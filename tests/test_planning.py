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


def test_deliveries_say_when_each_order_ends_against_its_due_date(s: Session) -> None:
    from print_farm_os.db.models import PrintRun
    from print_farm_os.services import orders
    from print_farm_os.services import products as product_svc

    busy = add_printer(s, name="Busy", connection_kind="bambu-lan", host="h", serial="SERIAL0001")
    add_printer(s, name="Bench", model_key="a1", connection_kind="manual")
    statuses = {
        busy: PrinterStatus(
            busy,
            link=Link.ONLINE,
            activity=Activity.PRINTING,
            remaining_min=90,
            ams=(AmsUnit(0, trays=(AmsTray(0, 0, "PLA", "#161616", 50),)),),
        )
    }

    def product(name: str, models: list[str]) -> int:
        data = product_svc.ProductInput(
            name=name,
            print_time_min=60,
            filament_g=10,
            materials=["PLA:#161616"],
            printer_models=models,
            unit_price=1,
        )
        return product_svc.create(s, data).id

    # The farm has no A1 mini, so nothing can print the vent.
    clip, vent = product("Clip", []), product("Vent", ["a1-mini"])

    def order(reference: str, product_id: int, due: timedelta | None, **kw: object) -> int:
        data = orders.OrderInput(
            reference=reference,
            status="open",
            due_at=T0 + due if due is not None else None,
            lines=[orders.LineInput(2, product_id=product_id)],
            **kw,  # type: ignore[arg-type]
        )
        return orders.create(s, data).id

    early = order("SO-EARLY", clip, timedelta(days=30))
    late = order("SO-LATE", clip, timedelta(minutes=30))  # two one-hour plates: cannot be met
    open_end = order("SO-NODUE", clip, None)
    order("SO-WAITING", clip, timedelta(days=30))  # accepted, not released
    stuck = order("SO-STUCK", vent, timedelta(days=30))
    quote = orders.create(
        s,
        orders.OrderInput(
            reference="Q-1", status="quote", lines=[orders.LineInput(2, product_id=clip)]
        ),
    ).id
    for o in (early, late, open_end, stuck):
        orders.release(s, o)
    # A loose job that is printing now on the busy printer, due in an hour; one without a
    # due date, which is no delivery.
    running = job(s, "urgent jig", 120, ["PLA:#161616"], due_at=T0 + timedelta(minutes=60))
    s.add(PrintRun(printer_id=busy, job_id=running, outcome="running", started_at=T0))
    job_svc.get(s, running).status = "printing"
    job(s, "whenever", 30, ["PLA:#161616"])
    s.flush()

    out = planning.plan(s, statuses, T0, iterations=0)
    by_name = {d["name"]: d for d in out["deliveries"]}
    assert set(by_name) == {
        "SO-EARLY",
        "SO-LATE",
        "SO-NODUE",
        "SO-WAITING",
        "SO-STUCK",
        "urgent jig",
    }
    assert quote not in [d["id"] for d in out["deliveries"] if d["kind"] == "order"]

    def last_end(order_id: int) -> datetime:
        ids = {j.id for j in orders.get(s, order_id).jobs}
        return max(
            datetime.fromisoformat(a["end"]) for a in out["assignments"] if a["job_id"] in ids
        )

    ok = by_name["SO-EARLY"]
    assert (ok["kind"], ok["state"], ok["plates_planned"], ok["problems"]) == (
        "order",
        "on_time",
        2,
        [],
    )
    assert datetime.fromisoformat(ok["finish"]) == last_end(early)
    assert ok["late_min"] == (last_end(early) - (T0 + timedelta(days=30))).total_seconds() / 60
    assert ok["late_min"] < 0

    bad = by_name["SO-LATE"]
    assert bad["state"] == "late" and bad["late_min"] > 0
    assert datetime.fromisoformat(bad["finish"]) == last_end(late)
    assert by_name["SO-NODUE"]["state"] == "no_due_date"
    assert by_name["SO-NODUE"]["finish"] and by_name["SO-NODUE"]["late_min"] is None

    # Nothing is forecast from part of the work.
    w = by_name["SO-WAITING"]
    assert (w["state"], w["finish"], w["late_min"]) == ("unknown", None, None)
    assert w["problems"] == ["Clip is not released to the queue"]
    st = by_name["SO-STUCK"]
    assert (st["state"], st["finish"]) == ("unknown", None)
    assert st["problems"] == ["2 plates of Vent: no printer can take it"]

    # The print on the bed counts: it ends when the printer says, 30 minutes after it is due.
    jig = by_name["urgent jig"]
    assert (jig["kind"], jig["plates_planned"], jig["plates_printing"]) == ("job", 0, 1)
    assert datetime.fromisoformat(jig["finish"]) == T0 + timedelta(minutes=90)
    assert (jig["state"], jig["late_min"]) == ("late", 30.0)

    # Late first (the latest first), then what cannot be forecast, then on time.
    states = [d["state"] for d in out["deliveries"]]
    assert states == sorted(states, key=["late", "unknown", "on_time", "no_due_date"].index)
    lates = [d["late_min"] for d in out["deliveries"] if d["state"] == "late"]
    assert lates == sorted(lates, reverse=True)

    # The work list's short plan makes no forecast.
    assert planning.plan(s, statuses, T0, iterations=0, copy_cap=lambda _: 1)["deliveries"] == []


def test_an_order_is_forecast_as_if_it_were_released_now(s: Session) -> None:
    from print_farm_os.db.models import Job
    from print_farm_os.services import Conflict, orders
    from print_farm_os.services import products as product_svc

    add_printer(s, name="Bench", model_key="a1", connection_kind="manual")

    def product(name: str, **kw: object) -> int:
        data = product_svc.ProductInput(name=name, unit_price=1, **kw)  # type: ignore[arg-type]
        return product_svc.create(s, data).id

    clip = product("Clip", print_time_min=60, filament_g=10, materials=["PLA:#161616"])
    vent = product("Vent", print_time_min=60, materials=["PLA:#161616"], printer_models=["a1-mini"])
    untimed = product("Sketch")

    def order(reference: str, status: str, lines: list[tuple[int, int]], **kw: object) -> int:
        data = orders.OrderInput(
            reference=reference,
            status=status,
            lines=[orders.LineInput(q, product_id=p) for q, p in lines],
            **kw,  # type: ignore[arg-type]
        )
        return orders.create(s, data).id

    # Three one-hour plates with a higher priority are queued on the only printer.
    job(s, "backlog", 60, ["PLA:#161616"], copies=3, priority=5)

    # A quote: its two plates run after the backlog. Nothing is written by asking.
    quote = order("Q-7", "quote", [(2, clip)], due_at=T0 + timedelta(days=2))
    jobs_before = s.query(Job).count()
    out = planning.order_forecast(s, {}, T0, quote)
    assert s.query(Job).count() == jobs_before and orders.get(s, quote).status == "quote"
    assert (out["reference"], out["status"], out["state"]) == ("Q-7", "quote", "on_time")
    assert (out["plates_queued"], out["plates_printing"], out["plates_to_release"]) == (0, 0, 2)
    assert out["problems"] == [] and out["reasons"] == {}
    finish = datetime.fromisoformat(out["finish"])
    # It waits for the backlog: five hours of printing on one printer, plus plate changes.
    assert finish >= T0 + timedelta(hours=5)
    assert out["late_min"] == (finish - (T0 + timedelta(days=2))).total_seconds() / 60

    # A due date that cannot be met is late by the right amount.
    rush = order("Q-8", "quote", [(2, clip)], due_at=T0 + timedelta(hours=1))
    out = planning.order_forecast(s, {}, T0, rush)
    assert out["state"] == "late" and out["late_min"] > 0

    # Partly released: the queued plates and the plates still to release both count.
    part = order("SO-9", "open", [(1, clip)])
    orders.release(s, part)
    o = orders.get(s, part)
    orders.update(
        s,
        part,
        orders.OrderInput(
            reference="SO-9",
            status="open",
            lines=[
                orders.LineInput(1, product_id=clip, id=o.lines[0].id),
                orders.LineInput(3, product_id=clip),
            ],
        ),
    )
    out = planning.order_forecast(s, {}, T0, part)
    assert (out["plates_queued"], out["plates_to_release"]) == (1, 3)
    assert out["state"] == "no_due_date" and out["finish"] and out["late_min"] is None

    # What cannot be planned gives no date, and says why.
    stuck = order("Q-10", "quote", [(1, clip), (2, vent), (1, untimed)])
    out = planning.order_forecast(s, {}, T0, stuck)
    assert (out["state"], out["finish"], out["late_min"]) == ("unknown", None, None)
    assert out["problems"] == [
        "Sketch cannot be planned: no print time: upload a sliced file or set print_time_min",
        "2 plates of Vent: no printer can take it",
    ]
    assert list(out["reasons"]) == ["Vent"] and "Bench" in out["reasons"]["Vent"]

    # Nothing to forecast.
    done = order("SO-11", "open", [(1, clip)])
    orders.set_status(s, done, "cancelled")
    with pytest.raises(Conflict, match="cancelled"):
        planning.order_forecast(s, {}, T0, done)
    empty = order("SO-12", "open", [])
    with pytest.raises(Conflict, match="nothing left to print"):
        planning.order_forecast(s, {}, T0, empty)
    with pytest.raises(ServiceError, match="strategy"):
        planning.order_forecast(s, {}, T0, quote, strategy="nope")


def test_a_plate_printing_on_a_disconnected_printer_has_no_known_end(s: Session) -> None:
    from print_farm_os.db.models import PrintRun

    live = add_printer(s, name="Live", connection_kind="bambu-lan", host="h", serial="SERIAL0001")
    gone = add_printer(s, name="Gone", connection_kind="bambu-lan", host="h", serial="SERIAL0002")
    printing = PrinterStatus(
        live,
        link=Link.ONLINE,
        activity=Activity.PRINTING,
        remaining_min=40,
        ams=(AmsUnit(0, trays=(AmsTray(0, 0, "PLA", "#161616", 50),)),),
    )
    due = T0 + timedelta(days=1)
    seen = job(s, "seen", 60, ["PLA:#161616"], due_at=due)
    lost = job(s, "lost", 60, ["PLA:#161616"], due_at=due)
    both = job(s, "both", 60, ["PLA:#161616"], copies=2, due_at=due)
    for printer, job_id in ((live, seen), (gone, lost)):
        s.add(PrintRun(printer_id=printer, job_id=job_id, outcome="running", started_at=T0))
        job_svc.get(s, job_id).status = "printing"
    s.flush()

    def forecast(statuses: dict[int, PrinterStatus]) -> dict[str, dict[str, object]]:
        out = planning.plan(s, statuses, T0, iterations=0)
        return {d["name"]: d for d in out["deliveries"]}

    # Gone reports nothing: its plate is printing, but when it ends is anyone's guess.
    d = forecast({live: printing, gone: PrinterStatus(gone, link=Link.OFFLINE)})
    assert (d["seen"]["state"], d["seen"]["plates_printing"]) == ("on_time", 1)
    assert datetime.fromisoformat(str(d["seen"]["finish"])) == T0 + timedelta(minutes=40)
    assert (d["lost"]["state"], d["lost"]["finish"], d["lost"]["plates_printing"]) == (
        "unknown",
        None,
        1,
    )
    assert d["lost"]["problems"] == [
        "a plate of lost is printing on Gone, which is not connected: when it ends is not known"
    ]
    assert d["both"]["state"] == "on_time" and d["both"]["plates_planned"] == 2

    # Right after a start no printer has reported yet: nothing running has a known end.
    d = forecast({})
    assert d["seen"]["state"] == "unknown" and d["lost"]["state"] == "unknown"
    assert "printing on Live, which is not connected" in str(d["seen"]["problems"])

    # A second plate of the same job on the lost printer: the planned one does not hide it.
    s.add(PrintRun(printer_id=gone, job_id=both, outcome="running", started_at=T0))
    s.flush()
    d = forecast({live: printing, gone: PrinterStatus(gone, link=Link.OFFLINE)})
    assert (d["both"]["state"], d["both"]["plates_planned"], d["both"]["plates_printing"]) == (
        "unknown",
        1,
        1,
    )


def test_an_order_forecast_says_whether_the_stock_covers_the_filament(s: Session) -> None:
    from print_farm_os.services import inventory, orders
    from print_farm_os.services import products as product_svc

    add_printer(s, name="Bench", model_key="a1", connection_kind="manual")
    inventory.create(
        s,
        inventory.SpoolInput(
            material="PLA", color_hex="#161616", color_name="black", remaining_g=500
        ),
    )

    def product(name: str, grams: float | None, material: str) -> int:
        data = product_svc.ProductInput(
            name=name, print_time_min=60, filament_g=grams, materials=[material], unit_price=1
        )
        return product_svc.create(s, data).id

    clip = product("Clip", 100, "PLA:#161616")
    knob = product("Knob", 50, "PETG:#0A6CFF")
    mystery = product("Mystery", None, "PLA:#161616")

    def order(reference: str, status: str, lines: list[tuple[int, int]]) -> int:
        data = orders.OrderInput(
            reference=reference,
            status=status,
            lines=[orders.LineInput(q, product_id=p) for q, p in lines],
        )
        return orders.create(s, data).id

    # 300 g of black is already promised: 200 g in the queue, 100 g accepted but not released.
    job(s, "backlog", 60, ["PLA:#161616"], copies=2, filament_g=100)
    order("SO-1", "open", [(1, clip)])

    # A quote for 100 g more fits: 400 g needed of 500 g.
    small = order("Q-1", "quote", [(1, clip)])
    out = planning.order_forecast(s, {}, T0, small)
    assert out["filament"] == [
        {
            "material": "PLA",
            "color_hex": "#161616",
            "color_name": "black",
            "order_g": 100.0,
            "needed_g": 400.0,
            "stock_g": 500.0,
            "shortfall_g": 0.0,
        }
    ]
    assert out["filament_unknown"] == [] and out["state"] == "no_due_date"

    # A larger quote does not: with the other quote left out, 300 + 300 g against 500 g. No
    # blue PETG is in stock at all. A product without a filament figure is named.
    big = order("Q-2", "quote", [(3, clip), (2, knob), (1, mystery)])
    out = planning.order_forecast(s, {}, T0, big)
    by_kind = {(f["material"], f["color_hex"]): f for f in out["filament"]}
    black = by_kind[("PLA", "#161616")]
    assert (black["order_g"], black["needed_g"], black["shortfall_g"]) == (300.0, 600.0, 100.0)
    blue = by_kind[("PETG", "#0A6CFF")]
    assert (blue["order_g"], blue["stock_g"], blue["shortfall_g"]) == (100.0, 0.0, 100.0)
    assert out["filament_unknown"] == ["Q-2: Mystery"]
    # The date is a matter of printer time; the filament is reported beside it.
    assert out["finish"] is not None

    # Once released, the order's own queued plates count as its filament.
    orders.set_status(s, small, "open")
    orders.release(s, small)
    out = planning.order_forecast(s, {}, T0, small)
    assert [(f["order_g"], f["needed_g"]) for f in out["filament"]] == [(100.0, 400.0)]

    # Asking does not turn a quote into an accepted order for anyone else.
    assert orders.get(s, big).status == "quote"
    from print_farm_os.services import materials

    assert materials.requirements(s)["summary"]["shortfall_g"] == 0.0
