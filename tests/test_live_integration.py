"""The whole live path: simulator -> TLS MQTT -> client -> hub -> recorder -> database."""

from __future__ import annotations

import asyncio
from pathlib import Path

from sqlalchemy import select

from print_farm_os.db import Database, migrate
from print_farm_os.db.models import Event, PrintRun
from print_farm_os.live.hub import LiveHub
from print_farm_os.live.status import Activity, Link
from print_farm_os.live.trust import TrustStore
from print_farm_os.secrets import MemorySecretStore
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import printers
from print_farm_os.sim import SimFarm, SimPrint, SimPrinter


async def wait(pred, timeout: float = 15.0) -> None:  # type: ignore[no-untyped-def]
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("timed out")


async def test_print_lifecycle_is_recorded(tmp_path: Path) -> None:
    sim = SimPrinter(serial="01P00SIM0000009", model="p1s", access_code="code1234", seed=3)
    farm = SimFarm([sim], speed=900, tick_s=0.05, cert_dir=tmp_path)
    await farm.start()
    db = Database(f"sqlite:///{(tmp_path / 'live.db').as_posix()}")
    migrate(db)
    secrets = MemorySecretStore()
    with db.session() as s:
        pid = printers.create(
            s,
            secrets,
            printers.PrinterInput(
                name="Sim",
                model_key="p1s",
                connection_kind="bambu-lan",
                host="127.0.0.1",
                port=farm.handles[sim.serial].port,
                serial=sim.serial,
                access_code="code1234",
                ams_units=1,
            ),
        ).id
        jid = job_svc.create(
            s, job_svc.JobInput(name="widget", print_time_min=20, copies=2, materials=["PLA"])
        ).id
    hub = LiveHub(db, secrets, TrustStore(tmp_path / "trust"))
    q = hub.subscribe()
    await hub.start()
    try:
        await wait(lambda: (st := hub.status(pid)) is not None and st.link == Link.ONLINE)
        sim.queue += [SimPrint("widget", 20, 80, 10), SimPrint("widget", 20, 80, 10, fail_at=0.5)]
        sim.idle_gap_min = 0.5

        def runs() -> list[PrintRun]:
            with db.session() as s:
                return list(s.scalars(select(PrintRun).order_by(PrintRun.id)))

        await wait(lambda: len(runs()) == 2 and runs()[1].outcome != "running", timeout=30)
        first, second = runs()
        assert (first.outcome, second.outcome) == ("success", "failed")
        assert first.job_id == jid and second.job_id == jid
        assert first.simulated and second.simulated
        with db.session() as s:
            job = job_svc.get(s, jid)
            assert job.copies_done == 1 and job.status == "queued"
            kinds = [e.kind for e in s.scalars(select(Event).order_by(Event.id))]
        assert kinds.count("print.started") == 2 and "print.failed" in kinds
        assert hub.status(pid).activity == Activity.FAILED  # type: ignore[union-attr]
        messages = []
        while not q.empty():
            messages.append(q.get_nowait())
        assert any('"type": "status"' in m for m in messages)
        assert any('"type": "event"' in m for m in messages)
        # The first print occupied the bed: open browsers are told to fetch the printer again.
        assert f'{{"type": "printer.changed", "printer_id": {pid}}}' in messages
        with db.session() as s:
            assert printers.get(s, pid).bed_clear is False
    finally:
        await hub.stop()
        await farm.stop()
        db.dispose()


async def test_pause_and_stop_through_the_hub(tmp_path: Path) -> None:
    sim = SimPrinter(serial="01P00SIM0000010", model="p1s", access_code="code1234", seed=4)
    farm = SimFarm([sim], speed=60, tick_s=0.05, cert_dir=tmp_path)
    await farm.start()
    db = Database(f"sqlite:///{(tmp_path / 'live.db').as_posix()}")
    migrate(db)
    secrets = MemorySecretStore()
    with db.session() as s:
        pid = printers.create(
            s,
            secrets,
            printers.PrinterInput(
                name="Sim",
                model_key="p1s",
                connection_kind="bambu-lan",
                host="127.0.0.1",
                port=farm.handles[sim.serial].port,
                serial=sim.serial,
                access_code="code1234",
            ),
        ).id
    hub = LiveHub(db, secrets, TrustStore(tmp_path / "trust"))
    await hub.start()
    try:
        await wait(lambda: hub.status(pid) is not None and hub.status(pid).link == Link.ONLINE)  # type: ignore[union-attr]
        sim.start_print(SimPrint("long", 600, 100, 50))
        await wait(lambda: hub.status(pid).activity == Activity.PRINTING)  # type: ignore[union-attr]
        await hub.command(pid, "pause")
        await wait(lambda: hub.status(pid).activity == Activity.PAUSED)  # type: ignore[union-attr]
        await hub.command(pid, "stop")
        with db.session() as s:
            await wait(
                lambda: s.scalar(select(PrintRun.outcome)) == "cancelled" or bool(s.expire_all())
            )
            run = s.scalars(select(PrintRun)).one()
        assert run.outcome == "cancelled"
    finally:
        await hub.stop()
        await farm.stop()
        db.dispose()
