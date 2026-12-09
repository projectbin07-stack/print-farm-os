"""Filament spools: stock, location (AMS slot or storage) and consumption."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Printer, Spool
from ..live.status import AmsTray, PrinterStatus
from . import Conflict, NotFound, ServiceError, events
from .registry import base_polymer, printer_spec

LOW_STOCK_PCT = 10.0
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass
class SpoolInput:
    material: str
    variant: str = ""
    brand: str = ""
    color_hex: str = "#808080"
    color_name: str = ""
    diameter_mm: float = 1.75
    net_weight_g: float = 1000.0
    remaining_g: float | None = None
    cost_per_kg: float | None = None
    location: str = ""


def get(s: Session, spool_id: int) -> Spool:
    sp = s.get(Spool, spool_id)
    if sp is None:
        raise NotFound(f"spool {spool_id} not found")
    return sp


def list_all(s: Session, include_archived: bool = False) -> list[Spool]:
    q = select(Spool).order_by(Spool.material, Spool.color_name, Spool.id)
    if not include_archived:
        q = q.where(Spool.archived.is_(False))
    return list(s.scalars(q))


def _apply(sp: Spool, data: SpoolInput) -> None:
    polymer = base_polymer(data.material)
    if polymer is None:
        raise ServiceError(f"unknown material {data.material!r} (not in the shared registry)")
    if not _HEX.match(data.color_hex):
        raise ServiceError("color_hex must look like #1A2B3C")
    if data.diameter_mm not in (1.75, 2.85):
        raise ServiceError("diameter_mm must be 1.75 or 2.85")
    if not 0 < data.net_weight_g <= 10_000:
        raise ServiceError("net_weight_g must be between 0 and 10000")
    remaining = data.net_weight_g if data.remaining_g is None else data.remaining_g
    if not 0 <= remaining <= data.net_weight_g:
        raise ServiceError("remaining_g must be between 0 and net_weight_g")
    if data.cost_per_kg is not None and data.cost_per_kg < 0:
        raise ServiceError("cost_per_kg cannot be negative")
    sp.material = polymer
    sp.variant = data.variant or (data.material if data.material.upper() != polymer else "")
    sp.brand = data.brand
    sp.color_hex = data.color_hex.upper()
    sp.color_name = data.color_name
    sp.diameter_mm = data.diameter_mm
    sp.net_weight_g = data.net_weight_g
    sp.remaining_g = remaining
    sp.cost_per_kg = data.cost_per_kg
    sp.location = data.location


def create(s: Session, data: SpoolInput) -> Spool:
    sp = Spool()
    _apply(sp, data)
    s.add(sp)
    s.flush()
    return sp


def update(s: Session, spool_id: int, data: SpoolInput) -> Spool:
    sp = get(s, spool_id)
    _apply(sp, data)
    return sp


def archive(s: Session, spool_id: int) -> Spool:
    sp = get(s, spool_id)
    sp.archived = True
    sp.printer_id = sp.ams_unit = sp.ams_slot = None
    return sp


def assign(
    s: Session, spool_id: int, printer_id: int | None, unit: int | None, slot: int | None
) -> Spool:
    """Put a spool in an AMS slot (unit >= 0), the external holder (unit -1) or storage."""
    sp = get(s, spool_id)
    if printer_id is None:
        sp.printer_id = sp.ams_unit = sp.ams_slot = None
        return sp
    printer = s.get(Printer, printer_id)
    if printer is None:
        raise NotFound(f"printer {printer_id} not found")
    if unit is None or slot is None:
        raise ServiceError("unit and slot are required (unit -1, slot 0 for the external spool)")
    spec = printer_spec(printer.model_key)
    per_unit = spec.ams_slots_per_unit if spec else 4
    if unit == -1:
        if slot != 0:
            raise ServiceError("the external spool holder has only slot 0")
    elif not (0 <= unit < printer.ams_units and 0 <= slot < per_unit):
        raise ServiceError(
            f"{printer.name} has {printer.ams_units} AMS unit(s) with {per_unit} slots each"
        )
    taken = s.scalar(
        select(Spool).where(
            Spool.printer_id == printer_id,
            Spool.ams_unit == unit,
            Spool.ams_slot == slot,
            Spool.id != spool_id,
            Spool.archived.is_(False),
        )
    )
    if taken is not None:
        raise Conflict(f"that slot holds spool #{taken.id}; move it first")
    sp.printer_id, sp.ams_unit, sp.ams_slot = printer_id, unit, slot
    sp.location = ""
    return sp


def in_slot(s: Session, printer_id: int, unit: int, slot: int) -> Spool | None:
    return s.scalar(
        select(Spool).where(
            Spool.printer_id == printer_id,
            Spool.ams_unit == unit,
            Spool.ams_slot == slot,
            Spool.archived.is_(False),
        )
    )


def consume(s: Session, sp: Spool, grams: float, printer_id: int | None = None) -> None:
    before = sp.remaining_g
    sp.remaining_g = max(0.0, sp.remaining_g - max(0.0, grams))
    _check_low(s, sp, before, printer_id)


def _check_low(s: Session, sp: Spool, before: float, printer_id: int | None) -> None:
    limit = sp.net_weight_g * LOW_STOCK_PCT / 100.0
    if before > limit >= sp.remaining_g:
        events.record(
            s,
            "spool.low",
            f"Spool #{sp.id} {sp.material} {sp.color_name or sp.color_hex} is low "
            f"({sp.remaining_g:.0f} g left)",
            level="warning",
            printer_id=printer_id,
            data={"spool_id": sp.id},
        )


def sync_from_status(s: Session, status: PrinterStatus) -> list[Spool]:
    """Update spools assigned to AMS slots from the remaining % the AMS reports.

    Only slots with a reported percentage are touched; the AMS cannot estimate third-party
    spools without RFID tags and reports nothing for them.
    """
    changed: list[Spool] = []
    for unit in status.ams:
        for tray in unit.trays:
            if tray.remaining_pct is None:
                continue
            sp = in_slot(s, status.printer_id, tray.unit, tray.slot)
            if sp is None:
                continue
            value = round(sp.net_weight_g * tray.remaining_pct / 100.0, 1)
            if abs(value - sp.remaining_g) >= 0.5:
                before = sp.remaining_g
                sp.remaining_g = value
                _check_low(s, sp, before, status.printer_id)
                changed.append(sp)
    return changed


def tray_mismatch(sp: Spool, tray: AmsTray) -> str | None:
    """Why a spool recorded in a slot disagrees with what the AMS reports there, if it does."""
    if tray.material is None:
        return None
    reported = base_polymer(tray.material)
    if reported and reported != sp.material:
        return f"AMS reports {tray.material}, inventory says {sp.material}"
    return None


def stock_by_material(s: Session) -> list[dict[str, Any]]:
    totals: dict[tuple[str, str], dict[str, Any]] = {}
    for sp in list_all(s):
        key = (sp.material, sp.color_hex)
        t = totals.setdefault(
            key,
            {
                "material": sp.material,
                "color_hex": sp.color_hex,
                "color_name": sp.color_name,
                "spools": 0,
                "remaining_g": 0.0,
            },
        )
        t["spools"] += 1
        t["remaining_g"] = round(t["remaining_g"] + sp.remaining_g, 1)
    return sorted(totals.values(), key=lambda t: (t["material"], -t["remaining_g"]))


def to_dict(sp: Spool) -> dict[str, Any]:
    return {
        "id": sp.id,
        "material": sp.material,
        "variant": sp.variant,
        "brand": sp.brand,
        "color_hex": sp.color_hex,
        "color_name": sp.color_name,
        "diameter_mm": sp.diameter_mm,
        "net_weight_g": sp.net_weight_g,
        "remaining_g": sp.remaining_g,
        "remaining_pct": round(100 * sp.remaining_g / sp.net_weight_g, 1),
        "cost_per_kg": sp.cost_per_kg,
        "printer_id": sp.printer_id,
        "ams_unit": sp.ams_unit,
        "ams_slot": sp.ams_slot,
        "location": sp.location,
        "archived": sp.archived,
        "low": sp.remaining_g <= sp.net_weight_g * LOW_STOCK_PCT / 100.0,
    }
