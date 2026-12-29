# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.0] - 2026-12-29

### Added

- **The order forecast checks the filament.** Beside the date, `GET /orders/{id}/forecast`
  and the order page now say what the order still needs of each polymer and colour, and
  whether the stock covers it together with everything queued and accepted: "PETG Blue:
  this order needs 6.20 kg. With the queue and the accepted orders that is 6.51 kg against
  910 g in stock: 5.60 kg short." A quote is counted as if it were accepted; asking
  changes nothing.
- Plates whose filament use is not known are named, not counted as zero.

The date is still a matter of printer time alone: a shortage is reported beside it and does
not change it, because filament can be bought.

## [0.5.1] - 2026-12-29

### Fixed

- **A forecast no longer counts a plate as finished when nobody knows when it ends.** A
  plate recorded as printing on a printer that is not connected (or right after a start,
  before the printers have reported) was counted as ending now, so an order whose last
  plate was on that printer could be shown as on time. Such a delivery is now "not fully
  planned", with the printer named. This affected the plan's delivery forecast (0.4.0)
  and the order forecast (0.5.0).

## [0.5.0] - 2026-12-29

### Added

- **"When would this be ready?" for a quote or an order.** `GET /orders/{id}/forecast` and a
  Delivery forecast card on the order page plan the queue as it is now with the plates the
  order still needs added, and say when its last plate would end, against the date the
  customer asked for. For a quote it is the date that can be promised today. Nothing is
  queued or changed by asking.
- When a date cannot be given, the forecast says why: a product without a print time, a
  product that no longer exists, or plates no printer can take, with each printer's reason.

The forecast uses the planner's greedy plan, without the search the Plan page runs. Other
quotes and orders that are not released are not part of it, so accepting them later can
move the date. It is the end of printing, not of packing or shipping.

### Changed

- The plan's delivery forecast and the order forecast share one calculation.

## [0.4.0] - 2026-12-29

### Added

- **Delivery forecast in the plan.** For every accepted order with work left, and every
  loose job with a due date, the plan says when its last plate ends and compares that with
  the due date: late by how much, or how much time is to spare. Late deliveries come first.
  A plate that is printing now counts with the end its printer reports.
- A forecast is made only from the whole of the work: when a line is not released, a plate
  cannot be scheduled or a job has no print time, the delivery is shown as "not fully
  planned" with the reason, and never as on time.
- `POST /plan` returns the same as `deliveries`.

The forecast is the end of printing according to the plan, not of packing or shipping, and
it is as good as the print times and the reported time left it is made from.

## [0.3.0] - 2026-12-29

### Added

- **Filament for the queue.** The Inventory page compares the filament the queue and the
  accepted orders need with what the spools hold, per material and colour: grams for the
  plates still to print, grams for order lines that are not released yet, the stock, and what
  is short. A need that names no colour is met from what the coloured needs leave of that
  material. Jobs without a filament weight or a material are listed as not counted rather
  than counted as zero. `GET /inventory/requirements` returns the same figures.
- **A "filament short" task on the work list** when the queue itself needs more of a filament
  than is in stock, with how much is missing and which jobs need it. Order lines that are not
  released yet do not raise it; they show as a warning on the Inventory page.

The figures count whole plates still to print: a plate that is printing is counted in full
until it ends, and stock is what the inventory says the spools hold.

## [0.2.1] - 2026-12-29

Faster with a long queue and many orders. Nothing changes in what is planned or shown.

### Changed

- **The order list is read with a fixed number of queries.** It read each order's lines,
  products, jobs, files and prints separately (733 queries for 108 orders). `GET /orders` for
  120 orders now takes 48 ms instead of 198 ms on the benchmark machine.
- **printfarm-planner 0.6.1**, which scores each job once per placement instead of each plate
  and gives the same plans: the greedy plan of 1,387 queued plates takes 1.1 s instead of
  3.8 s, and of 287 plates 56 ms instead of 169 ms.

## [0.2.0] - 2026-12-29

The production workflow, from quote to shipped order, and the tools to validate the printer
integration on real hardware. The Bambu Lab LAN integration is **still not validated on real
printers**: this release adds a read-only check that makes doing so safe
([docs/hardware-validation.md](docs/hardware-validation.md)).

### Added

- **To do: the operator's work list.** One page (and a panel on the dashboard) that says what to
  do next, most urgent first: printers that need attention, plates to clear, the next print for
  each free printer with the spools to load and where suitable spools are, orders that are
  ready to ship, maintenance that is due, and queued jobs no printer can take, with the reasons. It follows the live printer states
  and a fast plan of the queue. API: `GET /tasks`.
- **Plate-clear confirmation.** A printer reports "finished" until its next print and cannot
  tell that the plate was taken off, so an operator confirms it with one click. The planner
  books a plate change on beds that are not clear, and the next print for that printer is shown
  as waiting for the plate. API: `POST /printers/{id}/bed-clear`.
- **Products.** A catalogue of what the farm sells: a sliced file or typed-in plate figures,
  parts per plate and a price per part. Each product shows what one part costs to make, the
  price that would reach the target margin, and the margin at the current price.
- **Costing engine.** One calculation used by products, orders and analytics: material at the
  average purchase price of the farm's own spools of that material, electricity from the
  measured wattage, machine time, labour for the plate change and a failure allowance. A cost
  is shown as unknown, with what is missing, rather than guessed.
- **Quotes and order lines.**
  - an order has lines: a product and a quantity, or a free-text charge;
  - it can start as a quote, with a validity date, and become an order when accepted;
  - totals with an optional agreed price (shown as a discount or adjustment) and tax, with the
    rate fixed when the order is written;
  - a printable quote or order confirmation (`GET /orders/{id}/quote.html`) that carries the
    business name and terms from the settings and never shows costs, margins or notes;
  - **release to production** queues the plates of every product line (quantity over parts per
    plate, rounded up), and progress is then counted in parts as well as plates;
  - estimated cost and margin before production, and the actual cost of the prints recorded so
    far;
  - cancelling an order takes its plates out of the queue; orders can be deleted.
- **Hardware validation kit.**
  - `print-farm-os validate` checks one real printer without changing anything on it: TCP, TLS
    and the certificate, the MQTT sign-in, and whether the app's own parser understands what the
    printer sends. The only message it sends is the status request the app also sends. It
    writes a redacted zip (report, capture, parsed status) that can be shared.
  - `print-farm-os replay` serves such a capture as a simulated printer, so a real printer's
    telemetry can be replayed through the app and turned into a regression test.
  - **Download diagnostics** on a printer's page (`GET /printers/{id}/diagnostics`) gives a
    redacted snapshot of its connection from a running app.
  - The access code is read from a hidden prompt or `PFOS_ACCESS_CODE`, never from the command
    line, and is never written anywhere.
- **Backups.** `print-farm-os backup` and **Settings → Backup** write a zip of the database,
  the uploaded files and the TLS pins (never access codes, the API token or logs).
  `print-farm-os restore` checks an archive before touching anything and moves the current data
  aside instead of deleting it. A snapshot is taken automatically before every database upgrade.
- **Notification formats.** Webhooks can be sent as Discord, Slack or ntfy messages as well as
  JSON, with a minimum level, a list of event kinds that are always sent, and a test button.
- **Plate previews.** The preview image a slicer stores in a `.3mf` or `.gcode` is shown in the
  file list, the queue, the work list and the catalogue.
- **Settings** for costing (failure allowance, target margin), tax, and the business name,
  details and terms printed on quotes.
- **One server per data directory.** Starting the app twice opens the running one instead of a
  second process on the same database.
- **Demo.** A simulated operator does what the work list says: it clears finished plates after
  a while (at once when you confirm them in the app) and starts the planned print on each free
  printer, and ships finished orders. The demo database has a catalogue, two orders in
  production and a quote, and new orders arrive when the queue runs dry.

### Changed

- **The plan's search has a time limit.** `POST /plan` takes `time_limit_s` (default 5, at most
  120) and its answer has `search`, which says how many iterations ran and what stopped them.
  The search simulates the whole queue for every candidate, so without a limit a queue of a
  few hundred plates took many seconds and one of a thousand took minutes. A plan cut short is
  still complete; with a long queue it can differ between runs.
- **Material cost in analytics and the runs CSV** uses the farm's own spool prices for each
  material instead of the single default price per kg. Figures for past periods can differ from
  those 0.1.0 showed.
- **Orders API.** Responses now carry `lines`, `totals`, `costing` and parts progress, and the
  status `quote` exists. Requests that worked with 0.1.0 still work.
- **Database schema revision 0002.** An existing database is upgraded at the first start after
  a snapshot is written to `backups/`. There is no downgrade: to go back, restore the snapshot.
  Printers that have recorded prints start as "plate on the bed" until it is confirmed once.
- The demo's jobs are named after its products. An existing demo database is brought up to
  date at the next start; `print-farm-os demo --reset` starts a fresh one.

### Fixed

- A job that was cancelled while one of its copies was printing went back to "queued" when
  that copy finished. It now stays cancelled, and the finished copy still counts.
- A change is committed before the API answers. The answer used to go out first, so a client
  that acted on it at once (the interface reloading a list, a script making its next call)
  could read the state from before its own change.
- The webhook sender stopped for good after a reply that was not HTTP or a URL it could not
  use, and shutting down could hang once 200 events were waiting. Such deliveries now count as
  failed, and the test button reports them instead of answering with a server error.
- A job's priority is limited to ±1,000,000; a larger number was a server error.
- A customer's email address can be changed from an order.

## [0.1.0] - 2026-12-09

First release. The Bambu Lab LAN integration has been tested against the bundled simulator only,
**not yet on real printers** (see "Hardware validation" in the README).

### Added

- **Live fleet monitoring** over the Bambu LAN MQTT protocol (community-documented; every field
  used is sourced in `docs/bambu-protocol.md`):
  - P1-style delta reports are merged into a cached state;
  - AMS units and trays, active tray, print errors and HMS codes are read;
  - `pushall` is rate-limited, a watchdog catches stale connections, and reconnects back off;
  - pause, resume and stop are supported;
  - the app detects when a printer requires signed commands (Authorization Control).
- **TLS trust on first use.** The printer certificate is pinned on the first connection and
  checked before the access code is sent.
- **SSDP discovery** of printers on the LAN, listen-only.
- **Simulator**, for development only. Each simulated printer is a TLS MQTT server with a printer
  model (temperatures, progress, AMS consumption, seeded failures, pause/resume/stop) and SSDP
  announcements. Its reports are marked `simulated`, and so are the runs recorded from them.
  - `print-farm-os demo` runs four simulated printers with the full app.
  - `print-farm-os simulate` runs the printers alone.
- **Recorder.** Status transitions become print runs:
  - each run is matched to its queued job by the reported task name;
  - its outcome is success, failed, cancelled (only when Print Farm OS sent the stop) or unknown;
  - it advances the job's copy count and moves the order's status;
  - filament is charged to the spool, AMS percentages sync to spool weights, and events are
    written.
- **Files.** Uploads are stored by SHA-256. `.gcode` and `.gcode.3mf` are analysed with
  gcode-insight 0.4.0; `.stl` and model `.3mf` are checked with stl-doctor 0.4.0.
- **Queue and planning.** Jobs have copies, priority, due dates, materials and allowed models.
  Plans come from printfarm-planner 0.6.0 (greedy plan plus local search), using the live
  starting state of each printer (busy until, plate on bed, offline) and its loaded AMS spools.
- **Inventory.** Spools are resolved through the shared registry and can be placed in AMS slots
  or the external holder. Includes stock by material and colour, and low-stock events.
- **Orders, maintenance, failures and analytics:**
  - orders with customers;
  - maintenance tasks by print hours and/or days, with a work log;
  - manual runs and run corrections;
  - analytics: utilisation, success rate, filament, failure reasons, and material, machine and
    electricity cost (electricity only once a measured wattage is set);
  - CSV and HTML reports, with simulated runs labelled.
- **Event log** with acknowledgement and a live WebSocket stream. **Webhook notifications** POST
  warning and error events as JSON from a background worker with a timeout.
- **Per-job filament estimate** for jobs without a sliced file, used for spool consumption,
  material totals and cost. Analytics counts finished runs with no recorded weight instead of
  treating them as zero.
- **Web interface:** a React and TypeScript single-page app served by the backend.
- **REST API** under `/api/v1` with an OpenAPI document (`docs/openapi.json`, checked in CI) and
  interactive docs at `/api/docs`.
- **Security:**
  - the server binds to loopback by default, and a Host header check blocks DNS rebinding;
  - a LAN binding requires an API token;
  - access codes are kept only in the OS credential store.
- **SQLite database** with Alembic migrations applied at start-up, and a test that the models
  match the migrations.
- **Packaging:** a wheel, and a portable Windows build (PyInstaller). Each is smoke-tested in CI
  by installing it, migrating, serving and analysing uploads.

[0.2.0]: https://github.com/projectbin07-stack/print-farm-os/releases/tag/v0.2.0
[0.1.0]: https://github.com/projectbin07-stack/print-farm-os/releases/tag/v0.1.0
