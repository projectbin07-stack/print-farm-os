"""Owns printer connections, records their status changes and fans updates out to clients."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Protocol

from ..db import Database
from ..db.models import Event, Printer
from ..secrets import SecretStore, SecretStoreError, printer_secret_key
from ..services import events as event_svc
from ..services import maintenance
from ..services.registry import has_chamber_sensor
from .bambu.client import BambuConnection
from .notify import NotifyConfig, WebhookNotifier, send_test
from .recorder import record_transition
from .status import Link, PrinterStatus, StatusDelta
from .trust import TrustStore

log = logging.getLogger(__name__)

# Persist a status that only changed in temperatures or progress at most this often.
MAX_BROADCAST_HZ = 2.0
STOP_WINDOW_S = 600.0


class Connection(Protocol):
    printer_id: int

    @property
    def status(self) -> PrinterStatus: ...
    def start(self) -> None: ...
    def stop(self, timeout: float = 5.0) -> None: ...
    def send(self, command: str) -> int: ...


ConnectionFactory = Callable[..., Connection]
# Fields whose change is recorded (runs, events); others are broadcast only.
RECORDED = {"link", "activity", "task_name", "errors", "ams", "active_tray"}


class LiveHub:
    def __init__(
        self,
        db: Database,
        secrets: SecretStore,
        trust: TrustStore,
        *,
        connection_factory: ConnectionFactory = BambuConnection,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.db = db
        self.secrets = secrets
        self.trust = trust
        self._factory = connection_factory
        self._clock = clock
        self._connections: dict[int, Connection] = {}
        self._status: dict[int, PrinterStatus] = {}
        self._recorded: dict[int, PrinterStatus] = {}
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_sent: dict[int, float] = {}
        self._last_sent: dict[int, float] = {}
        self._pending: dict[int, asyncio.TimerHandle] = {}
        self._maintenance_task: asyncio.Task[None] | None = None
        self._connect_enabled = True
        self._notify = NotifyConfig()
        self.notifier = WebhookNotifier(lambda: self._notify)
        event_svc.listeners.append(self._on_event)

    # -- lifecycle ----------------------------------------------------------------------------

    async def start(self, connect: bool = True) -> None:
        self._loop = asyncio.get_running_loop()
        self._connect_enabled = connect
        self.refresh_settings()
        with self.db.session() as s:
            printers = list(s.query(Printer))
            for p in printers:
                self._status[p.id] = self._initial_status(p)
        if connect:
            for p in printers:
                self._connect(p)
        self._maintenance_task = asyncio.create_task(self._maintenance_loop())

    async def stop(self) -> None:
        if self._maintenance_task:
            self._maintenance_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._maintenance_task
        conns = list(self._connections.values())
        self._connections.clear()
        await asyncio.gather(*(asyncio.to_thread(c.stop) for c in conns))
        with contextlib.suppress(ValueError):
            event_svc.listeners.remove(self._on_event)
        await asyncio.to_thread(self.notifier.close)

    def refresh_settings(self) -> None:
        """Re-read settings the hub uses (notifications); called after they change."""
        from ..services import settings as settings_svc

        with self.db.session() as s:
            fs = settings_svc.get(s)
        self._notify = NotifyConfig(
            url=fs.webhook_url,
            format=fs.webhook_format,
            min_level=fs.notify_min_level,
            kinds=tuple(fs.notify_kinds),
        )

    async def test_notification(self) -> dict[str, Any]:
        """Send a test message with the saved notification settings."""
        cfg = self._notify
        result = await asyncio.to_thread(send_test, cfg)
        return {**result, "format": cfg.format}

    @property
    def notify_config(self) -> NotifyConfig:
        return self._notify

    def printer_changed(self, printer_id: int) -> None:
        """Tell clients that a printer row changed (for example its bed state)."""
        self._broadcast({"type": "printer.changed", "printer_id": printer_id})

    def _initial_status(self, p: Printer) -> PrinterStatus:
        if not self._connect_enabled and p.connection_kind != "manual":
            return PrinterStatus(
                p.id, link=Link.DISABLED, link_detail="printer connections are off (--no-connect)"
            )
        if p.connection_kind == "manual":
            return PrinterStatus(p.id, link=Link.DISABLED, link_detail="no connection (manual)")
        if not p.enabled:
            return PrinterStatus(p.id, link=Link.DISABLED, link_detail="disabled")
        if not p.has_access_code:
            return PrinterStatus(p.id, link=Link.DISABLED, link_detail="no access code stored")
        return PrinterStatus(p.id, link=Link.CONNECTING)

    def _connect(self, p: Printer) -> None:
        if not self._connect_enabled:
            return
        if p.connection_kind != "bambu-lan" or not p.enabled or not p.has_access_code:
            return
        try:
            code = self.secrets.get(printer_secret_key(p.id))
        except SecretStoreError as exc:
            self._apply(PrinterStatus(p.id, link=Link.DISABLED, link_detail=str(exc)))
            return
        if not code or not p.host or not p.serial:
            self._apply(
                PrinterStatus(
                    p.id,
                    link=Link.DISABLED,
                    link_detail="access code missing from the credential store",
                )
            )
            return
        conn = self._factory(
            printer_id=p.id,
            host=p.host,
            port=p.port or 8883,
            serial=p.serial,
            access_code=code,
            trust=self.trust,
            on_status=self._from_thread,
            chamber_sensor=has_chamber_sensor(p.model_key),
        )
        self._connections[p.id] = conn
        conn.start()

    async def reload_printer(self, printer_id: int) -> None:
        """Reconnect one printer after it was added, edited or removed."""
        old = self._connections.pop(printer_id, None)
        if old is not None:
            await asyncio.to_thread(old.stop)
        with self.db.session() as s:
            p = s.get(Printer, printer_id)
            if p is None:
                self._status.pop(printer_id, None)
                self._recorded.pop(printer_id, None)
                self._broadcast({"type": "printer.removed", "printer_id": printer_id})
                return
            status = self._initial_status(p)
        self._status[printer_id] = status
        self._recorded.pop(printer_id, None)
        self._broadcast({"type": "status", "status": status.to_dict()})
        with self.db.session() as s:
            p = s.get(Printer, printer_id)
            if p is not None:
                self._connect(p)

    # -- status flow --------------------------------------------------------------------------

    def _from_thread(self, status: PrinterStatus) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._apply, status)

    def _apply(self, status: PrinterStatus) -> None:
        pid = status.printer_id
        self._status[pid] = status
        before = self._recorded.get(pid)
        delta = StatusDelta.between(before, status) if before else None
        if before is None or (delta and delta.changed & RECORDED):
            self._record(before, status)
        # Throttle broadcasts that only carry temperature/progress changes.
        now = time.monotonic()
        important = before is None or (delta is not None and bool(delta.changed & RECORDED))
        if important or now - self._last_sent.get(pid, 0.0) >= 1.0 / MAX_BROADCAST_HZ:
            self._send_status(pid)
        elif pid not in self._pending and self._loop is not None:
            wait = 1.0 / MAX_BROADCAST_HZ - (now - self._last_sent.get(pid, 0.0))
            self._pending[pid] = self._loop.call_later(wait, self._send_status, pid)

    def _send_status(self, pid: int) -> None:
        handle = self._pending.pop(pid, None)
        if handle is not None:
            handle.cancel()
        status = self._status.get(pid)
        if status is not None:
            self._last_sent[pid] = time.monotonic()
            self._broadcast({"type": "status", "status": status.to_dict()})

    def _record(self, before: PrinterStatus | None, after: PrinterStatus) -> None:
        stop_at = self._stop_sent.get(after.printer_id)
        stop_requested = stop_at is not None and time.monotonic() - stop_at < STOP_WINDOW_S
        try:
            with self.db.session() as s:
                printer = s.get(Printer, after.printer_id)
                bed_before = printer.bed_clear if printer is not None else None
                record_transition(s, before, after, self._clock(), stop_requested=stop_requested)
                bed_changed = printer is not None and printer.bed_clear != bed_before
            self._recorded[after.printer_id] = after
            if bed_changed:
                # A print started (or a finished one was first seen): the bed is occupied.
                self.printer_changed(after.printer_id)
            if stop_requested and after.activity.value in ("failed", "idle", "finished"):
                self._stop_sent.pop(after.printer_id, None)
        except Exception:
            log.exception("recording status of printer %s failed", after.printer_id)

    # -- queries and commands -----------------------------------------------------------------

    def statuses(self) -> dict[int, PrinterStatus]:
        return dict(self._status)

    def status(self, printer_id: int) -> PrinterStatus | None:
        return self._status.get(printer_id)

    async def command(self, printer_id: int, command: str) -> int:
        conn = self._connections.get(printer_id)
        if conn is None:
            raise ConnectionError("printer has no live connection")
        seq = await asyncio.to_thread(conn.send, command)
        if command == "stop":
            self._stop_sent[printer_id] = time.monotonic()
        with self.db.session() as s:
            p = s.get(Printer, printer_id)
            event_svc.record(
                s,
                f"command.{command}",
                f"Sent {command} to {p.name if p else printer_id}",
                printer_id=printer_id,
                data={"sequence_id": seq},
            )
        return seq

    def signing_required(self, printer_id: int) -> bool | None:
        conn = self._connections.get(printer_id)
        return getattr(conn, "signing_required", None)

    def connection(self, printer_id: int) -> Connection | None:
        """The live connection of a printer, if it has one (read by the diagnostics endpoint)."""
        return self._connections.get(printer_id)

    # -- subscribers --------------------------------------------------------------------------

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, message: dict[str, Any]) -> None:
        text = json.dumps(message, default=str)
        for q in list(self._subscribers):
            try:
                q.put_nowait(text)
            except asyncio.QueueFull:
                self._subscribers.discard(q)  # a stalled client is dropped, not waited for

    def _on_event(self, ev: Event) -> None:
        event: dict[str, Any] = {
            "id": ev.id,
            "ts": ev.ts.isoformat() if ev.ts else None,
            "level": ev.level,
            "kind": ev.kind,
            "printer_id": ev.printer_id,
            "message": ev.message,
            "simulated": bool((ev.data or {}).get("simulated")),
        }
        self.notifier.notify(event)
        payload = {"type": "event", "event": event}
        loop = self._loop
        if loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._broadcast(payload)
        else:
            loop.call_soon_threadsafe(self._broadcast, payload)

    async def _maintenance_loop(self) -> None:
        while True:
            try:
                with self.db.session() as s:
                    maintenance.check_due(s, self._clock())
            except Exception:
                log.exception("maintenance check failed")
            await asyncio.sleep(600)
