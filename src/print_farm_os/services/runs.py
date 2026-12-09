"""Print runs: listing, manual entry and corrections (failure tracking)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, PrintRun
from . import NotFound, ServiceError, events
from . import jobs as job_svc
from . import printers as printer_svc

OUTCOMES = ("success", "failed", "cancelled", "unknown")


def get(s: Session, run_id: int) -> PrintRun:
    r = s.get(PrintRun, run_id)
    if r is None:
        raise NotFound(f"run {run_id} not found")
    return r


def list_runs(
    s: Session,
    *,
    printer_id: int | None = None,
    job_id: int | None = None,
    outcome: str | None = None,
    limit: int = 200,
) -> list[PrintRun]:
    q = select(PrintRun).order_by(PrintRun.started_at.desc()).limit(min(max(limit, 1), 2000))
    if printer_id:
        q = q.where(PrintRun.printer_id == printer_id)
    if job_id:
        q = q.where(PrintRun.job_id == job_id)
    if outcome:
        q = q.where(PrintRun.outcome == outcome)
    return list(s.scalars(q))


def add_manual(
    s: Session,
    *,
    printer_id: int,
    job_id: int | None,
    task_name: str,
    started_at: datetime,
    ended_at: datetime,
    outcome: str,
    failure_reason: str,
    filament_g: float | None,
) -> PrintRun:
    p = printer_svc.get(s, printer_id)
    if started_at.tzinfo is None or ended_at.tzinfo is None:
        raise ServiceError("times need a timezone")
    if ended_at <= started_at:
        raise ServiceError("ended_at must be after started_at")
    if outcome not in ("success", "failed", "cancelled"):
        raise ServiceError("outcome must be success, failed or cancelled")
    job: Job | None = job_svc.get(s, job_id) if job_id else None
    if filament_g is None and job is not None and job.file is not None and outcome == "success":
        filament_g = job.file.filament_g
    run = PrintRun(
        printer_id=p.id,
        job_id=job_id,
        task_name=task_name or (job.name if job else ""),
        started_at=started_at,
        ended_at=ended_at,
        outcome=outcome,
        failure_reason=failure_reason if outcome != "success" else "",
        filament_g=filament_g,
        source="manual",
    )
    s.add(run)
    s.flush()
    if job is not None and outcome == "success":
        job_svc.copy_finished(s, job)
    events.record(
        s,
        f"print.{outcome}",
        f"{p.name}: recorded {run.task_name or 'print'} ({outcome}) by hand",
        printer_id=p.id,
        data={"run_id": run.id},
    )
    return run


def patch(
    s: Session,
    run_id: int,
    *,
    outcome: str | None,
    failure_reason: str | None,
    filament_g: float | None,
    job_id: int | None,
) -> PrintRun:
    run = get(s, run_id)
    if run.outcome == "running" and outcome is not None:
        raise ServiceError("a running print cannot be given an outcome by hand")
    if outcome is not None:
        if outcome not in OUTCOMES:
            raise ServiceError(f"outcome must be one of {OUTCOMES}")
        if run.job is not None and run.outcome != outcome:
            # Keep the job's copy count consistent with the corrected outcome.
            if run.outcome == "success":
                run.job.copies_done = max(0, run.job.copies_done - 1)
                if run.job.status == "done":
                    run.job.status = "queued"
            elif outcome == "success":
                job_svc.copy_finished(s, run.job)
        run.outcome = outcome
    if failure_reason is not None:
        run.failure_reason = failure_reason
    if filament_g is not None:
        run.filament_g = filament_g
    if job_id is not None:
        job_svc.get(s, job_id)
        run.job_id = job_id
    return run


def to_dict(r: PrintRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "printer_id": r.printer_id,
        "printer": r.printer.name if r.printer else None,
        "job_id": r.job_id,
        "job": r.job.name if r.job else None,
        "task_name": r.task_name,
        "started_at": r.started_at.isoformat(),
        "ended_at": r.ended_at.isoformat() if r.ended_at else None,
        "duration_min": round((r.ended_at - r.started_at).total_seconds() / 60.0, 1)
        if r.ended_at
        else None,
        "outcome": r.outcome,
        "failure_reason": r.failure_reason,
        "filament_g": r.filament_g,
        "progress_pct": r.progress_pct,
        "source": r.source,
        "simulated": r.simulated,
        "errors": r.errors,
    }
