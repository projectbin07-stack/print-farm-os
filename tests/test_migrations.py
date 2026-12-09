from __future__ import annotations

from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from print_farm_os.db import Database, migrate
from print_farm_os.db.engine import MIGRATIONS, current_revision
from print_farm_os.db.models import Base


def test_migrations_build_the_models_schema(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    migrate(db)
    heads = sorted(p.name.split("_")[0] for p in (MIGRATIONS / "versions").glob("*.py"))
    assert current_revision(db) == heads[-1]
    with db.engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"models and migrations differ: {diff}"
    migrate(db)  # idempotent
    db.dispose()
