"""The demo farm: simulated printers, demo data and a simulated operator.

Everything here is synthetic, and the app labels it so. The simulated operator stands in for
the person at the farm and does what the To do page says: it takes each finished plate off
the bed (after a while, so the page has something on it; at once when someone confirms the
plate in the app) and then starts the print the plan gives that printer. When the queue runs
dry a new demo order arrives, so the demo keeps going however long it runs.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Database
from .db.models import Job, Order, Printer, Product
from .live.status import PrinterStatus
from .secrets import SecretStore
from .services import events, inventory, orders, printers, tasks
from .services import jobs as job_svc
from .services import products as product_svc
from .services import settings as settings_svc
from .sim import SimFarm, SimPrint, SimPrinter

log = logging.getLogger(__name__)

PRINTERS = [
    # (name, registry model, serial, AMS units, failure rate)
    ("P1S-1", "p1s", "01P00DEMO000001", 1, 0.0),
    ("P1S-2", "p1s", "01P00DEMO000002", 2, 0.15),
    ("A1-1", "a1", "03919DEMO000003", 1, 0.0),
    ("A1-mini-1", "a1-mini", "0309DDEMO000004", 1, 0.1),
]
# Default simulator AMS palette (sim/printer.py): spool -> slot.
SLOTS = {"PLA:#161616": 0, "PLA:#FFFFFF": 1, "PETG:#0A6CFF": 2, "PLA:#F2754E": 3}
SPOOLS = [
    # (material, colour, colour name, grams left, price per kg)
    ("PLA", "#161616", "Black", 820, 21.0),
    ("PLA", "#FFFFFF", "White", 640, 21.0),
    ("PETG", "#0A6CFF", "Blue", 910, 26.0),
    ("PLA", "#F2754E", "Orange", 130, 24.0),
    ("PETG", "#161616", "Black", 1000, 26.0),
]


@dataclass(frozen=True)
class DemoProduct:
    sku: str
    name: str
    parts_per_plate: int
    minutes: float
    grams: float
    material: str
    price: float | None
    description: str = ""


PRODUCTS = [
    DemoProduct("CLIP-06", "Cable clip", 24, 95, 38, "PLA:#161616", 0.25, "Snap-on, 6 mm cable"),
    DemoProduct("ENC-LID", "Enclosure lid", 1, 340, 155, "PETG:#0A6CFF", 14.0, "150 x 90 mm"),
    DemoProduct("PLT-S", "Planter small", 1, 180, 92, "PLA:#FFFFFF", 9.5, "With drainage"),
    # Priced below the target margin on purpose: the catalogue shows it.
    DemoProduct("GEAR-M1", "Gear set M1", 1, 70, 24, "PLA:#F2754E", 3.0, "Module 1, five gears"),
    DemoProduct("HNG-2", "Hinge pair", 1, 55, 18, "PLA:#161616", 4.5, "Two print-in-place hinges"),
]
# The job names of the 0.1.0 demo that do not match a product name.
LEGACY_JOB_NAMES = {"cable-clip-x24": "Cable clip"}
# Orders that arrive when the queue runs dry: (customer, [(product, quantity), ...]).
ARRIVALS = [
    ("Acme Robotics", [("Cable clip", 96), ("Hinge pair", 6)]),
    ("Example Labs", [("Planter small", 4)]),
    ("Sample Makers Co.", [("Enclosure lid", 2), ("Gear set M1", 6)]),
]
FIRST_REFERENCE = 1041

TICK_S = 1.0
BUSY = ("PREPARE", "RUNNING", "PAUSE")
CLEAR_AFTER_MIN = (8.0, 25.0)  # simulated minutes a finished plate waits for the operator
START_AFTER_MIN = 2.0  # simulated minutes between an empty bed and the next print
NEW_ORDER_AFTER_MIN = 30.0  # simulated minutes of an empty queue before a new order arrives
SHIP_AFTER_MIN = 90.0  # simulated minutes a finished order waits before it is shipped


def make_printers() -> list[SimPrinter]:
    """The simulated printers. Their queues stay empty: the operator starts every print."""
    return [
        SimPrinter(
            serial=serial,
            model=model,
            name=name,
            access_code=f"demo{n:04d}",
            seed=n,
            ams_units=ams,
            failure_rate=fail,
        )
        for n, (name, model, serial, ams, fail) in enumerate(PRINTERS, start=1)
    ]


def register_printers(
    s: Session, secrets: SecretStore, sims: list[SimPrinter], farm: SimFarm
) -> bool:
    """Point the demo's printer rows at the running simulators. True for a new database."""
    existing = {p.serial: p for p in printers.list_all(s)}
    for sim, (name, model, serial, ams, _fail) in zip(sims, PRINTERS, strict=True):
        port = farm.handles[serial].port
        if serial in existing:
            p = existing[serial]
            p.host, p.port = "127.0.0.1", port
            secrets.set(f"printer/{p.id}/access-code", sim.access_code)
            continue
        printers.create(
            s,
            secrets,
            printers.PrinterInput(
                name=name,
                model_key=model,
                connection_kind="bambu-lan",
                host="127.0.0.1",
                port=port,
                serial=serial,
                access_code=sim.access_code,
                ams_units=ams,
                notes="Simulated printer from `print-farm-os demo`.",
            ),
        )
    return not existing


def seed_inventory(s: Session) -> None:
    for material, colour, colour_name, grams, price in SPOOLS:
        inventory.create(
            s,
            inventory.SpoolInput(
                material=material,
                color_hex=colour,
                color_name=colour_name,
                remaining_g=grams,
                cost_per_kg=price,
                brand="Demo",
                location="Shelf A",
            ),
        )


def _order(
    s: Session,
    reference: str,
    customer: str,
    lines: list[orders.LineInput],
    *,
    status: str = "open",
    due_at: datetime | None = None,
) -> Order:
    return orders.create(
        s,
        orders.OrderInput(
            reference=reference,
            customer_name=customer,
            status=status,
            due_at=due_at,
            lines=lines,
        ),
    )


def seed_commerce(s: Session, now: datetime) -> None:
    """Costing figures, the catalogue, two orders in production and an open quote."""
    settings_svc.update(
        s,
        {
            "printer_watts": 110.0,
            "machine_cost_per_hour": 0.5,
            "labour_cost_per_hour": 18.0,
            "plate_change_min": 3.0,
            "failure_allowance_pct": 5.0,
            "tax_pct": 10.0,
            "business_name": "Demo Print Farm",
            "business_details": "1 Example Street, Sampletown\nprints@example.test",
            "quote_footer": "Demo data: this is not a real offer.",
        },
    )
    by_name: dict[str, Product] = {}
    for d in PRODUCTS:
        by_name[d.name] = product_svc.create(
            s,
            product_svc.ProductInput(
                name=d.name,
                sku=d.sku,
                description=d.description,
                parts_per_plate=d.parts_per_plate,
                print_time_min=d.minutes,
                filament_g=d.grams,
                materials=[d.material],
                unit_price=d.price,
            ),
        )
    # Not sliced yet: the catalogue shows that its cost is unknown rather than guessing one.
    product_svc.create(
        s,
        product_svc.ProductInput(
            name="Wall bracket", sku="BRK-W", description="Awaiting slicing", unit_price=6.0
        ),
    )

    def line(name: str, quantity: int) -> orders.LineInput:
        return orders.LineInput(quantity, product_id=by_name[name].id)

    first = _order(
        s,
        f"SO-{FIRST_REFERENCE}",
        "Acme Robotics",
        [line("Cable clip", 144), line("Enclosure lid", 2)],
        due_at=now + timedelta(hours=30),
    )
    second = _order(
        s,
        f"SO-{FIRST_REFERENCE + 1}",
        "Example Labs",
        [line("Planter small", 4), line("Hinge pair", 8)],
        due_at=now + timedelta(hours=44),
    )
    for o in (first, second):
        orders.release(s, o.id)
    _order(
        s,
        "Q-2087",
        "Sample Makers Co.",
        [
            line("Gear set M1", 12),
            line("Cable clip", 240),
            orders.LineInput(1, description="Design adjustment", unit_price=25.0),
        ],
        status="quote",
    )
    # A plate printed for stock, with no order behind it.
    job_svc.create(
        s,
        job_svc.JobInput(
            name="Gear set M1",
            copies=3,
            print_time_min=70,
            filament_g=24.0,
            materials=["PLA:#F2754E"],
        ),
    )


def prepare(s: Session, secrets: SecretStore, sims: list[SimPrinter], farm: SimFarm) -> None:
    """Bring a new or an existing demo database up to this version's demo."""
    new = register_printers(s, secrets, sims, farm)
    for old, name in LEGACY_JOB_NAMES.items():
        for job in s.scalars(select(Job).where(Job.name == old)):
            job.name = name  # the simulated prints are named after the products now
    if new:
        seed_inventory(s)
    if s.scalar(select(Product.id).limit(1)) is None:
        seed_commerce(s, datetime.now(timezone.utc))
    if new:
        events.record(
            s,
            "demo.started",
            f"Demo farm created: {len(sims)} simulated printers and a simulated operator. "
            "All telemetry in this database is synthetic.",
            level="warning",
        )


class _Hub(Protocol):
    def statuses(self) -> dict[int, PrinterStatus]: ...

    def printer_changed(self, printer_id: int) -> None: ...


class Operator:
    """Does what the To do page says, on simulated printers."""

    def __init__(
        self, db: Database, hub: _Hub, sims: list[SimPrinter], speed: float, seed: int = 7
    ) -> None:
        self.db = db
        self.hub = hub
        self.sims = {sim.serial: sim for sim in sims}
        self.speed = speed
        self.rng = random.Random(seed)
        self._plate_waited: dict[str, float] = {}
        self._patience: dict[str, float] = {}
        self._free_for: dict[str, float] = {}
        self._queue_empty_for = 0.0
        self._arrivals = 0
        self._ready_for: dict[int, float] = {}

    async def run(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                self.step(TICK_S * self.speed / 60.0)
            except Exception:
                log.exception("the demo operator's step failed")

    def step(self, minutes: float, now: datetime | None = None) -> None:
        """Advance the operator by ``minutes`` of simulated time."""
        now = now or datetime.now(timezone.utc)
        with self.db.session() as s:
            rows = s.scalars(select(Printer).where(Printer.serial.in_(list(self.sims))))
            by_serial = {p.serial: p for p in rows}
            board: dict[str, Any] | None = None
            for serial, sim in self.sims.items():
                p = by_serial.get(serial)
                if p is None or not p.enabled or sim.state in BUSY:
                    self._plate_waited.pop(serial, None)
                    self._free_for.pop(serial, None)
                    continue
                if sim.state in ("FINISH", "FAILED") or not p.bed_clear:
                    self._free_for.pop(serial, None)
                    self._plate(s, p, sim, minutes)
                    continue
                free = self._free_for.get(serial, 0.0) + minutes
                self._free_for[serial] = free
                if free < START_AFTER_MIN:
                    continue
                if board is None:
                    board = tasks.build(s, self.hub.statuses(), now)
                if self._start(s, p, sim, board):
                    self._free_for.pop(serial, None)
            self._ship(s, minutes)
            self._new_order(s, minutes, now)

    def _ship(self, s: Session, minutes: float) -> None:
        """Finished orders stay on the To do page for a while, then go out."""
        ready = {o.id: o for o in s.scalars(select(Order).where(Order.status == "ready"))}
        self._ready_for = {oid: self._ready_for.get(oid, 0.0) + minutes for oid in ready}
        for oid, waited in list(self._ready_for.items()):
            if waited >= SHIP_AFTER_MIN:
                orders.set_status(s, oid, "shipped")
                events.record(
                    s,
                    "demo.shipped",
                    f"Demo: order {ready[oid].reference} was shipped by the simulated operator",
                    data={"order_id": oid},
                )
                del self._ready_for[oid]

    def _plate(self, s: Session, p: Printer, sim: SimPrinter, minutes: float) -> None:
        """A plate is on the bed: take it off when confirmed in the app, or after a while."""
        serial = sim.serial
        if not p.bed_clear:
            waited = self._plate_waited.get(serial, 0.0) + minutes
            self._plate_waited[serial] = waited
            patience = self._patience.setdefault(serial, self.rng.uniform(*CLEAR_AFTER_MIN))
            if waited < patience:
                return
            printers.set_bed_clear(s, p.id, True, by="the simulated operator")
            s.commit()
            self.hub.printer_changed(p.id)
        sim.clear_plate()
        self._plate_waited.pop(serial, None)
        self._patience.pop(serial, None)

    def _start(self, s: Session, p: Printer, sim: SimPrinter, board: dict[str, Any]) -> bool:
        """Start the print the plan gives this printer, if it has one that can start now."""
        task = next(
            (
                t
                for t in board["tasks"]
                if t["kind"] == "start_print" and t["printer_id"] == p.id and not t["blocked_by"]
            ),
            None,
        )
        job = s.get(Job, task["job_id"]) if task else None
        if job is None:
            return False
        pf = job.file
        minutes = job.print_time_min or (pf.print_time_s / 60.0 if pf and pf.print_time_s else 60.0)
        grams = job.filament_g or (pf.filament_g if pf and pf.filament_g else 20.0)
        spool = str(job.materials[0]).upper() if job.materials else ""
        slot = SLOTS.get(spool, self.rng.randrange(4))
        unit = self.rng.randrange(max(1, sim.ams_units))
        sim.start_print(
            SimPrint(job.name, minutes, max(20, int(minutes * 1.7)), grams, slot=slot),
            (unit, slot),
        )
        return True

    def _new_order(self, s: Session, minutes: float, now: datetime) -> None:
        """When nothing is left to print for a while, a new demo order arrives."""
        waiting = s.scalar(select(Job.id).where(Job.status.in_(("queued", "printing"))).limit(1))
        if waiting is not None:
            self._queue_empty_for = 0.0
            return
        self._queue_empty_for += minutes
        if self._queue_empty_for < NEW_ORDER_AFTER_MIN:
            return
        self._queue_empty_for = 0.0
        customer, wanted = ARRIVALS[self._arrivals % len(ARRIVALS)]
        self._arrivals += 1
        lines = []
        for name, quantity in wanted:
            product = s.scalar(select(Product).where(Product.name == name, Product.active))
            if product is not None and (product.file_id or product.print_time_min):
                lines.append(orders.LineInput(quantity, product_id=product.id))
        if not lines:
            return  # the demo products were changed or removed: nothing to order
        number = FIRST_REFERENCE
        taken = set(s.scalars(select(Order.reference)))
        while f"SO-{number}" in taken:
            number += 1
        order = _order(s, f"SO-{number}", customer, lines, due_at=now + timedelta(hours=36))
        orders.release(s, order.id)
        events.record(
            s,
            "demo.order",
            f"Demo: order {order.reference} from {customer} arrived (simulated customer)",
            data={"order_id": order.id},
        )
