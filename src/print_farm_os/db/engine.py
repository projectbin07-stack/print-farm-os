from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

log = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).parent / "migrations"
KEEP_MIGRATION_BACKUPS = 5


def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    # WAL lets the API read while the live recorder writes; foreign keys are off by default.
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.engine: Engine = create_engine(
            url, connect_args={"check_same_thread": False}, future=True
        )
        event.listen(self.engine, "connect", _sqlite_pragmas)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self._sessions()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def dispose(self) -> None:
        self.engine.dispose()


def _alembic_config(url: str) -> Any:
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def head_revision(db: Database) -> str | None:
    """The newest schema revision this version of the code knows."""
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config(db.url)).get_current_head()


def snapshot(db_path: Path, dest: Path) -> None:
    """Write a consistent copy of a live SQLite database (including its WAL) to ``dest``."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(db_path)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def _backup_before_migration(db: Database, backup_dir: Path, current: str) -> Path | None:
    name = db.engine.url.database
    if not name or name == ":memory:" or not Path(name).exists():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = backup_dir / f"before-migration-{current}-{stamp}.db"
    snapshot(Path(name), dest)
    old = sorted(backup_dir.glob("before-migration-*.db"))
    for stale in old[:-KEEP_MIGRATION_BACKUPS]:
        stale.unlink(missing_ok=True)
    return dest


def migrate(db: Database, revision: str = "head", *, backup_dir: Path | None = None) -> None:
    """Bring the database schema up to ``revision`` (default: the newest).

    When an existing database is about to change revision and ``backup_dir`` is given, a
    snapshot of it is written there first. Migrations only go forward; that copy is the way
    back.
    """
    from alembic import command

    cfg = _alembic_config(db.url)
    current = current_revision(db)
    target = head_revision(db) if revision == "head" else revision
    if backup_dir is not None and current is not None and current != target:
        saved = _backup_before_migration(db, backup_dir, current)
        if saved is not None:
            log.info("schema %s -> %s: database backed up to %s", current, target, saved)
    with db.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)
    log.info("database at %s is at revision %s", db.url, target)


def current_revision(db: Database) -> str | None:
    from alembic.runtime.migration import MigrationContext

    with db.engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()
