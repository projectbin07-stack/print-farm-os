"""The planning bridge: database + live state in, printfarm-planner schedule out."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from print_farm_os.live.status import Activity, AmsTray, AmsUnit, Link, PrinterStatus
from print_farm_os.services import ServiceError, planning
from print_farm_os.services import jobs as job_svc

from .conftest import T0, add_printer


def job(
    s: Session, name: str, minutes: float, mats: list[str], copies: int = 1, **kw: object
) -> int:
    return job_svc.create(
        s, job_svc.JobInput(name=name, print_time_min=minutes, materials=mats, copies=copies, **kw)
    ).id  # type: ignore[arg-type]


def test_plan_respects_busy_offline_and_manual_printers(s: Session) -> None:
    busy = add_printer(s, name="Busy", connection_kind="bambu-lan", host="h", serial="SERIAL0001")
    off = add_printer(s, name="Off", connection_kind="bambu-lan", host="h", serial="SERIAL0002")
    manual = add_printer(s, name="Bench", model_key="a1", connection_kind="manual")
    j = job(s, "clip", 60, ["PLA:#161616"], copies=3)
    statuses = {
        busy: PrinterStatus(
            busy,
            link=Link.ONLINE,
            activity=Activity.PRINTING,
            remaining_min=90,
            ams=(AmsUnit(0, trays=(AmsTray(0, 0, "PLA", "#161616", 50),)),),
        ),
        off: PrinterStatus(off, link=Link.OFFLINE),
    }
    out = planning.plan(s, statuses, T0, iterations=0)
    assert len(out["assignments"]) == 3
    assert {a["printer_id"] for a in out["assignments"]} <= {busy, manual}
    assert all(a["job_id"] == j and a["job"] == "clip" for a in out["assignments"])
    on_busy = [a for a in out["assignments"] if a["printer_id"] == busy]
    for a in on_busy:
        assert datetime.fromisoformat(a["setup_start"]) >= T0 + timedelta(minutes=90)
    assert busy in out["busy_until"]
    assert any("Off: not connected" in n for n in out["notes"])
    assert out["planner"].startswith("printfarm-planner 0.6")


def test_jobs_that_cannot_be_planned_are_reported(s: Session) -> None:
    add_printer(s, name="Mini", model_key="a1-mini")  # open frame: no ABS
    job(s, "abs-part", 30, ["ABS"])
    out = planning.plan(s, {}, T0, iterations=0)
    assert out["assignments"] == []
    (u,) = out["unscheduled"]
    assert u["job"] == "abs-part" and "Mini" in u["reasons"]


def test_copies_already_printing_are_not_planned_again(s: Session) -> None:
    from print_farm_os.db.models import PrintRun

    pid = add_printer(s)
    j = job(s, "a", 30, ["PLA"], copies=2)
    s.add(PrintRun(printer_id=pid, job_id=j, outcome="running", started_at=T0))
    s.flush()
    out = planning.plan(s, {}, T0, iterations=0)
    assert len(out["assignments"]) == 1


def test_model_restriction_and_due_dates(s: Session) -> None:
    add_printer(s, name="P1S")
    a1 = add_printer(s, name="A1", model_key="a1")
    job(s, "only-a1", 30, ["PLA"], printer_models=["a1"], due_at=T0 + timedelta(hours=1))
    out = planning.plan(s, {}, T0, iterations=50)
    assert [a["printer_id"] for a in out["assignments"]] == [a1]


def test_the_search_reports_how_it_ended_and_stops_at_its_time_limit(s: Session) -> None:
    add_printer(s, name="P1S")
    add_printer(s, name="A1", model_key="a1")
    for i in range(6):
        job(s, f"j{i}", 30 + 10 * i, ["PLA"], copies=3, due_at=T0 + timedelta(hours=2 + i))

    greedy = planning.plan(s, {}, T0, iterations=0)
    assert greedy["search"] is None

    full = planning.plan(s, {}, T0, iterations=40)
    assert full["search"]["stopped_by"] == "iterations"
    assert full["search"]["iterations"] == full["search"]["requested"] == 40
    assert full["objective"]["total"] <= full["objective"]["before_search"]

    # A limit that has passed before the first candidate is timed: the greedy plan comes back.
    cut = planning.plan(s, {}, T0, iterations=20000, time_limit_s=1e-9)
    assert cut["search"]["stopped_by"] == "time"
    assert cut["search"]["iterations"] < 20000
    assert len(cut["assignments"]) == len(greedy["assignments"]) == 18

    with pytest.raises(ServiceError, match="time limit"):
        planning.plan(s, {}, T0, time_limit_s=0)


def test_needs_a_printer(s: Session) -> None:
    with pytest.raises(ServiceError, match="add a printer"):
        planning.plan(s, {}, T0)


def test_spool_text() -> None:
    assert planning.spool_text("pla  silk:#aabbcc") == "PLA SILK:#AABBCC"
    assert planning.spool_text("PETG") == "PETG"


def test_a_plate_change_is_planned_only_while_the_bed_is_not_clear(s: Session) -> None:
    from print_farm_os.services import printers as printer_svc

    pid = add_printer(s, name="P", connection_kind="bambu-lan", host="h", serial="SERIAL0009")
    bench = add_printer(s, name="Bench", model_key="a1", connection_kind="manual")
    job(s, "clip", 60, ["PLA:#161616"])
    done = {pid: PrinterStatus(pid, link=Link.ONLINE, activity=Activity.FINISHED)}

    state = planning.build_input(s, done, T0).initial
    assert state["P"].plate_on_bed is False and state["Bench"].plate_on_bed is False

    printer_svc.set_bed_clear(s, pid, False)
    printer_svc.set_bed_clear(s, bench, False)
    state = planning.build_input(s, done, T0).initial
    assert state["P"].plate_on_bed is True and state["Bench"].plate_on_bed is True

    # While printing there is always a plate, whatever the flag says.
    printer_svc.set_bed_clear(s, pid, True)
    busy = {pid: PrinterStatus(pid, link=Link.ONLINE, activity=Activity.PRINTING, remaining_min=10)}
    assert planning.build_input(s, busy, T0).initial["P"].plate_on_bed is True
