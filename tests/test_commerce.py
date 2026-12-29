"""Products, costing, order lines, quotes and releasing orders to the queue."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from print_farm_os.db.models import PrintFile, PrintRun
from print_farm_os.live.status import Activity
from print_farm_os.services import (
    Conflict,
    NotFound,
    ServiceError,
    costing,
    documents,
    inventory,
    orders,
)
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import products as product_svc
from print_farm_os.services import settings as settings_svc

from .conftest import T0, add_printer
from .test_api import client  # noqa: F401  (pytest fixture)
from .test_recorder import run_seq, st

FARM = {
    "currency": "INR",
    "default_cost_per_kg": 1000.0,
    "printer_watts": 100.0,
    "electricity_per_kwh": 10.0,
    "machine_cost_per_hour": 20.0,
    "labour_cost_per_hour": 120.0,
    "plate_change_min": 5.0,
    "failure_allowance_pct": 10.0,
    "margin_pct": 50.0,
    "tax_pct": 18.0,
    "tax_label": "GST",
}


def sliced(s: Session, name: str = "clip-plate", minutes: float = 120, grams: float = 50) -> int:
    """A sliced two-slot project whose plate uses only the first slot (made once per name)."""
    existing = s.query(PrintFile).filter_by(sha256=name.ljust(64, "0")).one_or_none()
    if existing is not None:
        return existing.id
    pf = PrintFile(
        filename=f"{name}.gcode.3mf",
        sha256=name.ljust(64, "0"),
        kind="gcode.3mf",
        size_bytes=1,
        stored_name="x",
        filament_g=grams,
        print_time_s=minutes * 60,
        analysis={
            "metadata": {
                "filament_type": ["PLA", "PETG"],
                "filament_colour": ["#161616", "#0A6CFF"],
                "filament_used_g": [grams, 0.0],
            }
        },
    )
    s.add(pf)
    s.flush()
    return pf.id


def clip(s: Session, **kw: Any) -> Any:
    data = {"name": "Cable clip", "sku": "CLIP", "parts_per_plate": 24, "unit_price": 12.0}
    data.update(kw)
    if "file_id" not in data and "print_time_min" not in data:
        data["file_id"] = sliced(s)
    return product_svc.create(s, product_svc.ProductInput(**data))


# -- costing ------------------------------------------------------------------------------------


def test_plate_cost_adds_up_from_the_farm_settings(s: Session) -> None:
    fs = settings_svc.update(s, FARM)
    plate = costing.plate_of(s.get(PrintFile, sliced(s)))
    assert plate.to_dict() == {
        "minutes": 120.0,
        "grams": 50.0,
        "materials": ["PLA:#161616"],  # the unused PETG slot of the project is not a material
        "source": "file",
    }
    c = costing.plate_cost(plate, fs, costing.material_prices(s, fs))
    assert c["material"] == pytest.approx(50.0)  # 50 g at 1000 per kg
    assert c["electricity"] == pytest.approx(2.0)  # 2 h x 0.1 kW x 10
    assert c["machine"] == pytest.approx(40.0)  # 2 h x 20
    assert c["labour"] == pytest.approx(10.0)  # 5 min of 120 per hour
    assert c["failure_allowance"] == pytest.approx(10.2)  # 10% of 102
    assert c["total"] == pytest.approx(112.2) and c["complete"] and c["missing"] == []


def test_material_is_priced_from_the_farms_own_spools(s: Session) -> None:
    fs = settings_svc.update(s, FARM)
    for price in (800.0, 1200.0):
        inventory.create(s, inventory.SpoolInput(material="PETG", cost_per_kg=price))
    inventory.create(s, inventory.SpoolInput(material="PETG"))  # no price: not in the average
    archived = inventory.create(s, inventory.SpoolInput(material="PETG", cost_per_kg=9000.0))
    inventory.archive(s, archived.id)
    prices = costing.material_prices(s, fs)
    assert prices.per_kg("PETG:#0A6CFF") == 1000.0  # mean of the two priced, stocked spools
    assert prices.per_kg("petg") == 1000.0
    assert prices.per_kg("PLA") == 1000.0 and prices.per_kg(None) == 1000.0  # farm default
    fs2 = settings_svc.update(s, {"default_cost_per_kg": 500.0})
    assert costing.material_prices(s, fs2).per_kg("ABS") == 500.0


def test_unknown_figures_give_no_cost_rather_than_a_guess(s: Session) -> None:
    fs = settings_svc.update(s, FARM)
    prices = costing.material_prices(s, fs)
    bare = costing.plate_of(None)
    assert bare.source is None
    c = costing.part_cost(bare, 4, fs, prices)
    assert c["total"] is None and c["per_plate"] is None and not c["complete"]
    assert c["missing"] == ["print time", "filament weight"]
    only_time = costing.plate_cost(costing.plate_of(None, minutes=60), fs, prices)
    assert only_time["missing"] == ["filament weight"] and only_time["total"] is None
    assert costing.suggested_price(None, fs) is None
    assert costing.margin_pct(None, 5.0) is None and costing.margin_pct(0.0, 5.0) is None


def test_overrides_win_over_the_file_and_the_source_says_so(s: Session) -> None:
    pf = s.get(PrintFile, sliced(s))
    manual = costing.plate_of(None, 30, 10, ["PETG:#0A6CFF"])
    assert manual.source == "manual" and manual.filament == (("PETG:#0A6CFF", 10.0),)
    mixed = costing.plate_of(pf, minutes=90)
    assert (mixed.minutes, mixed.grams, mixed.source) == (90, 50, "mixed")
    assert costing.plate_of(pf).filament == (("PLA", 50.0),)
    assert costing.plates_needed(100, 24) == 5 and costing.plates_needed(24, 24) == 1
    assert costing.plates_needed(1, 24) == 1


# -- products -----------------------------------------------------------------------------------


def test_product_reports_cost_suggested_price_and_margin_per_part(s: Session) -> None:
    settings_svc.update(s, FARM)
    d = product_svc.describe(s, clip(s))
    assert d["plate"]["source"] == "file" and d["file_name"] == "clip-plate.gcode.3mf"
    assert d["cost"]["per_plate"] == 112.2
    assert d["cost"]["total"] == pytest.approx(4.675)  # 112.2 over 24 parts
    assert d["cost"]["material"] == pytest.approx(2.0833, abs=1e-4)
    assert d["suggested_price"] == 9.35  # cost / (1 - 50%)
    assert d["margin_pct"] == 61.0  # (12 - 4.675) / 12
    assert d["has_thumbnail"] is False


def test_product_validation_and_catalogue_rules(s: Session) -> None:
    p = clip(s)
    with pytest.raises(Conflict, match="sku CLIP is already used"):
        clip(s, name="Other", print_time_min=5)
    for bad, message in [
        ({"name": " "}, "name must be"),
        ({"parts_per_plate": 0}, "parts_per_plate"),
        ({"unit_price": -1}, "unit_price"),
        ({"materials": ["PLA#fff"]}, "must look like"),
        ({"printer_models": ["voron"]}, "unknown printer model"),
        ({"file_id": 999}, "not found"),
        ({"print_time_min": 0}, "print_time_min"),
    ]:
        with pytest.raises(ServiceError, match=message):
            clip(s, sku=None, **bad)
    # An empty SKU is "no SKU", and several products may have none.
    a = clip(s, name="A", sku="  ", print_time_min=5)
    b = clip(s, name="B", sku=None, print_time_min=5)
    assert a.sku is None and b.sku is None
    upd = product_svc.update(
        s, p.id, product_svc.ProductInput(name="Cable clip v2", sku="CLIP", active=False)
    )
    assert upd.name == "Cable clip v2"
    assert [x.name for x in product_svc.list_all(s)] == ["A", "B"]
    assert len(product_svc.list_all(s, include_inactive=True)) == 3
    with pytest.raises(NotFound):
        product_svc.get(s, 999)


def test_a_product_on_an_order_cannot_be_deleted(s: Session) -> None:
    p = clip(s)
    spare = clip(s, name="Spare", sku="SPARE", print_time_min=5)
    orders.create(
        s, orders.OrderInput(reference="SO-1", lines=[orders.LineInput(1, product_id=p.id)])
    )
    with pytest.raises(Conflict, match="SO-1; deactivate"):
        product_svc.delete(s, p.id)
    product_svc.delete(s, spare.id)
    assert [x.name for x in product_svc.list_all(s)] == ["Cable clip"]


# -- orders -------------------------------------------------------------------------------------


def quote(s: Session, qty: int = 100, **kw: Any) -> Any:
    p = clip(s)
    lines = [
        orders.LineInput(qty, product_id=p.id),
        orders.LineInput(1, description="Express delivery", unit_price=150.0),
    ]
    data = {"reference": "Q-204", "customer_name": "Acme", "status": "quote", "lines": lines}
    data.update(kw)
    return orders.create(s, orders.OrderInput(**data))


def test_quote_totals_tax_and_estimated_margin(s: Session) -> None:
    settings_svc.update(s, FARM)
    d = orders.to_dict(s, quote(s))
    assert d["status"] == "quote" and d["valid_until"] is not None  # 14 days by default
    product_line, charge = d["lines"]
    assert product_line["description"] == "Cable clip" and product_line["sku"] == "CLIP"
    assert product_line["unit_price"] == 12.0  # copied from the product
    assert (product_line["amount"], product_line["plates"]) == (1200.0, 5)  # ceil(100 / 24)
    assert product_line["cost"] == 561.0  # five whole plates at 112.20
    assert product_line["unit_cost"] == pytest.approx(5.61)
    assert not product_line["released"] and product_line["job_ids"] == []
    assert charge["product_id"] is None and charge["plates"] is None and charge["cost"] is None
    assert d["totals"] == {
        "lines_net": 1350.0,
        "adjustment": 0.0,
        "net": 1350.0,
        "tax_pct": 18.0,
        "tax_label": "GST",
        "tax": 243.0,
        "gross": 1593.0,
        "priced": True,
    }
    assert d["costing"]["estimated_cost"] == 561.0 and d["costing"]["complete"]
    assert d["costing"]["estimated_margin_pct"] == 58.4  # (1350 - 561) / 1350
    assert d["progress"] == {
        "jobs": 0,
        "copies": 0,
        "copies_done": 0,
        "parts": 100,
        "parts_done": 0,
    }
    assert d["releasable"] is False  # a quote is not released


def test_agreed_total_shows_as_an_adjustment_and_tax_is_fixed_at_creation(s: Session) -> None:
    settings_svc.update(s, FARM)
    o = quote(s, price=1200.0)
    settings_svc.update(s, {"tax_pct": 5.0})  # the farm's rate changes later
    t = orders.to_dict(s, o)["totals"]
    assert (t["lines_net"], t["adjustment"], t["net"]) == (1350.0, -150.0, 1200.0)
    assert (t["tax_pct"], t["tax"], t["gross"]) == (18.0, 216.0, 1416.0)


def test_unpriced_lines_make_the_total_incomplete(s: Session) -> None:
    p = clip(s, unit_price=None)
    o = orders.create(
        s, orders.OrderInput(reference="SO-2", lines=[orders.LineInput(10, product_id=p.id)])
    )
    d = orders.to_dict(s, o)
    assert d["lines"][0]["unit_price"] is None and d["lines"][0]["amount"] is None
    assert d["totals"]["priced"] is False and d["totals"]["net"] == 0.0
    assert d["costing"]["estimated_margin_pct"] is None
    empty = orders.to_dict(s, orders.create(s, orders.OrderInput(reference="SO-3")))
    assert empty["totals"]["priced"] is False and empty["costing"]["estimated_cost"] is None


def test_release_queues_whole_plates_and_progress_counts_parts(s: Session) -> None:
    settings_svc.update(s, FARM)
    pid = add_printer(s)
    o = quote(s, due_at=T0 + timedelta(days=2))
    with pytest.raises(Conflict, match="still a quote"):
        orders.release(s, o.id)
    orders.set_status(s, o.id, "open")
    assert orders.to_dict(s, o)["releasable"] is True
    orders.release(s, o.id)

    (job,) = o.jobs
    assert (job.name, job.copies, job.parts_per_plate) == ("Cable clip", 5, 24)
    assert job.order_line_id == o.lines[0].id and job.due_at == o.due_at
    d = orders.to_dict(s, o)
    assert d["lines"][0]["released"] and d["lines"][0]["job_ids"] == [job.id]
    assert d["releasable"] is False and o.status == "open"
    with pytest.raises(Conflict, match="already in the queue"):
        orders.release(s, o.id)

    # Two plates print: 48 of 100 parts, the order is in production.
    for _ in range(2):
        run_seq(
            s,
            [st(pid, Activity.PRINTING, "Cable clip"), st(pid, Activity.FINISHED, "Cable clip")],
        )
    d = orders.to_dict(s, o)
    assert o.status == "in_production"
    assert d["lines"][0]["plates_done"] == 2 and d["lines"][0]["parts_done"] == 48
    assert d["progress"]["parts_done"] == 48 and d["progress"]["copies_done"] == 2
    # The two runs are costed: 50 g and 10 minutes each (labour is not attributed to runs).
    assert d["costing"]["actual_runs"] == 2
    one_run = 50.0 + (10 / 60) * 0.1 * 10 + (10 / 60) * 20
    assert d["costing"]["actual_cost"] == pytest.approx(2 * round(one_run, 2), abs=0.02)

    # The last plate over-produces (5 x 24 = 120): parts done never exceed what was ordered.
    job.copies_done = 5
    job.status = "done"
    orders.refresh_status(s, o)
    assert o.status == "ready" and orders.to_dict(s, o)["lines"][0]["parts_done"] == 100


def test_an_order_is_not_ready_while_a_line_is_unreleased(s: Session) -> None:
    p, q = clip(s), clip(s, name="Bracket", sku="BRK", print_time_min=30, parts_per_plate=1)
    o = orders.create(
        s, orders.OrderInput(reference="SO-4", lines=[orders.LineInput(24, product_id=p.id)])
    )
    orders.release(s, o.id)
    job = o.jobs[0]
    job.copies_done, job.status = 1, "done"
    orders.refresh_status(s, o)
    assert o.status == "ready"
    # A second product is added afterwards: there is production left, so it is releasable.
    line = o.lines[0]
    orders.update(
        s,
        o.id,
        orders.OrderInput(
            reference="SO-4",
            lines=[
                orders.LineInput(24, id=line.id, product_id=p.id),
                orders.LineInput(2, product_id=q.id),
            ],
        ),
    )
    d = orders.to_dict(s, o)
    assert d["releasable"] is True and [x["released"] for x in d["lines"]] == [True, False]
    orders.release(s, o.id)
    assert sorted(j.name for j in o.jobs) == ["Bracket", "Cable clip"]
    assert next(j for j in o.jobs if j.name == "Bracket").copies == 2


def test_release_refuses_products_that_cannot_be_printed(s: Session) -> None:
    unknown = product_svc.create(s, product_svc.ProductInput(name="Idea only"))
    huge = clip(s, name="Bead", sku="BEAD", parts_per_plate=1)
    o = orders.create(
        s,
        orders.OrderInput(
            reference="SO-5",
            lines=[
                orders.LineInput(1, product_id=unknown.id),
                orders.LineInput(5000, product_id=huge.id),
            ],
        ),
    )
    with pytest.raises(Conflict) as exc:
        orders.release(s, o.id)
    assert "Idea only has neither a sliced file nor a print time" in str(exc.value)
    assert "more than 1000 plates" in str(exc.value)
    assert o.jobs == []  # nothing was queued for the lines that were fine either


def test_editing_lines_protects_production(s: Session) -> None:
    p = clip(s)
    o = orders.create(
        s,
        orders.OrderInput(
            reference="SO-6",
            lines=[orders.LineInput(24, product_id=p.id), orders.LineInput(1, description="Fee")],
        ),
    )
    first, fee = o.lines
    orders.release(s, o.id)
    keep = orders.LineInput(24, id=first.id, product_id=p.id, unit_price=9.0)
    with pytest.raises(Conflict, match="already has jobs"):
        orders.update(s, o.id, orders.OrderInput(reference="SO-6", lines=[]))
    with pytest.raises(Conflict, match="in production"):
        orders.update(
            s,
            o.id,
            orders.OrderInput(
                reference="SO-6", lines=[orders.LineInput(48, id=first.id, product_id=p.id)]
            ),
        )
    with pytest.raises(ServiceError, match="does not belong"):
        orders.update(
            s, o.id, orders.OrderInput(reference="SO-6", lines=[orders.LineInput(1, id=999)])
        )
    with pytest.raises(ServiceError, match="needs a description"):
        orders.update(
            s, o.id, orders.OrderInput(reference="SO-6", lines=[keep, orders.LineInput(1)])
        )
    # Price changes are fine, a line without jobs can go, and omitting lines leaves them alone.
    orders.update(s, o.id, orders.OrderInput(reference="SO-6", lines=[keep]))
    assert [(x.description, x.unit_price) for x in o.lines] == [("Cable clip", 9.0)]
    assert fee not in o.lines
    orders.update(s, o.id, orders.OrderInput(reference="SO-6", notes="call first"))
    assert len(o.lines) == 1 and o.notes == "call first"


def test_cancelling_an_order_empties_its_queue_and_delete_needs_that(s: Session) -> None:
    pid = add_printer(s)
    p = clip(s)
    o = orders.create(
        s, orders.OrderInput(reference="SO-7", lines=[orders.LineInput(72, product_id=p.id)])
    )
    orders.release(s, o.id)
    job = o.jobs[0]
    run_seq(s, [st(pid, Activity.PRINTING, "Cable clip")])
    assert job.status == "printing"
    with pytest.raises(Conflict, match="still has jobs in the queue"):
        orders.delete(s, o.id)

    orders.set_status(s, o.id, "cancelled")
    assert job.status == "cancelled"
    # The copy that was on the printer finishes: it counts, but the job stays cancelled and
    # the order does not come back to life.
    run_seq(s, [st(pid, Activity.PRINTING, "Cable clip"), st(pid, Activity.FINISHED, "Cable clip")])
    assert (job.status, job.copies_done, o.status) == ("cancelled", 1, "cancelled")
    orders.delete(s, o.id)
    assert orders.list_all(s) == [] and job_svc.get(s, job.id).order_id is None


def test_a_cancelled_job_stays_cancelled_when_its_running_copy_finishes(s: Session) -> None:
    pid = add_printer(s)
    jid = job_svc.create(s, job_svc.JobInput(name="vase", print_time_min=30, copies=3)).id
    run_seq(s, [st(pid, Activity.PRINTING, "vase")])
    job_svc.cancel(s, jid)
    record = run_seq  # the same printer finishes the copy it was printing
    record(s, [st(pid, Activity.PRINTING, "vase"), st(pid, Activity.FINISHED, "vase")])
    job = job_svc.get(s, jid)
    assert job.status == "cancelled" and job.copies_done == 1
    assert s.query(PrintRun).filter_by(outcome="success").count() == 1


# -- documents ----------------------------------------------------------------------------------


def test_quote_document_shows_prices_and_never_costs(s: Session) -> None:
    settings_svc.update(
        s,
        {
            **FARM,
            "business_name": "Example Prints <Ltd>",
            "business_details": "12 Mill Lane\nhello@example.test",
            "quote_footer": "50% advance.\nPrices valid as stated.",
        },
    )
    o = quote(s, customer_email="buyer@acme.test", notes="internal: rush job, charge more")
    page = documents.order_document(s, o, T0)
    assert "<h1>Quote</h1>" in page and "Valid until" in page
    assert "Example Prints &lt;Ltd&gt;" in page and "12 Mill Lane<br>hello@example.test" in page
    assert "Acme" in page and "buyer@acme.test" in page
    assert "1,200.00\u00a0INR" in page and "GST 18%" in page and "1,593.00\u00a0INR" in page
    assert "50% advance.<br>Prices valid as stated." in page
    # Internal figures stay internal.
    for secret in ("561", "5.61", "112.2", "internal: rush job", "58.4"):
        assert secret not in page
    assert "<script" not in page.lower()

    orders.set_status(s, o.id, "open")
    confirmed = documents.order_document(s, o, T0)
    assert "<h1>Order confirmation</h1>" in confirmed and "Valid until" not in confirmed


def test_document_marks_unpriced_drafts_and_shows_discounts(s: Session) -> None:
    settings_svc.update(s, {"currency": "EUR"})
    p = clip(s, unit_price=None)
    o = orders.create(
        s,
        orders.OrderInput(
            reference="Q-<1>", status="quote", lines=[orders.LineInput(3, product_id=p.id)]
        ),
    )
    page = documents.order_document(s, o, T0)
    assert "Draft: at least one line has no price" in page and "Q-&lt;1&gt;" in page
    assert "Tax" not in page  # no tax row at 0%

    o2 = orders.create(
        s,
        orders.OrderInput(
            reference="Q-2",
            status="quote",
            price=80.0,
            lines=[orders.LineInput(1, description="Prototype", unit_price=100.0)],
        ),
    )
    page = documents.order_document(s, o2, T0)
    assert "Discount" in page and "-20.00\u00a0EUR" in page and "80.00\u00a0EUR" in page


# -- HTTP ---------------------------------------------------------------------------------------


def test_products_orders_and_quotes_over_http(client: TestClient) -> None:  # noqa: F811
    api = "/api/v1"
    client.put(f"{api}/settings", json={"values": {"tax_pct": 18, "tax_label": "GST"}})
    r = client.post(
        f"{api}/products",
        json={"name": "Hinge", "sku": "HNG", "parts_per_plate": 6, "unit_price": 40},
    )
    assert r.status_code == 201, r.text
    product = r.json()
    # No file and no figures yet: the API says what is missing instead of inventing a cost.
    assert product["cost"]["total"] is None and product["cost"]["missing"]
    assert product["suggested_price"] is None and product["plate"]["source"] is None
    r = client.put(
        f"{api}/products/{product['id']}",
        json={
            "name": "Hinge",
            "sku": "HNG",
            "parts_per_plate": 6,
            "unit_price": 40,
            "print_time_min": 90,
            "filament_g": 30,
            "materials": ["PETG:#0A6CFF"],
        },
    )
    assert r.json()["cost"]["complete"] and r.json()["plate"]["source"] == "manual"
    assert client.post(f"{api}/products", json={"name": "x", "sku": "HNG"}).status_code == 409
    assert client.post(f"{api}/products", json={"name": "x", "bogus": 1}).status_code == 422
    assert [p["name"] for p in client.get(f"{api}/products").json()] == ["Hinge"]

    r = client.post(
        f"{api}/orders",
        json={
            "reference": "Q-1",
            "status": "quote",
            "customer_name": "Acme",
            "lines": [{"product_id": product["id"], "quantity": 20}],
        },
    )
    assert r.status_code == 201, r.text
    order = r.json()
    oid = order["id"]
    assert order["status"] == "quote" and order["totals"]["gross"] == 944.0  # 800 + 18%
    assert order["lines"][0]["plates"] == 4  # ceil(20 / 6)

    page = client.get(f"{api}/orders/{oid}/quote.html")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "<h1>Quote</h1>" in page.text and "944.00" in page.text

    # The date that can be promised for the quote: planned, with nothing queued by asking.
    r = client.get(f"{api}/orders/{oid}/forecast")
    assert r.status_code == 400 and "add a printer" in r.text
    r = client.post(f"{api}/printers", json={"name": "Bench", "model_key": "p1s"})
    assert r.status_code == 201, r.text
    forecast = client.get(f"{api}/orders/{oid}/forecast").json()
    assert (forecast["reference"], forecast["state"]) == ("Q-1", "no_due_date")
    assert forecast["plates_to_release"] == 4 and forecast["finish"]
    assert client.get(f"{api}/jobs").json() == []
    assert client.get(f"{api}/orders/{oid}/forecast?strategy=nope").status_code == 400

    assert client.post(f"{api}/orders/{oid}/release").status_code == 409
    assert client.post(f"{api}/orders/{oid}/status", json={"status": "open"}).status_code == 200
    released = client.post(f"{api}/orders/{oid}/release").json()
    assert released["lines"][0]["released"] and not released["releasable"]
    (job,) = client.get(f"{api}/jobs").json()
    assert (job["name"], job["copies"], job["parts_per_plate"]) == ("Hinge", 4, 6)
    assert job["order_line_id"] == released["lines"][0]["id"] and job["order_reference"] == "Q-1"
    assert job["materials"] == ["PETG:#0A6CFF"]

    assert client.delete(f"{api}/products/{product['id']}").status_code == 409
    assert client.delete(f"{api}/orders/{oid}").status_code == 409
    assert client.get(f"{api}/orders/{oid}").json()["progress"]["parts"] == 20
    client.post(f"{api}/orders/{oid}/status", json={"status": "cancelled"})
    assert client.get(f"{api}/jobs").json()[0]["status"] == "cancelled"
    assert client.get(f"{api}/orders/{oid}/forecast").status_code == 409
    assert client.delete(f"{api}/orders/{oid}").status_code == 204
    assert client.get(f"{api}/orders/{oid}/forecast").status_code == 404
    assert client.get(f"{api}/orders/{oid}").status_code == 404
    assert client.get(f"{api}/orders/{oid}/quote.html").status_code == 404
    assert client.get(f"{api}/orders").json() == []


def test_orders_created_the_0_1_0_way_still_work(client: TestClient) -> None:  # noqa: F811
    api = "/api/v1"
    r = client.post(f"{api}/orders", json={"reference": "SO-1", "price": 120.0})
    assert r.status_code == 201
    order = r.json()
    assert order["status"] == "open" and order["lines"] == []
    assert order["totals"]["net"] == 120.0 and order["totals"]["priced"] is True
    client.post(
        f"{api}/jobs",
        json={"name": "part", "print_time_min": 30, "filament_g": 10, "order_id": order["id"]},
    )
    order = client.get(f"{api}/orders/{order['id']}").json()
    # A job attached straight to the order is production too, so it is costed.
    assert order["progress"]["jobs"] == 1 and order["costing"]["complete"] is True
    assert order["costing"]["estimated_cost"] == pytest.approx(0.2)  # 10 g at the default 20/kg
    assert order["releasable"] is False


# -- regressions found in the 0.2.0 review ------------------------------------------------------


def priced(s: Session, net_lines: list[tuple[int, float]], tax: float) -> dict[str, Any]:
    lines = [
        orders.LineInput(q, description=f"charge {i}", unit_price=p)
        for i, (q, p) in enumerate(net_lines)
    ]
    reference = f"R-{len(orders.list_all(s))}"
    o = orders.create(s, orders.OrderInput(reference=reference, tax_pct=tax, lines=lines))
    return orders.to_dict(s, o)


def test_money_is_rounded_half_up_and_the_figures_add_up(s: Session) -> None:
    # 2.50 at 19% is 0.475: 0.48, where binary floats gave 0.47 and a gross of 2.98.
    t = priced(s, [(1, 2.5)], 19.0)["totals"]
    assert (t["net"], t["tax"], t["gross"]) == (2.5, 0.48, 2.98)
    t = priced(s, [(1, 1.5)], 21.0)["totals"]
    assert (t["net"], t["tax"], t["gross"]) == (1.5, 0.32, 1.82)
    # Lines are rounded one by one and then added, so the printed lines add up to the net.
    d = priced(s, [(3, 0.125), (3, 0.125)], 0.0)
    assert [line["amount"] for line in d["lines"]] == [0.38, 0.38]
    assert d["totals"]["lines_net"] == d["totals"]["net"] == 0.76
    for cents in range(100, 20_000, 50):
        net = cents / 100
        t = priced(s, [(1, net)], 19.0)["totals"]
        assert round(t["net"] + t["tax"], 2) == t["gross"], net
        assert abs(t["tax"] - net * 0.19) <= 0.005 + 1e-9, net


def released(s: Session, qty: int = 10, per_plate: int = 4) -> tuple[Any, Any]:
    p = clip(s, parts_per_plate=per_plate)
    o = orders.create(
        s, orders.OrderInput(reference="SO-9", lines=[orders.LineInput(qty, product_id=p.id)])
    )
    orders.release(s, o.id)
    return o, o.jobs[0]


def as_input(job: Any, **changes: Any) -> job_svc.JobInput:
    data: dict[str, Any] = {
        "name": job.name,
        "file_id": job.file_id,
        "order_id": job.order_id,
        "copies": job.copies,
        "priority": job.priority,
        "print_time_min": job.print_time_min,
        "materials": list(job.materials),
    }
    data.update(changes)
    return job_svc.JobInput(**data)


def test_editing_a_released_job_keeps_its_parts_per_plate(s: Session) -> None:
    o, job = released(s)
    assert (job.copies, job.parts_per_plate) == (3, 4)
    # The queue's edit form does not send parts_per_plate.
    job_svc.update(s, job.id, as_input(job, priority=5))
    assert job.parts_per_plate == 4
    job.copies_done, job.status = 3, "done"
    assert orders.to_dict(s, o)["progress"]["parts_done"] == 10
    # It can still be set on purpose.
    job_svc.update(s, job.id, as_input(job, parts_per_plate=2))
    assert job.parts_per_plate == 2


def test_a_line_job_cannot_move_to_another_order_and_priority_is_bounded(s: Session) -> None:
    o, job = released(s)
    other = orders.create(s, orders.OrderInput(reference="SO-10"))
    with pytest.raises(Conflict, match="cannot move"):
        job_svc.update(s, job.id, as_input(job, order_id=other.id))
    with pytest.raises(ServiceError, match="priority"):
        job_svc.update(s, job.id, as_input(job, priority=10**30))
    assert job.order_id == o.id


def test_a_ready_order_goes_back_into_production_when_more_is_released(s: Session) -> None:
    o, job = released(s)
    job.copies_done, job.status = 3, "done"
    orders.refresh_status(s, o)
    assert o.status == "ready"

    gear = clip(s, name="Gear", sku="GEAR", parts_per_plate=1)
    d = orders.to_dict(s, o)
    lines = [
        orders.LineInput(line["quantity"], id=line["id"], product_id=line["product_id"])
        for line in d["lines"]
    ]
    orders.update(
        s,
        o.id,
        orders.OrderInput(
            reference="SO-9", lines=[*lines, orders.LineInput(2, product_id=gear.id)]
        ),
    )
    orders.release(s, o.id)
    assert o.status == "in_production"  # not "ready" with two plates in the queue
    from print_farm_os.services import tasks

    assert not [t for t in tasks.build(s, {}, T0)["tasks"] if t["kind"] == "ship_order"]

    # Raising the copies of a finished job does the same.
    for j in o.jobs:
        j.copies_done, j.status = j.copies, "done"
    orders.refresh_status(s, o)
    assert o.status == "ready"
    job_svc.update(s, job.id, as_input(job, copies=4))
    orders.refresh_status(s, o)
    assert job.status == "queued" and o.status == "in_production"


def test_status_changes_follow_rules(s: Session) -> None:
    q = quote(s)
    for status in ("ready", "shipped", "in_production"):
        with pytest.raises(Conflict, match="still a quote"):
            orders.set_status(s, q.id, status)
    orders.set_status(s, q.id, "open")
    orders.set_status(s, q.id, "quote")  # nothing in production yet: it can be a quote again
    orders.set_status(s, q.id, "open")
    orders.release(s, q.id)
    with pytest.raises(Conflict, match="nothing in production"):
        orders.set_status(s, q.id, "quote")
    for status in ("ready", "shipped"):
        with pytest.raises(Conflict, match="still has 5 plates to print"):
            orders.set_status(s, q.id, status)
    assert q.status == "open" and all(j.status == "queued" for j in q.jobs)

    orders.set_status(s, q.id, "cancelled")
    with pytest.raises(Conflict, match="reopen it first"):
        orders.set_status(s, q.id, "shipped")
    orders.set_status(s, q.id, "open")
    assert q.status == "open"

    # An order with nothing to print can be marked ready and shipped by hand.
    stock = orders.create(s, orders.OrderInput(reference="STOCK-1"))
    orders.set_status(s, stock.id, "ready")
    orders.refresh_status(s, stock)
    assert stock.status == "ready"
    orders.set_status(s, stock.id, "shipped")


def test_a_cancelled_job_keeps_its_finished_plates_and_the_rest_is_released_again(
    s: Session,
) -> None:
    settings_svc.update(s, FARM)
    o, job = released(s)  # 10 parts, 4 per plate: 3 plates
    job.copies_done = 2
    job_svc.cancel(s, job.id)
    s.refresh(o)
    orders.refresh_status(s, o)

    d = orders.to_dict(s, o)
    line = d["lines"][0]
    assert line["parts_done"] == 8 and line["plates_done"] == 2
    assert line["released"] is False and d["releasable"] is True
    assert (line["plates"], line["plates_to_release"]) == (3, 1)
    assert d["progress"]["parts_done"] == 8 and o.status == "in_production"
    # Fewer parts than are printed is refused; exactly those ends the line.
    with pytest.raises(Conflict, match="8 parts"):
        orders.update(
            s,
            o.id,
            orders.OrderInput(
                reference="SO-9",
                lines=[orders.LineInput(7, id=line["id"], product_id=line["product_id"])],
            ),
        )

    orders.release(s, o.id)
    again = [j for j in o.jobs if j.status == "queued"]
    assert [(j.copies, j.parts_per_plate) for j in again] == [(1, 4)]  # only the 2 parts left
    again[0].copies_done, again[0].status = 1, "done"
    orders.refresh_status(s, o)
    d = orders.to_dict(s, o)
    assert (
        o.status == "ready" and d["lines"][0]["parts_done"] == 10 and d["lines"][0]["plates"] == 3
    )

    # A job cancelled before anything printed leaves no trace on the line.
    o2 = orders.create(
        s,
        orders.OrderInput(
            reference="SO-11", lines=[orders.LineInput(4, product_id=o.lines[0].product_id)]
        ),
    )
    orders.release(s, o2.id)
    job_svc.cancel(s, o2.jobs[0].id)
    s.refresh(o2)
    line2 = orders.to_dict(s, o2)["lines"][0]
    assert line2["job_ids"] == [] and line2["plates"] == line2["plates_to_release"] == 1


def test_queue_changes_move_the_order_over_http(client: TestClient) -> None:  # noqa: F811
    api = "/api/v1"
    pid = client.post(
        f"{api}/products",
        json={"name": "Clip", "parts_per_plate": 4, "print_time_min": 30, "materials": ["PLA"]},
    ).json()["id"]
    order = client.post(
        f"{api}/orders", json={"reference": "SO-1", "lines": [{"product_id": pid, "quantity": 10}]}
    ).json()
    order = client.post(f"{api}/orders/{order['id']}/release").json()
    (jid,) = order["job_ids"]
    job = client.get(f"{api}/jobs/{jid}").json()
    assert job["parts_per_plate"] == 4

    # The queue's form: no parts_per_plate in the body.
    body = {k: job[k] for k in ("name", "order_id", "copies", "print_time_min", "materials")}
    edited = client.put(f"{api}/jobs/{jid}", json={**body, "priority": 3})
    assert edited.status_code == 200 and edited.json()["parts_per_plate"] == 4
    assert client.put(f"{api}/jobs/{jid}", json={**body, "priority": 1e30}).status_code == 422
    assert (
        client.post(f"{api}/orders/{order['id']}/status", json={"status": "shipped"}).status_code
        == 409
    )

    # A loose job is the order's only production; deleting it leaves nothing to wait for.
    assert client.post(f"{api}/jobs/{jid}/cancel").status_code == 200
    assert client.get(f"{api}/orders/{order['id']}").json()["releasable"] is True


def test_the_order_list_is_read_with_a_fixed_number_of_queries(s: Session) -> None:
    from sqlalchemy import event

    settings_svc.update(s, FARM)
    pid = add_printer(s)
    product = clip(s)

    def add_orders(n: int, start: int) -> None:
        for i in range(start, start + n):
            o = orders.create(
                s,
                orders.OrderInput(
                    reference=f"SO-{i}",
                    customer_name=f"Customer {i % 3}",
                    lines=[
                        orders.LineInput(30, product_id=product.id),
                        orders.LineInput(1, description="Delivery", unit_price=5.0),
                    ],
                ),
            )
            if i % 2 == 0:
                orders.release(s, o.id)

    def queries() -> int:
        s.flush()
        s.expire_all()
        seen: list[str] = []

        def count(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
            seen.append(statement)

        engine = s.get_bind()
        event.listen(engine, "before_cursor_execute", count)
        try:
            listed = orders.describe_all(s)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        # The list says what the single-order description says.
        for d in listed:
            assert d == orders.to_dict(s, orders.get(s, d["id"]))
        return len(seen)

    add_orders(4, 0)
    run_seq(s, [st(pid, Activity.PRINTING, "Cable clip"), st(pid, Activity.FINISHED, "Cable clip")])
    few = queries()
    add_orders(40, 4)
    many = queries()
    assert many == few, (few, many)
    assert many <= 12
