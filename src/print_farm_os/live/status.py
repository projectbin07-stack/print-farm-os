"""The printer state Print Farm OS works with, independent of any one protocol.

Every telemetry field is optional. A field is ``None`` when the printer has not reported it,
never a guessed value: the dashboard shows "not reported" rather than a made-up number.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from enum import Enum
from typing import Any


class Link(str, Enum):
    """The connection to the printer, not what the printer is doing."""

    DISABLED = "disabled"  # printer disabled, or a manual printer
    CONNECTING = "connecting"
    ONLINE = "online"
    OFFLINE = "offline"  # unreachable, refused or timed out
    AUTH_FAILED = "auth_failed"
    UNTRUSTED = "untrusted"  # TLS certificate changed since it was first pinned


class Activity(str, Enum):
    """What the printer is doing, mapped from protocol-specific states."""

    UNKNOWN = "unknown"
    IDLE = "idle"
    PREPARING = "preparing"
    PRINTING = "printing"
    PAUSED = "paused"
    FINISHED = "finished"  # print done, plate presumably still on the bed
    FAILED = "failed"


@dataclass(frozen=True)
class AmsTray:
    unit: int
    slot: int
    material: str | None = None  # as reported, e.g. "PLA", "PETG-CF"
    color_hex: str | None = None  # "#RRGGBB"
    remaining_pct: int | None = None  # None when the printer cannot estimate it
    name: str | None = None  # brand/sub-brand string reported for the tray


@dataclass(frozen=True)
class AmsUnit:
    unit: int
    humidity_level: int | None = None  # coarse 1-5 index as reported by the AMS
    temperature_c: float | None = None
    trays: tuple[AmsTray, ...] = ()


@dataclass(frozen=True)
class PrinterError:
    code: str
    message: str
    severity: str = "error"  # "error" or "warning"


@dataclass(frozen=True)
class PrinterStatus:
    printer_id: int
    link: Link = Link.CONNECTING
    activity: Activity = Activity.UNKNOWN
    raw_state: str | None = None  # the protocol's own state string
    task_name: str | None = None
    progress_pct: float | None = None
    remaining_min: float | None = None
    layer: int | None = None
    total_layers: int | None = None
    nozzle_c: float | None = None
    nozzle_target_c: float | None = None
    bed_c: float | None = None
    bed_target_c: float | None = None
    chamber_c: float | None = None
    speed_level: int | None = None
    wifi_dbm: int | None = None
    active_tray: tuple[int, int] | None = None  # (unit, slot); unit -1 is the external spool
    ams: tuple[AmsUnit, ...] = ()
    external_spool: AmsTray | None = None
    errors: tuple[PrinterError, ...] = ()
    firmware: str | None = None
    updated_at: datetime | None = None
    link_detail: str | None = None
    simulated: bool = False

    def with_(self, **changes: Any) -> PrinterStatus:
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["link"] = self.link.value
        d["activity"] = self.activity.value
        d["updated_at"] = self.updated_at.isoformat() if self.updated_at else None
        d["active_tray"] = list(self.active_tray) if self.active_tray else None
        return d


@dataclass
class StatusDelta:
    """What changed between two statuses, used to record runs and events."""

    before: PrinterStatus
    after: PrinterStatus
    changed: set[str] = field(default_factory=set)

    @classmethod
    def between(cls, before: PrinterStatus, after: PrinterStatus) -> StatusDelta:
        b, a = asdict(before), asdict(after)
        return cls(before, after, {k for k in a if k != "updated_at" and a[k] != b[k]})
