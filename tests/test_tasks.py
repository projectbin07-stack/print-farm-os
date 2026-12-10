"""The operator task board, built from statuses, the bed flag, the plan and inventory."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from print_farm_os.live.status import Activity, AmsTray, AmsUnit, Link, PrinterError, PrinterStatus
from print_farm_os.services import inventory, maintenance, tasks
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import printers as printer_svc

from .conftest import T0, add_printer
from .test_recorder import run_seq, st

BLACK = AmsUnit(0, trays=(AmsTray(0, 0, "PLA", "#161616", 80),))


def lan(s: Session, name: str, n: int, **kw: object) -> int:
    return add_printer(
        s, name=name, connection_kind="bambu-lan", host="h", serial=f"SERIAL{n:04d}", **kw
    )


def job(s: Session, name: str, mats: list[str], copies: int = 1, **kw: Any) -> int:
    data = job_svc.JobInput(name=name, print_time_min=95, materials=mats, copies=copies, **kw)
    return job_svc.create(s, data).id


def by_kind(board: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [t for t in board["tasks"] if t["kind"] == kind]


def test_finished_plate_must_be_cleared_before_the_next_print(s: Session) -> None:
    pid = lan(s, "P1S-1", 1)
    jid = job(s, "bracket", ["PLA:#161616"], copies=2)
    run_seq(
        s,
        [
            st(pid, Activity.IDLE, None, ams=(BLACK,)),
            st(pid, Activity.PRINTING, ams=(BLACK,)),
            st(pid, Activity.FINISHED, ams=(BLACK,)),
        ],
    )
    done = st(pid, Activity.FINISHED, ams=(BLACK,))
    board = tasks.build(s, {pid: done}, T0 + timedelta(minutes=32))

    clear, start = board["tasks"]
    assert clear["id"] == f"clear_plate:{pid}" and clear["kind"] == "clear_plate"
    assert clear["title"] == "Clear the plate on P1S-1"
    assert clear["detail"] == "bracket finished 12 min ago"  # the run ended at T0 + 20 min
    assert clear["action"] == {"type": "bed_clear", "printer_id": pid}
    assert start["kind"] == "start_print" and start["blocked_by"] == clear["id"]
    assert start["title"] == "Start bracket on P1S-1" and start["job_id"] == jid
    assert (start["copy"], start["copies"]) == (2, 2)  # copy 1 is done
    assert start["detail"] == "copy 2 of 2 · 1 h 35 min"
    assert start["load"] == [{"spool": "PLA:#161616", "loaded": True, "suggestions": []}]
    assert board["summary"] == {
        "attention": 0,
        "clear_plate": 1,
        "start_print": 1,
        "maintenance": 0,
        "unscheduled": 0,
    }

    printer_svc.set_bed_clear(s, pid, True)
    board = tasks.build(s, {pid: done}, T0 + timedelta(minutes=33))
    (only,) = board["tasks"]
    assert only["kind"] == "start_print" and only["blocked_by"] is None


def test_missing_spool_comes_with_inventory_suggestions(s: Session) -> None:
    p1 = lan(s, "P1S-1", 1)
    p2 = lan(s, "P1S-2", 2)
    job(s, "lid", ["PETG:#0A6CFF"])
    spare = inventory.create(
        s,
        inventory.SpoolInput(
            material="PETG",
            color_hex="#0a6cff",
            color_name="Blue",
            brand="Acme",
            remaining_g=910,
            location="Shelf A",
        ),
    )
    held = inventory.create(
        s, inventory.SpoolInput(material="PETG", color_hex="#0A6CFF", remaining_g=300)
    )
    inventory.assign(s, held.id, p2, 0, 2)
    inventory.create(s, inventory.SpoolInput(material="PETG", color_hex="#FFFFFF"))  # wrong colour
    empty = inventory.create(s, inventory.SpoolInput(material="PETG", color_hex="#0A6CFF"))
    empty.remaining_g = 0
    statuses = {
        p1: PrinterStatus(p1, link=Link.ONLINE, activity=Activity.IDLE, ams=(BLACK,)),
        p2: PrinterStatus(p2, link=Link.OFFLINE),
    }
    board = tasks.build(s, statuses, T0)

    (start,) = by_kind(board, "start_print")
    assert start["printer"] == "P1S-1" and start["blocked_by"] is None
    (need,) = start["load"]
    assert need["spool"] == "PETG:#0A6CFF" and need["loaded"] is False
    # Stored spools first, then one sitting in another printer; empty and wrong-colour ones never.
    assert [(x["spool_id"], x["location"]) for x in need["suggestions"]] == [
        (spare.id, "Shelf A"),
        (held.id, "in P1S-2, AMS 1 slot 3"),
    ]
    assert need["suggestions"][0]["label"] == "PETG Blue · Acme"
    assert need["suggestions"][0]["remaining_g"] == 910.0


def test_a_job_without_a_colour_is_satisfied_by_any_tray_of_the_material(s: Session) -> None:
    pid = lan(s, "P1S-1", 1)
    job(s, "jig", ["PLA"])
    status = PrinterStatus(pid, link=Link.ONLINE, activity=Activity.IDLE, ams=(BLACK,))
    (start,) = by_kind(tasks.build(s, {pid: status}, T0), "start_print")
    assert start["load"] == [{"spool": "PLA", "loaded": True, "suggestions": []}]


def test_problems_come_first_errors_before_warnings(s: Session) -> None:
    ok = lan(s, "A-ok", 1)
    err = lan(s, "B-error", 2)
    paused = lan(s, "C-paused", 3)
    off = lan(s, "D-offline", 4)
    auth = lan(s, "E-auth", 5)
    lan(s, "F-disabled", 6, enabled=False)
    job(s, "clip", ["PLA:#161616"], copies=4)
    statuses = {
        ok: PrinterStatus(ok, link=Link.ONLINE, activity=Activity.IDLE, ams=(BLACK,)),
        err: PrinterStatus(
            err,
            link=Link.ONLINE,
            activity=Activity.FAILED,
            task_name="x",
            errors=(
                PrinterError("0300_8004", "filament ran out"),
                PrinterError("0C00_0100", "camera dirty", severity="warning"),
            ),
        ),
        paused: PrinterStatus(
            paused, link=Link.ONLINE, activity=Activity.PAUSED, task_name="vase", remaining_min=30
        ),
        off: PrinterStatus(off, link=Link.OFFLINE, link_detail="timed out"),
        auth: PrinterStatus(auth, link=Link.AUTH_FAILED, link_detail="bad access code"),
    }
    board = tasks.build(s, statuses, T0)
    order = [(t["kind"], t["severity"], t["printer"]) for t in board["tasks"]]
    assert order[:4] == [
        ("attention", "error", "B-error"),
        ("attention", "error", "E-auth"),
        ("attention", "warning", "C-paused"),
        ("attention", "warning", "D-offline"),
    ]
    attention = {t["printer"]: t for t in by_kind(board, "attention")}
    assert attention["B-error"]["detail"] == "filament ran out"  # warnings are not errors
    assert attention["E-auth"]["title"] == "E-auth refused the access code"
    assert attention["D-offline"]["detail"] == "timed out"
    assert attention["C-paused"]["action"] == {"type": "open", "href": f"/printers/{paused}"}
    # Only printers that are free now get a plate: not the paused, offline or disabled ones.
    assert {t["printer"] for t in by_kind(board, "start_print")} == {"A-ok", "B-error"}
    assert all(t["printer"] != "F-disabled" for t in board["tasks"])


def test_manual_printers_take_part_and_overdue_maintenance_is_listed(s: Session) -> None:
    bench = add_printer(s, name="Bench", model_key="a1", connection_kind="manual")
    job(s, "clip", ["PLA:#161616"])
    maintenance.create_task(
        s, maintenance.TaskInput(printer_id=bench, title="Clean the rods", interval_days=7)
    )
    board = tasks.build(s, {}, T0 + timedelta(days=400))  # created "now", so long overdue here
    kinds = [t["kind"] for t in board["tasks"]]
    assert kinds == ["start_print", "maintenance"]
    start, due = board["tasks"]
    assert start["printer"] == "Bench" and start["load"][0]["loaded"] is False
    assert due["title"] == "Clean the rods on Bench" and "overdue" in due["detail"]
    assert due["action"] == {"type": "open", "href": "/maintenance"}

    printer_svc.set_bed_clear(s, bench, False)
    board = tasks.build(s, {}, T0)
    assert [t["kind"] for t in board["tasks"]] == ["clear_plate", "start_print"]
    assert board["tasks"][0]["detail"] == "A finished print is still on the bed"


def test_jobs_that_cannot_be_planned_are_reported_with_the_reason(s: Session) -> None:
    pid = lan(s, "A1-mini-1", 1, model_key="a1-mini")
    job(s, "too-big", ["PLA:#161616"], printer_models=["p1s"])
    board = tasks.build(s, {pid: PrinterStatus(pid, link=Link.ONLINE, activity=Activity.IDLE)}, T0)
    (stuck,) = by_kind(board, "unscheduled")
    assert stuck["title"] == "too-big cannot be scheduled" and stuck["detail"]
    assert stuck["severity"] == "warning" and by_kind(board, "start_print") == []


def test_without_printers_the_board_is_empty_and_says_why(s: Session) -> None:
    board = tasks.build(s, {}, T0)
    assert board["tasks"] == [] and board["notes"] == ["add a printer before planning"]


def test_relative_times_and_durations() -> None:
    assert tasks.ago(T0, T0 - timedelta(seconds=20)) == "just now"
    assert tasks.ago(T0, T0 - timedelta(minutes=59)) == "59 min ago"
    assert tasks.ago(T0, T0 - timedelta(hours=5, minutes=30)) == "5 h ago"
    assert tasks.ago(T0, T0 - timedelta(days=3)) == "3 d ago"
    assert [tasks.duration(m) for m in (0.4, 55, 60, 95.4)] == [
        "0 min",
        "55 min",
        "1 h",
        "1 h 35 min",
    ]
