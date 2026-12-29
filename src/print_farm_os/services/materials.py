"""Filament requirements: what the queue and the accepted orders need, against the stock.

Demand is counted per spool kind, a base polymer and a colour (``PLA`` ``#161616``), or a
polymer alone when a job does not say which colour:

- **queued**: the plates still to print of every queued or printing job;
- **unreleased**: the plates of product lines on accepted orders that are not in the queue
  yet, so a shortage shows before the order is released.

Stock is what the spools in the inventory hold. A figure that is not known (a job without a
filament weight or without a material) is listed as unknown instead of being counted as zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..db.models import Job, Order, OrderLine, PrintFile, Product
from . import costing, inventory, orders
from . import jobs as job_svc

ACCEPTED = ("open", "in_production", "ready")


def spool_kind(spool: str) -> tuple[str, str | None]:
    """``PLA:#161616`` as (base polymer, colour); the colour is ``None`` when not given."""
    material, _, colour = spool.partition(":")
    colour = colour.strip().upper()
    return costing.polymer(material), colour or None


def plate_filament(
    pf: PrintFile | None, grams: float | None, materials: list[Any] | None
) -> tuple[list[tuple[str, float]], str | None]:
    """Grams per spool for one plate, or the reason they are not known.

    A sliced file says how much each of its filaments uses. Explicit materials replace the
    file's, filament by filament when there are as many; an explicit weight is one figure,
    so all of it goes to the first material.
    """
    plate = costing.plate_of(pf, None, grams, materials)
    if plate.grams is None:
        return [], "no filament weight"
    if not plate.materials:
        return [], "no material"
    file_spools, file_split = costing.file_spools(pf)
    if not grams and file_split and len(file_split) == len(file_spools):
        used = [g for _, g in file_split]
        if not materials:
            return list(zip(file_spools, used, strict=True)), None
        if len(materials) == len(used):
            return list(zip([str(m) for m in materials], used, strict=True)), None
    return [(plate.materials[0], float(plate.grams))], None


@dataclass
class _Row:
    material: str
    color_hex: str | None
    queued_g: float = 0.0
    unreleased_g: float = 0.0
    jobs: dict[int, dict[str, Any]] = field(default_factory=dict)
    orders: dict[int, dict[str, Any]] = field(default_factory=dict)
    earliest_due: datetime | None = None

    def due(self, when: datetime | None) -> None:
        if when is not None and (self.earliest_due is None or when < self.earliest_due):
            self.earliest_due = when


def requirements(s: Session, also_order: int | None = None) -> dict[str, Any]:
    """What the queue and the accepted orders need of each polymer and colour, against the
    stock. ``also_order`` counts one more order as accepted whatever its status: a quote,
    to see what accepting it would need."""
    rows: dict[tuple[str, str | None], _Row] = {}
    unknown: list[dict[str, Any]] = []

    def row(spool: str) -> _Row:
        key = spool_kind(spool)
        return rows.setdefault(key, _Row(*key))

    # The work list asks for this on every poll: everything is loaded in a fixed number of
    # queries, not job by job and order by order.
    queued = (
        select(Job)
        .where(Job.status.in_(("queued", "printing")))
        .options(joinedload(Job.file), joinedload(Job.order))
    )
    for job in s.scalars(queued.order_by(Job.id)):
        copies = job_svc.remaining_copies(job)
        if copies <= 0:
            continue
        split, why = plate_filament(job.file, job.filament_g, job.materials)
        if why is not None:
            unknown.append({"job_id": job.id, "order_id": None, "name": job.name, "reason": why})
            continue
        for spool, grams in split:
            r = row(spool)
            r.queued_g += copies * grams
            entry = r.jobs.setdefault(
                job.id,
                {
                    "id": job.id,
                    "name": job.name,
                    "order_reference": job.order.reference if job.order else None,
                    "plates": copies,
                    "grams": 0.0,
                },
            )
            entry["grams"] = round(entry["grams"] + copies * grams, 1)
            r.due(job.due_at)

    accepted = (
        select(Order)
        .where(or_(Order.status.in_(ACCEPTED), Order.id == also_order))
        .options(
            selectinload(Order.lines).selectinload(OrderLine.jobs),
            selectinload(Order.lines).selectinload(OrderLine.product).selectinload(Product.file),
        )
    )
    for o in s.scalars(accepted.order_by(Order.id)):
        for line in orders.unreleased(o):
            p = line.product
            if p is None:
                continue
            plates = costing.plates_needed(orders.parts_to_release(line), p.parts_per_plate)
            split, why = plate_filament(p.file, p.filament_g, p.materials)
            if why is not None:
                unknown.append(
                    {
                        "job_id": None,
                        "order_id": o.id,
                        "name": f"{o.reference}: {line.description}",
                        "reason": why,
                    }
                )
                continue
            for spool, grams in split:
                r = row(spool)
                r.unreleased_g += plates * grams
                entry = r.orders.setdefault(
                    o.id, {"id": o.id, "reference": o.reference, "plates": 0, "grams": 0.0}
                )
                entry["plates"] += plates
                entry["grams"] = round(entry["grams"] + plates * grams, 1)
                r.due(o.due_at)

    # Stock by polymer and colour, from the spools that are not archived.
    stock: dict[tuple[str, str], dict[str, Any]] = {}
    for sp in inventory.list_all(s):
        key = (costing.polymer(sp.material), sp.color_hex.upper())
        held = stock.setdefault(key, {"grams": 0.0, "spools": 0, "color_name": ""})
        held["grams"] += sp.remaining_g
        held["spools"] += 1
        held["color_name"] = held["color_name"] or sp.color_name

    # A need without a colour can be met by any spool of the polymer, after the needs that
    # name a colour have taken theirs.
    left_of_polymer: dict[str, float] = {}
    spools_of_polymer: dict[str, int] = {}
    for (material, _), held in stock.items():
        left_of_polymer[material] = left_of_polymer.get(material, 0.0) + held["grams"]
        spools_of_polymer[material] = spools_of_polymer.get(material, 0) + held["spools"]
    for (material, colour), r in rows.items():
        if colour is not None:
            have = stock.get((material, colour), {"grams": 0.0})["grams"]
            taken = min(have, r.queued_g + r.unreleased_g)
            left_of_polymer[material] = left_of_polymer.get(material, 0.0) - taken

    out = []
    for (material, colour), r in rows.items():
        if colour is not None:
            held = stock.get((material, colour), {"grams": 0.0, "spools": 0, "color_name": ""})
            have, spools, name = held["grams"], held["spools"], held["color_name"]
        else:
            have = max(0.0, left_of_polymer.get(material, 0.0))
            spools, name = spools_of_polymer.get(material, 0), ""
        needed = r.queued_g + r.unreleased_g
        out.append(
            {
                "material": material,
                "color_hex": colour,
                "color_name": name,
                "queued_g": round(r.queued_g, 1),
                "unreleased_g": round(r.unreleased_g, 1),
                "needed_g": round(needed, 1),
                "stock_g": round(have, 1),
                "spools": spools,
                # Short for what is already in the queue, and for everything accepted.
                "queue_shortfall_g": round(max(0.0, r.queued_g - have), 1),
                "shortfall_g": round(max(0.0, needed - have), 1),
                "earliest_due": r.earliest_due.isoformat() if r.earliest_due else None,
                "jobs": list(r.jobs.values()),
                "orders": list(r.orders.values()),
            }
        )
    out.sort(
        key=lambda m: (
            -m["queue_shortfall_g"],
            -m["shortfall_g"],
            m["material"],
            m["color_hex"] or "",
        )
    )
    return {
        "materials": out,
        "unknown": unknown,
        "summary": {
            "needed_g": round(sum(m["needed_g"] for m in out), 1),
            "shortfall_g": round(sum(m["shortfall_g"] for m in out), 1),
            "short": sum(1 for m in out if m["shortfall_g"] > 0),
            "short_for_queue": sum(1 for m in out if m["queue_shortfall_g"] > 0),
            "unknown": len(unknown),
        },
    }


def label(material: str, color_hex: str | None, color_name: str = "") -> str:
    """``PLA black (#161616)``, ``PETG #0A6CFF`` or ``PLA``: what to call a spool kind."""
    if color_hex is None:
        return material
    return f"{material} {color_name} ({color_hex})" if color_name else f"{material} {color_hex}"
