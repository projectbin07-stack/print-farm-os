"""Serve a recorded capture as a printer, so the whole app can run against real telemetry.

The replay is a TLS MQTT server on localhost, built on the simulator's broker. It publishes the
capture's reports with their original timing. Every message it sends carries
``"simulated": true`` and ``"replay": true`` inside ``print``: replayed telemetry is a
recording, and nothing derived from it may be mistaken for a live printer.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..live.bambu import protocol
from ..live.bambu.client import looks_full
from ..sim.certs import server_context
from ..sim.mqtt import MiniBroker

log = logging.getLogger(__name__)

DEFAULT_SERIAL = "00REPLAY0000001"
DEFAULT_ACCESS_CODE = "12345678"
CAPTURE_MEMBER = "capture.jsonl"
# The same rules the app applies to a printer's serial and access code, so the replay can be added.
_SERIAL = re.compile(r"^[A-Za-z0-9]{6,32}$")
_ACCESS = re.compile(r"^[A-Za-z0-9]{4,32}$")


class CaptureError(ValueError):
    """The capture file cannot be used."""


@dataclass(frozen=True)
class Frame:
    t: float
    payload: dict[str, Any]


@dataclass
class Capture:
    frames: list[Frame]
    source: str
    skipped: int = 0  # lines that held no usable report

    @property
    def duration_s(self) -> float:
        return self.frames[-1].t - self.frames[0].t if self.frames else 0.0


def parse_capture(text: str, source: str = "capture") -> Capture:
    frames: list[Frame] = []
    skipped = 0
    last = 0.0
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise CaptureError(f"{source} line {n} is not JSON: {exc.msg}") from exc
        if not isinstance(entry, dict):
            skipped += 1  # a line of another shape
            continue
        # A line without a usable time is placed one second after the line before it.
        t = entry.get("t")
        last = float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else last + 1.0
        payload = entry.get("payload")
        if isinstance(payload, str):
            payload = protocol.decode(payload.encode())
        if not isinstance(payload, dict):
            skipped += 1  # a message that was not a JSON object when it was captured
            continue
        frames.append(Frame(last, payload))
    if not frames:
        raise CaptureError(f"{source} holds no report messages")
    frames.sort(key=lambda f: f.t)
    return Capture(frames, source, skipped)


def load_capture(path: Path) -> Capture:
    """Read a ``capture.jsonl`` file, or the ``capture.jsonl`` inside a validation zip."""
    if not path.is_file():
        raise CaptureError(f"{path} does not exist")
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            member = (
                CAPTURE_MEMBER
                if CAPTURE_MEMBER in names
                else next((n for n in names if n.endswith(".jsonl")), None)
            )
            if member is None:
                raise CaptureError(f"{path.name} contains no {CAPTURE_MEMBER}")
            text = z.read(member).decode("utf-8")
        return parse_capture(text, f"{path.name}:{member}")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise CaptureError(f"{path.name} is not a text capture or a validation zip") from exc
    return parse_capture(text, path.name)


def mark(payload: dict[str, Any]) -> dict[str, Any]:
    """A copy of a report labelled as replayed, simulated telemetry."""
    out = copy.deepcopy(payload)
    p = out.get("print")
    if not isinstance(p, dict):
        p = {}
        out["print"] = p
    p["simulated"] = True
    p["replay"] = True
    return out


class ReplayServer:
    """One replayed printer. Playback starts when a client subscribes to its report topic."""

    def __init__(
        self,
        capture: Capture,
        *,
        serial: str = DEFAULT_SERIAL,
        access_code: str = DEFAULT_ACCESS_CODE,
        host: str = "127.0.0.1",
        speed: float = 1.0,
        loop: bool = False,
        cert_dir: Path | None = None,
        reuse_certificate: bool = False,
    ) -> None:
        if not _SERIAL.match(serial):
            raise CaptureError("serial must be 6-32 letters and digits")
        if not _ACCESS.match(access_code):
            raise CaptureError("access code must be 4-32 letters and digits")
        if speed <= 0:
            raise CaptureError("speed must be greater than 0")
        self.capture = capture
        self.serial = serial
        self.access_code = access_code
        self.host = host
        self.speed = speed
        self.loop = loop
        self._cert_dir = cert_dir
        self._reuse_certificate = reuse_certificate
        self._broker = MiniBroker(
            protocol.USERNAME, access_code, self._on_publish, self._on_subscribe
        )
        self._server: asyncio.base_events.Server | None = None
        self._task: asyncio.Task[None] | None = None
        self._state: dict[str, Any] = {}
        self._first_full = next((f.payload for f in capture.frames if looks_full(f.payload)), None)
        self.port = 0
        self.sent = 0
        self.cycles = 0
        self.finished = asyncio.Event()

    @property
    def report_topic(self) -> str:
        return protocol.report_topic(self.serial)

    @property
    def broker(self) -> MiniBroker:
        return self._broker

    async def start(self, port: int = 0) -> int:
        ctx = server_context(self.serial, self._cert_dir, reuse=self._reuse_certificate)
        self._server = await asyncio.start_server(self._broker.handle, self.host, port, ssl=ctx)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._broker.drop_all()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # -- broker callbacks -------------------------------------------------------------------------

    def _on_subscribe(self, topic: str) -> None:
        if topic != self.report_topic:
            return
        if self._task is None or self._task.done():
            self.finished.clear()
            self._task = asyncio.get_running_loop().create_task(self._play())

    def _on_publish(self, topic: str, payload: bytes) -> None:
        if topic != protocol.request_topic(self.serial):
            return
        message = protocol.decode(payload) or {}
        pushing = message.get("pushing")
        if isinstance(pushing, dict) and pushing.get("command") == "pushall":
            full = self._state or self._first_full
            if full:
                self._send(mark(full))
        # Anything else (pause, resume, stop ...) is ignored: a recording cannot be controlled.

    # -- playback ---------------------------------------------------------------------------------

    def _send(self, payload: dict[str, Any]) -> None:
        self._broker.publish(self.report_topic, json.dumps(payload).encode())
        self.sent += 1

    async def _play(self) -> None:
        loop = asyncio.get_running_loop()
        frames = self.capture.frames
        origin = frames[0].t
        while True:
            self._state = {}
            started = loop.time()
            for frame in frames:
                wait = (frame.t - origin) / self.speed - (loop.time() - started)
                if wait > 0:
                    await asyncio.sleep(wait)
                payload = mark(frame.payload)
                try:
                    protocol.merge(self._state, payload)
                except Exception:  # a report the merge cannot take is still replayed as it is
                    log.exception("replay: merging a recorded report failed")
                self._send(payload)
            self.cycles += 1
            if not self.loop:
                break
            await asyncio.sleep(max(0.05, 1.0 / self.speed))
        self.finished.set()
