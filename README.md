# Print Farm OS

Local-first management for a fleet of FDM 3D printers, from quote to shipped order. It shows
live printer status, tells the operator what to do next, plans production across the fleet,
prices products from the farm's own costs, turns quotes into orders and orders into queued
plates, tracks filament and AMS slots, records every print and failure, and handles maintenance
and cost reports. It runs on one PC on the printers' network and needs no cloud account or
internet connection.

![Dashboard with four simulated printers](docs/screenshots/dashboard.png)

*The screenshots show the built-in simulator, and every simulated printer is labelled as such in
the interface.*

> **Hardware status:** the Bambu Lab LAN integration has been tested only against the bundled
> simulator, which speaks the community-documented protocol over real TLS/MQTT sockets. It has
> **not yet been validated on a real P1S, A1 or A1 mini**. `print-farm-os validate` is a
> read-only check that shows how a real printer answers; see
> [Hardware validation](#hardware-validation) before relying on the integration.

## What it does

| Area | What you get |
|---|---|
| **Live fleet** | Status, progress, layer, time left and ETA, nozzle and bed temperatures, AMS trays (material, colour, remaining %), and errors (print errors and HMS codes) for every printer, pushed to the browser over a WebSocket. Pause, resume and stop. |
| **Discovery** | Finds Bambu printers on the LAN from their SSDP announcements. It only listens and needs no credentials. |
| **Files** | Upload `.gcode`, `.gcode.3mf`, `.3mf` or `.stl`. Sliced files are analysed by [gcode-insight](https://github.com/projectbin07-stack/gcode-insight): print time, filament per tool, layers and the printer model they were sliced for. The plate preview the slicer stored in the file is shown wherever the file is used. Meshes are checked by [stl-doctor](https://github.com/projectbin07-stack/stl-doctor). |
| **To do** | The operator's work list, most urgent first: printers that need attention, plates to clear, the next print for each free printer with the spools to load and where to find them, orders that are ready to ship, filament the queue needs and the stock does not hold, maintenance that is due, and jobs nothing can print, with the reasons. A printer cannot tell that its plate was taken off, so one click confirms it, and the plan waits for that. |
| **Queue** | Jobs with copies, priority, due dates, materials (`PLA:#161616`) and allowed printer models. Each running print is matched to its job by the name the printer reports, so copy counts advance by themselves. |
| **Planning** | One click runs [printfarm-planner](https://github.com/projectbin07-stack/printfarm-planner) against the live farm. Busy printers are booked until their reported end, plates waiting on the bed get cleared, offline printers are left out, and loaded AMS spools are considered. The result is shown as a Gantt chart, with the reasons for anything it cannot schedule, and a **delivery forecast**: when the last plate of each accepted order ends against its due date, late ones first, and no forecast at all when part of an order is not in the plan. |
| **Inventory** | Spools with their weight, cost and location. A spool can be assigned to an AMS slot, in which case its weight follows the AMS-reported percentage, or is charged from the file's filament use when the AMS cannot estimate it. Low-stock warnings. **Filament for the queue** compares what the queued plates and the accepted orders need, per material and colour, with what the spools hold, and says what to buy before a print runs out. |
| **Failures and history** | Every print is recorded as a run: telemetry or manual, success, failed, cancelled or unknown, with the reason, error codes and filament used. An operator can correct a run. |
| **Maintenance** | Tasks due by print hours and/or days, with a log of the work done and part costs. Overdue tasks raise events. |
| **Products and costing** | A catalogue of what you sell: a sliced file, parts per plate and a price per part. Each product shows its cost per part (material at your own spool prices, electricity from your measured wattage, machine time, labour for the plate change, a failure allowance), the price that reaches your target margin, and the margin at your price. An unknown cost is shown as unknown, with what is missing. |
| **Quotes and orders** | Orders with lines (a product and a quantity, or a free-text charge), tax and an optional agreed total. Start with a quote and print it; when it is accepted, one click queues the plates (quantity over parts per plate, rounded up). Status follows production: open, in production, ready, shipped. Each order shows parts done, estimated cost and margin, and what its prints have cost so far. A quote or an open order can be asked **when it would be ready**: the queue is planned as it is now with the order's plates added, the filament it needs is checked against the stock, and nothing is queued by asking. |
| **Analytics and reports** | Print hours, utilisation, success rate, filament use, failure reasons, and material, machine and electricity cost per period, with CSV and HTML export. |
| **Events and notifications** | One log of connections, prints, errors, low spools and maintenance, with acknowledgement. Events can be sent to a webhook as a Discord, Slack or ntfy message or as JSON (Home Assistant, n8n), filtered by level and kind, with a test button. |
| **Backups** | One zip of the database, the uploaded files and the TLS pins, from the settings page or `print-farm-os backup`; `print-farm-os restore` puts it back. A snapshot is taken automatically before every database upgrade. |
| **Hardware validation kit** | `print-farm-os validate` checks a real printer without changing anything on it and writes a redacted report; `print-farm-os replay` plays such a capture back through the app. |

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

Data lives in `%LOCALAPPDATA%\PrintFarmOS`: the database, uploaded files, logs, TLS pins and
automatic snapshots. Printer access codes go into Windows Credential Manager. On Linux the same
commands work, and data goes to `~/.local/share/print-farm-os`.

**Upgrading from 0.1.0:** install the new version and start it. The database is upgraded at the
first start, after a snapshot is written to the `backups` folder of the data directory.

### Try it without printers

```powershell
print-farm-os demo --open
```

The demo starts four simulated printers (two P1S, an A1 and an A1 mini) at 60× speed in a
separate demo database, with a small catalogue, two orders in production, a quote and spools.
A simulated operator does what the **To do** page says: it takes finished plates off after a
while (at once if you confirm them yourself) and starts the print the plan gives each free
printer, and ships finished orders. Accept the quote and release it, and its plates are printed too; when the queue runs
dry a new demo order arrives. Prints sometimes fail and filament is used up. Everything is marked
*simulated*, and because time is compressed, recorded print hours and the time-based costs are
60 times smaller than the plates' real figures.

## Connect a Bambu Lab printer

0. Optional but recommended: check the printer first with the read-only
   [validation kit](#hardware-validation). It shows whether the printer answers the way the app
   expects before you add it.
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

**Checking a real printer.** `print-farm-os validate` connects to one printer, listens for a
minute and reports how it answered: TCP, TLS and the certificate, the sign-in, and whether the
app's own parser understands every field the printer sends.

```powershell
print-farm-os validate --host 192.168.1.50 --serial <serial> --model p1s
```

- It only reads. The one message it sends is the status request the app also sends when it
  connects; it never starts, pauses or stops a print and sends no motion or temperature command.
- It asks for the access code at a hidden prompt (or takes it from `PFOS_ACCESS_CODE`), never
  from the command line, and does not store it.
- It writes a zip with a readable report and the captured telemetry, with the serial, address,
  access code, network names and account identifiers replaced. Read it before sharing it.
- `print-farm-os replay <zip>` serves the capture as a simulated printer, so what a real
  printer sent can be run through the app again and turned into a regression test.

The kit itself has so far been run only against the simulator.
[docs/hardware-validation.md](docs/hardware-validation.md) has the steps for each model, what is
redacted, and the full validation matrix.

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
| ![To do: the operator's work list](docs/screenshots/todo.png) | ![An order with its lines, production and costing](docs/screenshots/order.png) |
| ![Product catalogue with cost, suggested price and margin](docs/screenshots/products.png) | ![Dashboard](docs/screenshots/dashboard.png) |
| ![Production plan](docs/screenshots/plan.png) | ![Analytics](docs/screenshots/analytics.png) |
| ![Inventory and AMS slots](docs/screenshots/inventory.png) | ![Printers](docs/screenshots/printers.png) |

A quote asked when it could be ready, with the filament it needs checked against the stock:

![Delivery forecast on a quote](docs/screenshots/order-forecast.png)

## Command line

```text
print-farm-os serve      [--host 127.0.0.1] [--port 8787] [--data-dir DIR] [--no-connect] [--open]
print-farm-os demo       [--port 8788] [--speed 60] [--reset] [--open]
print-farm-os backup     [--data-dir DIR] [--out FILE]
print-farm-os restore    BACKUP [--data-dir DIR] [--yes]
print-farm-os discover   [--seconds 6]
print-farm-os validate   --host IP --serial SERIAL [--model p1s] [--seconds 60] [--out DIR]
print-farm-os replay     CAPTURE [--port 18883] [--speed 1] [--loop]
print-farm-os simulate   [--count 2] [--model p1s] [--base-port 18883] [--ssdp-port PORT]
print-farm-os migrate    [--data-dir DIR]
```

`serve` binds to `127.0.0.1`. Binding to another address requires an API token, which it prints
and stores in the data directory. One server runs per data directory: starting it again opens
the one that is running. Stop the server before `restore`.

## Development

```bash
python -m pip install -e ".[dev]"
pytest                      # protocol, recorder, services, costing, planning, API, migrations, live TLS/MQTT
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
