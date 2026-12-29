"""The demo's data and its simulated operator."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from print_farm_os import demo
from print_farm_os.db import Database
from print_farm_os.db.models import Event, Job, Order, Printer, PrintRun, Product, Spool
from print_farm_os.live.recorder import record_transition
from print_farm_os.live.status import Activity, Link, PrinterStatus
from print_farm_os.secrets import MemorySecretStore
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import orders, printers
from print_farm_os.services import products as product_svc
from print_farm_os.sim import SimPrint, SimPrinter

from .conftest import T0

ACTIVITY = {
    "IDLE": Activity.IDLE,
    "PREPARE": Activity.PREPARING,
    "RUNNING": Activity.PRINTING,
    "PAUSE": Activity.PAUSED,
    "FINISH": Activity.FINISHED,
    "FAILED": Activity.FAILED,
}


class Hub:
    """Stands in for the live hub: statuses out, change notices in."""

    def __init__(self) -> None:
        self.current: dict[int, PrinterStatus] = {}
        self.changed: list[int] = []

    def statuses(self) -> dict[int, PrinterStatus]:
        return self.current

    def printer_changed(self, printer_id: int) -> None:
        self.changed.append(printer_id)


def farm_for(sims: list[SimPrinter]) -> Any:
    return SimpleNamespace(
        handles={sim.serial: SimpleNamespace(port=18000 + n) for n, sim in enumerate(sims)}
    )


def sync(db: Database, hub: Hub, sims: list[SimPrinter], now: datetime) -> None:
    """What the live hub does with telemetry: turn each simulator's state into a status and
    hand the change to the recorder."""
    by_serial = {sim.serial: sim for sim in sims}
    with db.session() as s:
        for p in s.scalars(select(Printer)):
            sim = by_serial[p.serial]
            after = PrinterStatus(
                p.id,
                link=Link.ONLINE,
                activity=ACTIVITY[sim.state],
                task_name=sim.print_job.name if sim.print_job else None,
                simulated=True,
            )
            record_transition(s, hub.current.get(p.id), after, now)
            hub.current[p.id] = after


def demo_farm(db: Database) -> tuple[list[SimPrinter], Hub, demo.Operator]:
    sims = demo.make_printers()
    for sim in sims:
        sim.failure_rate = 0.0  # failures are tested on their own
    with db.session() as s:
        demo.prepare(s, MemorySecretStore(), sims, farm_for(sims))
    hub = Hub()
    sync(db, hub, sims, T0)
    return sims, hub, demo.Operator(db, hub, sims, speed=60.0)


def counts(db: Database) -> dict[str, int]:
    with db.session() as s:
        return {
            m.__name__: len(s.scalars(select(m)).all())
            for m in (Printer, Product, Order, Job, Spool)
        }


def finish_a_print(db: Database, hub: Hub, sims: list[SimPrinter], name: str = "Cable clip") -> int:
    sim = sims[0]
    sim.start_print(SimPrint(name, 10, 20, 5.0))
    sim.advance(3.5)  # heat-up
    sync(db, hub, sims, T0 + timedelta(minutes=4))
    sim.advance(10)
    assert sim.state == "FINISH"
    sync(db, hub, sims, T0 + timedelta(minutes=14))
    with db.session() as s:
        p = s.scalar(select(Printer).where(Printer.serial == sim.serial))
        assert p is not None and p.bed_clear is False
        return p.id


def test_demo_database_has_a_catalogue_orders_and_a_quote(db: Database) -> None:
    demo_farm(db)
    with db.session() as s:
        assert [p.connection_kind for p in s.scalars(select(Printer))] == ["bambu-lan"] * 4
        catalogue = {p["name"]: p for p in product_svc.describe_all(s)}
        assert len(catalogue) == 6
        unsliced = catalogue.pop("Wall bracket")
        assert unsliced["cost"]["total"] is None and unsliced["cost"]["missing"]
        assert unsliced["suggested_price"] is None and unsliced["margin_pct"] is None
        assert all(p["cost"]["complete"] and p["cost"]["total"] > 0 for p in catalogue.values())
        # One product is priced under the 40% target so the catalogue has something to flag.
        low = [name for name, p in catalogue.items() if p["margin_pct"] < 40]
        assert low == ["Gear set M1"]
        assert all(p["margin_pct"] > 0 for p in catalogue.values())

        by_ref = {o.reference: o for o in orders.list_all(s)}
        assert sorted(by_ref) == ["Q-2087", "SO-1041", "SO-1042"]
        first = orders.to_dict(s, by_ref["SO-1041"])
        assert first["status"] == "open" and not first["releasable"]
        assert [(line["description"], line["plates"]) for line in first["lines"]] == [
            ("Cable clip", 6),  # 144 clips at 24 per plate
            ("Enclosure lid", 2),
        ]
        assert first["totals"]["priced"] and first["totals"]["tax_pct"] == 10.0
        assert first["costing"]["complete"] and first["costing"]["estimated_margin_pct"] > 0
        quote = orders.to_dict(s, by_ref["Q-2087"])
        assert quote["status"] == "quote" and quote["job_ids"] == [] and quote["valid_until"]
        assert quote["totals"]["net"] == 12 * 3.0 + 240 * 0.25 + 25.0

        queued = [j for j in job_svc.list_all(s) if j.status == "queued"]
        assert sorted(j.name for j in queued) == [
            "Cable clip",
            "Enclosure lid",
            "Gear set M1",
            "Hinge pair",
            "Planter small",
        ]
        # Every demo plate prints from a colour the simulated AMS holds.
        assert all(j.materials[0] in demo.SLOTS for j in queued)
        note = s.scalars(select(Event).where(Event.kind == "demo.started")).one()
        assert "synthetic" in note.message and note.level == "warning"


def test_preparing_the_demo_twice_adds_nothing(db: Database) -> None:
    sims, _hub, _op = demo_farm(db)
    before = counts(db)
    assert before == {"Printer": 4, "Product": 6, "Order": 3, "Job": 5, "Spool": 5}
    with db.session() as s:
        demo.prepare(s, MemorySecretStore(), sims, farm_for(sims))
    assert counts(db) == before


def test_an_older_demo_database_is_brought_up_to_date(db: Database) -> None:
    sims = demo.make_printers()
    secrets = MemorySecretStore()
    with db.session() as s:  # what 0.1.0's demo left behind: printers, spools, loose jobs
        demo.register_printers(s, secrets, sims, farm_for(sims))
        demo.seed_inventory(s)
        job_svc.create(s, job_svc.JobInput(name="cable-clip-x24", copies=6, print_time_min=95))
        job_svc.create(s, job_svc.JobInput(name="planter-small", copies=3, print_time_min=180))
    with db.session() as s:
        demo.prepare(s, secrets, sims, farm_for(sims))
    with db.session() as s:
        names = sorted(j.name for j in job_svc.list_all(s))
        assert "cable-clip-x24" not in names and names.count("Cable clip") == 2  # old + order
        # The simulated prints are named after the products; old jobs still match them.
        assert job_svc.match_task(s, "Planter small") is not None
        assert len(s.scalars(select(Product)).all()) == 6
        assert len(s.scalars(select(Spool)).all()) == 5  # not seeded a second time
        assert s.scalars(select(Event).where(Event.kind == "demo.started")).all() == []
        # Ports follow the simulators that are running now.
        assert {p.port for p in s.scalars(select(Printer))} == {18000, 18001, 18002, 18003}


def test_operator_takes_a_finished_plate_off_after_a_while(db: Database) -> None:
    sims, hub, op = demo_farm(db)
    pid = finish_a_print(db, hub, sims)
    op.step(5.0)  # nobody has got to it yet
    assert sims[0].state == "FINISH" and hub.changed == []
    op.step(25.0)
    assert sims[0].state == "IDLE" and hub.changed == [pid]
    with db.session() as s:
        assert printers.get(s, pid).bed_clear is True
        cleared = s.scalars(select(Event).where(Event.kind == "printer.bed_cleared")).one()
        assert cleared.message == "Plate cleared on P1S-1 by the simulated operator"


def test_a_plate_confirmed_in_the_app_comes_off_at_once(db: Database) -> None:
    sims, hub, op = demo_farm(db)
    pid = finish_a_print(db, hub, sims)
    with db.session() as s:
        printers.set_bed_clear(s, pid, True)  # what the "Plate cleared" button does
    op.step(0.5)
    assert sims[0].state == "IDLE"
    with db.session() as s:
        messages = [
            e.message for e in s.scalars(select(Event).where(Event.kind == "printer.bed_cleared"))
        ]
        assert messages == ["Plate cleared on P1S-1"]  # the person did it, not the simulation
    assert hub.changed == []


def test_operator_starts_what_the_plan_gives_each_free_printer(db: Database) -> None:
    sims, hub, op = demo_farm(db)
    op.step(1.0)
    assert {sim.state for sim in sims} == {"IDLE"}  # a moment between plate and print
    op.step(1.5)
    assert {sim.state for sim in sims} == {"PREPARE"}
    started = sorted(sim.print_job.name for sim in sims if sim.print_job)
    with db.session() as s:
        queued = {j.name: j for j in job_svc.list_all(s)}
    assert set(started) <= set(queued)
    for sim in sims:  # figures come from the job, the slot from its colour
        job = queued[sim.print_job.name]  # type: ignore[union-attr]
        assert sim.print_job.minutes == job.print_time_min  # type: ignore[union-attr]
        assert sim.tray_now % 4 == demo.SLOTS[job.materials[0]]

    # The recorder matches every one of those prints to its job, as with real printers.
    for sim in sims:
        sim.advance(3.5)
    sync(db, hub, sims, T0 + timedelta(minutes=5))
    with db.session() as s:
        runs = s.scalars(select(PrintRun)).all()
        assert len(runs) == 4 and all(r.job_id is not None and r.simulated for r in runs)
        status = {o.reference: o.status for o in orders.list_all(s)}
        assert status["Q-2087"] == "quote"  # a quote is never put into production
        assert "in_production" in status.values()
    op.step(5.0)  # busy printers are left alone
    assert {sim.state for sim in sims} == {"RUNNING"}


def test_a_disabled_printer_is_left_alone(db: Database) -> None:
    sims, _hub, op = demo_farm(db)
    with db.session() as s:
        p = s.scalar(select(Printer).where(Printer.serial == sims[0].serial))
        assert p is not None
        p.enabled = False
    op.step(3.0)
    assert sims[0].state == "IDLE" and all(sim.state == "PREPARE" for sim in sims[1:])


def test_a_new_order_arrives_when_the_queue_runs_dry(db: Database) -> None:
    _sims, _hub, op = demo_farm(db)
    with db.session() as s:
        for job in job_svc.list_all(s):
            job.copies_done, job.status = job.copies, "done"
    op.step(20.0)
    assert counts(db)["Order"] == 3  # not yet
    op.step(15.0, now=T0)
    with db.session() as s:
        new = s.scalar(select(Order).where(Order.reference == "SO-1043"))
        assert new is not None and new.customer is not None
        assert new.customer.name == "Acme Robotics" and new.due_at is not None
        assert sorted((j.name, j.copies, j.status) for j in new.jobs) == [
            ("Cable clip", 4, "queued"),  # 96 clips at 24 per plate
            ("Hinge pair", 6, "queued"),
        ]
        arrived = s.scalars(select(Event).where(Event.kind == "demo.order")).one()
        assert "simulated customer" in arrived.message
    op.step(60.0)  # there is work again: no further order
    assert counts(db)["Order"] == 4


def test_finished_orders_wait_on_the_board_and_are_then_shipped(db: Database) -> None:
    _sims, _hub, op = demo_farm(db)
    with db.session() as s:
        first = s.scalar(select(Order).where(Order.reference == "SO-1041"))
        assert first is not None
        for job in first.jobs:
            job.copies_done, job.status = job.copies, "done"
        orders.refresh_status(s, first)
        assert first.status == "ready"
    op.step(60.0)
    with db.session() as s:
        assert orders.get(s, first.id).status == "ready"  # still on the To do page
    op.step(40.0)
    with db.session() as s:
        assert orders.get(s, first.id).status == "shipped"
        shipped = s.scalars(select(Event).where(Event.kind == "demo.shipped")).one()
        assert shipped.message == "Demo: order SO-1041 was shipped by the simulated operator"
