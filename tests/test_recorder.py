"""Status sequences in, runs/jobs/spools/events out."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from print_farm_os.db.models import Event, PrintFile, PrintRun
from print_farm_os.live.recorder import record_transition
from print_farm_os.live.status import Activity, AmsTray, AmsUnit, Link, PrinterError, PrinterStatus
from print_farm_os.services import inventory
from print_farm_os.services import jobs as job_svc

from .conftest import T0, add_printer


def st(pid: int, activity: Activity, task: str | None = "bracket", **kw: object) -> PrinterStatus:
    base = {"link": Link.ONLINE, "activity": activity, "task_name": task}
    base.update(kw)
    return PrinterStatus(pid, **base)  # type: ignore[arg-type]


def kinds(s: Session) -> list[str]:
    return [e.kind for e in s.scalars(select(Event).order_by(Event.id))]


def run_seq(s: Session, statuses: list[PrinterStatus], stop_requested: bool = False) -> None:
    before = None
    for i, after in enumerate(statuses):
        record_transition(
            s, before, after, T0 + timedelta(minutes=10 * i), stop_requested=stop_requested
        )
        before = after


def make_job(s: Session, name: str = "bracket", copies: int = 2, grams: float | None = 40.0) -> int:
    pf = PrintFile(
        filename=f"{name}.gcode.3mf",
        sha256=name.ljust(64, "0"),
        kind="gcode.3mf",
        size_bytes=1,
        stored_name="x",
        filament_g=grams,
        print_time_s=3600,
    )
    s.add(pf)
    s.flush()
    return job_svc.create(s, job_svc.JobInput(name=name, file_id=pf.id, copies=copies)).id


def test_successful_print_records_a_run_and_advances_the_job(s: Session) -> None:
    pid = add_printer(s)
    jid = make_job(s)
    run_seq(
        s,
        [
            st(pid, Activity.IDLE, None),
            st(pid, Activity.PREPARING),
            st(pid, Activity.PRINTING, progress_pct=50.0),
            st(pid, Activity.FINISHED, progress_pct=100.0),
        ],
    )
    (run,) = s.scalars(select(PrintRun)).all()
    assert run.outcome == "success" and run.job_id == jid
    assert run.started_at == T0 + timedelta(minutes=10) and run.ended_at == T0 + timedelta(
        minutes=30
    )
    assert run.filament_g == 40.0
    job = job_svc.get(s, jid)
    assert job.copies_done == 1 and job.status == "queued"
    assert kinds(s)[-2:] == ["print.started", "print.finished"]


def test_job_matching_ignores_case_punctuation_and_extensions(s: Session) -> None:
    pid = add_printer(s)
    jid = make_job(s, "Cable Clip x24")
    run_seq(
        s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING, "cable_clip-x24.gcode.3mf")]
    )
    assert s.scalars(select(PrintRun)).one().job_id == jid
    assert job_svc.get(s, jid).status == "printing"


def test_unmatched_print_is_recorded_without_a_job(s: Session) -> None:
    pid = add_printer(s)
    run_seq(s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING, "something else")])
    run = s.scalars(select(PrintRun)).one()
    assert run.job_id is None and run.outcome == "running"
    started = s.scalars(select(Event).where(Event.kind == "print.started")).one()
    assert "no matching job" in started.message


def test_last_copy_completes_the_job(s: Session) -> None:
    pid = add_printer(s)
    jid = make_job(s, copies=1)
    run_seq(
        s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING), st(pid, Activity.FINISHED)]
    )
    assert job_svc.get(s, jid).status == "done"
    assert "job.done" in kinds(s)


def test_failed_print_returns_the_copy_and_estimates_filament(s: Session) -> None:
    pid = add_printer(s)
    jid = make_job(s)
    err = (PrinterError("0C004003", "print error 0C004003"),)
    run_seq(
        s,
        [
            st(pid, Activity.IDLE, None),
            st(pid, Activity.PRINTING, progress_pct=25.0),
            st(pid, Activity.FAILED, progress_pct=25.0, errors=err),
        ],
    )
    run = s.scalars(select(PrintRun)).one()
    assert run.outcome == "failed" and run.failure_reason == "0C004003"
    assert run.filament_g == 10.0  # 25% of 40 g
    assert job_svc.get(s, jid).status == "queued" and job_svc.get(s, jid).copies_done == 0
    assert {"print.failed", "printer.error"} <= set(kinds(s))


def test_stop_sent_from_print_farm_os_is_a_cancellation(s: Session) -> None:
    pid = add_printer(s)
    make_job(s)
    run_seq(
        s,
        [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING), st(pid, Activity.FAILED)],
        stop_requested=True,
    )
    run = s.scalars(select(PrintRun)).one()
    assert run.outcome == "cancelled" and "Print Farm OS" in run.failure_reason


def test_open_run_from_before_a_restart(s: Session) -> None:
    pid = add_printer(s)
    run_seq(s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING, "a")])
    # Restart: no previous status in memory; the printer is now idle.
    record_transition(s, None, st(pid, Activity.IDLE, None), T0 + timedelta(hours=5))
    run = s.scalars(select(PrintRun)).one()
    assert run.outcome == "unknown" and "not connected" in run.failure_reason


def test_open_run_continues_after_a_restart_when_still_printing(s: Session) -> None:
    pid = add_printer(s)
    run_seq(s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING, "a")])
    record_transition(s, None, st(pid, Activity.PRINTING, "a"), T0 + timedelta(hours=1))
    record_transition(
        s, st(pid, Activity.PRINTING, "a"), st(pid, Activity.FINISHED, "a"), T0 + timedelta(hours=2)
    )
    (run,) = s.scalars(select(PrintRun)).all()
    assert run.outcome == "success" and run.started_at == T0 + timedelta(minutes=10)


def test_finished_while_disconnected_is_closed_as_success(s: Session) -> None:
    pid = add_printer(s)
    run_seq(s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING, "a")])
    record_transition(s, None, st(pid, Activity.FINISHED, "a"), T0 + timedelta(hours=3))
    assert s.scalars(select(PrintRun)).one().outcome == "success"


def test_link_changes_are_logged_but_not_the_first_failed_attempt(s: Session) -> None:
    pid = add_printer(s)
    offline = PrinterStatus(pid, link=Link.OFFLINE, link_detail="cannot reach")
    record_transition(s, None, offline, T0)
    assert "printer.offline" not in kinds(s)
    online = PrinterStatus(pid, link=Link.ONLINE, activity=Activity.IDLE)
    record_transition(s, offline, online, T0)
    record_transition(s, online, offline, T0)
    record_transition(s, offline, PrinterStatus(pid, link=Link.AUTH_FAILED), T0)
    assert kinds(s)[-3:] == ["printer.online", "printer.offline", "printer.auth_failed"]


def test_ams_percentages_update_assigned_spools_and_warn_when_low(s: Session) -> None:
    pid = add_printer(s)
    sp = inventory.create(s, inventory.SpoolInput(material="PLA", color_hex="#161616"))
    inventory.assign(s, sp.id, pid, 0, 1)
    ams = (AmsUnit(0, trays=(AmsTray(0, 1, "PLA", "#161616", 12),)),)
    record_transition(s, None, st(pid, Activity.IDLE, None, ams=ams), T0)
    assert sp.remaining_g == 120.0
    ams = (AmsUnit(0, trays=(AmsTray(0, 1, "PLA", "#161616", 8),)),)
    record_transition(s, st(pid, Activity.IDLE, None), st(pid, Activity.IDLE, None, ams=ams), T0)
    assert sp.remaining_g == 80.0
    assert kinds(s).count("spool.low") == 1


def test_filament_is_charged_to_the_active_spool_when_the_ams_gives_no_percentage(
    s: Session,
) -> None:
    pid = add_printer(s)
    make_job(s, grams=40.0)
    sp = inventory.create(s, inventory.SpoolInput(material="PLA", remaining_g=500))
    inventory.assign(s, sp.id, pid, 0, 0)
    ams = (AmsUnit(0, trays=(AmsTray(0, 0, "PLA", None, None),)),)
    run_seq(
        s,
        [
            st(pid, Activity.IDLE, None),
            st(pid, Activity.PRINTING, ams=ams, active_tray=(0, 0)),
            st(pid, Activity.FINISHED, ams=ams, active_tray=(0, 0)),
        ],
    )
    assert sp.remaining_g == 460.0


def test_job_level_filament_estimate_is_used_without_a_file(s: Session) -> None:
    pid = add_printer(s)
    jid = job_svc.create(
        s, job_svc.JobInput(name="manual", print_time_min=30, materials=["PLA"], filament_g=25.0)
    ).id
    run_seq(
        s,
        [
            st(pid, Activity.IDLE, None),
            st(pid, Activity.PRINTING, "manual"),
            st(pid, Activity.FINISHED, "manual"),
        ],
    )
    run = s.scalars(select(PrintRun)).one()
    assert run.job_id == jid and run.filament_g == 25.0


def bed(s: Session, pid: int) -> bool:
    from print_farm_os.db.models import Printer

    p = s.get(Printer, pid)
    assert p is not None
    return p.bed_clear


def test_a_started_print_occupies_the_bed_until_an_operator_clears_it(s: Session) -> None:
    from print_farm_os.services import printers as printer_svc

    pid = add_printer(s)
    assert bed(s, pid) is True  # a newly added printer is taken to be empty
    run_seq(s, [st(pid, Activity.IDLE, None), st(pid, Activity.PRINTING)])
    assert bed(s, pid) is False
    record_transition(s, st(pid, Activity.PRINTING), st(pid, Activity.FINISHED), T0)
    assert bed(s, pid) is False  # "finished" says nothing about the plate

    printer_svc.set_bed_clear(s, pid, True)
    printer_svc.set_bed_clear(s, pid, True)  # repeating it records nothing new
    assert bed(s, pid) is True and kinds(s).count("printer.bed_cleared") == 1
    record_transition(s, st(pid, Activity.FINISHED), st(pid, Activity.PRINTING, "next"), T0)
    assert bed(s, pid) is False


def test_first_sight_of_an_unrecorded_finished_print_marks_the_bed_occupied(s: Session) -> None:
    from print_farm_os.services import printers as printer_svc

    # Never seen before and sitting on a finished print: the plate is presumably still there.
    fresh = add_printer(s, name="Fresh")
    record_transition(s, None, st(fresh, Activity.FINISHED, "old-print"), T0)
    assert bed(s, fresh) is False

    # Idle at first sight: nothing suggests a plate.
    idle = add_printer(s, name="Idle")
    record_transition(s, None, st(idle, Activity.IDLE, None), T0)
    assert bed(s, idle) is True

    # A print we recorded, cleared by the operator, then a restart: the confirmation stands.
    known = add_printer(s, name="Known")
    run_seq(s, [st(known, Activity.PRINTING), st(known, Activity.FINISHED)])
    printer_svc.set_bed_clear(s, known, True)
    record_transition(s, None, st(known, Activity.FINISHED), T0)
    assert bed(s, known) is True
    # ...but a different finished print (made while we were not running) occupies it again.
    record_transition(s, None, st(known, Activity.FINISHED, "printed-while-away"), T0)
    assert bed(s, known) is False


def test_a_simulators_connection_is_marked_once_it_says_what_it_is(s: Session) -> None:
    pid = add_printer(s)
    other = add_printer(s, name="Real", serial="SERIAL0002")
    connecting = PrinterStatus(pid, link=Link.CONNECTING)
    up = PrinterStatus(pid, link=Link.ONLINE)  # connected, no report yet
    record_transition(s, None, connecting, T0)
    record_transition(s, connecting, up, T0)
    record_transition(s, None, PrinterStatus(other, link=Link.ONLINE), T0)

    def connected() -> dict[int, bool]:
        return {
            e.printer_id: bool((e.data or {}).get("simulated"))
            for e in s.scalars(select(Event).where(Event.kind == "printer.online"))
        }

    assert connected() == {pid: False, other: False}
    # The first report carries the simulator's mark.
    record_transition(s, up, st(pid, Activity.IDLE, None, simulated=True), T0)
    s.flush()
    s.expire_all()
    assert connected() == {pid: True, other: False}


def test_a_confirmed_plate_stays_cleared_when_the_same_finished_print_is_seen_again(
    s: Session,
) -> None:
    from print_farm_os.services import printers as printer_svc

    # A printer first seen sitting on a print made before the app knew it.
    pid = add_printer(s)
    record_transition(s, None, st(pid, Activity.FINISHED, "old-print"), T0)
    assert bed(s, pid) is False
    printer_svc.set_bed_clear(s, pid, True, task_name="old-print")

    # The link drops and comes back (or the app restarts): the printer still says the same.
    offline = PrinterStatus(pid, link=Link.OFFLINE)
    record_transition(s, st(pid, Activity.FINISHED, "old-print"), offline, T0)
    record_transition(s, offline, st(pid, Activity.FINISHED, "old-print"), T0)
    record_transition(s, None, st(pid, Activity.FINISHED, "old-print"), T0)
    assert bed(s, pid) is True

    # Another print finished meanwhile: that plate is on the bed.
    record_transition(s, None, st(pid, Activity.FINISHED, "made-while-away"), T0)
    assert bed(s, pid) is False
    # An operator who says the plate is on the bed is not overruled either.
    printer_svc.set_bed_clear(s, pid, True, task_name="made-while-away")
    printer_svc.set_bed_clear(s, pid, False)
    record_transition(s, None, st(pid, Activity.FINISHED, "made-while-away"), T0)
    assert bed(s, pid) is False
