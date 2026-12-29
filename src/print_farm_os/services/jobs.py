from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, Order, PrintRun
from . import Conflict, NotFound, ServiceError, events
from . import files as file_svc
from .registry import printer_spec

STATUSES = ("queued", "printing", "done", "cancelled")
_SPOOL = re.compile(r"^[A-Za-z0-9+\- ]{2,24}(:#[0-9A-Fa-f]{6})?$")


@dataclass
class JobInput:
    name: str
    file_id: int | None = None
    order_id: int | None = None
    copies: int = 1
    priority: int = 0
    due_at: datetime | None = None
    print_time_min: float | None = None
    filament_g: float | None = None
    materials: list[str] = field(default_factory=list)
    printer_models: list[str] = field(default_factory=list)
    notes: str = ""
    # None: one part per plate for a new job, and unchanged when a job is updated.
    parts_per_plate: int | None = None
    order_line_id: int | None = None


def get(s: Session, job_id: int) -> Job:
    j = s.get(Job, job_id)
    if j is None:
        raise NotFound(f"job {job_id} not found")
    return j


def list_all(s: Session, status: str | None = None) -> list[Job]:
    q = select(Job).order_by(Job.priority.desc(), Job.due_at.is_(None), Job.due_at, Job.id)
    if status:
        q = q.where(Job.status == status)
    return list(s.scalars(q))


def _validate(s: Session, data: JobInput) -> None:
    if not data.name.strip() or len(data.name) > 128:
        raise ServiceError("name must be 1-128 characters")
    if not 1 <= data.copies <= 1000:
        raise ServiceError("copies must be 1-1000")
    if data.parts_per_plate is not None and not 1 <= data.parts_per_plate <= 100_000:
        raise ServiceError("parts_per_plate must be 1-100000")
    if not -1_000_000 <= data.priority <= 1_000_000:
        raise ServiceError("priority must be between -1000000 and 1000000")
    if data.file_id is not None:
        file_svc.get(s, data.file_id)
    if data.order_id is not None and s.get(Order, data.order_id) is None:
        raise NotFound(f"order {data.order_id} not found")
    if data.print_time_min is not None and data.print_time_min <= 0:
        raise ServiceError("print_time_min must be positive")
    if data.filament_g is not None and not 0 < data.filament_g <= 20_000:
        raise ServiceError("filament_g must be between 0 and 20000")
    for m in data.materials:
        if not _SPOOL.match(m):
            raise ServiceError(f"material {m!r} must look like PLA or PLA:#161616")
    for key in data.printer_models:
        if printer_spec(key) is None:
            raise ServiceError(f"unknown printer model {key!r}")
    if data.due_at is not None and data.due_at.tzinfo is None:
        raise ServiceError("due_at needs a timezone (for example 2026-12-10T17:00:00Z)")
    if data.file_id is None and data.print_time_min is None:
        raise ServiceError("a job needs a file or a print time")


def create(s: Session, data: JobInput) -> Job:
    _validate(s, data)
    job = Job(
        name=data.name.strip(),
        file_id=data.file_id,
        order_id=data.order_id,
        copies=data.copies,
        priority=data.priority,
        due_at=data.due_at,
        print_time_min=data.print_time_min,
        filament_g=data.filament_g,
        materials=list(data.materials),
        printer_models=[printer_spec(k).key for k in data.printer_models],  # type: ignore[union-attr]
        notes=data.notes,
        parts_per_plate=data.parts_per_plate or 1,
        order_line_id=data.order_line_id,
    )
    s.add(job)
    s.flush()
    events.record(s, "job.created", f"Queued {job.name} x{job.copies}", data={"job_id": job.id})
    return job


def update(s: Session, job_id: int, data: JobInput) -> Job:
    job = get(s, job_id)
    _validate(s, data)
    if data.copies < job.copies_done:
        raise ServiceError(f"{job.copies_done} copies are already done")
    if job.order_line_id is not None and data.order_id != job.order_id:
        raise Conflict(
            "this job makes a line of its order and cannot move to another one; "
            "cancel it and release the line again"
        )
    job.name = data.name.strip()
    job.file_id = data.file_id
    job.order_id = data.order_id
    job.copies = data.copies
    job.priority = data.priority
    job.due_at = data.due_at
    job.print_time_min = data.print_time_min
    job.filament_g = data.filament_g
    job.materials = list(data.materials)
    job.printer_models = list(data.printer_models)
    job.notes = data.notes
    if data.parts_per_plate is not None:
        job.parts_per_plate = data.parts_per_plate
    if job.status == "done" and job.copies_done < job.copies:
        job.status = "queued"
    return job


def cancel(s: Session, job_id: int) -> Job:
    job = get(s, job_id)
    if job.status in ("done", "cancelled"):
        raise Conflict(f"job is already {job.status}")
    job.status = "cancelled"
    events.record(s, "job.cancelled", f"Cancelled {job.name}", data={"job_id": job.id})
    return job


def delete(s: Session, job_id: int) -> None:
    job = get(s, job_id)
    if job.status == "printing":
        raise Conflict("a job that is printing cannot be deleted; cancel it first")
    s.delete(job)


def remaining_copies(job: Job) -> int:
    return max(0, job.copies - job.copies_done)


def _norm(text: str) -> str:
    text = text.lower()
    for suffix in (".gcode.3mf", ".3mf", ".gcode", ".stl"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return re.sub(r"[^a-z0-9]+", "", text)


def match_task(s: Session, task_name: str) -> Job | None:
    """The active job a printer's reported print name belongs to.

    Bambu printers report the print's ``subtask_name`` (the project or plate name sent from
    the slicer). It is compared, ignoring case, punctuation and file extensions, with each
    active job's name and its file's name. With several matches the highest-priority,
    oldest job wins.
    """
    key = _norm(task_name)
    if not key:
        return None
    candidates = [j for j in list_all(s) if j.status in ("queued", "printing")]
    for j in candidates:
        names = {_norm(j.name)}
        if j.file is not None:
            names.add(_norm(j.file.filename))
        if key in names and remaining_copies(j) > 0:
            return j
    return None


def copy_finished(s: Session, job: Job) -> None:
    job.copies_done = min(job.copies, job.copies_done + 1)
    if job.status == "cancelled":
        return  # the copy counts, but a cancelled job does not go back into the queue
    if job.copies_done >= job.copies:
        job.status = "done"
        events.record(s, "job.done", f"{job.name}: all {job.copies} done", data={"job_id": job.id})
    else:
        job.status = "queued"


def runs_of(s: Session, job_id: int) -> list[PrintRun]:
    return list(
        s.scalars(select(PrintRun).where(PrintRun.job_id == job_id).order_by(PrintRun.started_at))
    )


def estimated_minutes(job: Job) -> float | None:
    if job.print_time_min:
        return job.print_time_min
    if job.file is not None and job.file.print_time_s:
        return job.file.print_time_s / 60.0
    return None


def file_materials(job: Job) -> list[str]:
    """Spools the job's sliced file asks for, as ``MATERIAL:#RRGGBB`` (empty if unknown)."""
    if job.file is None or not job.file.analysis:
        return []
    meta = job.file.analysis.get("metadata") or {}
    types = meta.get("filament_type") or []
    colours = meta.get("filament_colour") or []
    used = meta.get("filament_used_g") or []
    out = []
    for i, t in enumerate(types):
        if i < len(used) and not used[i]:
            continue  # a filament defined in the project but not used by this plate
        colour = colours[i] if i < len(colours) else None
        out.append(f"{str(t).upper()}:{colour}" if colour else str(t).upper())
    return out


def filament_per_copy(job: Job) -> float | None:
    """Grams per copy: the job's own figure, else its sliced file's, else unknown."""
    if job.filament_g:
        return job.filament_g
    if job.file is not None and job.file.filament_g:
        return job.file.filament_g
    return None


def to_dict(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "name": job.name,
        "file_id": job.file_id,
        "file_name": job.file.filename if job.file else None,
        "order_id": job.order_id,
        "order_reference": job.order.reference if job.order else None,
        "order_line_id": job.order_line_id,
        "parts_per_plate": job.parts_per_plate,
        "has_thumbnail": bool(job.file is not None and job.file.thumbnail),
        "copies": job.copies,
        "copies_done": job.copies_done,
        "priority": job.priority,
        "due_at": job.due_at.isoformat() if job.due_at else None,
        "status": job.status,
        "print_time_min": job.print_time_min,
        "estimated_min": estimated_minutes(job),
        "filament_g": filament_per_copy(job),
        "filament_g_override": job.filament_g,
        "materials": job.materials,
        "file_materials": file_materials(job),
        "printer_models": job.printer_models,
        "notes": job.notes,
        "created_at": job.created_at.isoformat(),
    }
