"""Run simulated printers: each is a TLS MQTT server on its own port, ticking in real time.

``speed`` multiplies time: 60 runs one simulated hour per real minute.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import ssl
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ..live.bambu import protocol
from .certs import server_context
from .mqtt import MiniBroker
from .printer import MODEL_CODES, SimPrinter

log = logging.getLogger(__name__)


@dataclass
class SimHandle:
    printer: SimPrinter
    broker: MiniBroker
    server: asyncio.base_events.Server
    port: int
    ssl_context: ssl.SSLContext
    commands: list[str] = field(default_factory=list)

    @property
    def topic(self) -> str:
        return protocol.report_topic(self.printer.serial)

    def push_full(self) -> None:
        self.broker.publish(self.topic, json.dumps(self.printer.full_report()).encode())
        self.printer.mark_full_sent()


class SimFarm:
    def __init__(
        self,
        printers: Iterable[SimPrinter],
        *,
        host: str = "127.0.0.1",
        speed: float = 1.0,
        tick_s: float = 1.0,
        ssdp_port: int | None = None,
        cert_dir: Path | None = None,
    ) -> None:
        self.printers = list(printers)
        self.host = host
        self.speed = speed
        self.tick_s = tick_s
        self.ssdp_port = ssdp_port
        self.cert_dir = cert_dir
        self.handles: dict[str, SimHandle] = {}
        self._task: asyncio.Task[None] | None = None

    async def start(self, base_port: int = 0) -> None:
        for n, p in enumerate(self.printers):
            handle = await self._serve(p, base_port + n if base_port else 0)
            self.handles[p.serial] = handle
            log.info("simulated %s (%s) on %s:%s", p.name, p.model, self.host, handle.port)
        self._task = asyncio.create_task(self._loop())

    async def _serve(self, p: SimPrinter, port: int) -> SimHandle:
        ctx = server_context(p.serial, self.cert_dir)
        holder: dict[str, SimHandle] = {}

        def on_publish(topic: str, payload: bytes) -> None:
            h = holder["h"]
            if topic != protocol.request_topic(p.serial):
                return
            msg = protocol.decode(payload) or {}
            if msg.get("pushing", {}).get("command") == "pushall":
                h.push_full()
            cmd = msg.get("print", {}).get("command")
            if isinstance(cmd, str):
                h.commands.append(cmd)
                if p.signing_required:
                    log.info("%s: refusing unsigned %s (signing required)", p.name, cmd)
                elif p.command(cmd):
                    h.push_full()

        broker = MiniBroker(protocol.USERNAME, p.access_code, on_publish)
        server = await asyncio.start_server(broker.handle, self.host, port, ssl=ctx)
        actual = server.sockets[0].getsockname()[1]
        holder["h"] = SimHandle(p, broker, server, actual, ctx)
        return holder["h"]

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.tick_s)
            for h in self.handles.values():
                h.printer.advance(self.tick_s * self.speed / 60.0)
                delta = h.printer.delta_report()
                if delta:
                    h.broker.publish(h.topic, json.dumps(delta).encode())
            if self.ssdp_port:
                self._announce()

    def _announce(self) -> None:
        assert self.ssdp_port
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for h in self.handles.values():
                p = h.printer
                msg = (
                    "NOTIFY * HTTP/1.1\r\n"
                    "HOST: 239.255.255.250:1990\r\n"
                    "Server: Buildroot/2018.02-rc3 UPnP/1.0 ssdpd/1.8\r\n"
                    f"Location: {self.host}\r\nNT: urn:bambulab-com:device:3dprinter:1\r\n"
                    f"USN: {p.serial}\r\nCache-Control: max-age=1800\r\n"
                    f"DevModel.bambu.com: {MODEL_CODES.get(p.model, '')}\r\n"
                    f"DevName.bambu.com: {p.name}\r\nDevConnect.bambu.com: lan\r\n"
                    f"DevBind.bambu.com: free\r\nDevPort.pfos-sim: {h.port}\r\n\r\n"
                )
                s.sendto(msg.encode(), ("127.0.0.1", self.ssdp_port))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        for h in self.handles.values():
            h.broker.drop_all()
            h.server.close()
            await h.server.wait_closed()
