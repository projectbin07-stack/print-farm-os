from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import inspect, select, text

from print_farm_os.db import Database, migrate
from print_farm_os.db.engine import current_revision, head_revision
from print_farm_os.db.models import Base, Job, Order, Printer, PrintRun


def test_migrations_match_models(db: Database) -> None:
    """A fresh database built by the migrations has exactly the tables and columns of the models."""
    insp = inspect(db.engine)
    tables = set(insp.get_table_names()) - {"alembic_version"}
    assert tables == set(Base.metadata.tables)
    for name, table in Base.metadata.tables.items():
        assert {c["name"] for c in insp.get_columns(name)} == {c.name for c in table.columns}, name
    assert current_revision(db) == head_revision(db) == "0002"


def test_migrate_is_idempotent(db: Database) -> None:
    migrate(db)
    migrate(db)


def _v010_database(path: Path) -> Database:
    """A database as Print Farm OS 0.1.0 left it (schema 0001), with rows in every table the
    0002 migration touches. Rows go in as SQL: the models already describe the newer schema."""
    d = Database(f"sqlite:///{path.as_posix()}")
    migrate(d, "0001")
    now = "2026-12-09 10:00:00.000000"
    with d.engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO printers (id, name, model_key, connection_kind, has_access_code, "
                "nozzle_mm, ams_units, enabled, base_print_hours, notes, created_at) VALUES "
                "(1, 'P1S-1', 'p1s', 'manual', 0, 0.4, 1, 1, 0, '', :now), "
                "(2, 'A1-1', 'a1', 'manual', 0, 0.4, 0, 1, 0, '', :now)"
            ),
            {"now": now},
        )
        c.execute(
            text(
                "INSERT INTO orders (id, reference, status, price, notes, created_at) "
                "VALUES (1, 'SO-1', 'in_production', 120.0, 'keep me', :now)"
            ),
            {"now": now},
        )
        c.execute(
            text(
                "INSERT INTO jobs (id, name, order_id, copies, copies_done, priority, status, "
                "print_time_min, filament_g, materials, printer_models, notes, created_at) "
                "VALUES (1, 'clip', 1, 4, 1, 0, 'printing', 30, 12.5, '[\"PLA\"]', '[]', '', :now)"
            ),
            {"now": now},
        )
        c.execute(
            text(
                "INSERT INTO print_runs (id, printer_id, job_id, task_name, started_at, outcome, "
                "failure_reason, source, simulated, errors) "
                "VALUES (1, 1, 1, 'clip', :now, 'running', '', 'telemetry', 0, '[]')"
            ),
            {"now": now},
        )
    return d


def test_upgrade_from_0_1_0_keeps_data_and_backs_up(tmp_path: Path) -> None:
    d = _v010_database(tmp_path / "printfarm.db")
    try:
        assert current_revision(d) == "0001"
        backups = tmp_path / "backups"
        migrate(d, backup_dir=backups)
        assert current_revision(d) == "0002"

        with d.session() as s:
            order = s.scalars(select(Order)).one()
            assert (order.reference, order.status, order.price, order.notes) == (
                "SO-1",
                "in_production",
                120.0,
                "keep me",
            )
            assert order.lines == [] and order.tax_pct is None and order.valid_until is None
            job = s.scalars(select(Job)).one()
            assert (job.copies, job.copies_done, job.filament_g) == (4, 1, 12.5)
            assert job.parts_per_plate == 1 and job.order_line_id is None
            # The run still points at its job: no table was rebuilt under foreign keys.
            assert s.scalars(select(PrintRun)).one().job_id == job.id
            clear = {p.name: p.bed_clear for p in s.scalars(select(Printer))}
            # A printer with print history has not had its plate confirmed as removed.
            assert clear == {"P1S-1": False, "A1-1": True}
        with d.engine.connect() as c:
            assert c.execute(text("PRAGMA foreign_key_check")).fetchall() == []
            assert c.execute(text("PRAGMA integrity_check")).scalar() == "ok"

        # The pre-migration snapshot is a complete 0.1.0 database.
        (saved,) = list(backups.glob("before-migration-0001-*.db"))
        con = sqlite3.connect(saved)
        try:
            assert con.execute("SELECT version_num FROM alembic_version").fetchone() == ("0001",)
            assert con.execute("SELECT reference FROM orders").fetchone() == ("SO-1",)
            columns = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
            assert "parts_per_plate" not in columns
        finally:
            con.close()

        # Nothing to migrate: no further backup is written.
        migrate(d, backup_dir=backups)
        assert len(list(backups.glob("*.db"))) == 1
    finally:
        d.dispose()


def test_new_database_is_not_backed_up(tmp_path: Path) -> None:
    d = Database(f"sqlite:///{(tmp_path / 'new.db').as_posix()}")
    try:
        migrate(d, backup_dir=tmp_path / "backups")
        assert not (tmp_path / "backups").exists()
    finally:
        d.dispose()


def test_schema_does_not_downgrade(tmp_path: Path) -> None:
    from alembic import command

    from print_farm_os.db.engine import _alembic_config

    d = Database(f"sqlite:///{(tmp_path / 'x.db').as_posix()}")
    try:
        migrate(d)
        cfg = _alembic_config(d.url)
        with d.engine.begin() as conn:
            cfg.attributes["connection"] = conn
            with pytest.raises(NotImplementedError, match="restore the backup"):
                command.downgrade(cfg, "0001")
    finally:
        d.dispose()
