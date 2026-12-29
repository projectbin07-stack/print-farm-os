# Architecture

Print Farm OS is one local process: a Python server that talks to the printers on the LAN, keeps
everything in a SQLite file, and serves a browser interface on `127.0.0.1`. No cloud account and
no internet connection are needed for anything it does.

```
 Browser (React SPA)  ── REST /api/v1 ──┐
        ▲                                │
        └──── WebSocket /api/v1/ws ──────┤
                                         ▼
 ┌──────────────────────────── print-farm-os (FastAPI, uvicorn) ───────────────────────────┐
 │  api/        routes, request schemas, error mapping, Host/token checks                  │
 │  services/   printers · files · jobs · planning · tasks · inventory · maintenance       │
 │              products · costing · orders · documents · runs · analytics/reports         │
 │              events · settings · backup · registry                                      │
 │  live/       hub ── recorder        status model         trust (TLS pinning)            │
 │                │                                                                         │
 │              bambu/ client (paho-mqtt, one thread per printer) · protocol · discovery   │
 │  db/         SQLAlchemy models · Alembic migrations · SQLite (WAL)                       │
 └─────────────────────────────────────────────────────────────────────────────────────────┘
        │ TLS MQTT 8883 (community protocol)          │ UDP 2021 SSDP (listen only)
        ▼                                             ▼
   Bambu printers  ·  or  ·  sim/ (TLS MQTT server + printer model, for development)
```

## Layers

**`live/status.py`** defines `PrinterStatus`, the protocol-independent view of a printer. Every
telemetry field is optional; `None` means "not reported", never a default number.

**`live/bambu/`** is the only code that knows the Bambu protocol. `protocol.py` is pure functions:
merging P1-style delta reports into a cached state, and mapping that state to `PrinterStatus`.
`client.py` runs one MQTT connection per printer on its own thread with reconnect backoff, a
staleness watchdog and rate-limited `pushall`. A second vendor would add a sibling package that
produces the same `PrinterStatus`.

**`live/hub.py`** owns the connections. Status callbacks arrive on connection threads and are moved
onto the asyncio loop. Changes to the fields that matter (link, activity, task, errors, AMS) go to
the recorder; everything is broadcast to WebSocket clients, with temperature-only updates
throttled to 2 Hz.

**`live/recorder.py`** turns transitions into records: it opens a print run when a printer starts,
matches it to a queued job by the printer's reported task name, closes it as success / failed /
cancelled / unknown, advances the job's copy count, moves the order forward, charges filament to
the spool in the active slot, syncs spool weights from AMS percentages and writes events. It is a
plain function of (previous status, new status, database), which is why it is tested by feeding
status sequences.

**`services/`** holds the business rules and validation, independent of HTTP. Routes call
services; services raise `ServiceError` subclasses that the API maps to 400/404/409 with a readable
`detail`. Three of them carry the production workflow:

- **`tasks.py`** builds the operator's work list from the live statuses, the bed states and a
  greedy plan of the queue: printers that need attention, plates to clear, the next print for
  each free printer with the spools to load, maintenance that is due, and jobs nothing can take.
- **`costing.py`** is the one place that turns a plate into money: material at the farm's own
  spool prices, electricity from the measured wattage, machine time, labour for the plate change
  and a failure allowance. It returns `None` rather than a guess when a figure is unknown.
  Products, orders and the analytics all use it, so a cost means the same thing everywhere.
- **`orders.py`** holds quotes and orders with their lines, totals and tax, and releases an
  order to the queue (plates = quantity over parts per plate, rounded up). **`documents.py`**
  renders the customer-facing quote or order confirmation as one self-contained HTML page.

**`lock.py`** allows one server per data directory: a second start says where the first one is
running instead of opening the same database twice.

## Reuse of the existing print tools

| Tool | Used for | How |
|---|---|---|
| [gcode-insight](https://github.com/projectbin07-stack/gcode-insight) v0.4.0 | analysing uploaded `.gcode` / `.gcode.3mf` (time, filament per tool, layers, sliced-for model); the shared printer/material registry | in-process library (`analyze_file`, `load_registry`) |
| [printfarm-planner](https://github.com/projectbin07-stack/printfarm-planner) v0.6.1 | production planning: greedy plan, local search, live starting state (busy / plate on bed / offline) | in-process library, declared API (`plan`, `improve`, `PrinterState`, `job_from_insight`) |
| [stl-doctor](https://github.com/projectbin07-stack/stl-doctor) v0.4.0 | checking uploaded `.stl` / model `.3mf` | its CLI entry point called in-process with `--json` |
| [print-forge](https://github.com/projectbin07-stack/print-forge) | generating batch plates whose `jobs.csv` and 3MF files can be uploaded | file hand-off |

All four share the registry vendored from gcode-insight (schema 2), so a printer model means the
same thing in every tool.

## Data

One SQLite database in the data directory (`%LOCALAPPDATA%\PrintFarmOS` on Windows), opened in WAL
mode with foreign keys on. Times are stored as UTC and returned as ISO 8601 with an offset.
Migrations are Alembic scripts in `db/migrations/versions`, applied automatically at start-up;
`tests/test_migrations.py` fails if the models and the migrations disagree, and upgrades a
database built with the 0.1.0 schema to check that its rows survive.

Before a migration changes an existing database, a snapshot is written to `backups/` (the last
five are kept). Migrations only add tables and columns: with foreign keys on, SQLite's
"rebuild the table" path would fire `ON DELETE` actions of other tables, so it is not used, and
there are no downgrades. Going back means restoring the snapshot
(`print-farm-os restore`).

| Table | Holds |
|---|---|
| `printers` | name, registry model, connection (host, port, serial), nozzle, AMS units, whether the bed is clear; *not* the access code |
| `print_files` | uploads by SHA-256 (stored once), with the gcode-insight / stl-doctor analysis and whether a plate preview was found |
| `jobs` | queue entries: file or manual time + materials, copies, priority, due date, allowed models, the order line they produce and the parts per plate |
| `products` | the catalogue: sliced file or manual plate figures, parts per plate, price per part |
| `print_runs` | every print: printer, job, start/end, outcome, failure reason, filament, telemetry or manual, simulated flag |
| `spools` | filament stock and location (AMS slot, external holder, shelf) |
| `orders`, `order_lines`, `customers` | quotes and orders, their lines (a product and a quantity, or a free-text charge), tax rate and validity; their jobs drive their status |
| `maintenance_tasks`, `maintenance_logs` | interval tasks (print hours and/or days) and the work done |
| `events` | the event log: connection changes, print start/finish/failure, errors, low spools, overdue maintenance |
| `settings` | farm settings (currency, costs, measured wattage, operator hours) |

Uploaded files live in `files/` under their hash, with the plate preview that the slicer put
into a `.3mf` or `.gcode` (when there is one) in `files/thumbs/`. TLS pins live in `trust/`,
snapshots in `backups/`. Logs rotate in `logs/`.

## Performance

`scripts/benchmark.py` builds a throw-away farm and times the services behind the requests the
interface makes most often. These figures are from one run on a desktop PC (Ryzen 5 3600,
Windows 11, Python 3.11); they depend on the machine, so compare runs on one machine only.

| Request | 6 printers, 30 orders, 287 plates queued | 12 printers, 120 orders, 1,387 plates queued |
|---|---|---|
| Work list (`GET /tasks`, polled) | 49 ms | 250 ms |
| Order list (`GET /orders`) | 14 ms | 48 ms |
| Catalogue (`GET /products`) | 1 ms | 3 ms |
| One order (`GET /orders/{id}`) | 3 ms | 3 ms |
| Whole plan, greedy only (`POST /plan`, `iterations: 0`) | 0.06 s | 1.1 s |
| Order forecast (`GET /orders/{id}/forecast`, on demand) | 0.06 s | 1.1 s |
| Whole plan with search (`POST /plan`, defaults) | 5.1 s | 6.5 s |

The work list plans only what can start now (at most one plate per job and printer), which is
why it stays fast while the whole plan grows with the queue; nearly all of its time is that
small plan. The plan's search simulates the whole queue for every candidate, so it runs
against a time limit (5 s by default) rather than to a fixed number of iterations: with 300
iterations and no limit, the 1,387-plate plan took minutes. The order list loads what every
order's description needs (lines, products, jobs, files, prints) in a fixed number of queries,
whatever the number of orders.

An order forecast is one greedy plan of the whole queue, so it costs what that plan costs. That
is why it is asked for with a button on the order page, and why the polled work list does not
warn about late deliveries: the Plan page's delivery forecast does.

## Simulator

`sim/` is a development tool, not a mock inside the app: each simulated printer is a real TLS MQTT
server on localhost that sends P1-style delta reports, accepts pause/resume/stop and announces
itself over SSDP. The production client code talks to it over real sockets, so the tests exercise
TLS, MQTT framing, authentication, certificate pinning, delta merging and command round trips.
Its reports carry `"simulated": true`; the status, the recorded runs, the reports and the UI all
say so. Simulator behaviour (timings, error codes) is synthetic and proves nothing about real
printers.

`demo.py` builds the demo on top of it: four simulated printers, a small catalogue, two orders
and a quote, and a **simulated operator** that does what the work list says. It takes each
finished plate off after a while (or at once when someone confirms the plate in the app), then
starts the print the plan gives that printer. When the queue runs dry a new demo order arrives.
The printers never start a print by themselves, which is how it is on a real farm.
