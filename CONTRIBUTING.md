# Contributing

## Setup

```bash
python -m venv .venv && .venv/Scripts/activate   # Windows; on Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
cd frontend && npm ci && cd ..
```

## Run against simulated printers

```bash
print-farm-os demo --port 8788          # backend + four simulated printers and a simulated operator
cd frontend && npm run dev              # UI with hot reload on http://localhost:5173
```

## Checks (CI runs all of these)

```bash
ruff check . && ruff format --check . && mypy && pytest --cov
cd frontend && npm run typecheck && npm test && npm run build
python scripts/export_openapi.py        # after changing the API; commit docs/openapi.json
```

## Rules

- Schema changes need an Alembic migration in `src/print_farm_os/db/migrations/versions`;
  `tests/test_migrations.py` fails otherwise.
- Migrations only add tables and columns (`ALTER TABLE ... ADD COLUMN`). Do not use Alembic's
  batch mode: with foreign keys on, SQLite's table rebuild fires `ON DELETE` actions in other
  tables and would, for example, detach every recorded print from its job. Never edit a
  migration that has shipped in a release.
- Money comes from `services/costing.py` only. A cost is `None` when a figure it needs is
  unknown; it is never estimated from a default for a printer model.
- Never present simulated data as real. Anything that comes from `sim/` stays labelled.
- Protocol facts need a source in `docs/bambu-protocol.md`, marked official or community.
- Access codes never go into the database, the logs or an API response.
