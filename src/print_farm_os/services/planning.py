"""Production planning with printfarm-planner, fed from the database and live printer state."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import printfarm_planner as pp
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, Order, Printer, PrintRun
from ..live.status import Activity, Link, PrinterStatus
from . import Conflict, ServiceError, costing, materials
from . import jobs as job_svc
from . import orders as order_svc
from . import settings as settings_svc
from .registry import printer_spec

ACTIVE = (Activity.PREPARING, Activity.PRINTING, Activity.PAUSED)

# How long the plan's search may run by default. A request is answered in about this long
# however long the queue is; the plan is the best one found by then.
SEARCH_TIME_LIMIT_S = 5.0


@dataclass
class PlanInput:
    fleet: pp.Fleet
    jobs: list[pp.Job]
    initial: dict[str, pp.PrinterState]
    job_ids: dict[str, int]
    printer_ids: dict[str, int]
    skipped: list[dict[str, Any]]
    notes: list[str]


def spool_text(text: str) -> str:
    """A spool in printfarm-planner's documented ``MATERIAL:#RRGGBB`` form."""
    material, _, color = text.partition(":")
    material = " ".join(material.split()).upper()
    return f"{material}:{color.strip().upper()}" if color.strip() else material


def _spool(tray_material: str | None, color: str | None) -> str | None:
    if not tray_material:
        return None
    return spool_text(f"{tray_material}:{color}" if color else tray_material)


def _printer_state(p: Printer, status: PrinterStatus | None, notes: list[str]) -> pp.PrinterState:
    if not p.enabled:
        return pp.PrinterState(offline=True)
    if p.connection_kind == "manual":
        return pp.PrinterState(plate_on_bed=not p.bed_clear)
    if status is None or status.link != Link.ONLINE:
        notes.append(f"{p.name}: not connected, planned as offline")
        return pp.PrinterState(offline=True)
    if status.activity in ACTIVE:
        remaining = status.remaining_min
        if remaining is None:
            notes.append(f"{p.name}: printing with no reported time left; assumed 60 min")
            remaining = 60.0
        if status.activity == Activity.PAUSED:
            notes.append(f"{p.name}: paused; planned as if it resumes now")
        return pp.PrinterState(available_at_min=max(0.0, remaining), plate_on_bed=True)
    # Not printing: the plate is on the bed until an operator has confirmed it was removed.
    return pp.PrinterState(plate_on_bed=not p.bed_clear)


def _planner_job(job: Job, copies: int, now: datetime) -> pp.Job:
    return _planner_spec(
        f"#{job.id} {job.name}",
        job.file.analysis if job.file is not None else None,
        job.print_time_min,
        job.materials,
        job.printer_models,
        job.due_at,
        job.priority,
        copies,
        now,
    )


def _planner_spec(
    key: str,
    analysis: dict[str, Any] | None,
    print_time_min: float | None,
    materials: Sequence[Any],
    printer_models: Sequence[Any],
    due_at: datetime | None,
    priority: int,
    copies: int,
    now: datetime,
) -> pp.Job:
    """A planner job from a sliced file's analysis, typed values, or both (typed values win)."""
    base: pp.Job | None = None
    if analysis and "estimated_time_s" in analysis:
        base = pp.job_from_insight(analysis, key, copies=copies, default_material="PLA")
    if print_time_min or base is None:
        minutes = print_time_min or (base.print_time_min if base else None)
        if minutes is None:
            raise ServiceError("no print time: upload a sliced file or set print_time_min")
        spools = tuple(spool_text(str(m)) for m in materials) or (base.spools if base else ())
        if not spools:
            raise ServiceError("no material: set the job's materials (for example PLA:#161616)")
        base = pp.Job(
            name=key,
            print_time_min=minutes,
            spools=spools,
            copies=copies,
            nozzle_mm=base.nozzle_mm if base else None,
            size_mm=base.size_mm if base else None,
            mass_g=base.mass_g if base else None,
            models=base.models if base else frozenset(),
            source=key,
        )
    elif materials:
        base = _replace(base, spools=tuple(spool_text(str(m)) for m in materials))
    models = base.models
    if printer_models:
        models = frozenset(
            pp.canonical_model_name(spec.full_name)
            for spec in (printer_spec(str(k)) for k in printer_models)
            if spec is not None
        )
    due = None
    if due_at is not None:
        due = (due_at - now).total_seconds() / 60.0
    return _replace(base, models=models, due_min=due, priority=priority, copies=copies)


def _replace(job: pp.Job, **changes: Any) -> pp.Job:
    import dataclasses

    return dataclasses.replace(job, **changes)


def build_input(
    s: Session,
    statuses: Mapping[int, PrinterStatus],
    now: datetime,
    copy_cap: Callable[[int], int] | None = None,
) -> PlanInput:
    """The planner's view of the farm. ``copy_cap`` (job id -> copies) limits how many copies
    of a job are planned."""
    fs = settings_svc.get(s)
    notes: list[str] = []
    printers: list[pp.Printer] = []
    initial: dict[str, pp.PrinterState] = {}
    printer_ids: dict[str, int] = {}
    for p in s.scalars(select(Printer).order_by(Printer.name)):
        spec = printer_spec(p.model_key)
        model = pp.builtin_model(p.model_key) if spec else None
        if model is None:
            notes.append(f"{p.name}: model {p.model_key} unknown to the planner; skipped")
            continue
        status = statuses.get(p.id)
        loaded: list[str] = []
        if status is not None and status.link == Link.ONLINE:
            for unit in status.ams:
                for tray in unit.trays:
                    spool = _spool(tray.material, tray.color_hex)
                    if spool:
                        loaded.append(spool)
        per_unit = spec.ams_slots_per_unit if spec else 4
        printers.append(
            pp.Printer(
                name=p.name,
                model=model,
                nozzle_mm=p.nozzle_mm,
                ams_slots=p.ams_units * per_unit,
                loaded=tuple(loaded),
            )
        )
        initial[p.name] = _printer_state(p, status, notes)
        printer_ids[p.name] = p.id
    if not printers:
        raise ServiceError("add a printer before planning")

    # Copies already printing are not planned again.
    printing: dict[int, int] = {}
    for run in s.scalars(select(PrintRun).where(PrintRun.outcome == "running")):
        if run.job_id:
            printing[run.job_id] = printing.get(run.job_id, 0) + 1

    planner_jobs: list[pp.Job] = []
    job_ids: dict[str, int] = {}
    skipped: list[dict[str, Any]] = []
    for job in job_svc.list_all(s):
        if job.status not in ("queued", "printing"):
            continue
        copies = job_svc.remaining_copies(job) - printing.get(job.id, 0)
        if copies <= 0:
            continue
        if copy_cap is not None:
            copies = min(copies, max(1, copy_cap(job.id)))
        try:
            pj = _planner_job(job, copies, now)
        except (ServiceError, pp.JobError) as exc:
            skipped.append({"job_id": job.id, "name": job.name, "reason": str(exc)})
            continue
        planner_jobs.append(pj)
        job_ids[pj.name] = job.id
    try:
        weekly = pp.parse_weekly(fs.operator_hours)
    except pp.LabourError as exc:
        raise ServiceError(f"operator hours: {exc}") from exc
    labour = pp.Labour(
        weekly=weekly,
        operators=1,
        plate_change_min=fs.plate_change_min,
        material_change_min=fs.material_change_min,
    )
    return PlanInput(
        pp.Fleet(tuple(printers), labour),
        planner_jobs,
        initial,
        job_ids,
        printer_ids,
        skipped,
        notes,
    )


def _reasons(s: Session, job_id: int | None, reasons: dict[str, list[str]]) -> dict[str, list[str]]:
    """The planner's reasons per printer, in this app's words.

    The planner words a model restriction as "sliced for X". When the restriction comes from
    the job's own list of allowed models, that is what the operator should read.
    """
    job = s.get(Job, job_id) if job_id is not None else None
    if job is None or not job.printer_models:
        return reasons
    return {
        printer: [
            "limited to" + r[len("sliced for") :] if r.startswith("sliced for") else r
            for r in items
        ]
        for printer, items in reasons.items()
    }


def _job_key(job: Job) -> str:
    return f"#{job.id} {job.name}"


class _Forecast:
    """When work ends according to a schedule: plates planned, plus plates printing now."""

    def __init__(self, s: Session, inp: PlanInput, schedule: pp.Schedule, now: datetime) -> None:
        self.base = now.replace(second=0, microsecond=0)
        self.planned: dict[str, list[float]] = {}
        for a in schedule.assignments:
            self.planned.setdefault(a.plate.job.name, []).append(a.end)
        self.unscheduled = {u.job.name for u in schedule.unscheduled}
        self.skipped = {sk["job_id"]: sk["reason"] for sk in inp.skipped}
        by_printer_id = {pid: name for name, pid in inp.printer_ids.items()}
        # Minutes until each running plate of a job ends, as its printer reports.
        self.running: dict[int, list[float]] = {}
        # Printers with a running plate of a job whose end nobody can tell: the printer is
        # not connected (or not in the plan), so it reports no time left.
        self.blind: dict[int, list[str]] = {}
        for run in s.scalars(select(PrintRun).where(PrintRun.outcome == "running")):
            if not run.job_id:
                continue
            name = by_printer_id.get(run.printer_id)
            state = inp.initial.get(name) if name is not None else None
            if state is None or state.offline:
                self.blind.setdefault(run.job_id, []).append(name or run.printer.name)
            else:
                self.running.setdefault(run.job_id, []).append(state.available_at_min)

    def plates(
        self, key: str, name: str, left: int, printing: list[float]
    ) -> tuple[float | None, int, list[str]]:
        """(minutes until the last of ``left`` plates ends, plates planned, problems)."""
        ends = self.planned.get(key, [])
        problems: list[str] = []
        if len(ends) + len(printing) < left:
            missing = left - len(ends) - len(printing)
            why = "no printer can take it" if key in self.unscheduled else "not in the plan"
            problems.append(f"{missing} plate{'' if missing == 1 else 's'} of {name}: {why}")
        finish = max([*ends, *printing], default=None)
        return (None if problems else finish), len(ends), problems

    def job(self, job: Job) -> tuple[float | None, int, int, list[str]]:
        """(minutes until its last plate ends, plates planned, plates printing, problems)."""
        printing = self.running.get(job.id, [])
        blind = self.blind.get(job.id, [])
        on_printers = len(printing) + len(blind)
        unknown = [
            f"a plate of {job.name} is printing on {name}, which is not connected: "
            "when it ends is not known"
            for name in blind
        ]
        if job.id in self.skipped:
            why = [f"{job.name} is not planned: {self.skipped[job.id]}", *unknown]
            return None, 0, on_printers, why
        left = job_svc.remaining_copies(job) - len(blind)
        finish, planned, problems = self.plates(_job_key(job), job.name, left, printing)
        problems.extend(unknown)
        return (None if problems else finish), planned, on_printers, problems

    def verdict(
        self, finishes: list[float | None], due_at: datetime | None, problems: list[str]
    ) -> dict[str, Any]:
        """``finish``, ``late_min`` and ``state`` for work with these ends. Nothing is
        forecast from part of the work: any problem, or any end that is not known, leaves
        the finish unknown."""
        known = [f for f in finishes if f is not None]
        complete = bool(known) and len(known) == len(finishes) and not problems
        finish_at = self.base + timedelta(minutes=max(known)) if complete else None
        late_min = None
        if finish_at is not None and due_at is not None:
            late_min = round((finish_at - due_at).total_seconds() / 60.0, 1)
        if finish_at is None:
            state = "unknown"
        elif late_min is None:
            state = "no_due_date"
        else:
            state = "late" if late_min > 0 else "on_time"
        return {
            "due_at": due_at.isoformat() if due_at else None,
            "finish": finish_at.isoformat() if finish_at else None,
            "late_min": late_min,
            "state": state,
        }


def _open_jobs(o: Order) -> list[Job]:
    return [
        j for j in o.jobs if j.status in ("queued", "printing") and job_svc.remaining_copies(j) > 0
    ]


def deliveries(
    s: Session,
    inp: PlanInput,
    schedule: pp.Schedule,
    now: datetime,
) -> list[dict[str, Any]]:
    """When each accepted order, and each loose job with a due date, will have its last
    plate printed according to this plan, against its due date.

    A finish time is given only when everything still to print is in the plan or on a
    printer now. Otherwise ``finish`` is ``None`` and ``problems`` says what is missing: a
    forecast is not made from part of the work.
    """
    fc = _Forecast(s, inp, schedule, now)

    def entry(
        kind: str,
        ident: int,
        name: str,
        customer: str | None,
        due_at: datetime | None,
        jobs: list[Job],
        problems: list[str],
    ) -> dict[str, Any]:
        finishes: list[float | None] = []
        plates = printing = 0
        for job in jobs:
            finish, n, m, why = fc.job(job)
            plates += n
            printing += m
            problems.extend(why)
            finishes.append(finish)
        return {
            "kind": kind,
            "id": ident,
            "name": name,
            "customer": customer,
            **fc.verdict(finishes, due_at, problems),
            "plates_planned": plates,
            "plates_printing": printing,
            "problems": problems,
        }

    out: list[dict[str, Any]] = []
    accepted = select(Order).where(Order.status.in_(("open", "in_production")))
    for o in s.scalars(accepted.order_by(Order.id)):
        problems = [
            f"{line.description} is not released to the queue" for line in order_svc.unreleased(o)
        ]
        jobs = _open_jobs(o)
        if not jobs and not problems:
            continue
        customer = o.customer.name if o.customer else None
        out.append(entry("order", o.id, o.reference, customer, o.due_at, jobs, problems))
    loose = select(Job).where(Job.status.in_(("queued", "printing")), Job.order_id.is_(None))
    for job in s.scalars(loose.order_by(Job.id)):
        if job.due_at is None or job_svc.remaining_copies(job) <= 0:
            continue
        out.append(entry("job", job.id, job.name, None, job.due_at, [job], []))

    rank = {"late": 0, "unknown": 1, "on_time": 2, "no_due_date": 3}
    out.sort(key=lambda d: (rank[d["state"]], -(d["late_min"] or 0.0), d["finish"] or ""))
    return out


def order_forecast(
    s: Session,
    statuses: Mapping[int, PrinterStatus],
    now: datetime,
    order_id: int,
    *,
    strategy: str = "fill",
) -> dict[str, Any]:
    """When one order would have its last plate printed if the plates it still needs were
    released to the queue now: the answer to "when can we promise this?" for a quote, and
    to "when will it be ready?" for an order that is not fully released.

    The queue is planned as it is, with this order's unreleased plates added. Nothing is
    written. Other quotes and unreleased orders are not in the plan, so accepting them
    later can move this date. The plan is the planner's greedy one, without the search.
    """
    if strategy not in pp.STRATEGIES:
        raise ServiceError(f"strategy must be one of {', '.join(pp.STRATEGIES)}")
    o = order_svc.get(s, order_id)
    if o.status in ("cancelled", "shipped", "ready"):
        raise Conflict(f"order {o.reference} is {o.status}: nothing is left to print")
    inp = build_input(s, statuses, now)
    problems: list[str] = []
    added: list[tuple[str, str, int]] = []  # planner key, product name, plates
    for line in order_svc.unreleased(o):
        p = line.product
        if p is None:
            problems.append(f"the product of line {line.description!r} no longer exists")
            continue
        copies = costing.plates_needed(order_svc.parts_to_release(line), p.parts_per_plate)
        if copies > 1000:
            problems.append(f"{line.quantity} x {p.name} is more than 1000 plates; split the line")
            continue
        key = f"+{line.id} {p.name}"
        try:
            pj = _planner_spec(
                key,
                p.file.analysis if p.file is not None else None,
                p.print_time_min,
                p.materials,
                p.printer_models,
                o.due_at,
                0,
                copies,
                now,
            )
        except (ServiceError, pp.JobError) as exc:
            problems.append(f"{p.name} cannot be planned: {exc}")
            continue
        inp.jobs.append(pj)
        added.append((key, p.name, copies))
    jobs = _open_jobs(o)
    if not jobs and not added and not problems:
        raise Conflict(f"order {o.reference} has nothing left to print")

    start = now.astimezone().replace(tzinfo=None, second=0, microsecond=0)
    schedule = pp.plan(inp.fleet, inp.jobs, start, strategy=strategy, initial=inp.initial)
    fc = _Forecast(s, inp, schedule, now)
    finishes: list[float | None] = []
    queued = printing = to_release = 0
    for job in jobs:
        finish, n, m, why = fc.job(job)
        queued += n
        printing += m
        problems.extend(why)
        finishes.append(finish)
    reasons: dict[str, dict[str, list[str]]] = {}
    by_key = {u.job.name: u.reasons for u in schedule.unscheduled}
    for key, name, copies in added:
        finish, n, why = fc.plates(key, name, copies, [])
        to_release += copies
        problems.extend(why)
        finishes.append(finish)
        if key in by_key:
            reasons[name] = by_key[key]
    # Whether the stock covers the filament: for everything queued and accepted, with this
    # order counted in even while it is a quote. A shortage is not this order's alone.
    need = materials.requirements(s, also_order=o.id)
    mine = {j.id for j in jobs}
    filament: list[dict[str, Any]] = []
    for m in need["materials"]:
        grams = sum(e["grams"] for e in m["jobs"] if e["id"] in mine)
        grams += sum(e["grams"] for e in m["orders"] if e["id"] == o.id)
        if grams > 0:
            filament.append(
                {
                    "material": m["material"],
                    "color_hex": m["color_hex"],
                    "color_name": m["color_name"],
                    "order_g": round(grams, 1),
                    "needed_g": m["needed_g"],
                    "stock_g": m["stock_g"],
                    "shortfall_g": m["shortfall_g"],
                }
            )
    filament_unknown = [
        u["name"] for u in need["unknown"] if u["order_id"] == o.id or u["job_id"] in mine
    ]
    return {
        "order_id": o.id,
        "reference": o.reference,
        "status": o.status,
        "generated_at": now.isoformat(),
        "planner": f"printfarm-planner {pp.__version__}",
        "strategy": strategy,
        **fc.verdict(finishes, o.due_at, problems),
        "plates_queued": queued,
        "plates_printing": printing,
        # Plates this forecast added for lines that are not in the queue.
        "plates_to_release": to_release,
        "problems": problems,
        # Product name -> printer -> why it cannot print there.
        "reasons": reasons,
        "notes": inp.notes,
        # What this order still needs of each polymer and colour (order_g), with the need of
        # everything queued and accepted including this order (needed_g) against the stock.
        "filament": filament,
        # Plates of this order whose filament use is not known.
        "filament_unknown": filament_unknown,
    }


def plan(
    s: Session,
    statuses: Mapping[int, PrinterStatus],
    now: datetime,
    *,
    strategy: str = "fill",
    iterations: int = 300,
    time_limit_s: float | None = SEARCH_TIME_LIMIT_S,
    seed: int = 1,
    copy_cap: Callable[[int], int] | None = None,
) -> dict[str, Any]:
    """Plan the queue on the live farm.

    The search that improves the greedy plan times every candidate by simulating the whole
    queue, so one iteration costs more the longer the queue is. ``time_limit_s`` stops it
    after that long with the best plan found so far (``None``: run every iteration).

    ``copy_cap`` (job id -> copies) plans at most that many copies of a job; the work list
    uses it to plan only what can start now (see ``tasks.next_prints``).
    """
    if strategy not in pp.STRATEGIES:
        raise ServiceError(f"strategy must be one of {', '.join(pp.STRATEGIES)}")
    if time_limit_s is not None and time_limit_s <= 0:
        raise ServiceError("the search time limit must be more than 0 seconds")
    inp = build_input(s, statuses, now, copy_cap)
    # The planner works in naive local minutes from the start.
    start = now.astimezone().replace(tzinfo=None, second=0, microsecond=0)
    schedule = pp.plan(inp.fleet, inp.jobs, start, strategy=strategy, initial=inp.initial)
    objective_before = pp.evaluate(schedule).total
    search: dict[str, Any] | None = None
    if iterations > 0 and schedule.assignments:
        result = pp.improve(
            inp.fleet,
            inp.jobs,
            start,
            schedule,
            config=pp.SearchConfig(iterations=iterations, time_limit_s=time_limit_s, seed=seed),
        )
        schedule = result.schedule
        search = {
            "iterations": result.iterations,
            "requested": iterations,
            "stopped_by": result.stopped_by,
            "seconds": round(result.seconds, 3),
        }
    metrics = pp.compute_metrics(schedule)
    objective = pp.evaluate(schedule)
    base = now.replace(second=0, microsecond=0)

    def at(minutes: float) -> str:
        return (base + timedelta(minutes=minutes)).isoformat()

    return {
        "generated_at": now.isoformat(),
        "planner": f"printfarm-planner {pp.__version__}",
        "strategy": strategy,
        "assignments": [
            {
                "printer_id": inp.printer_ids[a.printer],
                "printer": a.printer,
                "job_id": inp.job_ids.get(a.plate.job.name),
                "job": a.plate.job.name.split(" ", 1)[1],
                "copy": a.plate.copy,
                "setup_start": at(a.setup_start),
                "start": at(a.start),
                "end": at(a.end),
                "material_change": a.material_change,
                "spools": list(a.plate.job.spools),
            }
            for a in schedule.assignments
        ],
        "busy_until": {
            inp.printer_ids[name]: at(st.available_at_min)
            for name, st in inp.initial.items()
            if st.available_at_min > 0
        },
        "unscheduled": [
            {
                "job_id": inp.job_ids.get(u.job.name),
                "job": u.job.name.split(" ", 1)[1],
                "reasons": _reasons(s, inp.job_ids.get(u.job.name), u.reasons),
            }
            for u in schedule.unscheduled
        ],
        "skipped": inp.skipped,
        "notes": inp.notes,
        "metrics": {
            "makespan_min": metrics.makespan_min,
            "plates": metrics.plates,
            "print_min": metrics.print_min,
            "fleet_utilisation": metrics.fleet_utilisation,
            "material_changes": metrics.material_changes,
            "operator_tasks": metrics.operator_tasks,
            "wait_off_hours_min": metrics.wait_off_hours_min,
        },
        "objective": {"before_search": objective_before, "total": objective.total},
        "search": search,
        # The work list plans only what can start now, which says nothing about deliveries.
        "deliveries": deliveries(s, inp, schedule, now) if copy_cap is None else [],
    }
