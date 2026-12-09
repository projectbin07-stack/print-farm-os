from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from print_farm_os.db import Database, migrate
from print_farm_os.secrets import MemorySecretStore
from print_farm_os.services import printers

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    d = Database(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    migrate(d)
    yield d
    d.dispose()


@pytest.fixture
def s(db: Database) -> Iterator[Session]:
    with db.session() as session:
        yield session


@pytest.fixture
def secrets() -> MemorySecretStore:
    return MemorySecretStore()


def add_printer(s: Session, secrets: MemorySecretStore | None = None, **kw: object) -> int:
    data = {"name": "P1S-1", "model_key": "p1s", "ams_units": 1}
    data.update(kw)
    p = printers.create(s, secrets or MemorySecretStore(), printers.PrinterInput(**data))  # type: ignore[arg-type]
    s.flush()
    return p.id
