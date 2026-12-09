"""Find Bambu printers on the LAN by listening for their SSDP NOTIFY messages.

Ports 1990/2021 for SSDP discovery are official (Bambu Lab network ports page); the header
names are community-documented. Discovery only listens: it sends nothing and needs no access
code. Windows may ask to allow Python through the firewall for UDP 2021.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass
from typing import Any

from ...services.registry import model_for_code

log = logging.getLogger(__name__)

SSDP_PORT = 2021
NT = "urn:bambulab-com:device:3dprinter:1"


@dataclass(frozen=True)
class Discovered:
    serial: str
    host: str
    name: str | None
    model_code: str | None
    model_key: str | None
    connect_mode: str | None  # "lan" or "cloud"
    bind_state: str | None  # "free" or "occupied"
    port: int | None = None  # only set by the development simulator

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_notify(data: bytes, sender_ip: str) -> Discovered | None:
    try:
        text = data.decode("utf-8", errors="replace")
    except Exception:  # pragma: no cover
        return None
    lines = text.split("\r\n") if "\r\n" in text else text.split("\n")
    if not lines or not (lines[0].startswith("NOTIFY") or lines[0].startswith("HTTP/1.1 200")):
        return None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip().lower()] = value.strip()
    nt = headers.get("nt") or headers.get("st") or ""
    if NT not in nt and "devmodel.bambu.com" not in headers:
        return None
    serial = headers.get("usn", "").strip()
    if not serial:
        return None
    code = headers.get("devmodel.bambu.com") or None
    spec = model_for_code(code) if code else None
    port_text = headers.get("devport.pfos-sim")
    return Discovered(
        serial=serial,
        host=headers.get("location") or sender_ip,
        name=headers.get("devname.bambu.com") or None,
        model_code=code,
        model_key=spec.key if spec else None,
        connect_mode=headers.get("devconnect.bambu.com") or None,
        bind_state=headers.get("devbind.bambu.com") or None,
        port=int(port_text) if port_text and port_text.isdigit() else None,
    )


class _Listener(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.found: dict[str, Discovered] = {}

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        d = parse_notify(data, str(addr[0]))
        if d is not None:
            self.found[d.serial] = d


async def discover(
    seconds: float = 6.0, port: int = SSDP_PORT, bind: str = "0.0.0.0"
) -> list[Discovered]:
    """Listen for ``seconds`` and return each printer heard (printers announce every few s)."""
    loop = asyncio.get_running_loop()
    try:
        transport, proto = await loop.create_datagram_endpoint(
            _Listener, local_addr=(bind, port), reuse_port=False, allow_broadcast=True
        )
    except OSError as exc:
        raise OSError(
            f"cannot listen on UDP {port} ({exc}). Another program is using it; Bambu Farm "
            "Manager and Bambu Studio's device discovery do. Close it, or add the printer by IP."
        ) from exc
    try:
        await asyncio.sleep(seconds)
    finally:
        transport.close()
    return sorted(proto.found.values(), key=lambda d: d.serial)
