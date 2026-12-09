"""Farm-wide settings used by costing and planning. Stored as JSON rows in ``settings``."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Setting
from . import ServiceError

KEY = "farm"


@dataclass
class FarmSettings:
    currency: str = "EUR"
    electricity_per_kwh: float = 0.30
    # Average electrical draw while printing, per printer, in watts. Set it from your own meter
    # readings: Print Farm OS does not assume a figure for any model.
    printer_watts: float = 0.0
    machine_cost_per_hour: float = 0.0
    labour_cost_per_hour: float = 0.0
    default_cost_per_kg: float = 20.0
    # When operators can change plates, in printfarm-planner syntax: "24/7", or a mapping
    # such as {"mon-fri": "08:00-18:00", "sat": ["09:00-13:00"]}.
    operator_hours: Any = "24/7"
    plate_change_min: float = 5.0
    material_change_min: float = 3.0
    webhook_url: str = ""


def get(s: Session) -> FarmSettings:
    row = s.scalar(select(Setting).where(Setting.key == KEY))
    known = {f.name for f in fields(FarmSettings)}
    values = {k: v for k, v in (row.value if row else {}).items() if k in known}
    return FarmSettings(**values)


def update(s: Session, changes: dict[str, Any]) -> FarmSettings:
    current = asdict(get(s))
    unknown = set(changes) - set(current)
    if unknown:
        raise ServiceError(f"unknown settings: {', '.join(sorted(unknown))}")
    current.update(changes)
    fs = FarmSettings(**current)
    for name in (
        "electricity_per_kwh",
        "printer_watts",
        "machine_cost_per_hour",
        "labour_cost_per_hour",
        "default_cost_per_kg",
        "plate_change_min",
        "material_change_min",
    ):
        if float(getattr(fs, name)) < 0:
            raise ServiceError(f"{name} cannot be negative")
    if fs.webhook_url and not fs.webhook_url.startswith(("http://", "https://")):
        raise ServiceError("webhook_url must start with http:// or https://")
    from printfarm_planner import LabourError, parse_weekly

    try:
        parse_weekly(fs.operator_hours)
    except LabourError as exc:
        raise ServiceError(f"operator_hours: {exc}") from exc
    row = s.scalar(select(Setting).where(Setting.key == KEY))
    if row is None:
        row = Setting(key=KEY, value={})
        s.add(row)
    row.value = asdict(fs)
    return fs
