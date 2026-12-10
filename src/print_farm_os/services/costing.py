"""What a plate, a part and a print run cost, from the farm's own figures.

Every figure comes from the farm settings and the inventory: electricity only when the
measured printer wattage is set, material at the average purchase price of the farm's own
spools of that material (the default price per kg when none has a price). Nothing is assumed
for a printer model. A cost is ``None`` when a figure it needs is unknown: it is never guessed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import PrintFile, Spool
from .registry import base_polymer
from .settings import FarmSettings


def polymer(material: str) -> str:
    material = material.partition(":")[0].strip()
    return base_polymer(material) or material.upper()


@dataclass(frozen=True)
class MaterialPrices:
    """Price per kg by base polymer, averaged over the spools in stock that have a price."""

    by_material: dict[str, float]
    default: float

    def per_kg(self, material: str | None) -> float:
        if not material:
            return self.default
        return self.by_material.get(polymer(material), self.default)


def material_prices(s: Session, fs: FarmSettings) -> MaterialPrices:
    totals: dict[str, list[float]] = {}
    spools = s.scalars(
        select(Spool).where(Spool.archived.is_(False), Spool.cost_per_kg.is_not(None))
    )
    for sp in spools:
        totals.setdefault(polymer(sp.material), []).append(float(sp.cost_per_kg or 0.0))
    return MaterialPrices(
        {m: sum(v) / len(v) for m, v in totals.items()}, float(fs.default_cost_per_kg)
    )


@dataclass(frozen=True)
class Plate:
    """One print: how long it takes and what it uses."""

    minutes: float | None = None
    grams: float | None = None
    # Spools in the planner's form, e.g. ("PLA:#161616",).
    materials: tuple[str, ...] = ()
    # Filament by material for costing: ((material or None, grams), ...).
    filament: tuple[tuple[str | None, float], ...] = field(default=())
    # "file", "manual", "mixed", or None when nothing is known.
    source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "minutes": round(self.minutes, 1) if self.minutes is not None else None,
            "grams": round(self.grams, 1) if self.grams is not None else None,
            "materials": list(self.materials),
            "source": self.source,
        }


def file_spools(pf: PrintFile | None) -> tuple[list[str], list[tuple[str | None, float]]]:
    """The spools a sliced file asks for and its filament by material."""
    if pf is None or not pf.analysis:
        return [], []
    meta = pf.analysis.get("metadata") or {}
    types = meta.get("filament_type") or []
    colours = meta.get("filament_colour") or []
    used = meta.get("filament_used_g") or []
    spools: list[str] = []
    split: list[tuple[str | None, float]] = []
    for i, t in enumerate(types):
        grams = float(used[i]) if i < len(used) and used[i] else 0.0
        if i < len(used) and not grams:
            continue  # defined in the project, not used by this plate
        colour = colours[i] if i < len(colours) else None
        spools.append(f"{str(t).upper()}:{colour}" if colour else str(t).upper())
        if grams:
            split.append((str(t), grams))
    return spools, split


def plate_of(
    pf: PrintFile | None,
    minutes: float | None = None,
    grams: float | None = None,
    materials: list[Any] | None = None,
) -> Plate:
    """A plate's figures: explicit values win over the sliced file's."""
    file_minutes = pf.print_time_s / 60.0 if pf is not None and pf.print_time_s else None
    file_grams = pf.filament_g if pf is not None and pf.filament_g else None
    file_materials, file_split = file_spools(pf)
    own_materials = [str(m) for m in (materials or [])]
    chosen_minutes = minutes or file_minutes
    chosen_grams = grams or file_grams
    chosen_materials = own_materials or file_materials
    first = chosen_materials[0] if chosen_materials else None
    if grams:
        split: list[tuple[str | None, float]] = [(first, float(grams))]
    elif file_split and not own_materials:
        split = file_split
    elif chosen_grams:
        split = [(first, float(chosen_grams))]
    else:
        split = []
    from_file = (
        (not minutes and file_minutes is not None)
        or (not grams and file_grams is not None)
        or (not own_materials and bool(file_materials))
    )
    manual = bool(minutes or grams or own_materials)
    source = (
        "mixed" if from_file and manual else "file" if from_file else "manual" if manual else None
    )
    return Plate(chosen_minutes, chosen_grams, tuple(chosen_materials), tuple(split), source)


def plate_cost(plate: Plate, fs: FarmSettings, prices: MaterialPrices) -> dict[str, Any]:
    """Cost of printing the plate once. ``total`` is None while a figure is missing."""
    missing = []
    if plate.minutes is None:
        missing.append("print time")
    if plate.grams is None:
        missing.append("filament weight")
    hours = (plate.minutes or 0.0) / 60.0
    material = sum(g / 1000.0 * prices.per_kg(m) for m, g in plate.filament)
    electricity = hours * fs.printer_watts / 1000.0 * fs.electricity_per_kwh
    machine = hours * fs.machine_cost_per_hour
    labour = fs.plate_change_min / 60.0 * fs.labour_cost_per_hour
    subtotal = material + electricity + machine + labour
    allowance = subtotal * fs.failure_allowance_pct / 100.0
    return {
        "material": material,
        "electricity": electricity,
        "machine": machine,
        "labour": labour,
        "failure_allowance": allowance,
        "total": None if missing else subtotal + allowance,
        "complete": not missing,
        "missing": missing,
    }


def part_cost(
    plate: Plate, parts_per_plate: int, fs: FarmSettings, prices: MaterialPrices
) -> dict[str, Any]:
    """Cost of one part: the plate's cost shared by the parts it yields."""
    c = plate_cost(plate, fs, prices)
    n = max(1, parts_per_plate)
    out: dict[str, Any] = {
        k: round(c[k] / n, 4)
        for k in ("material", "electricity", "machine", "labour", "failure_allowance")
    }
    out["total"] = round(c["total"] / n, 4) if c["total"] is not None else None
    out["per_plate"] = round(c["total"], 2) if c["total"] is not None else None
    out["complete"] = c["complete"]
    out["missing"] = c["missing"]
    return out


def suggested_price(cost: float | None, fs: FarmSettings) -> float | None:
    """The price at which ``cost`` leaves the target margin (a share of the price)."""
    if cost is None:
        return None
    margin = min(max(float(fs.margin_pct), 0.0), 95.0)
    return round(cost / (1.0 - margin / 100.0), 2)


def margin_pct(price: float | None, cost: float | None) -> float | None:
    if price is None or cost is None or price <= 0:
        return None
    return round((price - cost) / price * 100.0, 1)


def plates_needed(quantity: int, parts_per_plate: int) -> int:
    return math.ceil(quantity / max(1, parts_per_plate))


def run_cost(
    grams: float | None,
    material: str | None,
    hours: float,
    fs: FarmSettings,
    prices: MaterialPrices,
) -> dict[str, float]:
    """What one recorded print run cost (labour is not attributed to single runs)."""
    material_cost = (grams or 0.0) / 1000.0 * prices.per_kg(material)
    electricity = hours * fs.printer_watts / 1000.0 * fs.electricity_per_kwh
    machine = hours * fs.machine_cost_per_hour
    return {
        "material": round(material_cost, 2),
        "electricity": round(electricity, 2),
        "machine": round(machine, 2),
        "total": round(material_cost + electricity + machine, 2),
    }
