"""Turn printer status changes into print runs, job progress, spool use and events.

``record_transition`` is called with the previous and the new status of one printer. It is a
plain function of those two values and the database, so every rule is unit-tested by feeding
status sequences, without a connection.
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Event, Printer, PrintRun
from ..services import events, inventory, orders
from ..services import jobs as job_svc
from .status import Activity, Link, PrinterStatus

log = logging.getLogger(__name__)

ACTIVE = (Activity.PREPARING, Activity.PRINTING, Activity.PAUSED)
LINK_EVENTS = {
    Link.ONLINE: ("printer.online", "info", "connected"),
    Link.OFFLINE: ("printer.offline", "warning", "went offline"),
    Link.AUTH_FAILED: ("printer.auth_failed", "error", "refused the access code"),
    Link.UNTRUSTED: (
        "printer.untrusted",
        "error",
        "presented a different TLS certificate; connection refused",
    ),
}


def open_run(s: Session, printer_id: int) -> PrintRun | None:
    return s.scalar(
        select(PrintRun)
        .where(PrintRun.printer_id == printer_id, PrintRun.outcome == "running")
        .order_by(PrintRun.id.desc())
    )


def _start_run(s: Session, p: Printer, st: PrinterStatus, now: datetime) -> PrintRun:
    task = st.task_name or ""
    job = job_svc.match_task(s, task) if task else None
    run = PrintRun(
        printer_id=p.id,
        job_id=job.id if job else None,
        task_name=task,
        started_at=now,
        source="telemetry",
        simulated=st.simulated,
        progress_pct=st.progress_pct,
    )
    s.add(run)
    s.flush()
    p.bed_clear = False  # until an operator confirms the plate was removed
    if job is not None:
        job.status = "printing"
        if job.order is not None:
            orders.refresh_status(s, job.order)
    msg = f"{p.name} started {task or 'a print'}"
    if job is not None:
        msg += f" (job {job.name})"
    elif task:
        msg += " (no matching job in the queue)"
    events.record(
        s,
        "print.started",
        msg,
        printer_id=p.id,
        data={"run_id": run.id, "job_id": job.id if job else None, "simulated": st.simulated},
    )
    return run


def _errors_text(st: PrinterStatus) -> str:
    return "; ".join(e.code for e in st.errors if e.severity == "error")


def _finish_run(
    s: Session,
    p: Printer,
    run: PrintRun,
    st: PrinterStatus,
    outcome: str,
    now: datetime,
    reason: str = "",
) -> None:
    run.ended_at = now
    run.outcome = outcome
    run.progress_pct = st.progress_pct if st.progress_pct is not None else run.progress_pct
    run.errors = [{"code": e.code, "severity": e.severity} for e in st.errors]
    job = run.job
    file_g = job_svc.filament_per_copy(job) if job is not None else None
    if outcome == "success":
        run.filament_g = file_g
    elif file_g is not None and run.progress_pct is not None:
        # A failed print used roughly its progress share of the file's filament.
        run.filament_g = round(file_g * run.progress_pct / 100.0, 1)
    if outcome != "success":
        run.failure_reason = reason or _errors_text(st) or "stopped before completion"

    # Charge filament to the spool in the active slot when the AMS gives no percentage for it.
    if run.filament_g and st.active_tray is not None:
        unit, slot = st.active_tray
        sp = inventory.in_slot(s, p.id, unit, slot)
        reported = next(
            (t.remaining_pct for u in st.ams for t in u.trays if (u.unit, t.slot) == (unit, slot)),
            None,
        )
        if sp is not None and reported is None:
            inventory.consume(s, sp, run.filament_g, p.id)

    name = run.task_name or "print"
    if outcome == "success":
        events.record(
            s,
            "print.finished",
            f"{p.name} finished {name}",
            printer_id=p.id,
            data={"run_id": run.id, "simulated": run.simulated},
        )
        if job is not None:
            job_svc.copy_finished(s, job)
    else:
        events.record(
            s,
            f"print.{outcome}",
            f"{p.name}: {name} {outcome} ({run.failure_reason})",
            level="error" if outcome == "failed" else "warning",
            printer_id=p.id,
            data={"run_id": run.id, "simulated": run.simulated},
        )
        if job is not None and job.status == "printing":
            job.status = "queued"  # the copy goes back into the queue
    if job is not None and job.order is not None:
        orders.refresh_status(s, job.order)


def _plate_of_this_print_was_cleared(s: Session, p: Printer, task_name: str | None) -> bool:
    """Whether the last thing an operator said about this bed is that the plate of the print
    the printer still reports as finished was taken off."""
    if not p.bed_clear or not task_name:
        return False
    last = s.scalar(
        select(Event)
        .where(
            Event.printer_id == p.id,
            Event.kind.in_(("printer.bed_cleared", "printer.bed_occupied")),
        )
        .order_by(Event.id.desc())
    )
    return (
        last is not None
        and last.kind == "printer.bed_cleared"
        and (last.data or {}).get("task_name") == task_name
    )


def record_transition(
    s: Session,
    before: PrinterStatus | None,
    after: PrinterStatus,
    now: datetime,
    *,
    stop_requested: bool = False,
) -> None:
    """``stop_requested``: Print Farm OS sent "stop" for the current print, so a FAILED state
    that follows is recorded as cancelled. No error code is assumed to mean "cancelled"."""
    p = s.get(Printer, after.printer_id)
    if p is None:
        return
    prev_link = before.link if before else None
    # The first failed attempt of a session (no previous status) is not logged as "offline".
    first_failure = before is None and after.link == Link.OFFLINE
    if after.link != prev_link and after.link in LINK_EVENTS and not first_failure:
        kind, level, text = LINK_EVENTS[after.link]
        detail = f": {after.link_detail}" if after.link_detail and level != "info" else ""
        events.record(
            s,
            kind,
            f"{p.name} {text}{detail}",
            level=level,
            printer_id=p.id,
            data={"simulated": after.simulated},
        )

    if after.link != Link.ONLINE:
        return  # activity is unknown while disconnected; runs stay open until it is back

    # A simulator says what it is in its reports, and the first report arrives after the
    # connection is up: mark the "connected" event that was written a moment ago.
    if after.simulated and before is not None and not before.simulated:
        connected = s.scalar(
            select(Event)
            .where(Event.printer_id == p.id, Event.kind == "printer.online")
            .order_by(Event.id.desc())
        )
        if connected is not None and not (connected.data or {}).get("simulated"):
            connected.data = {**(connected.data or {}), "simulated": True}

    run = open_run(s, p.id)
    act = after.activity
    prev_act = before.activity if before and before.link == Link.ONLINE else None

    # A run left open from before (restart, or a disconnect) that is no longer running.
    if run is not None and prev_act is None:
        same = act in ACTIVE and (after.task_name or "") == run.task_name
        if not same:
            if act == Activity.FINISHED and (after.task_name or "") == run.task_name:
                _finish_run(s, p, run, after, "success", now)
            elif act == Activity.FAILED and (after.task_name or "") == run.task_name:
                _finish_run(s, p, run, after, "failed", now)
            else:
                run.ended_at, run.outcome = now, "unknown"
                run.failure_reason = "ended while Print Farm OS was not connected"
                events.record(
                    s,
                    "print.unknown",
                    f"{p.name}: outcome of {run.task_name or 'a print'} unknown "
                    "(ended while not connected)",
                    level="warning",
                    printer_id=p.id,
                )
            run = None

    # First sight of a printer that sits on a finished print Print Farm OS did not record:
    # its plate is presumably still on the bed. (A print it did record already cleared the
    # flag when it started, and an operator may have confirmed the plate since.)
    if prev_act is None and run is None and act in (Activity.FINISHED, Activity.FAILED):
        last = s.scalar(
            select(PrintRun).where(PrintRun.printer_id == p.id).order_by(PrintRun.id.desc())
        )
        unrecorded = last is None or (after.task_name or "") != last.task_name
        if unrecorded and not _plate_of_this_print_was_cleared(s, p, after.task_name):
            p.bed_clear = False

    if act in ACTIVE:
        if (
            run is not None
            and after.task_name
            and run.task_name
            and after.task_name != run.task_name
        ):
            _finish_run(s, p, run, after, "unknown", now, "replaced by a new print")
            run = None
        if run is None:
            run = _start_run(s, p, after, now)
        else:
            run.progress_pct = after.progress_pct
        if act == Activity.PAUSED and prev_act != Activity.PAUSED:
            events.record(
                s,
                "print.paused",
                f"{p.name} paused {run.task_name or 'its print'}",
                level="warning",
                printer_id=p.id,
            )
    elif act == Activity.FINISHED and run is not None:
        _finish_run(s, p, run, after, "success", now)
    elif act == Activity.FAILED and run is not None:
        if stop_requested:
            _finish_run(s, p, run, after, "cancelled", now, "stopped from Print Farm OS")
        else:
            _finish_run(s, p, run, after, "failed", now)
    elif act == Activity.IDLE and run is not None:
        _finish_run(s, p, run, after, "cancelled", now, "printer returned to idle")

    # New errors while connected.
    before_codes = {e.code for e in before.errors} if before else set()
    for e in after.errors:
        if e.code not in before_codes:
            events.record(
                s,
                "printer.error",
                f"{p.name} reports {e.message}",
                level=e.severity if e.severity in ("warning", "error") else "error",
                printer_id=p.id,
                data={"code": e.code},
            )

    inventory.sync_from_status(s, after)
