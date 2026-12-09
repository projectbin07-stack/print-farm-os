"""The real Bambu LAN client against the simulator, over TLS sockets on localhost."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from print_farm_os.live.bambu.client import BambuConnection
from print_farm_os.live.status import Activity, Link, PrinterStatus
from print_farm_os.live.trust import TrustStore
from print_farm_os.sim import SimFarm, SimPrint, SimPrinter


class Recorder:
    def __init__(self) -> None:
        self.statuses: list[PrinterStatus] = []
        self.cond = threading.Condition()

    def __call__(self, s: PrinterStatus) -> None:
        with self.cond:
            self.statuses.append(s)
            self.cond.notify_all()

    async def wait_for(self, pred, timeout: float = 10.0) -> PrinterStatus:  # type: ignore[no-untyped-def]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            with self.cond:
                for s in reversed(self.statuses):
                    if pred(s):
                        return s
            await asyncio.sleep(0.05)
        last = self.statuses[-1] if self.statuses else None
        raise AssertionError(f"condition not met; last status {last}")


async def _farm(tmp_path: Path, **kw) -> tuple[SimFarm, SimPrinter]:  # type: ignore[no-untyped-def]
    p = SimPrinter(serial="01S00SIM0000001", model="p1s", access_code="abcd1234", seed=1, **kw)
    farm = SimFarm([p], speed=600, tick_s=0.05, cert_dir=tmp_path)
    await farm.start()
    return farm, p


def _conn(
    farm: SimFarm, p: SimPrinter, tmp_path: Path, rec: Recorder, code: str = "abcd1234"
) -> BambuConnection:
    return BambuConnection(
        printer_id=7,
        host="127.0.0.1",
        port=farm.handles[p.serial].port,
        serial=p.serial,
        access_code=code,
        trust=TrustStore(tmp_path / "trust"),
        on_status=rec,
        simulated=True,
    )


async def test_connects_reads_state_and_follows_a_print(tmp_path: Path) -> None:
    farm, p = await _farm(tmp_path)
    rec = Recorder()
    conn = _conn(farm, p, tmp_path, rec)
    conn.start()
    try:
        idle = await rec.wait_for(lambda s: s.link == Link.ONLINE and s.activity == Activity.IDLE)
        assert idle.ams and len(idle.ams[0].trays) == 4
        assert idle.ams[0].trays[2].material == "PETG"
        assert idle.ams[0].trays[2].color_hex == "#0A6CFF"
        assert idle.chamber_c is None  # no chamber sensor declared for this connection
        assert idle.simulated

        p.start_print(SimPrint("bracket-x4", minutes=30, layers=120, grams=40), tray=(0, 2))
        running = await rec.wait_for(
            lambda s: s.activity == Activity.PRINTING and (s.layer or 0) > 0
        )
        assert running.task_name == "bracket-x4"
        assert running.total_layers == 120
        assert running.active_tray == (0, 2)
        done = await rec.wait_for(lambda s: s.activity == Activity.FINISHED, timeout=15)
        assert done.progress_pct == 100
        # 40 g came out of a tray seeded with 700 g of 1000 g: 660 g left is 66%
        tray = done.ams[0].trays[2]
        assert tray.remaining_pct == 66
    finally:
        conn.stop()
        await farm.stop()


async def test_pause_resume_stop_reach_the_printer(tmp_path: Path) -> None:
    farm, p = await _farm(tmp_path)
    rec = Recorder()
    conn = _conn(farm, p, tmp_path, rec)
    conn.start()
    try:
        await rec.wait_for(lambda s: s.link == Link.ONLINE)
        p.start_print(SimPrint("long", minutes=10_000, layers=500, grams=100))
        await rec.wait_for(lambda s: s.activity == Activity.PRINTING)
        await asyncio.to_thread(conn.send, "pause")
        await rec.wait_for(lambda s: s.activity == Activity.PAUSED)
        await asyncio.to_thread(conn.send, "resume")
        await rec.wait_for(lambda s: s.activity == Activity.PRINTING)
        await asyncio.to_thread(conn.send, "stop")
        failed = await rec.wait_for(lambda s: s.activity == Activity.FAILED)
        assert failed.errors and failed.errors[0].code == "0300400C"
        assert farm.handles[p.serial].commands == ["pause", "resume", "stop"]
    finally:
        conn.stop()
        await farm.stop()


async def test_wrong_access_code_is_auth_failed(tmp_path: Path) -> None:
    farm, p = await _farm(tmp_path)
    rec = Recorder()
    conn = _conn(farm, p, tmp_path, rec, code="wrong")
    conn.start()
    try:
        s = await rec.wait_for(lambda s: s.link == Link.AUTH_FAILED)
        assert "access code" in (s.link_detail or "")
        assert farm.handles[p.serial].broker.rejected >= 1
    finally:
        conn.stop()
        await farm.stop()


async def test_changed_certificate_is_refused_before_sending_the_code(tmp_path: Path) -> None:
    farm, p = await _farm(tmp_path)
    trust = TrustStore(tmp_path / "trust")
    trust.pin(p.serial, "0" * 64)  # a different printer was pinned under this serial
    rec = Recorder()
    conn = _conn(farm, p, tmp_path, rec)
    conn._trust = trust
    conn.start()
    try:
        s = await rec.wait_for(lambda s: s.link == Link.UNTRUSTED)
        assert "fingerprint changed" in (s.link_detail or "")
        # The access code was never offered: no MQTT session, accepted or rejected.
        h = farm.handles[p.serial].broker
        assert h.connections == 0 and h.rejected == 0
    finally:
        conn.stop()
        await farm.stop()


async def test_first_connection_pins_the_certificate(tmp_path: Path) -> None:
    farm, p = await _farm(tmp_path)
    rec = Recorder()
    conn = _conn(farm, p, tmp_path, rec)
    conn.start()
    try:
        await rec.wait_for(lambda s: s.link == Link.ONLINE)
        assert TrustStore(tmp_path / "trust").pinned(p.serial) is not None
    finally:
        conn.stop()
        await farm.stop()


async def test_unreachable_printer_is_offline(tmp_path: Path) -> None:
    rec = Recorder()
    conn = BambuConnection(
        printer_id=1,
        host="127.0.0.1",
        port=1,
        serial="X",
        access_code="x",
        trust=TrustStore(tmp_path),
        on_status=rec,
    )
    conn.start()
    try:
        s = await rec.wait_for(lambda s: s.link == Link.OFFLINE)
        assert "cannot reach" in (s.link_detail or "")
    finally:
        conn.stop()
