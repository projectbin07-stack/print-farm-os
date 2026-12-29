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
    kw.setdefault("print_time_min", 95)
    data = job_svc.JobInput(name=name, materials=mats, copies=copies, **kw)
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
        "ship_order": 0,
        "material": 0,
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


def test_orders_whose_plates_are_done_are_listed_for_shipping(s: Session) -> None:
    from print_farm_os.services import orders
    from print_farm_os.services import products as product_svc

    clip = product_svc.create(
        s,
        product_svc.ProductInput(
            name="Cable clip", parts_per_plate=24, print_time_min=95, filament_g=38
        ),
    )
    late = orders.create(
        s,
        orders.OrderInput(
            reference="SO-1",
            customer_name="Acme",
            due_at=T0 - timedelta(hours=3),
            lines=[orders.LineInput(48, product_id=clip.id)],
        ),
    )
    soon = orders.create(
        s, orders.OrderInput(reference="SO-2", due_at=T0 + timedelta(hours=5, minutes=30))
    )
    job_svc.create(s, job_svc.JobInput(name="spare", print_time_min=10, order_id=soon.id))
    waiting = orders.create(
        s, orders.OrderInput(reference="SO-3", lines=[orders.LineInput(24, product_id=clip.id)])
    )
    orders.release(s, late.id)
    orders.release(s, waiting.id)
    s.refresh(soon)
    for order in (late, soon):
        for j in order.jobs:
            j.copies_done, j.status = j.copies, "done"
        orders.refresh_status(s, order)
    assert (late.status, soon.status, waiting.status) == ("ready", "ready", "open")

    board = tasks.build(s, {}, T0)
    ship = by_kind(board, "ship_order")
    assert [(t["title"], t["severity"]) for t in ship] == [
        ("Pack and ship order SO-1", "warning"),  # overdue orders first, and flagged
        ("Pack and ship order SO-2", "action"),
    ]
    assert ship[0]["detail"] == "every plate is done · 48 parts for Acme · was due 3 h ago"
    assert ship[1]["detail"] == "every plate is done · 1 plate · due in 5 h 30 min"
    assert ship[0]["action"] == {"type": "open", "href": f"/orders/{late.id}"}
    assert board["summary"]["ship_order"] == 2

    orders.set_status(s, late.id, "shipped")
    assert [t["title"] for t in by_kind(tasks.build(s, {}, T0), "ship_order")] == [
        "Pack and ship order SO-2"
    ]


def _first_prints(plan: dict[str, Any], free: set[int]) -> dict[int, tuple[Any, ...]]:
    out: dict[int, tuple[Any, ...]] = {}
    for a in sorted(plan["assignments"], key=lambda a: a["setup_start"]):
        if a["printer_id"] in free and a["printer_id"] not in out:
            out[a["printer_id"]] = (a["job_id"], a["copy"], a["start"], a["end"])
    return out


def test_next_prints_match_the_full_plan_without_planning_the_backlog(s: Session) -> None:
    from print_farm_os.services import planning

    ids = [lan(s, f"P{n}", n, model_key=("p1s", "a1", "a1-mini")[n % 3]) for n in range(1, 6)]
    statuses = {
        pid: st(pid, Activity.IDLE, None, ams=[AmsUnit(0, [AmsTray(0, 0, "PLA", "#161616")])])
        for pid in ids
    }
    # One urgent job with more copies than there are printers, others behind it, one of them
    # tied to a model, and a long tail that must not matter.
    job(s, "clip", ["PLA:#161616"], copies=40, due_at=T0 + timedelta(hours=4))
    job(s, "lid", ["PLA:#161616"], copies=3, print_time_min=200, due_at=T0 + timedelta(hours=9))
    job(s, "mini-only", ["PLA:#161616"], copies=6, printer_models=["a1-mini"], priority=5)
    for n in range(25):
        job(s, f"tail-{n}", ["PLA:#161616"], copies=8, print_time_min=30 + 7 * n)
    free = set(ids)

    full = planning.plan(s, statuses, T0, iterations=0)
    plan, first = tasks.next_prints(s, statuses, T0, free, {})
    assert {pid: (a["job_id"], a["copy"], a["start"], a["end"]) for pid, a in first.items()} == (
        _first_prints(full, free)
    )
    assert len(first) == len(ids)
    # The point of it: a fraction of the plates were planned.
    assert len(plan["assignments"]) < len(full["assignments"]) / 4

    # With one printer free there is exactly one plate to choose: one pass, one copy each.
    one = {ids[0]}
    _, single = tasks.next_prints(s, statuses, T0, one, {})
    assert {p: (a["job_id"], a["copy"], a["start"], a["end"]) for p, a in single.items()} == (
        _first_prints(full, one)
    )


def test_copies_of_one_job_are_numbered_down_the_list(s: Session) -> None:
    a = lan(s, "P1S-1", 1)
    b = lan(s, "P1S-2", 2)
    c = lan(s, "P1S-3", 3)
    jid = job(s, "clip", ["PLA"], copies=6)
    job_svc.get(s, jid).copies_done = 2
    printer_svc.get(s, a).bed_clear = False  # its start is behind a plate change
    statuses = {pid: st(pid, Activity.IDLE, None) for pid in (a, b, c)}
    starts = by_kind(tasks.build(s, statuses, T0), "start_print")
    assert [(t["printer"], t["copy"], t["blocked_by"]) for t in starts] == [
        ("P1S-2", 3, None),
        ("P1S-3", 4, None),
        ("P1S-1", 5, f"clear_plate:{a}"),
    ]
    assert starts[0]["detail"].startswith("copy 3 of 6")


def test_reasons_for_an_unschedulable_job_are_readable(s: Session) -> None:
    assert tasks.why_not({"A": ["bed too small"], "B": ["bed too small"]}) == "bed too small"
    assert (
        tasks.why_not({"A": ["bed too small", "printer is offline"], "B": ["bed too small"]})
        == "bed too small; printer is offline (A)"
    )
    assert tasks.why_not({"A": ["no AMS"]}) == "no AMS (A)"
    assert tasks.why_not({"A": [], "B": []}) == "cannot run it"
    assert tasks.why_not({}) == "no printer can run it"

    pid = lan(s, "A1-1", 1, model_key="a1")
    job(s, "x1-part", ["PLA"], printer_models=["x1c"])
    board = tasks.build(s, {pid: st(pid, Activity.IDLE, None)}, T0)
    (stuck,) = by_kind(board, "unscheduled")
    # The job is limited to a model in the queue; nothing was "sliced for" anything.
    assert stuck["detail"].startswith("limited to ") and "sliced for" not in stuck["detail"]
    assert "A1-1" in stuck["detail"] or "printer is" in stuck["detail"]
