from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Event, MaintenanceLog, MaintenanceTask
from . import NotFound, ServiceError, events
from . import printers as printer_svc


@dataclass
class TaskInput:
    printer_id: int
    title: str
    interval_hours: float | None = None
    interval_days: int | None = None
    notes: str = ""


def _check(data: TaskInput) -> None:
    if not data.title.strip():
        raise ServiceError("title is required")
    if data.interval_hours is None and data.interval_days is None:
        raise ServiceError("set an interval in print hours, days, or both")
    if (data.interval_hours is not None and data.interval_hours <= 0) or (
        data.interval_days is not None and data.interval_days <= 0
    ):
        raise ServiceError("intervals must be positive")


def create_task(s: Session, data: TaskInput) -> MaintenanceTask:
    printer_svc.get(s, data.printer_id)
    _check(data)
    now = datetime.now(timezone.utc)
    t = MaintenanceTask(
        printer_id=data.printer_id,
        title=data.title.strip(),
        interval_hours=data.interval_hours,
        interval_days=data.interval_days,
        notes=data.notes,
        created_at=now,
        hours_at_creation=printer_svc.print_hours(s, data.printer_id, now),
    )
    s.add(t)
    s.flush()
    return t


def get_task(s: Session, task_id: int) -> MaintenanceTask:
    t = s.get(MaintenanceTask, task_id)
    if t is None:
        raise NotFound(f"maintenance task {task_id} not found")
    return t


def delete_task(s: Session, task_id: int) -> None:
    s.delete(get_task(s, task_id))


def complete(
    s: Session,
    task_id: int,
    description: str = "",
    parts_cost: float | None = None,
    now: datetime | None = None,
) -> MaintenanceLog:
    t = get_task(s, task_id)
    now = now or datetime.now(timezone.utc)
    hours = printer_svc.print_hours(s, t.printer_id, now)
    t.last_done_at, t.last_done_hours = now, hours
    log = MaintenanceLog(
        printer_id=t.printer_id,
        task_id=t.id,
        done_at=now,
        print_hours=hours,
        description=description or t.title,
        parts_cost=parts_cost,
    )
    s.add(log)
    events.record(
        s, "maintenance.done", f"{t.title} done", printer_id=t.printer_id, data={"task_id": t.id}
    )
    return log


def log_entry(
    s: Session,
    printer_id: int,
    description: str,
    parts_cost: float | None = None,
    now: datetime | None = None,
) -> MaintenanceLog:
    printer_svc.get(s, printer_id)
    if not description.strip():
        raise ServiceError("description is required")
    now = now or datetime.now(timezone.utc)
    log = MaintenanceLog(
        printer_id=printer_id,
        done_at=now,
        print_hours=printer_svc.print_hours(s, printer_id, now),
        description=description.strip(),
        parts_cost=parts_cost,
    )
    s.add(log)
    s.flush()
    return log


def status_of(s: Session, t: MaintenanceTask, now: datetime | None = None) -> dict[str, Any]:
    """How close a task is to due, as the larger of its hour and day fractions."""
    now = now or datetime.now(timezone.utc)
    hours_now = printer_svc.print_hours(s, t.printer_id, now)
    since_hours = hours_now - (
        t.last_done_hours if t.last_done_hours is not None else t.hours_at_creation
    )
    since_days = (now - (t.last_done_at or t.created_at)).total_seconds() / 86400.0
    fractions = []
    if t.interval_hours:
        fractions.append(since_hours / t.interval_hours)
    if t.interval_days:
        fractions.append(since_days / t.interval_days)
    frac = max(fractions) if fractions else 0.0
    state = "overdue" if frac >= 1.0 else "due_soon" if frac >= 0.85 else "ok"
    return {
        "id": t.id,
        "printer_id": t.printer_id,
        "title": t.title,
        "interval_hours": t.interval_hours,
        "interval_days": t.interval_days,
        "last_done_at": t.last_done_at.isoformat() if t.last_done_at else None,
        "hours_since": round(since_hours, 1),
        "days_since": round(since_days, 1),
        "fraction": round(frac, 3),
        "state": state,
        "notes": t.notes,
    }


def overview(s: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    tasks = s.scalars(select(MaintenanceTask).order_by(MaintenanceTask.printer_id))
    rows = [status_of(s, t, now) for t in tasks]
    return sorted(rows, key=lambda r: -r["fraction"])


def logs(s: Session, printer_id: int | None = None, limit: int = 200) -> list[MaintenanceLog]:
    q = select(MaintenanceLog).order_by(MaintenanceLog.done_at.desc()).limit(limit)
    if printer_id:
        q = q.where(MaintenanceLog.printer_id == printer_id)
    return list(s.scalars(q))


def check_due(s: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """Record an event for each task that has just become overdue (once per completion)."""
    due = []
    for row in overview(s, now):
        if row["state"] != "overdue":
            continue
        t = get_task(s, row["id"])
        since = t.last_done_at or t.created_at
        already = s.scalars(
            select(Event).where(Event.kind == "maintenance.overdue", Event.ts >= since)
        )
        if any(e.data.get("task_id") == t.id for e in already):
            continue
        events.record(
            s,
            "maintenance.overdue",
            f"{t.title} is overdue",
            level="warning",
            printer_id=t.printer_id,
            data={"task_id": t.id},
        )
        due.append(row)
    return due
