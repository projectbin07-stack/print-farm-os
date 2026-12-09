# Contributing

## Setup

```bash
python -m venv .venv && .venv/Scripts/activate   # Windows; on Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
cd frontend && npm ci && cd ..
```

## Run against simulated printers

```bash
print-farm-os demo --port 8788          # backend + four simulated printers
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
- Never present simulated data as real. Anything that comes from `sim/` stays labelled.
- Protocol facts need a source in `docs/bambu-protocol.md`, marked official or community.
- Access codes never go into the database, the logs or an API response.
