# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[0.1.0]: https://github.com/projectbin07-stack/print-farm-os/releases/tag/v0.1.0
