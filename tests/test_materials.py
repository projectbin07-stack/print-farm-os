"""Filament requirements: the queue and the accepted orders against the stock."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from print_farm_os.services import inventory, materials, orders, tasks
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import products as product_svc

from .conftest import T0, add_printer
from .test_api import client  # noqa: F401  (pytest fixture)
from .test_commerce import sliced


def spool(s: Session, material: str, colour: str, grams: float, name: str = "") -> None:
    inventory.create(
        s,
        inventory.SpoolInput(
            material=material, color_hex=colour, color_name=name, remaining_g=grams
        ),
    )


def job(s: Session, name: str, grams: float | None, mats: list[str], **kw: Any) -> Any:
    return job_svc.create(
        s,
        job_svc.JobInput(name=name, print_time_min=60, filament_g=grams, materials=mats, **kw),
    )


def by_kind(result: dict[str, Any]) -> dict[tuple[str, str | None], dict[str, Any]]:
    return {(m["material"], m["color_hex"]): m for m in result["materials"]}


def test_the_queue_is_compared_with_the_stock_per_material_and_colour(s: Session) -> None:
    spool(s, "PLA", "#161616", 400, "black")
    spool(s, "PLA", "#161616", 250)
    spool(s, "PLA", "#FFFFFF", 900)
    spool(s, "PETG", "#0A6CFF", 100)
    archived = inventory.create(s, inventory.SpoolInput(material="PETG", color_hex="#0A6CFF"))
    inventory.archive(s, archived.id)

    a = job(s, "bracket", 120, ["PLA:#161616"], copies=6, due_at=T0 + timedelta(days=2))
    a.copies_done = 1  # five plates left: 600 g
    job(s, "lid", 80, ["petg:#0a6cff"], copies=2, due_at=T0 + timedelta(days=1))
    done = job(s, "old", 500, ["PLA:#FFFFFF"])
    done.status = "done"
    cancelled = job(s, "dropped", 500, ["PLA:#FFFFFF"])
    job_svc.cancel(s, cancelled.id)

    result = materials.requirements(s)
    rows = by_kind(result)
    assert set(rows) == {("PLA", "#161616"), ("PETG", "#0A6CFF")}  # white is not needed

    black = rows[("PLA", "#161616")]
    assert (black["queued_g"], black["stock_g"], black["spools"]) == (600.0, 650.0, 2)
    assert black["shortfall_g"] == black["queue_shortfall_g"] == 0.0
    assert black["color_name"] == "black"
    assert black["jobs"] == [
        {"id": a.id, "name": "bracket", "order_reference": None, "plates": 5, "grams": 600.0}
    ]

    petg = rows[("PETG", "#0A6CFF")]  # the archived spool does not count
    assert (petg["queued_g"], petg["stock_g"], petg["queue_shortfall_g"]) == (160.0, 100.0, 60.0)
    assert petg["earliest_due"] == (T0 + timedelta(days=1)).isoformat()
    # What is short comes first.
    assert result["materials"][0] is petg
    assert result["summary"] == {
        "needed_g": 760.0,
        "shortfall_g": 60.0,
        "short": 1,
        "short_for_queue": 1,
        "unknown": 0,
    }


def test_a_need_without_a_colour_takes_what_the_coloured_needs_leave(s: Session) -> None:
    spool(s, "PLA", "#161616", 500)
    spool(s, "PLA", "#FFFFFF", 300)
    job(s, "black part", 200, ["PLA:#161616"], copies=2)  # 400 g of the 500 g black
    job(s, "any colour", 150, ["PLA"], copies=3)  # 450 g of any PLA

    rows = by_kind(materials.requirements(s))
    assert rows[("PLA", "#161616")]["shortfall_g"] == 0.0
    any_pla = rows[("PLA", None)]
    # 800 g of PLA in stock, 400 g of it spoken for: 400 g left for 450 g.
    assert (any_pla["stock_g"], any_pla["shortfall_g"], any_pla["spools"]) == (400.0, 50.0, 2)


def test_a_sliced_file_gives_grams_per_filament_and_unknown_figures_are_listed(
    s: Session,
) -> None:
    from print_farm_os.db.models import PrintFile

    two = PrintFile(
        filename="two-colour.gcode.3mf",
        sha256="2".ljust(64, "0"),
        kind="gcode.3mf",
        size_bytes=1,
        stored_name="x",
        filament_g=50.0,
        print_time_s=3600,
        analysis={
            "metadata": {
                "filament_type": ["PLA", "PLA", "PETG"],
                "filament_colour": ["#161616", "#FFFFFF", "#0A6CFF"],
                "filament_used_g": [40.0, 10.0, 0.0],  # the third is defined but not used
            }
        },
    )
    s.add(two)
    s.flush()
    job_svc.create(s, job_svc.JobInput(name="badge", file_id=two.id, copies=3))
    # The job's own materials replace the file's colours, filament by filament.
    job_svc.create(
        s,
        job_svc.JobInput(
            name="badge-red", file_id=two.id, materials=["PLA:#FF0000", "PLA:#FFFFFF"]
        ),
    )
    # An explicit weight is one figure: all of it goes to the first material.
    job_svc.create(
        s,
        job_svc.JobInput(
            name="heavy", file_id=two.id, filament_g=70, materials=["PETG:#0A6CFF", "PLA"]
        ),
    )
    nothing = job(s, "no weight", None, ["PLA"])
    bare = job(s, "no material", 20, [])

    result = materials.requirements(s)
    rows = by_kind(result)
    assert rows[("PLA", "#161616")]["queued_g"] == 120.0
    assert rows[("PLA", "#FFFFFF")]["queued_g"] == 40.0  # 30 g + 10 g
    assert rows[("PLA", "#FF0000")]["queued_g"] == 40.0
    assert rows[("PETG", "#0A6CFF")]["queued_g"] == 70.0
    assert ("PLA", None) not in rows
    assert result["unknown"] == [
        {
            "job_id": nothing.id,
            "order_id": None,
            "name": "no weight",
            "reason": "no filament weight",
        },
        {"job_id": bare.id, "order_id": None, "name": "no material", "reason": "no material"},
    ]
    assert result["summary"]["unknown"] == 2


def test_accepted_orders_count_before_they_are_released_and_quotes_do_not(s: Session) -> None:
    spool(s, "PLA", "#161616", 300)
    clip = product_svc.create(
        s,
        product_svc.ProductInput(name="Clip", parts_per_plate=24, file_id=sliced(s), unit_price=1),
    )  # 50 g of PLA #161616 per plate

    def order(reference: str, quantity: int, status: str = "open") -> Any:
        lines = [orders.LineInput(quantity, product_id=clip.id)]
        return orders.create(
            s,
            orders.OrderInput(
                reference=reference, status=status, lines=lines, due_at=T0 + timedelta(days=3)
            ),
        )

    order("Q-1", 1000, status="quote")
    o = order("SO-1", 100)  # 5 plates: 250 g
    row = by_kind(materials.requirements(s))[("PLA", "#161616")]
    assert (row["queued_g"], row["unreleased_g"], row["shortfall_g"]) == (0.0, 250.0, 0.0)
    assert row["orders"] == [{"id": o.id, "reference": "SO-1", "plates": 5, "grams": 250.0}]
    assert row["earliest_due"] == (T0 + timedelta(days=3)).isoformat()

    o2 = order("SO-2", 48)  # 2 plates: 100 g more than the stock holds
    row = by_kind(materials.requirements(s))[("PLA", "#161616")]
    assert (row["needed_g"], row["shortfall_g"], row["queue_shortfall_g"]) == (350.0, 50.0, 0.0)
    # Nothing is short for the queue yet, so the work list stays quiet.
    assert not [t for t in tasks.build(s, {}, T0)["tasks"] if t["kind"] == "material"]

    # Released, the same grams are in the queue and not counted twice.
    orders.release(s, o.id)
    orders.release(s, o2.id)
    row = by_kind(materials.requirements(s))[("PLA", "#161616")]
    assert (row["queued_g"], row["unreleased_g"], row["queue_shortfall_g"]) == (350.0, 0.0, 50.0)
    assert [j["order_reference"] for j in row["jobs"]] == ["SO-1", "SO-2"]

    # A job cancelled part-way leaves only its missing parts to release again.
    first = o.jobs[0]
    first.copies_done = 3
    job_svc.cancel(s, first.id)
    s.refresh(o)
    row = by_kind(materials.requirements(s))[("PLA", "#161616")]
    assert (row["queued_g"], row["unreleased_g"]) == (100.0, 100.0)  # 28 parts: 2 plates


def test_the_work_list_says_when_the_queue_needs_more_than_the_stock(s: Session) -> None:
    add_printer(s)
    spool(s, "PETG", "#0A6CFF", 1000, "blue")
    job(s, "lid", 800, ["PETG:#0A6CFF"], copies=2)
    job(s, "tray", 100, ["PETG:#0A6CFF"])
    board = tasks.build(s, {}, T0)
    (task,) = [t for t in board["tasks"] if t["kind"] == "material"]
    assert task["id"] == "material:PETG:#0A6CFF" and task["severity"] == "warning"
    assert task["title"] == "Not enough PETG blue (#0A6CFF) for the queue"
    assert task["detail"] == (
        "700 g short: the queue needs 1,700 g and 1,000 g is in stock · for lid and 1 more"
    )
    assert task["action"] == {"type": "open", "href": "/inventory"}
    assert board["summary"]["material"] == 1
    # It ranks below what a printer needs now and above overdue maintenance.
    kinds = [t["kind"] for t in board["tasks"]]
    assert kinds.index("material") > kinds.index("start_print")

    spool(s, "PETG", "#0A6CFF", 700)
    assert tasks.build(s, {}, T0)["summary"]["material"] == 0


def test_requirements_over_http(client: TestClient) -> None:  # noqa: F811
    api = "/api/v1"
    assert client.get(f"{api}/inventory/requirements").json() == {
        "materials": [],
        "unknown": [],
        "summary": {
            "needed_g": 0,
            "shortfall_g": 0,
            "short": 0,
            "short_for_queue": 0,
            "unknown": 0,
        },
    }
    client.post(
        f"{api}/spools", json={"material": "PLA", "color_hex": "#161616", "remaining_g": 100}
    )
    job = {"name": "clip", "print_time_min": 30, "filament_g": 60, "materials": ["PLA:#161616"]}
    assert client.post(f"{api}/jobs", json={**job, "copies": 3}).status_code == 201
    result = client.get(f"{api}/inventory/requirements").json()
    (row,) = result["materials"]
    assert (row["material"], row["color_hex"], row["shortfall_g"]) == ("PLA", "#161616", 80.0)
    assert result["summary"]["short_for_queue"] == 1
    assert client.get(f"{api}/tasks").json()["summary"]["material"] == 1


def test_requirements_are_read_with_a_fixed_number_of_queries(s: Session) -> None:
    from sqlalchemy import event

    clip = product_svc.create(
        s,
        product_svc.ProductInput(name="Clip", parts_per_plate=24, file_id=sliced(s), unit_price=1),
    )

    def add(count: int, start: int) -> None:
        for i in range(start, start + count):
            lines = [orders.LineInput(48, product_id=clip.id)]
            o = orders.create(s, orders.OrderInput(reference=f"SO-{i}", status="open", lines=lines))
            if i % 2 == 0:
                orders.release(s, o.id)
            job(s, f"loose {i}", 30, ["PLA:#161616"])

    def queries() -> int:
        s.flush()
        s.expire_all()
        seen: list[str] = []

        def count(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
            seen.append(statement)

        engine = s.get_bind()
        event.listen(engine, "before_cursor_execute", count)
        try:
            materials.requirements(s)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(seen)

    add(4, 0)
    few = queries()
    add(40, 4)
    many = queries()
    assert many == few, (few, many)
    assert many <= 8
    row = by_kind(materials.requirements(s))[("PLA", "#161616")]
    # 22 released orders and 44 loose jobs in the queue, 22 orders not released.
    assert (row["queued_g"], row["unreleased_g"]) == (22 * 100.0 + 44 * 30.0, 22 * 100.0)
