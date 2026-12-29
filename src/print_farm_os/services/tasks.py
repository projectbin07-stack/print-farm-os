"""The operator's work list: what needs a person at a printer right now.

Built from live printer state, the bed flag, the planner's next plate for every free printer,
loaded and stored spools, orders whose plates are all done, and overdue maintenance. Nothing
here starts a print: a ``start_print`` task tells the operator which plate to send from the
slicer.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, Order, Printer, PrintRun, Spool
from ..live.status import Activity, Link, PrinterStatus
from . import ServiceError, maintenance, materials, planning
from . import jobs as job_svc
from .registry import base_polymer

ACTIVE = (Activity.PREPARING, Activity.PRINTING, Activity.PAUSED)
KINDS = (
    "attention",
    "clear_plate",
    "start_print",
    "ship_order",
    "material",
    "maintenance",
    "unscheduled",
)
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


def why_not(reasons: Mapping[str, list[str]]) -> str:
    """Why no printer can run a job: each reason once, with the printers it applies to."""
    printers_of: dict[str, list[str]] = {}
    for printer, items in reasons.items():
        for reason in items or ["cannot run it"]:
            printers_of.setdefault(reason, []).append(printer)
    everyone = len(reasons)
    parts = []
    for reason, printers in printers_of.items():
        if len(printers) == everyone:
            parts.append(reason if everyone > 1 else f"{reason} ({printers[0]})")
        else:
            parts.append(f"{reason} ({', '.join(sorted(printers))})")
    return "; ".join(parts) or "no printer can run it"


def next_prints(
    s: Session,
    statuses: Mapping[int, PrinterStatus],
    now: datetime,
    free: set[int],
    printing: Mapping[int, int],
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """The plan's first print for every free printer, without planning the whole backlog.

    Returns the (partial) plan and, per free printer, its first assignment. The planner's
    cost grows with the square of the number of plates, and a backlog can hold thousands,
    but what each free printer should start now depends only on the first few. So the queue
    is planned with one copy of every job, and the jobs that come out first are planned again
    with as many copies as there are free printers, until the answer no longer changes. The
    result is the same first print per printer as planning every copy.
    """
    cap = max(1, len(free))
    wide: set[int] = set()

    def copies(job_id: int) -> int:
        return cap if job_id in wide else 1

    while True:
        plan = planning.plan(s, statuses, now, iterations=0, copy_cap=copies)
        first: dict[int, dict[str, Any]] = {}
        for a in sorted(plan["assignments"], key=lambda a: a["setup_start"]):
            if a["printer_id"] in free and a["printer_id"] not in first:
                first[a["printer_id"]] = a
        if cap == 1:
            return plan, first
        more = set()
        for a in first.values():
            job = s.get(Job, a["job_id"]) if a["job_id"] is not None else None
            if job is None or job.id in wide:
                continue
            if job_svc.remaining_copies(job) - printing.get(job.id, 0) > 1:
                more.add(job.id)
        if not more:
            return plan, first
        wide.update(more)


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

    printing: dict[int, int] = {}
    for run in s.scalars(select(PrintRun).where(PrintRun.outcome == "running")):
        if run.job_id:
            printing[run.job_id] = printing.get(run.job_id, 0) + 1
    plan: dict[str, Any] | None = None
    first: dict[int, dict[str, Any]] = {}
    try:
        plan, first = next_prints(s, statuses, now, free, printing)
    except ServiceError as exc:
        notes.append(str(exc))
    if plan is not None:
        notes.extend(plan["notes"])
        # In the order the list shows them (printers that can start now first), so that the
        # copy numbers of one job count upwards down the list.
        shown = sorted(
            first.values(),
            key=lambda a: (not by_id[a["printer_id"]].bed_clear, a["start"], a["printer"]),
        )
        numbered: dict[int, int] = {}
        for a in shown:
            pid = a["printer_id"]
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
                numbered[job.id] = numbered.get(job.id, 0) + 1
                copy = job.copies_done + printing.get(job.id, 0) + numbered[job.id]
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
                    detail=why_not(u["reasons"]),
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

    ready = select(Order).where(Order.status == "ready")
    for o in s.scalars(ready.order_by(Order.due_at.is_(None), Order.due_at, Order.id)):
        parts = sum(line.quantity for line in o.lines if line.product_id is not None)
        plates = sum(j.copies for j in o.jobs if j.status != "cancelled")
        if parts:
            what = f"{parts} part{'' if parts == 1 else 's'}"
        else:
            what = f"{plates} plate{'' if plates == 1 else 's'}"
        if o.customer is not None:
            what += f" for {o.customer.name}"
        late = o.due_at is not None and o.due_at < now
        if o.due_at is None:
            when = ""
        elif late:
            when = f" · was due {ago(now, o.due_at)}"
        else:
            when = f" · due in {duration((o.due_at - now).total_seconds() / 60)}"
        tasks.append(
            _task(
                "ship_order",
                str(o.id),
                "warning" if late else "action",
                f"Pack and ship order {o.reference}",
                detail=f"every plate is done · {what}{when}",
                action={"type": "open", "href": f"/orders/{o.id}"},
            )
        )

    # Filament the queue needs and the inventory does not hold: worth knowing before the
    # print that runs out is on a bed.
    for need in materials.requirements(s)["materials"]:
        short = need["queue_shortfall_g"]
        if short <= 0:
            continue
        what = materials.label(need["material"], need["color_hex"], need["color_name"])
        needing = need["jobs"]
        first_job = needing[0]["name"] if needing else ""
        others = f" and {len(needing) - 1} more" if len(needing) > 1 else ""
        tasks.append(
            _task(
                "material",
                f"{need['material']}:{need['color_hex'] or ''}",
                "warning",
                f"Not enough {what} for the queue",
                detail=f"{short:,.0f} g short: the queue needs {need['queued_g']:,.0f} g and "
                f"{need['stock_g']:,.0f} g is in stock · for {first_job}{others}",
                action={"type": "open", "href": "/inventory"},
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
        elif kind == "ship_order":
            order = 5
        elif kind == "material":
            order = 6
        elif kind == "maintenance":
            order = 7
        else:
            order = 8
        return (order, t["start"] or "", t["printer"] or t["title"])

    tasks.sort(key=rank)
    return {
        "generated_at": now.isoformat(),
        "tasks": tasks,
        "summary": {k: sum(1 for t in tasks if t["kind"] == k) for k in KINDS},
        "notes": notes,
    }
