# Print Farm OS

Local-first management for a fleet of FDM 3D printers. It shows live printer status, keeps the
job queue, plans production across the fleet, tracks filament and AMS slots, records every print
and failure, and handles maintenance, orders and cost reports. It runs on one PC on the printers'
network and needs no cloud account or internet connection.

![Dashboard with four simulated printers](docs/screenshots/dashboard.png)

*The screenshots show the built-in simulator, and every simulated printer is labelled as such in
the interface.*

> **Hardware status:** the Bambu Lab LAN integration has been tested only against the bundled
> simulator, which speaks the community-documented protocol over real TLS/MQTT sockets. It has
> **not yet been validated on a real P1S, A1 or A1 mini**. See
> [Hardware validation](#hardware-validation) before relying on it.

## What it does

| Area | What you get |
|---|---|
| **Live fleet** | Status, progress, layer, time left and ETA, nozzle and bed temperatures, AMS trays (material, colour, remaining %), and errors (print errors and HMS codes) for every printer, pushed to the browser over a WebSocket. Pause, resume and stop. |
| **Discovery** | Finds Bambu printers on the LAN from their SSDP announcements. It only listens and needs no credentials. |
| **Files** | Upload `.gcode`, `.gcode.3mf`, `.3mf` or `.stl`. Sliced files are analysed by [gcode-insight](https://github.com/projectbin07-stack/gcode-insight): print time, filament per tool, layers and the printer model they were sliced for. Meshes are checked by [stl-doctor](https://github.com/projectbin07-stack/stl-doctor). |
| **Queue** | Jobs with copies, priority, due dates, materials (`PLA:#161616`) and allowed printer models. Each running print is matched to its job by the name the printer reports, so copy counts advance by themselves. |
| **Planning** | One click runs [printfarm-planner](https://github.com/projectbin07-stack/printfarm-planner) against the live farm. Busy printers are booked until their reported end, plates waiting on the bed get cleared, offline printers are left out, and loaded AMS spools are considered. The result is shown as a Gantt chart, with the reasons for anything it cannot schedule. |
| **Inventory** | Spools with their weight, cost and location. A spool can be assigned to an AMS slot, in which case its weight follows the AMS-reported percentage, or is charged from the file's filament use when the AMS cannot estimate it. Low-stock warnings. |
| **Failures and history** | Every print is recorded as a run: telemetry or manual, success, failed, cancelled or unknown, with the reason, error codes and filament used. An operator can correct a run. |
| **Maintenance** | Tasks due by print hours and/or days, with a log of the work done and part costs. Overdue tasks raise events. |
| **Orders** | Orders with customers and due dates. Their status follows their jobs: open, in production, ready, shipped. |
| **Analytics and reports** | Print hours, utilisation, success rate, filament use, failure reasons, and material, machine and electricity cost per period, with CSV and HTML export. |
| **Events and notifications** | One log of connections, prints, errors, low spools and maintenance, with acknowledgement. Warning and error events can also be POSTed as JSON to a webhook, for example ntfy, Home Assistant or n8n. |

## Install (Windows)

**Portable app.** Download `print-farm-os-<version>-windows-x64.zip` from
[Releases](https://github.com/projectbin07-stack/print-farm-os/releases), unzip it anywhere and run
`print-farm-os.exe`. It starts the server and opens the browser at <http://127.0.0.1:8787>. It needs
no Python and no admin rights.

**With Python 3.10 or later:** download the `.whl` from the same release, then:

```powershell
py -m pip install .\print_farm_os-<version>-py3-none-any.whl
print-farm-os serve --open
```

Data lives in `%LOCALAPPDATA%\PrintFarmOS`: the database, uploaded files, logs and TLS pins.
Printer access codes go into Windows Credential Manager. On Linux the same commands work, and
data goes to `~/.local/share/print-farm-os`.

### Try it without printers

```powershell
print-farm-os demo --open
```

The demo starts four simulated printers (two P1S, an A1 and an A1 mini) at 60× speed, with jobs
and spools, in a separate demo database. The simulated printers print, finish, sometimes fail, and
use up filament, and the whole app works against them. Everything they produce is marked
*simulated*.

## Connect a Bambu Lab printer

1. On the printer, enable **LAN Only Mode** and note the **access code** and **IP address**. The
   serial number is in the printer's device info.
2. In Print Farm OS, open **Printers → Discover on LAN**, or **Add printer**, then enter the
   model, IP, serial and access code.
   Discovery listens on UDP 2021. If Bambu Farm Manager is running on the same PC it holds that
   port, so discovery reports it as busy; add the printer by IP instead.
3. The first connection pins the printer's TLS certificate, so later connections refuse a
   different one ([security model](docs/security.md)).

Monitoring works in LAN Only Mode. **Pause, resume and stop** need **Developer Mode** on firmware
with Bambu Lab's Authorization Control (P1 01.08.02.00+, A1/A1 mini 01.05.00.00+, X1 01.08.05.00+).
Print Farm OS detects when the printer requires signed commands and says so.

**Starting prints** is not done remotely yet. Send the plate from Bambu Studio or OrcaSlicer as
usual. Print Farm OS sees the print start, matches it to the queued job by name, and records the
outcome. Remote start (FTPS upload plus `project_file`) waits for validation on real hardware,
because the community sources disagree on its fields ([protocol notes](docs/bambu-protocol.md)).

## Hardware validation

| Printer | Monitoring | Pause / resume / stop | Discovery |
|---|---|---|---|
| P1S | not yet tested on hardware | not yet tested | not yet tested |
| A1 | not yet tested on hardware | not yet tested | not yet tested |
| A1 mini | not yet tested on hardware | not yet tested | not yet tested |
| Simulator (community protocol) | tested in CI | tested in CI | tested in CI |

The protocol layer follows the published community documentation (OpenBambuAPI, ha-bambulab), and
every field it uses is listed with its source in [docs/bambu-protocol.md](docs/bambu-protocol.md).
This table will be updated only with results from real printers.

## How it fits together

```
 printers ── TLS MQTT (8883) ──► live client ─► hub ─► recorder ─► SQLite
                                                 │                  ▲
 browser ◄── WebSocket / REST ◄──── FastAPI ◄────┴──── services ────┘
                                                 gcode-insight · printfarm-planner · stl-doctor
```

[docs/architecture.md](docs/architecture.md) covers the layers, the data model, how the existing
print tools are reused, and the simulator. [docs/api.md](docs/api.md) documents the REST and
WebSocket API, and the interactive reference is at `/api/docs` on a running server.

| | |
|---|---|
| ![Production plan](docs/screenshots/plan.png) | ![Analytics](docs/screenshots/analytics.png) |
| ![Inventory and AMS slots](docs/screenshots/inventory.png) | ![Printers](docs/screenshots/printers.png) |

## Command line

```text
print-farm-os serve      [--host 127.0.0.1] [--port 8787] [--data-dir DIR] [--no-connect] [--open]
print-farm-os demo       [--port 8788] [--speed 60] [--reset] [--open]
print-farm-os discover   [--seconds 6]
print-farm-os simulate   [--count 2] [--model p1s] [--base-port 18883] [--ssdp-port PORT]
print-farm-os migrate    [--data-dir DIR]
```

`serve` binds to `127.0.0.1`. Binding to another address requires an API token, which it prints
and stores in the data directory.

## Development

```bash
python -m pip install -e ".[dev]"
pytest                      # protocol, recorder, services, planning, API, live TLS/MQTT integration
cd frontend && npm ci && npm run dev
```

See [CONTRIBUTING.md](CONTRIBUTING.md). CI runs these on Windows and Linux with Python 3.10 and
3.13:

- ruff and strict mypy;
- the tests, with coverage of at least 85%;
- a check that the OpenAPI document is up to date;
- the frontend type check, unit tests and build;
- a clean-venv install of the built wheel that serves the app.

Releases also build and smoke-test the portable Windows executable.

## Licence

MIT. Bambu Lab, P1S, A1 and AMS are trademarks of Bambu Lab. This project is not affiliated with or
endorsed by Bambu Lab.
