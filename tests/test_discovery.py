from __future__ import annotations

import asyncio
import socket
from pathlib import Path

from print_farm_os.live.bambu.discovery import discover, parse_notify
from print_farm_os.sim import SimFarm, SimPrinter

# Header layout of a real printer's NOTIFY as published in the community gist cited in
# docs/bambu-protocol.md (serial and address changed).
NOTIFY = (
    b"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1990\r\nServer: UPnP/1.0\r\n"
    b"Location: 192.168.1.77\r\nNT: urn:bambulab-com:device:3dprinter:1\r\n"
    b"USN: 01P00A123456789\r\nCache-Control: max-age=1800\r\nDevModel.bambu.com: C12\r\n"
    b"DevName.bambu.com: Farm P1S\r\nDevSignal.bambu.com: -40\r\n"
    b"DevConnect.bambu.com: lan\r\nDevBind.bambu.com: free\r\n\r\n"
)


def test_parse_notify() -> None:
    d = parse_notify(NOTIFY, "10.0.0.1")
    assert d is not None
    assert (d.serial, d.host, d.model_key, d.name, d.connect_mode, d.bind_state) == (
        "01P00A123456789",
        "192.168.1.77",
        "p1s",
        "Farm P1S",
        "lan",
        "free",
    )


def test_model_codes_from_the_registry() -> None:
    for code, key in [
        ("N1", "a1-mini"),
        ("N2S", "a1"),
        ("C11", "p1p"),
        ("3DPrinter-X1-Carbon", "x1c"),
    ]:
        d = parse_notify(NOTIFY.replace(b"C12", code.encode()), "x")
        assert d is not None and d.model_key == key, code


def test_ignores_other_ssdp_traffic() -> None:
    assert parse_notify(b"M-SEARCH * HTTP/1.1\r\nST: ssdp:all\r\n\r\n", "x") is None
    assert parse_notify(b"NOTIFY * HTTP/1.1\r\nNT: upnp:rootdevice\r\nUSN: x\r\n\r\n", "x") is None
    assert parse_notify(b"garbage", "x") is None


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_discovers_simulated_printers(tmp_path: Path) -> None:
    port = _free_udp_port()
    farm = SimFarm(
        [
            SimPrinter(serial="0309DSIM0000001", model="a1-mini"),
            SimPrinter(serial="03919SIM0000002", model="a1"),
        ],
        tick_s=0.2,
        ssdp_port=port,
        cert_dir=tmp_path,
    )
    await farm.start()
    try:
        found = await discover(1.5, port=port, bind="127.0.0.1")
    finally:
        await farm.stop()
    assert [(d.serial, d.model_key) for d in found] == [
        ("0309DSIM0000001", "a1-mini"),
        ("03919SIM0000002", "a1"),
    ]
    assert all(d.port for d in found)
    await asyncio.sleep(0)
