"""The operator's work list: what needs a person at a printer right now.

Built from live printer state, the bed flag, the planner's next plate for every free printer,
loaded and stored spools, and overdue maintenance. Nothing here starts a print: a
``start_print`` task tells the operator which plate to send from the slicer.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, Printer, PrintRun, Spool
from ..live.status import Activity, Link, PrinterStatus
from . import ServiceError, maintenance, planning
from .registry import base_polymer

ACTIVE = (Activity.PREPARING, Activity.PRINTING, Activity.PAUSED)
KINDS = ("attention", "clear_plate", "start_print", "maintenance", "unscheduled")
_OUTCOME_WORDS = {
    "success": "finished",
    "failed": "failed",
    "cancelled": "was cancelled",
    "unknown": "ended",
}
_LINK_PROBLEMS = {
    Link.AUTH_FAILED: ("error", "refused the access code"),
    Link.UNTRUSTED: ("error", "presented a different TLS certificate"),
    Link.OFFLINE: ("warning", "is offline"),
}


def ago(now: datetime, then: datetime) -> str:
    minutes = max(0, int((now - then).total_seconds() // 60))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} h ago"
    return f"{minutes // (24 * 60)} d ago"


def duration(minutes: float) -> str:
    total = max(0, round(minutes))
    hours, mins = divmod(total, 60)
    if hours and mins:
        return f"{hours} h {mins} min"
    return f"{hours} h" if hours else f"{mins} min"


def _task(kind: str, key: str, severity: str, title: str, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": f"{kind}:{key}",
        "kind": kind,
        "severity": severity,
        "printer_id": None,
        "printer": None,
        "title": title,
        "detail": "",
        "since": None,
        "job_id": None,
        "job": None,
        "file_id": None,
        "has_thumbnail": False,
        "copy": None,
        "copies": None,
        "start": None,
        "end": None,
        "spools": [],
        "load": [],
        "blocked_by": None,
        "action": None,
    }
    base.update(fields)
    return base


def _split(spool: str) -> tuple[str, str | None]:
    material, _, colour = spool.partition(":")
    material = material.strip()
    return (base_polymer(material) or material.upper()), (colour.strip().upper() or None)


def loaded_spools(status: PrinterStatus | None) -> list[tuple[str, str | None]]:
    """(material, colour) of every tray the printer reports, the external spool included."""
    if status is None or status.link != Link.ONLINE:
        return []
    trays = [t for unit in status.ams for t in unit.trays]
    if status.external_spool is not None:
        trays.append(status.external_spool)
    out = []
    for t in trays:
        if t.material:
            material = base_polymer(t.material) or t.material.upper()
            out.append((material, t.color_hex.upper() if t.color_hex else None))
    return out


def _is_loaded(needed: tuple[str, str | None], loaded: list[tuple[str, str | None]]) -> bool:
    material, colour = needed
    return any(m == material and (colour is None or c == colour) for m, c in loaded)


def _suggestions(
    s: Session, needed: tuple[str, str | None], printers: Mapping[int, Printer]
) -> list[dict[str, Any]]:
    """Up to three inventory spools that could be loaded for ``needed``: stored ones first."""
    material, colour = needed
    spools = [
        sp
        for sp in s.scalars(select(Spool).where(Spool.archived.is_(False), Spool.remaining_g > 0))
        if (base_polymer(sp.material) or sp.material.upper()) == material
        and (colour is None or sp.color_hex.upper() == colour)
    ]
    spools.sort(key=lambda sp: (sp.printer_id is not None, -sp.remaining_g))
    out = []
    for sp in spools[:3]:
        where = sp.location
        holder = printers.get(sp.printer_id) if sp.printer_id is not None else None
        if holder is not None:
            slot = (
                "external holder"
                if sp.ams_unit in (None, -1)
                else f"AMS {(sp.ams_unit or 0) + 1} slot {(sp.ams_slot or 0) + 1}"
            )
            where = f"in {holder.name}, {slot}"
        name = " ".join(x for x in (sp.material, sp.color_name or sp.color_hex) if x)
        out.append(
            {
                "spool_id": sp.id,
                "label": f"{name} · {sp.brand}" if sp.brand else name,
                "remaining_g": round(sp.remaining_g, 1),
                "location": where,
            }
        )
    return out


def _last_ended_runs(s: Session) -> dict[int, PrintRun]:
    latest: dict[int, PrintRun] = {}
    rows = s.scalars(
        select(PrintRun).where(PrintRun.ended_at.is_not(None)).order_by(PrintRun.ended_at)
    )
    for run in rows:
        latest[run.printer_id] = run
    return latest


def build(s: Session, statuses: Mapping[int, PrinterStatus], now: datetime) -> dict[str, Any]:
    printers = list(s.scalars(select(Printer).order_by(Printer.name)))
    by_id = {p.id: p for p in printers}
    last_runs = _last_ended_runs(s)
    tasks: list[dict[str, Any]] = []
    notes: list[str] = []
    free: set[int] = set()

    for p in printers:
        if not p.enabled:
            continue
        st = statuses.get(p.id)
        manual = p.connection_kind == "manual"
        online = st is not None and st.link == Link.ONLINE
        open_printer = {"type": "open", "href": f"/printers/{p.id}"}
        if st is not None and not manual and st.link in _LINK_PROBLEMS:
            severity, text = _LINK_PROBLEMS[st.link]
            tasks.append(
                _task(
                    "attention",
                    f"{p.id}:link",
                    severity,
                    f"{p.name} {text}",
                    printer_id=p.id,
                    printer=p.name,
                    detail=st.link_detail or "",
                    action=open_printer,
                )
            )
        if online and st is not None:
            errors = [e for e in st.errors if e.severity == "error"]
            if errors:
                tasks.append(
                    _task(
                        "attention",
                        f"{p.id}:error",
                        "error",
                        f"{p.name} reports an error",
                        printer_id=p.id,
                        printer=p.name,
                        detail="; ".join(e.message for e in errors),
                        action=open_printer,
                    )
                )
            if st.activity == Activity.PAUSED:
                tasks.append(
                    _task(
                        "attention",
                        f"{p.id}:paused",
                        "warning",
                        f"{p.name} is paused",
                        printer_id=p.id,
                        printer=p.name,
                        detail=st.task_name or "",
                        action=open_printer,
                    )
                )
        if manual or (online and st is not None and st.activity not in ACTIVE):
            free.add(p.id)
            if not p.bed_clear:
                run = last_runs.get(p.id)
                detail, since = "A finished print is still on the bed", None
                if run is not None and run.ended_at is not None:
                    word = _OUTCOME_WORDS.get(run.outcome, "ended")
                    detail = f"{run.task_name or 'The print'} {word} {ago(now, run.ended_at)}"
                    since = run.ended_at.isoformat()
                tasks.append(
                    _task(
                        "clear_plate",
                        str(p.id),
                        "action",
                        f"Clear the plate on {p.name}",
                        printer_id=p.id,
                        printer=p.name,
                        detail=detail,
                        since=since,
                        action={"type": "bed_clear", "printer_id": p.id},
                    )
                )

    plan: dict[str, Any] | None = None
    try:
        # The greedy pass only: fast enough to run on every refresh.
        plan = planning.plan(s, statuses, now, iterations=0)
    except ServiceError as exc:
        notes.append(str(exc))
    if plan is not None:
        notes.extend(plan["notes"])
        printing: dict[int, int] = {}
        for run in s.scalars(select(PrintRun).where(PrintRun.outcome == "running")):
            if run.job_id:
                printing[run.job_id] = printing.get(run.job_id, 0) + 1
        seen: set[int] = set()
        for a in sorted(plan["assignments"], key=lambda a: a["setup_start"]):
            pid = a["printer_id"]
            if pid in seen or pid not in free:
                continue
            seen.add(pid)
            p = by_id[pid]
            job = s.get(Job, a["job_id"]) if a["job_id"] is not None else None
            loaded = loaded_spools(statuses.get(pid))
            load = []
            for spool in a["spools"]:
                needed = _split(spool)
                is_loaded = _is_loaded(needed, loaded)
                load.append(
                    {
                        "spool": spool,
                        "loaded": is_loaded,
                        "suggestions": [] if is_loaded else _suggestions(s, needed, by_id),
                    }
                )
            start = datetime.fromisoformat(a["start"])
            end = datetime.fromisoformat(a["end"])
            copy = a["copy"]
            if job is not None:
                copy += job.copies_done + printing.get(job.id, 0)
            detail = f"{duration((end - start).total_seconds() / 60)}"
            if job is not None:
                detail = f"copy {copy} of {job.copies} · {detail}"
                if job.order is not None:
                    detail += f" · order {job.order.reference}"
            tasks.append(
                _task(
                    "start_print",
                    str(pid),
                    "action",
                    f"Start {a['job']} on {p.name}",
                    printer_id=pid,
                    printer=p.name,
                    detail=detail,
                    job_id=a["job_id"],
                    job=a["job"],
                    file_id=job.file_id if job is not None else None,
                    has_thumbnail=bool(job and job.file is not None and job.file.thumbnail),
                    copy=copy,
                    copies=job.copies if job is not None else None,
                    start=a["start"],
                    end=a["end"],
                    spools=list(a["spools"]),
                    load=load,
                    blocked_by=None if p.bed_clear else f"clear_plate:{pid}",
                    action={"type": "open", "href": "/queue"},
                )
            )
        for u in plan["unscheduled"]:
            tasks.append(
                _task(
                    "unscheduled",
                    str(u["job_id"]),
                    "warning",
                    f"{u['job']} cannot be scheduled",
                    detail="; ".join(u["reasons"]),
                    job_id=u["job_id"],
                    job=u["job"],
                    action={"type": "open", "href": "/queue"},
                )
            )
        for sk in plan["skipped"]:
            tasks.append(
                _task(
                    "unscheduled",
                    f"{sk['job_id']}:skipped",
                    "warning",
                    f"{sk['name']} is not planned",
                    detail=sk["reason"],
                    job_id=sk["job_id"],
                    job=sk["name"],
                    action={"type": "open", "href": "/queue"},
                )
            )

    for m in maintenance.overview(s, now):
        if m["state"] != "overdue":
            continue
        printer = by_id.get(m["printer_id"])
        tasks.append(
            _task(
                "maintenance",
                str(m["id"]),
                "warning",
                f"{m['title']} on {printer.name if printer else 'a printer'}",
                printer_id=m["printer_id"],
                printer=printer.name if printer else None,
                detail=f"overdue: {m['hours_since']:g} print hours and "
                f"{m['days_since']:g} days since it was last done",
                action={"type": "open", "href": "/maintenance"},
            )
        )

    def rank(t: dict[str, Any]) -> tuple[int, str, str]:
        kind = t["kind"]
        if kind == "attention":
            order = 0 if t["severity"] == "error" else 1
        elif kind == "clear_plate":
            order = 2
        elif kind == "start_print":
            order = 3 if t["blocked_by"] is None else 4
        elif kind == "maintenance":
            order = 5
        else:
            order = 6
        return (order, t["start"] or "", t["printer"] or t["title"])

    tasks.sort(key=rank)
    return {
        "generated_at": now.isoformat(),
        "tasks": tasks,
        "summary": {k: sum(1 for t in tasks if t["kind"] == k) for k in KINDS},
        "notes": notes,
    }
