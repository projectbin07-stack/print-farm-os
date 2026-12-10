"""Validation and business rules of the domain services."""

from __future__ import annotations

import io
import struct
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from print_farm_os.db import Database
from print_farm_os.db.models import Printer, PrintRun
from print_farm_os.secrets import MemorySecretStore, printer_secret_key
from print_farm_os.services import (
    Conflict,
    NotFound,
    ServiceError,
    inventory,
    maintenance,
    orders,
    printers,
    runs,
)
from print_farm_os.services import files as file_svc
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import settings as settings_svc

from .conftest import T0, add_printer

FIXTURES = Path(__file__).parent / "fixtures"


# -- printers -----------------------------------------------------------------------------------


def lan(**kw: object) -> printers.PrinterInput:
    data = {
        "name": "P1S-1",
        "model_key": "P1S",
        "connection_kind": "bambu-lan",
        "host": "192.168.1.50",
        "serial": "01P00A000000001",
        "access_code": "12345678",
        "ams_units": 1,
    }
    data.update(kw)
    return printers.PrinterInput(**data)  # type: ignore[arg-type]


def test_access_code_goes_to_the_secret_store_never_the_database(
    s: Session, db: Database, secrets: MemorySecretStore
) -> None:
    p = printers.create(s, secrets, lan())
    s.flush()
    assert p.model_key == "p1s"  # alias resolved through the registry
    assert p.has_access_code
    assert secrets.get(printer_secret_key(p.id)) == "12345678"
    dump = "\n".join(str(r) for r in s.execute(text("SELECT * FROM printers")))
    assert "12345678" not in dump
    assert "12345678" not in str(printers.to_dict(p))


def test_access_code_kept_replaced_or_removed(s: Session, secrets: MemorySecretStore) -> None:
    p = printers.create(s, secrets, lan())
    printers.update(s, secrets, p.id, lan(access_code=None))
    assert secrets.get(printer_secret_key(p.id)) == "12345678"
    printers.update(s, secrets, p.id, lan(access_code="abcd9999"))
    assert secrets.get(printer_secret_key(p.id)) == "abcd9999"
    printers.update(s, secrets, p.id, lan(access_code=""))
    assert secrets.get(printer_secret_key(p.id)) is None and not p.has_access_code
    printers.delete(s, secrets, p.id)
    s.flush()
    assert s.get(Printer, p.id) is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"model_key": "ender-3"}, "unknown printer model"),
        ({"host": None}, "host"),
        ({"serial": "x!"}, "serial"),
        ({"nozzle_mm": 0.5}, "takes 0.2, 0.4, 0.6, 0.8 mm nozzles"),
        ({"ams_units": 9}, "supports 0-4 AMS units"),
        ({"access_code": "has space"}, "access code"),
        ({"port": 70000}, "port"),
    ],
)
def test_printer_validation(
    s: Session, secrets: MemorySecretStore, change: dict, message: str
) -> None:
    with pytest.raises(ServiceError, match=message):
        printers.create(s, secrets, lan(**change))


def test_a1_mini_limits_come_from_the_registry(s: Session, secrets: MemorySecretStore) -> None:
    # With the A Series AMS Hub an A1 mini takes up to four AMS units (registry, sourced).
    printers.create(s, secrets, lan(model_key="a1-mini", ams_units=4))
    with pytest.raises(ServiceError, match="A1 mini supports 0-4 AMS units"):
        printers.create(
            s, secrets, lan(name="m2", serial="0309DA000000002", model_key="a1-mini", ams_units=5)
        )


def test_duplicate_name_and_serial(s: Session, secrets: MemorySecretStore) -> None:
    printers.create(s, secrets, lan())
    with pytest.raises(Conflict, match="named"):
        printers.create(s, secrets, lan(name="p1s-1", serial="01P00A000000002"))
    with pytest.raises(Conflict, match="serial"):
        printers.create(s, secrets, lan(name="Other"))


def test_print_hours_include_base_and_running(s: Session) -> None:
    pid = add_printer(s, base_print_hours=100.0)
    s.add(
        PrintRun(printer_id=pid, started_at=T0, ended_at=T0 + timedelta(hours=2), outcome="success")
    )
    s.add(PrintRun(printer_id=pid, started_at=T0 + timedelta(hours=3), outcome="running"))
    s.flush()
    assert printers.print_hours(s, pid, now=T0 + timedelta(hours=4)) == pytest.approx(103.0)


# -- files --------------------------------------------------------------------------------------


def test_sliced_3mf_is_analysed_with_gcode_insight(s: Session, tmp_path: Path) -> None:
    data = (FIXTURES / "p1s-two-colour.gcode.3mf").read_bytes()
    pf, created = file_svc.store(s, tmp_path, "p1s-two-colour.gcode.3mf", io.BytesIO(data))
    assert created and pf.kind == "gcode.3mf" and pf.analysis_error is None
    assert pf.printer_model == "p1s"
    assert pf.print_time_s and pf.print_time_s > 60
    summary = file_svc.summary(pf)
    assert len(summary["materials"]) == 2 and summary["tool"].startswith("gcode-insight 0.4")
    assert "layers" not in pf.analysis  # per-layer data is not kept in the database
    job = job_svc.create(s, job_svc.JobInput(name="two", file_id=pf.id))
    mats = job_svc.to_dict(job)["file_materials"]
    assert len(mats) == 2 and all(m.count(":#") == 1 for m in mats)
    again, created = file_svc.store(s, tmp_path, "renamed.gcode.3mf", io.BytesIO(data))
    assert not created and again.id == pf.id


def test_plain_gcode(s: Session, tmp_path: Path) -> None:
    data = (FIXTURES / "bambu_cube.gcode").read_bytes()
    pf, _ = file_svc.store(s, tmp_path, "../../evil/bambu cube.gcode", io.BytesIO(data))
    assert pf.filename == "bambu cube.gcode"  # path components dropped
    assert pf.kind == "gcode" and pf.analysis_error is None and pf.filament_g


def _cube_stl(size: float = 20.0) -> bytes:
    v = [(x, y, z) for x in (0, size) for y in (0, size) for z in (0, size)]
    faces = [
        (0, 2, 1),
        (1, 2, 3),
        (4, 5, 6),
        (5, 7, 6),
        (0, 1, 4),
        (1, 5, 4),
        (2, 6, 3),
        (3, 6, 7),
        (0, 4, 2),
        (2, 4, 6),
        (1, 3, 5),
        (3, 7, 5),
    ]
    out = bytearray(b"cube".ljust(80, b" ") + struct.pack("<I", len(faces)))
    for f in faces:
        out += struct.pack("<3f", 0, 0, 0)
        for i in f:
            out += struct.pack("<3f", *v[i])
        out += b"\0\0"
    return bytes(out)


def test_stl_is_checked_with_stl_doctor(s: Session, tmp_path: Path) -> None:
    pf, _ = file_svc.store(s, tmp_path, "cube.stl", io.BytesIO(_cube_stl()))
    assert pf.kind == "stl" and pf.analysis_error is None, pf.analysis_error
    assert pf.analysis and pf.analysis["tool"].startswith("stl-doctor 0.4")
    assert file_svc.summary(pf)["verdict"] is not None


def test_bad_uploads(s: Session, tmp_path: Path) -> None:
    with pytest.raises(ServiceError, match="supported files"):
        file_svc.store(s, tmp_path, "model.obj", io.BytesIO(b"v 0 0 0"))
    with pytest.raises(ServiceError, match="empty"):
        file_svc.store(s, tmp_path, "x.gcode", io.BytesIO(b""))
    with pytest.raises(ServiceError, match="not a valid archive"):
        file_svc.store(s, tmp_path, "x.3mf", io.BytesIO(b"not a zip"))
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".upload-")]


def test_file_used_by_an_active_job_cannot_be_deleted(s: Session, tmp_path: Path) -> None:
    pf, _ = file_svc.store(
        s, tmp_path, "c.gcode", io.BytesIO((FIXTURES / "bambu_cube.gcode").read_bytes())
    )
    job_svc.create(s, job_svc.JobInput(name="c", file_id=pf.id))
    with pytest.raises(Conflict):
        file_svc.delete(s, tmp_path, pf.id)


# -- jobs ---------------------------------------------------------------------------------------


def test_job_validation(s: Session) -> None:
    with pytest.raises(ServiceError, match="needs a file or a print time"):
        job_svc.create(s, job_svc.JobInput(name="x"))
    with pytest.raises(ServiceError, match="material"):
        job_svc.create(s, job_svc.JobInput(name="x", print_time_min=5, materials=["PLA:red"]))
    with pytest.raises(ServiceError, match="timezone"):
        job_svc.create(
            s, job_svc.JobInput(name="x", print_time_min=5, due_at=T0.replace(tzinfo=None))
        )
    with pytest.raises(NotFound):
        job_svc.create(s, job_svc.JobInput(name="x", file_id=99))
    j = job_svc.create(s, job_svc.JobInput(name="x", print_time_min=5, printer_models=["A1 mini"]))
    assert j.printer_models == ["a1-mini"]


def test_queue_order_priority_then_due(s: Session) -> None:
    a = job_svc.create(
        s, job_svc.JobInput(name="a", print_time_min=5, due_at=T0 + timedelta(days=2))
    )
    b = job_svc.create(
        s, job_svc.JobInput(name="b", print_time_min=5, due_at=T0 + timedelta(days=1))
    )
    c = job_svc.create(s, job_svc.JobInput(name="c", print_time_min=5, priority=5))
    d = job_svc.create(s, job_svc.JobInput(name="d", print_time_min=5))
    assert [j.id for j in job_svc.list_all(s)] == [c.id, b.id, a.id, d.id]


def test_cancel_and_delete_rules(s: Session) -> None:
    j = job_svc.create(s, job_svc.JobInput(name="a", print_time_min=5))
    j.status = "printing"
    with pytest.raises(Conflict):
        job_svc.delete(s, j.id)
    job_svc.cancel(s, j.id)
    with pytest.raises(Conflict):
        job_svc.cancel(s, j.id)
    job_svc.delete(s, j.id)


# -- inventory ----------------------------------------------------------------------------------


def test_spool_material_resolves_through_the_registry(s: Session) -> None:
    sp = inventory.create(s, inventory.SpoolInput(material="PLA Silk", color_hex="#aabbcc"))
    assert (sp.material, sp.variant, sp.color_hex) == ("PLA", "PLA Silk", "#AABBCC")
    with pytest.raises(ServiceError, match="unknown material"):
        inventory.create(s, inventory.SpoolInput(material="Unobtainium"))
    with pytest.raises(ServiceError, match="remaining_g"):
        inventory.create(s, inventory.SpoolInput(material="PLA", remaining_g=2000))


def test_spool_slots(s: Session) -> None:
    pid = add_printer(s, ams_units=1)
    a = inventory.create(s, inventory.SpoolInput(material="PLA"))
    b = inventory.create(s, inventory.SpoolInput(material="PETG"))
    inventory.assign(s, a.id, pid, 0, 3)
    with pytest.raises(Conflict, match="holds spool"):
        inventory.assign(s, b.id, pid, 0, 3)
    with pytest.raises(ServiceError, match="1 AMS unit"):
        inventory.assign(s, b.id, pid, 1, 0)
    inventory.assign(s, b.id, pid, -1, 0)  # external holder
    assert inventory.in_slot(s, pid, -1, 0) is b
    inventory.assign(s, a.id, None, None, None)
    assert inventory.in_slot(s, pid, 0, 3) is None
    stock = inventory.stock_by_material(s)
    assert {r["material"] for r in stock} == {"PLA", "PETG"}


# -- orders -------------------------------------------------------------------------------------


def test_order_follows_its_jobs(s: Session) -> None:
    o = orders.create(
        s, orders.OrderInput(reference="SO-1", customer_name="Acme", due_at=T0 + timedelta(days=3))
    )
    j = job_svc.create(s, job_svc.JobInput(name="part", print_time_min=5, copies=2, order_id=o.id))
    s.refresh(o)
    j.copies_done = 1
    orders.refresh_status(s, o)
    assert o.status == "in_production"
    j.copies_done = 2
    orders.refresh_status(s, o)
    assert o.status == "ready"
    orders.set_status(s, o.id, "shipped")
    j.copies_done = 0
    orders.refresh_status(s, o)
    assert o.status == "shipped"  # never moved backwards
    assert orders.to_dict(s, o)["customer_name"] == "Acme"
    with pytest.raises(Conflict):
        orders.create(s, orders.OrderInput(reference="SO-1"))


# -- maintenance --------------------------------------------------------------------------------


def test_maintenance_due_by_hours_and_days(s: Session) -> None:
    pid = add_printer(s, base_print_hours=500.0)
    t = maintenance.create_task(
        s,
        maintenance.TaskInput(
            printer_id=pid, title="Lubricate rods", interval_hours=10, interval_days=30
        ),
    )
    now = t.created_at
    # Base hours before the task existed do not count towards it.
    assert maintenance.status_of(s, t, now)["state"] == "ok"
    s.add(
        PrintRun(
            printer_id=pid, started_at=now, ended_at=now + timedelta(hours=9), outcome="success"
        )
    )
    s.flush()
    row = maintenance.status_of(s, t, now + timedelta(hours=9))
    assert row["state"] == "due_soon" and row["hours_since"] == pytest.approx(9.0)
    assert maintenance.status_of(s, t, now + timedelta(days=31))["state"] == "overdue"
    due = maintenance.check_due(s, now + timedelta(days=31))
    assert len(due) == 1
    assert maintenance.check_due(s, now + timedelta(days=32)) == []  # warned once
    maintenance.complete(s, t.id, now=now + timedelta(days=32))
    assert maintenance.status_of(s, t, now + timedelta(days=32))["state"] == "ok"


def test_maintenance_needs_an_interval(s: Session) -> None:
    pid = add_printer(s)
    with pytest.raises(ServiceError, match="interval"):
        maintenance.create_task(s, maintenance.TaskInput(printer_id=pid, title="x"))


# -- runs ---------------------------------------------------------------------------------------


def test_manual_run_and_correction_keep_job_counts_right(s: Session) -> None:
    pid = add_printer(s)
    j = job_svc.create(s, job_svc.JobInput(name="a", print_time_min=60, copies=1))
    r = runs.add_manual(
        s,
        printer_id=pid,
        job_id=j.id,
        task_name="",
        started_at=T0,
        ended_at=T0 + timedelta(hours=1),
        outcome="success",
        failure_reason="",
        filament_g=12.0,
    )
    assert j.status == "done" and r.source == "manual" and r.task_name == "a"
    runs.patch(s, r.id, outcome="failed", failure_reason="spaghetti", filament_g=None, job_id=None)
    assert j.copies_done == 0 and j.status == "queued" and r.failure_reason == "spaghetti"
    with pytest.raises(ServiceError, match="after"):
        runs.add_manual(
            s,
            printer_id=pid,
            job_id=None,
            task_name="x",
            started_at=T0,
            ended_at=T0,
            outcome="success",
            failure_reason="",
            filament_g=None,
        )


# -- settings -----------------------------------------------------------------------------------


def test_settings_validation(s: Session) -> None:
    fs = settings_svc.update(s, {"currency": "INR", "operator_hours": {"mon-fri": "08:00-18:00"}})
    assert settings_svc.get(s).currency == "INR" and fs.operator_hours == {"mon-fri": "08:00-18:00"}
    with pytest.raises(ServiceError, match="unknown settings"):
        settings_svc.update(s, {"colour": 1})
    with pytest.raises(ServiceError, match="operator_hours"):
        settings_svc.update(s, {"operator_hours": "weekdays"})
    with pytest.raises(ServiceError, match="printer_watts must be between"):
        settings_svc.update(s, {"printer_watts": -5})
    assert s.scalar(select(PrintRun)) is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"margin_pct": 96}, "margin_pct must be between 0 and 95"),
        ({"tax_pct": "18"}, "tax_pct must be a number"),
        ({"failure_allowance_pct": True}, "failure_allowance_pct must be a number"),
        ({"quote_valid_days": 0}, "quote_valid_days must be between 1 and 365"),
        ({"quote_valid_days": 7.5}, "whole number"),
        ({"webhook_format": "teams"}, "webhook_format must be one of"),
        ({"notify_min_level": "debug"}, "notify_min_level must be one of"),
        ({"notify_kinds": "print.finished"}, "notify_kinds must be a list"),
        ({"notify_kinds": ["Print Finished!"]}, "is not an event kind"),
        ({"webhook_url": "ftp://x"}, "must start with http"),
        ({"business_name": "x" * 200}, "longer than 128"),
        ({"currency": "  "}, "currency cannot be empty"),
    ],
)
def test_settings_reject_bad_values(s: Session, change: dict[str, object], message: str) -> None:
    with pytest.raises(ServiceError, match=message):
        settings_svc.update(s, change)
    assert settings_svc.get(s) == settings_svc.FarmSettings()  # nothing was saved


def test_new_settings_round_trip_and_ignore_unknown_stored_keys(s: Session) -> None:
    from print_farm_os.db.models import Setting

    settings_svc.update(
        s,
        {
            "webhook_format": "discord",
            "notify_min_level": "error",
            "notify_kinds": ["print.finished", "order.status"],
            "margin_pct": 55,
            "tax_pct": 18,
            "tax_label": "GST",
            "business_name": "Example Prints",
            "quote_valid_days": 30,
        },
    )
    s.flush()
    fs = settings_svc.get(s)
    assert (fs.webhook_format, fs.notify_kinds, fs.tax_label) == (
        "discord",
        ["print.finished", "order.status"],
        "GST",
    )
    # A row written by a newer version (extra key) still loads.
    row = s.scalars(select(Setting)).one()
    row.value = {**row.value, "from_the_future": 1}
    s.flush()
    assert settings_svc.get(s).margin_pct == 55


def test_events_always_carry_a_timestamp(s: Session) -> None:
    from print_farm_os.services import events

    seen = []
    events.listeners.append(seen.append)
    try:
        events.record(s, "x.test", "hello")
    finally:
        events.listeners.remove(seen.append)
    assert seen[0].ts is not None and seen[0].ts.tzinfo is not None
