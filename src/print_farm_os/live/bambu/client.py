"""One LAN MQTT connection to a Bambu Lab printer.

Runs on its own thread (paho-mqtt), keeps the merged report state, and hands every new
``PrinterStatus`` to ``on_status``. The callback is called from that thread; the hub moves
it onto the asyncio loop.
"""

from __future__ import annotations

import copy
import logging
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from ..status import Link, PrinterStatus
from ..trust import (
    TrustStore,
    UntrustedCertificate,
    client_context,
    fetch_fingerprint,
    fingerprint_of,
)
from . import protocol

log = logging.getLogger(__name__)

PUSHALL_MIN_INTERVAL_S = 300.0  # OpenBambuAPI: not more often than every 5 minutes (P1P)
STALE_AFTER_S = 90.0  # no report for this long: the link is considered offline
BACKOFF_S = (2.0, 5.0, 10.0, 30.0, 60.0)

# A report that carries all of these (and is not tiny) is a full state, not a delta.
FULL_REPORT_KEYS = ("gcode_state", "mc_percent", "mc_remaining_time", "nozzle_temper", "bed_temper")
FULL_REPORT_MIN_KEYS = 15

StatusCallback = Callable[[PrinterStatus], None]


def looks_full(update: Mapping[str, Any]) -> bool:
    """Whether a report message is a full state (the answer to pushall) rather than a delta."""
    p = update.get("print")
    return (
        isinstance(p, Mapping)
        and len(p) >= FULL_REPORT_MIN_KEYS
        and all(k in p for k in FULL_REPORT_KEYS)
    )


class BambuConnection:
    def __init__(
        self,
        *,
        printer_id: int,
        host: str,
        serial: str,
        access_code: str,
        trust: TrustStore,
        on_status: StatusCallback,
        port: int = protocol.MQTT_PORT,
        chamber_sensor: bool = False,
        simulated: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.printer_id = printer_id
        self.host = host
        self.port = port
        self.serial = serial
        self._access_code = access_code
        self._trust = trust
        self._on_status = on_status
        self._chamber_sensor = chamber_sensor
        self._simulated = simulated
        self._clock = clock
        self._state: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._thread: threading.Thread | None = None
        self._client: mqtt.Client | None = None
        self._sequence = 0
        self._last_pushall = 0.0
        self._last_report = 0.0
        self.signing_required: bool | None = None
        # Counters for diagnostics; they are never used to make decisions.
        self.messages_received = 0
        self.full_reports = 0
        self._last_message: float | None = None
        self._status = PrinterStatus(printer_id, link=Link.CONNECTING, simulated=simulated)

    # -- public -------------------------------------------------------------------------------

    @property
    def status(self) -> PrinterStatus:
        return self._status

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name=f"bambu-{self.printer_id}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        client = self._client
        if client is not None:
            client.disconnect()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def send(self, command: str) -> int:
        """Publish pause/resume/stop. Returns the sequence id used. Raises if not connected."""
        client = self._client
        if client is None or not self._connected.is_set():
            raise ConnectionError("printer is not connected")
        with self._lock:
            self._sequence += 1
            seq = self._sequence
        info = client.publish(
            protocol.request_topic(self.serial), protocol.print_command(command, seq), qos=1
        )
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f"publish failed: {mqtt.error_string(info.rc)}")
        log.info("printer %s: sent %s (sequence %s)", self.printer_id, command, seq)
        return seq

    def raw_state(self) -> dict[str, Any]:
        """A copy of the merged report state as last received (for diagnostics)."""
        with self._lock:
            return copy.deepcopy(self._state)

    def last_message_age_s(self) -> float | None:
        """Seconds since the last report message, or None if none has arrived yet."""
        last = self._last_message
        return None if last is None else max(0.0, time.monotonic() - last)

    def request_full_state(self, force: bool = False) -> bool:
        client = self._client
        now = time.monotonic()
        if client is None or not self._connected.is_set():
            return False
        if not force and now - self._last_pushall < PUSHALL_MIN_INTERVAL_S:
            return False
        self._last_pushall = now
        client.publish(protocol.request_topic(self.serial), protocol.pushall(), qos=0)
        return True

    # -- internals ----------------------------------------------------------------------------

    def _emit(self, status: PrinterStatus) -> None:
        self._status = status
        try:
            self._on_status(status)
        except Exception:  # a broken consumer must not kill the connection thread
            log.exception("status consumer failed for printer %s", self.printer_id)

    def _set_link(self, link: Link, detail: str | None = None) -> None:
        if self._status.link != link or self._status.link_detail != detail:
            self._emit(self._status.with_(link=link, link_detail=detail, updated_at=self._clock()))

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            outcome = self._session()
            if self._stop.is_set():
                break
            if outcome in (Link.AUTH_FAILED, Link.UNTRUSTED):
                # Retrying with the same credentials or certificate will not help; wait long.
                delay = 300.0
            else:
                delay = BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)]
                attempt = 0 if outcome == Link.ONLINE else attempt + 1
            self._stop.wait(delay)
        self._set_link(Link.DISABLED, "stopped")

    def _session(self) -> Link:
        """One connection attempt and its lifetime. Returns the reason it ended."""
        self._set_link(Link.CONNECTING)
        identity = self.serial
        try:
            seen = fetch_fingerprint(self.host, self.port)
            pinned = self._trust.pinned(identity)
            if pinned is not None and pinned != seen:
                raise UntrustedCertificate(pinned, seen)
        except UntrustedCertificate as exc:
            log.warning("printer %s: %s", self.printer_id, exc)
            self._set_link(Link.UNTRUSTED, str(exc))
            return Link.UNTRUSTED
        except (OSError, ssl.SSLError) as exc:
            self._set_link(Link.OFFLINE, f"cannot reach {self.host}:{self.port}: {exc}")
            return Link.OFFLINE

        result: dict[str, Any] = {"rc": None}
        done = threading.Event()
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=f"print-farm-os-{self.printer_id}-{int(time.time())}",
            protocol=mqtt.MQTTv311,
        )
        client.username_pw_set(protocol.USERNAME, self._access_code)
        client.tls_set_context(client_context())
        client.tls_insecure_set(True)  # identity is checked by fingerprint instead

        def on_connect(c: mqtt.Client, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
            result["rc"] = rc
            if rc != 0:
                done.set()
                return
            sock = c.socket()
            der = sock.getpeercert(binary_form=True) if isinstance(sock, ssl.SSLSocket) else None
            if not der or fingerprint_of(der) != seen:
                result["rc"] = "untrusted"
                done.set()
                return
            self._trust.check(identity, seen)
            c.subscribe(protocol.report_topic(self.serial), qos=0)
            self._connected.set()
            self._last_report = time.monotonic()
            self.request_full_state(force=True)
            self._set_link(Link.ONLINE)

        def on_message(_c: mqtt.Client, _u: Any, msg: mqtt.MQTTMessage) -> None:
            update = protocol.decode(bytes(msg.payload))
            if update is None:
                return
            self._last_report = self._last_message = time.monotonic()
            with self._lock:
                self.messages_received += 1
                if looks_full(update):
                    self.full_reports += 1
                protocol.merge(self._state, update)
                snapshot = self._state
                self.signing_required = protocol.signing_required(snapshot)
                status = protocol.to_status(
                    self.printer_id,
                    snapshot,
                    now=self._clock(),
                    chamber_sensor=self._chamber_sensor,
                    simulated=self._simulated,
                )
            self._emit(status)

        def on_disconnect(_c: mqtt.Client, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
            if result["rc"] is None:
                result["rc"] = rc
            done.set()

        client.on_connect = on_connect
        client.on_message = on_message
        client.on_disconnect = on_disconnect
        self._client = client
        try:
            client.connect(self.host, self.port, keepalive=30)
        except (OSError, ssl.SSLError) as exc:
            self._client = None
            self._set_link(Link.OFFLINE, f"MQTT connect failed: {exc}")
            return Link.OFFLINE
        client.loop_start()
        try:
            while not self._stop.is_set() and not done.wait(1.0):
                if self._connected.is_set():
                    if time.monotonic() - self._last_report > STALE_AFTER_S:
                        self._set_link(Link.OFFLINE, "no report for 90 s")
                        break
                    self.request_full_state()
        finally:
            self._connected.clear()
            client.disconnect()
            client.loop_stop()
            self._client = None

        rc = result["rc"]
        if rc == "untrusted":
            self._set_link(Link.UNTRUSTED, "certificate changed during connect")
            return Link.UNTRUSTED
        if rc is not None and _is_auth_failure(rc):
            self._set_link(Link.AUTH_FAILED, "printer refused the access code")
            return Link.AUTH_FAILED
        if self._stop.is_set():
            return Link.DISABLED
        if self._status.link == Link.ONLINE:
            self._set_link(Link.OFFLINE, "connection closed")
            return Link.ONLINE  # it was up; retry quickly
        self._set_link(Link.OFFLINE, f"connection ended ({rc})")
        return Link.OFFLINE


def _is_auth_failure(rc: Any) -> bool:
    value = getattr(rc, "value", rc)
    # MQTT 3.1.1 CONNACK: 4 bad username or password, 5 not authorised (paho v2 maps to 134/135).
    return value in (4, 5, 134, 135)


is_auth_failure = _is_auth_failure
