"""Farm-wide settings used by costing, planning, notifications and quotes.

Stored as one JSON row in ``settings``. Unknown keys in the row are ignored, so a database
written by a newer version still loads.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Setting
from . import ServiceError

KEY = "farm"
WEBHOOK_FORMATS = ("json", "discord", "slack", "ntfy")
LEVELS = ("info", "warning", "error")
_KIND = re.compile(r"^[a-z][a-z0-9_.]{0,47}$")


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
    # Notifications: events at or above ``notify_min_level`` are POSTed to ``webhook_url`` in
    # ``webhook_format``; ``notify_kinds`` lists event kinds (prefixes) sent regardless of level.
    webhook_url: str = ""
    webhook_format: str = "json"
    notify_min_level: str = "warning"
    notify_kinds: list[str] = field(default_factory=list)
    # Costing and pricing. The allowance is a share of cost added for prints that fail; the
    # margin is the target share of the price that is profit, used for suggested prices.
    failure_allowance_pct: float = 0.0
    margin_pct: float = 40.0
    tax_pct: float = 0.0
    tax_label: str = "Tax"
    # Shown on quotes and order confirmations.
    business_name: str = ""
    business_details: str = ""
    quote_valid_days: int = 14
    quote_footer: str = ""


# name -> (lowest, highest) for numeric settings.
_RANGES: dict[str, tuple[float, float]] = {
    "electricity_per_kwh": (0, 1e6),
    "printer_watts": (0, 1e5),
    "machine_cost_per_hour": (0, 1e6),
    "labour_cost_per_hour": (0, 1e6),
    "default_cost_per_kg": (0, 1e6),
    "plate_change_min": (0, 600),
    "material_change_min": (0, 600),
    "failure_allowance_pct": (0, 100),
    "margin_pct": (0, 95),
    "tax_pct": (0, 100),
    "quote_valid_days": (1, 365),
}
_TEXT_LIMITS = {
    "currency": 8,
    "webhook_url": 2000,
    "tax_label": 24,
    "business_name": 128,
    "business_details": 2000,
    "quote_footer": 4000,
}


def get(s: Session) -> FarmSettings:
    row = s.scalar(select(Setting).where(Setting.key == KEY))
    known = {f.name for f in fields(FarmSettings)}
    values = {k: v for k, v in (row.value if row else {}).items() if k in known}
    return FarmSettings(**values)


def _validate(fs: FarmSettings) -> None:
    for name, (low, high) in _RANGES.items():
        value = getattr(fs, name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ServiceError(f"{name} must be a number")
        if not low <= float(value) <= high:
            raise ServiceError(f"{name} must be between {low:g} and {high:g}")
    if not isinstance(fs.quote_valid_days, int):
        raise ServiceError("quote_valid_days must be a whole number")
    for name, limit in _TEXT_LIMITS.items():
        value = getattr(fs, name)
        if not isinstance(value, str):
            raise ServiceError(f"{name} must be text")
        if len(value) > limit:
            raise ServiceError(f"{name} is longer than {limit} characters")
    if not fs.currency.strip():
        raise ServiceError("currency cannot be empty")
    if fs.webhook_url and not fs.webhook_url.startswith(("http://", "https://")):
        raise ServiceError("webhook_url must start with http:// or https://")
    if fs.webhook_format not in WEBHOOK_FORMATS:
        raise ServiceError(f"webhook_format must be one of {', '.join(WEBHOOK_FORMATS)}")
    if fs.notify_min_level not in LEVELS:
        raise ServiceError(f"notify_min_level must be one of {', '.join(LEVELS)}")
    kinds = fs.notify_kinds
    if not isinstance(kinds, list) or len(kinds) > 20:
        raise ServiceError("notify_kinds must be a list of at most 20 event kinds")
    for kind in kinds:
        if not isinstance(kind, str) or not _KIND.match(kind):
            raise ServiceError(
                f"notify_kinds: {kind!r} is not an event kind such as print.finished"
            )
    from printfarm_planner import LabourError, parse_weekly

    try:
        parse_weekly(fs.operator_hours)
    except LabourError as exc:
        raise ServiceError(f"operator_hours: {exc}") from exc


def update(s: Session, changes: dict[str, Any]) -> FarmSettings:
    current = asdict(get(s))
    unknown = set(changes) - set(current)
    if unknown:
        raise ServiceError(f"unknown settings: {', '.join(sorted(unknown))}")
    current.update(changes)
    fs = FarmSettings(**current)
    _validate(fs)
    row = s.scalar(select(Setting).where(Setting.key == KEY))
    if row is None:
        row = Setting(key=KEY, value={})
        s.add(row)
    row.value = asdict(fs)
    return fs
