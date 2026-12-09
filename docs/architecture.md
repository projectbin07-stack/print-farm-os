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
 │  services/   printers · files · jobs · planning · inventory · orders · maintenance      │
 │              runs · analytics/reports · events · settings · registry                    │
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
`detail`.

## Reuse of the existing print tools

| Tool | Used for | How |
|---|---|---|
| [gcode-insight](https://github.com/projectbin07-stack/gcode-insight) v0.4.0 | analysing uploaded `.gcode` / `.gcode.3mf` (time, filament per tool, layers, sliced-for model); the shared printer/material registry | in-process library (`analyze_file`, `load_registry`) |
| [printfarm-planner](https://github.com/projectbin07-stack/printfarm-planner) v0.6.0 | production planning: greedy plan, local search, live starting state (busy / plate on bed / offline) | in-process library, declared API (`plan`, `improve`, `PrinterState`, `job_from_insight`) |
| [stl-doctor](https://github.com/projectbin07-stack/stl-doctor) v0.4.0 | checking uploaded `.stl` / model `.3mf` | its CLI entry point called in-process with `--json` |
| [print-forge](https://github.com/projectbin07-stack/print-forge) | generating batch plates whose `jobs.csv` and 3MF files can be uploaded | file hand-off |

All four share the registry vendored from gcode-insight (schema 2), so a printer model means the
same thing in every tool.

## Data

One SQLite database in the data directory (`%LOCALAPPDATA%\PrintFarmOS` on Windows), opened in WAL
mode with foreign keys on. Times are stored as UTC and returned as ISO 8601 with an offset.
Migrations are Alembic scripts in `db/migrations/versions`, applied automatically at start-up;
`tests/test_migrations.py` fails if the models and the migrations disagree.

| Table | Holds |
|---|---|
| `printers` | name, registry model, connection (host, port, serial), nozzle, AMS units; *not* the access code |
| `print_files` | uploads by SHA-256 (stored once), with the gcode-insight / stl-doctor analysis |
| `jobs` | queue entries: file or manual time + materials, copies, priority, due date, allowed models |
| `print_runs` | every print: printer, job, start/end, outcome, failure reason, filament, telemetry or manual, simulated flag |
| `spools` | filament stock and location (AMS slot, external holder, shelf) |
| `orders`, `customers` | customer orders whose jobs drive their status |
| `maintenance_tasks`, `maintenance_logs` | interval tasks (print hours and/or days) and the work done |
| `events` | the event log: connection changes, print start/finish/failure, errors, low spools, overdue maintenance |
| `settings` | farm settings (currency, costs, measured wattage, operator hours) |

Uploaded files live in `files/` under their hash. TLS pins live in `trust/`. Logs rotate in `logs/`.

## Simulator

`sim/` is a development tool, not a mock inside the app: each simulated printer is a real TLS MQTT
server on localhost that sends P1-style delta reports, accepts pause/resume/stop and announces
itself over SSDP. The production client code talks to it over real sockets, so the tests exercise
TLS, MQTT framing, authentication, certificate pinning, delta merging and command round trips.
Its reports carry `"simulated": true`; the status, the recorded runs, the reports and the UI all
say so. Simulator behaviour (timings, error codes) is synthetic and proves nothing about real
printers.
