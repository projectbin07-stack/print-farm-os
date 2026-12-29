from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.models import Printer, PrintRun
from ..secrets import SecretStore, printer_secret_key
from . import Conflict, NotFound, ServiceError, events
from .registry import printer_spec

CONNECTION_KINDS = ("bambu-lan", "manual")
_SERIAL = re.compile(r"^[A-Za-z0-9]{6,32}$")
_ACCESS = re.compile(r"^[A-Za-z0-9]{4,32}$")


@dataclass
class PrinterInput:
    name: str
    model_key: str
    connection_kind: str = "manual"
    host: str | None = None
    port: int | None = None
    serial: str | None = None
    access_code: str | None = None
    nozzle_mm: float = 0.4
    ams_units: int = 0
    enabled: bool = True
    base_print_hours: float = 0.0
    notes: str = ""


def get(s: Session, printer_id: int) -> Printer:
    p = s.get(Printer, printer_id)
    if p is None:
        raise NotFound(f"printer {printer_id} not found")
    return p


def list_all(s: Session) -> list[Printer]:
    return list(s.scalars(select(Printer).order_by(Printer.name)))


def _validate(s: Session, data: PrinterInput, existing: Printer | None) -> str:
    name = data.name.strip()
    if not name or len(name) > 64:
        raise ServiceError("name must be 1-64 characters")
    spec = printer_spec(data.model_key)
    if spec is None:
        raise ServiceError(f"unknown printer model {data.model_key!r}")
    if data.connection_kind not in CONNECTION_KINDS:
        raise ServiceError(f"connection_kind must be one of {CONNECTION_KINDS}")
    if data.connection_kind == "bambu-lan":
        if not data.host:
            raise ServiceError("host (IP address) is required for a LAN printer")
        if not data.serial or not _SERIAL.match(data.serial):
            raise ServiceError("serial must be 6-32 letters and digits")
    if data.port is not None and not 1 <= data.port <= 65535:
        raise ServiceError("port must be 1-65535")
    if (
        data.access_code is not None
        and data.access_code != ""
        and not _ACCESS.match(data.access_code)
    ):
        raise ServiceError("access code must be 4-32 letters and digits")
    if data.nozzle_mm not in spec.nozzle_options_mm:
        options = ", ".join(f"{n:g}" for n in spec.nozzle_options_mm)
        raise ServiceError(f"{spec.full_name} takes {options} mm nozzles, not {data.nozzle_mm:g}")
    max_units = max(spec.ams_max_units, spec.ams_lite_max_units)
    if not 0 <= data.ams_units <= max_units:
        raise ServiceError(f"{spec.full_name} supports 0-{max_units} AMS units")
    clash = s.scalar(select(Printer).where(func.lower(Printer.name) == name.lower()))
    if clash is not None and clash is not existing:
        raise Conflict(f"a printer named {name!r} already exists")
    if data.serial:
        clash = s.scalar(select(Printer).where(Printer.serial == data.serial))
        if clash is not None and clash is not existing:
            raise Conflict(f"serial {data.serial} is already used by {clash.name}")
    return spec.key


def create(s: Session, secrets: SecretStore, data: PrinterInput) -> Printer:
    key = _validate(s, data, None)
    p = Printer(
        name=data.name.strip(),
        model_key=key,
        connection_kind=data.connection_kind,
        host=data.host or None,
        port=data.port,
        serial=data.serial or None,
        nozzle_mm=data.nozzle_mm,
        ams_units=data.ams_units,
        enabled=data.enabled,
        base_print_hours=data.base_print_hours,
        notes=data.notes,
    )
    s.add(p)
    s.flush()
    if data.access_code:
        secrets.set(printer_secret_key(p.id), data.access_code)
        p.has_access_code = True
    events.record(s, "printer.added", f"Added printer {p.name}", printer_id=p.id)
    return p


def update(s: Session, secrets: SecretStore, printer_id: int, data: PrinterInput) -> Printer:
    p = get(s, printer_id)
    key = _validate(s, data, p)
    p.name = data.name.strip()
    p.model_key = key
    p.connection_kind = data.connection_kind
    p.host = data.host or None
    p.port = data.port
    p.serial = data.serial or None
    p.nozzle_mm = data.nozzle_mm
    p.ams_units = data.ams_units
    p.enabled = data.enabled
    p.base_print_hours = data.base_print_hours
    p.notes = data.notes
    # None keeps the stored code; "" removes it.
    if data.access_code == "":
        secrets.delete(printer_secret_key(p.id))
        p.has_access_code = False
    elif data.access_code:
        secrets.set(printer_secret_key(p.id), data.access_code)
        p.has_access_code = True
    return p


def delete(s: Session, secrets: SecretStore, printer_id: int) -> None:
    p = get(s, printer_id)
    secrets.delete(printer_secret_key(p.id))
    events.record(s, "printer.removed", f"Removed printer {p.name}")
    s.delete(p)


def set_bed_clear(
    s: Session, printer_id: int, clear: bool, by: str = "", task_name: str | None = None
) -> Printer:
    """Record that an operator removed the plate (or, to undo, that one is on the bed).

    ``task_name`` is the print the printer reports as finished at that moment. The recorder
    reads it back, so the same finished print seen again after a reconnect or a restart does
    not put the plate back on the bed.
    """
    p = get(s, printer_id)
    if p.bed_clear != clear:
        p.bed_clear = clear
        who = f" by {by}" if by else ""
        events.record(
            s,
            "printer.bed_cleared" if clear else "printer.bed_occupied",
            f"Plate cleared on {p.name}{who}"
            if clear
            else f"Plate marked as on the bed of {p.name}{who}",
            printer_id=p.id,
            data={"task_name": task_name} if clear and task_name else None,
        )
    return p


def print_hours(s: Session, printer_id: int, now: datetime | None = None) -> float:
    """Hours of printing recorded (finished runs plus the running one) plus the base hours."""
    p = get(s, printer_id)
    now = now or datetime.now(timezone.utc)
    total = 0.0
    for start, end in s.execute(
        select(PrintRun.started_at, PrintRun.ended_at).where(PrintRun.printer_id == printer_id)
    ):
        total += ((end or now) - start).total_seconds() / 3600.0
    return p.base_print_hours + total


def to_dict(p: Printer) -> dict[str, Any]:
    spec = printer_spec(p.model_key)
    return {
        "id": p.id,
        "name": p.name,
        "model_key": p.model_key,
        "model_name": spec.full_name if spec else p.model_key,
        "connection_kind": p.connection_kind,
        "host": p.host,
        "port": p.port,
        "serial": p.serial,
        "has_access_code": p.has_access_code,
        "nozzle_mm": p.nozzle_mm,
        "ams_units": p.ams_units,
        "enabled": p.enabled,
        "base_print_hours": p.base_print_hours,
        "notes": p.notes,
        "bed_clear": p.bed_clear,
        "created_at": p.created_at.isoformat(),
    }
