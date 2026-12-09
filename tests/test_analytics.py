from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from print_farm_os.db.models import PrintRun
from print_farm_os.services import analytics
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import settings as settings_svc

from .conftest import T0, add_printer


def _runs(s: Session) -> int:
    pid = add_printer(s)
    add_printer(s, name="Idle")
    s.add_all(
        [
            PrintRun(
                printer_id=pid,
                started_at=T0,
                ended_at=T0 + timedelta(hours=2),
                outcome="success",
                filament_g=100.0,
            ),
            PrintRun(
                printer_id=pid,
                started_at=T0 + timedelta(hours=3),
                ended_at=T0 + timedelta(hours=4),
                outcome="failed",
                filament_g=20.0,
                failure_reason="spaghetti",
                simulated=True,
            ),
            # Window starts at T0-43h (now T0+5h minus 48 h): only 1 h of this run is inside it.
            PrintRun(
                printer_id=pid,
                started_at=T0 - timedelta(hours=44),
                ended_at=T0 - timedelta(hours=42),
                outcome="success",
                filament_g=5.0,
            ),
        ]
    )
    s.flush()
    return pid


def test_summary_figures(s: Session) -> None:
    pid = _runs(s)
    settings_svc.update(s, {"default_cost_per_kg": 20.0, "machine_cost_per_hour": 1.0})
    d = analytics.summary(s, days=2, now=T0 + timedelta(hours=5))
    t = d["totals"]
    assert t["runs_finished"] == 3 and t["success"] == 2 and t["failed"] == 1
    assert t["success_rate"] == round(2 / 3, 4)
    assert t["print_hours"] == 4.0  # 2 + 1 + 1 hour of the third run inside the window
    assert t["fleet_utilisation"] == round(4.0 / (48 * 2), 4)
    assert t["filament_g"] == 125.0
    assert t["simulated_runs"] == 1
    assert t["runs_without_filament"] == 0
    assert d["failure_reasons"] == [{"reason": "spaghetti", "count": 1}]
    # material 125 g x 20/kg = 2.50; machine 2 h + 1 h + 2 h (whole runs) = 5.00
    assert d["cost"]["material"] == 2.5 and d["cost"]["machine"] == 5.0
    assert not d["electricity_costed"] and d["cost"]["electricity"] == 0
    row = next(r for r in d["per_printer"] if r["printer_id"] == pid)
    assert row["success_rate"] == round(2 / 3, 4)
    assert sum(day["hours"] for day in d["daily"]) == 4.0


def test_csv_and_html_reports(s: Session) -> None:
    _runs(s)
    csv_text = analytics.runs_csv(s, days=2, now=T0 + timedelta(hours=5))
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("run_id,printer,job") and len(lines) == 4
    assert ",yes," in csv_text  # the simulated run is labelled
    html = analytics.report_html(s, days=2, now=T0 + timedelta(hours=5))
    assert "1 of these runs came from the development simulator" in html
    assert "Electricity is not costed" in html


def test_runs_without_filament_are_counted_not_treated_as_zero(s: Session) -> None:
    pid = add_printer(s)
    s.add(
        PrintRun(
            printer_id=pid,
            started_at=T0,
            ended_at=T0 + timedelta(hours=1),
            outcome="success",
            filament_g=None,
        )
    )
    s.flush()
    d = analytics.summary(s, days=1, now=T0 + timedelta(hours=2))
    assert d["totals"]["runs_without_filament"] == 1
    assert d["per_printer"][0]["runs_without_filament"] == 1


def test_material_comes_from_job_when_there_is_no_file(s: Session) -> None:
    pid = add_printer(s)
    job = job_svc.create(
        s, job_svc.JobInput(name="m", print_time_min=30, materials=["PETG:#0A6CFF"])
    )
    s.add(
        PrintRun(
            printer_id=pid,
            job_id=job.id,
            started_at=T0,
            ended_at=T0 + timedelta(hours=1),
            outcome="success",
            filament_g=12.0,
        )
    )
    s.flush()
    d = analytics.summary(s, days=1, now=T0 + timedelta(hours=2))
    assert [(m["material"], m["grams"]) for m in d["material_g"]] == [("PETG", 12.0)]
