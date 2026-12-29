"""Production, material, failure and cost figures computed from recorded print runs.

Everything here is derived from runs Print Farm OS recorded (from telemetry or entered by an
operator). Costs use the farm settings; electricity is only costed when the operator has set a
measured printer wattage.
"""

from __future__ import annotations

import csv
import html
import io
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, Printer, PrintRun
from . import costing
from . import settings as settings_svc


def _overlap_hours(start: datetime, end: datetime, lo: datetime, hi: datetime) -> float:
    a, b = max(start, lo), min(end, hi)
    return max(0.0, (b - a).total_seconds() / 3600.0)


def _runs(s: Session, lo: datetime, hi: datetime) -> list[PrintRun]:
    q = (
        select(PrintRun)
        .where(PrintRun.started_at < hi)
        .where((PrintRun.ended_at.is_(None)) | (PrintRun.ended_at >= lo))
        .order_by(PrintRun.started_at)
    )
    return list(s.scalars(q))


def run_cost(
    run: PrintRun,
    hours: float,
    settings: settings_svc.FarmSettings,
    prices: costing.MaterialPrices | None = None,
) -> dict[str, float]:
    """Material at the farm's spool prices (the default per kg without ``prices``), plus
    electricity and machine time."""
    prices = prices or costing.MaterialPrices({}, float(settings.default_cost_per_kg))
    material = run_material(run)
    return costing.run_cost(
        run.filament_g, None if material == "unknown" else material, hours, settings, prices
    )


def run_material(r: PrintRun) -> str:
    """Main material of a run: the job's first listed spool, else its file's, else unknown."""
    job = r.job
    if job is None:
        return "unknown"
    if job.materials:
        return str(job.materials[0]).split(":")[0].upper()
    if job.file is not None and job.file.analysis:
        types = (job.file.analysis.get("metadata") or {}).get("filament_type") or []
        if types:
            return str(types[0]).upper()
    return "unknown"


def summary(s: Session, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    lo = now - timedelta(days=days)
    fs = settings_svc.get(s)
    prices = costing.material_prices(s, fs)
    printers = list(s.scalars(select(Printer).order_by(Printer.name)))
    runs = _runs(s, lo, now)

    per_printer: dict[int, dict[str, Any]] = {
        p.id: {
            "printer_id": p.id,
            "name": p.name,
            "hours": 0.0,
            "runs": 0,
            "success": 0,
            "failed": 0,
            "cancelled": 0,
            "filament_g": 0.0,
            "runs_without_filament": 0,
        }
        for p in printers
    }
    daily: dict[date, dict[str, float]] = defaultdict(
        lambda: {"hours": 0.0, "success": 0.0, "failed": 0.0, "filament_g": 0.0}
    )
    reasons: Counter[str] = Counter()
    material_g: defaultdict[str, float] = defaultdict(float)
    cost = {"material": 0.0, "electricity": 0.0, "machine": 0.0, "total": 0.0}
    for r in runs:
        end = r.ended_at or now
        hours = _overlap_hours(r.started_at, end, lo, now)
        row = per_printer.get(r.printer_id)
        if row is None:
            continue
        row["hours"] += hours
        finished_in_window = r.ended_at is not None and r.ended_at >= lo
        if finished_in_window:
            row["runs"] += 1
            if r.outcome in ("success", "failed", "cancelled"):
                row[r.outcome] += 1
            day = r.ended_at.astimezone().date()  # type: ignore[union-attr]
            d = daily[day]
            if r.outcome == "success":
                d["success"] += 1
            elif r.outcome == "failed":
                d["failed"] += 1
                reasons[r.failure_reason or "no reason recorded"] += 1
            if r.filament_g is None:
                row["runs_without_filament"] += 1
            grams = r.filament_g or 0.0
            row["filament_g"] += grams
            d["filament_g"] += grams
            if grams:
                material_g[run_material(r)] += grams
            c = run_cost(r, (end - r.started_at).total_seconds() / 3600.0, fs, prices)
            for k in cost:
                cost[k] += c[k]
        # hours per day, split across midnight
        t = max(r.started_at, lo)
        while t < end:
            local = t.astimezone()
            next_day = (local + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            seg_end = min(end, next_day.astimezone(timezone.utc))
            daily[local.date()]["hours"] += (seg_end - t).total_seconds() / 3600.0
            t = seg_end

    window_h = days * 24.0
    enabled = [p for p in printers if p.enabled]
    total_hours = sum(r["hours"] for r in per_printer.values())
    finished = sum(r["success"] + r["failed"] for r in per_printer.values())
    success = sum(r["success"] for r in per_printer.values())
    for row in per_printer.values():
        row["hours"] = round(row["hours"], 2)
        row["filament_g"] = round(row["filament_g"], 1)
        row["utilisation"] = round(row["hours"] / window_h, 4)
        done = row["success"] + row["failed"]
        row["success_rate"] = round(row["success"] / done, 4) if done else None

    first = lo.astimezone().date()
    series = []
    for i in range(days + 1):
        day = first + timedelta(days=i)
        d = daily.get(day, {"hours": 0.0, "success": 0, "failed": 0, "filament_g": 0.0})
        series.append(
            {
                "date": day.isoformat(),
                "hours": round(d["hours"], 2),
                "success": int(d["success"]),
                "failed": int(d["failed"]),
                "filament_g": round(d["filament_g"], 1),
            }
        )

    jobs_done = s.scalars(select(Job).where(Job.status == "done")).all()
    return {
        "days": days,
        "from": lo.isoformat(),
        "to": now.isoformat(),
        "currency": fs.currency,
        "electricity_costed": fs.printer_watts > 0,
        "totals": {
            "print_hours": round(total_hours, 2),
            "runs_finished": finished,
            "success": success,
            "failed": finished - success,
            "success_rate": round(success / finished, 4) if finished else None,
            "fleet_utilisation": round(total_hours / (window_h * len(enabled)), 4)
            if enabled
            else None,
            "filament_g": round(sum(r["filament_g"] for r in per_printer.values()), 1),
            "jobs_done": len(jobs_done),
            "simulated_runs": sum(1 for r in runs if r.simulated),
            # Finished runs with no filament figure (no matched job file): not in filament_g.
            "runs_without_filament": sum(r["runs_without_filament"] for r in per_printer.values()),
        },
        "cost": {k: round(v, 2) for k, v in cost.items()},
        "per_printer": list(per_printer.values()),
        "daily": series,
        "failure_reasons": [{"reason": k, "count": v} for k, v in reasons.most_common(10)],
        "material_g": [
            {"material": k, "grams": round(v, 1)}
            for k, v in sorted(material_g.items(), key=lambda kv: -kv[1])
        ],
    }


def runs_csv(s: Session, days: int = 30, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    fs = settings_svc.get(s)
    prices = costing.material_prices(s, fs)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(
        [
            "run_id",
            "printer",
            "job",
            "task_name",
            "started_at",
            "ended_at",
            "hours",
            "outcome",
            "failure_reason",
            "filament_g",
            "source",
            "simulated",
            f"cost_{fs.currency}",
        ]
    )
    for r in _runs(s, now - timedelta(days=days), now):
        end = r.ended_at or now
        hours = (end - r.started_at).total_seconds() / 3600.0
        w.writerow(
            [
                r.id,
                r.printer.name,
                r.job.name if r.job else "",
                r.task_name,
                r.started_at.isoformat(),
                r.ended_at.isoformat() if r.ended_at else "",
                f"{hours:.2f}",
                r.outcome,
                r.failure_reason,
                "" if r.filament_g is None else f"{r.filament_g:.1f}",
                r.source,
                "yes" if r.simulated else "no",
                f"{run_cost(r, hours, fs, prices)['total']:.2f}" if r.ended_at else "",
            ]
        )
    return buf.getvalue()


def report_html(s: Session, days: int = 30, now: datetime | None = None) -> str:
    from .. import __version__

    data = summary(s, days, now)
    t = data["totals"]
    cur = html.escape(data["currency"])

    def pct(v: float | None) -> str:
        return "–" if v is None else f"{100 * v:.1f}%"

    rows = "".join(
        f"<tr><td>{html.escape(p['name'])}</td><td>{p['hours']:.1f}</td><td>{p['runs']}</td>"
        f"<td>{p['success']}</td><td>{p['failed']}</td><td>{pct(p['success_rate'])}</td>"
        f"<td>{pct(p['utilisation'])}</td><td>{p['filament_g']:.0f}</td></tr>"
        for p in data["per_printer"]
    )
    reasons = (
        "".join(
            f"<tr><td>{html.escape(r['reason'])}</td><td>{r['count']}</td></tr>"
            for r in data["failure_reasons"]
        )
        or "<tr><td colspan=2>No failures recorded.</td></tr>"
    )
    elec = (
        ""
        if data["electricity_costed"]
        else (
            "<p class=note>Electricity is not costed: set the measured printer wattage in Settings.</p>"
        )
    )
    sim = (
        f"<p class=note>{t['simulated_runs']} of these runs came from the development simulator, "
        "not from printers.</p>"
        if t["simulated_runs"]
        else ""
    )
    return f"""<!doctype html><html lang=en><meta charset=utf-8>
<title>Print Farm OS report, last {days} days</title>
<style>
body{{font:14px/1.5 system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#1d232b}}
h1{{font-size:1.5rem;margin:0}} .sub{{color:#5b6573;margin:.2rem 0 1.5rem}}
.k{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:1rem 0 2rem}}
.k div{{border:1px solid #dde2e8;border-radius:8px;padding:12px}} .k b{{display:block;font-size:1.4rem}}
table{{border-collapse:collapse;width:100%;margin:.5rem 0 2rem}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #e6e9ee}}
td:not(:first-child),th:not(:first-child){{text-align:right;font-variant-numeric:tabular-nums}}
.note{{color:#7a5b00;background:#fff7dd;padding:8px 12px;border-radius:6px}}
footer{{color:#8a93a0;font-size:12px}}
</style>
<h1>Print farm report</h1>
<p class=sub>{html.escape(data["from"][:10])} to {html.escape(data["to"][:10])} · generated by Print Farm OS {__version__}</p>
<div class=k>
<div>Print hours<b>{t["print_hours"]:.1f}</b></div>
<div>Finished prints<b>{t["runs_finished"]}</b></div>
<div>Success rate<b>{pct(t["success_rate"])}</b></div>
<div>Fleet utilisation<b>{pct(t["fleet_utilisation"])}</b></div>
<div>Filament<b>{t["filament_g"] / 1000:.2f} kg</b></div>
<div>Cost<b>{data["cost"]["total"]:.2f} {cur}</b></div>
</div>{elec}
<h2>Printers</h2><table><tr><th>Printer</th><th>Hours</th><th>Prints</th><th>OK</th><th>Failed</th><th>Success</th><th>Utilisation</th><th>Filament g</th></tr>{rows}</table>
<h2>Failure reasons</h2><table><tr><th>Reason</th><th>Count</th></tr>{reasons}</table>
{sim}<footer>Figures come from print runs recorded by Print Farm OS.</footer>
</html>"""
