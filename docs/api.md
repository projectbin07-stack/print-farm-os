# API

The web interface uses the same API you can script against. With the server running, the
interactive reference is at <http://127.0.0.1:8787/api/docs>. The OpenAPI document is
[`docs/openapi.json`](openapi.json); CI fails if it differs from the code.

- Base path `/api/v1`. JSON in and out. Times are ISO 8601. Times you send must carry a timezone
  (`2026-12-10T17:00:00Z` or `…+05:30`).
- Errors return `{"detail": "readable message"}` with status 400 (invalid), 404 (not found),
  409 (conflict) or 422 (malformed body, with `errors` listing each field).
- On a non-loopback binding, send `Authorization: Bearer <token>` (see [security.md](security.md)).

## Endpoints

| Area | Endpoints |
|---|---|
| System | `GET /health`, `GET /registry/printers`, `GET /registry/materials`, `GET/PUT /settings`, `POST /notifications/test`, `GET /backup` (a zip), `GET /backups` |
| Printers | `GET/POST /printers`, `GET/PUT/DELETE /printers/{id}`, `POST /printers/{id}/command` (`pause`/`resume`/`stop`), `POST /printers/{id}/bed-clear`, `GET /printers/{id}/diagnostics`, `DELETE /printers/{id}/trust`, `POST /discovery?seconds=6` |
| Files | `GET/POST /files` (multipart field `upload`), `GET/DELETE /files/{id}`, `GET /files/{id}/download`, `GET /files/{id}/thumbnail`, `POST /files/{id}/reanalyze` |
| Jobs | `GET/POST /jobs`, `GET/PUT/DELETE /jobs/{id}`, `POST /jobs/{id}/cancel`, `POST /plan`, `GET /tasks` |
| Runs | `GET/POST /runs`, `PATCH /runs/{id}` (correct an outcome, failure reason or filament) |
| Inventory | `GET/POST /spools`, `PUT /spools/{id}`, `POST /spools/{id}/assign`, `POST /spools/{id}/archive`, `GET /inventory/stock`, `GET /inventory/requirements` |
| Products | `GET/POST /products`, `GET/PUT/DELETE /products/{id}` |
| Orders | `GET/POST /orders`, `GET/PUT/DELETE /orders/{id}`, `POST /orders/{id}/status`, `POST /orders/{id}/release`, `GET /orders/{id}/forecast`, `GET /orders/{id}/quote.html` |
| Maintenance | `GET /maintenance`, `POST /maintenance/tasks`, `POST /maintenance/tasks/{id}/complete`, `DELETE /maintenance/tasks/{id}`, `GET/POST /maintenance/logs` |
| Events | `GET /events`, `POST /events/acknowledge` |
| Analytics | `GET /analytics?days=30`, `GET /reports/runs.csv?days=30`, `GET /reports/summary.html?days=30` |
| Live | `WS /ws` |

## Examples

Add a printer on the LAN. The access code is stored in the OS credential store and never
returned:

```bash
curl -s -X POST http://127.0.0.1:8787/api/v1/printers -H 'content-type: application/json' -d '{
  "name": "P1S-1", "model_key": "p1s", "connection_kind": "bambu-lan",
  "host": "192.168.1.50", "serial": "01P00A000000001", "access_code": "12345678", "ams_units": 1
}'
```

Upload a sliced file and queue four copies:

```bash
curl -s -F upload=@bracket.gcode.3mf http://127.0.0.1:8787/api/v1/files
curl -s -X POST http://127.0.0.1:8787/api/v1/jobs -H 'content-type: application/json' \
  -d '{"name": "bracket", "file_id": 1, "copies": 4, "due_at": "2026-12-12T17:00:00Z"}'
```

Plan the queue against the farm's live state:

```bash
curl -s -X POST http://127.0.0.1:8787/api/v1/plan -H 'content-type: application/json' \
  -d '{"strategy": "fill", "iterations": 300}'
```

The plan lists `assignments` (printer, job, copy, setup/start/end times, material change),
`busy_until` for printers that are printing, `unscheduled` jobs with each printer's reasons,
`skipped` jobs (for example a job with no material), `notes` and `metrics`.

The greedy plan is then improved by a search, which times every candidate by simulating the
whole queue. `iterations` (default 300) is how many candidates it tries and `time_limit_s`
(default 5, at most 120) is how long it may take; `search` in the answer says how many
iterations ran and whether it stopped at `iterations` or at `time`. A plan cut short by the time
limit is still a complete plan, and with a long queue it can differ between runs and machines.
`"iterations": 0` returns the greedy plan alone.

`deliveries` says, for every accepted order with work left and every loose job with a due date,
when its last plate ends in this plan: `finish`, `due_at`, `late_min` (minutes after the due
date, negative when early) and `state` (`late`, `on_time`, `no_due_date` or `unknown`). A plate
that is printing now counts with the end its printer reports; on a printer that is not
connected that end is not known, and the delivery is `unknown`. `finish` is given only when every
plate still to print is planned or printing; otherwise it is `null`, the state is `unknown` and
`problems` says what is missing (a line that is not released, plates no printer can take, a job
without a print time). It is the end of printing, not of packing or shipping. Late deliveries
come first.

## The operator's work list: `GET /tasks`

What a person at the farm should do next, most urgent first. It is computed from the live
printer states, the bed states and a fast plan of the queue, so it is always current.

| `kind` | Meaning | `action` |
|---|---|---|
| `attention` | A printer needs someone: it is offline, refused the access code, presented a different certificate, or its print failed or paused with an error | open the printer |
| `clear_plate` | A finished print is still on the bed | `{"type": "bed_clear", "printer_id": N}`: call `POST /printers/N/bed-clear` |
| `start_print` | The plan's next print for a free printer, with the spools to load (`load`: each spool, whether it is loaded, and stock spools that would do) | open the queue |
| `ship_order` | Every plate of an order is done: pack and ship it (a warning once it is overdue) | open the order |
| `material` | The queue needs more of a filament than the spools hold, with the grams missing and the jobs that need it | open the inventory |
| `maintenance` | A maintenance task is due | open maintenance |
| `unscheduled` | A queued job that no printer can take, with the reasons | open the queue |

`GET /inventory/requirements` gives the figures behind the `material` task, one entry per
material and colour (`color_hex` is `null` when the jobs name no colour): `queued_g` for plates
still to print, `unreleased_g` for product lines of accepted orders that are not in the queue
yet, `stock_g`, `queue_shortfall_g` and `shortfall_g` (for everything accepted), with the `jobs`
and `orders` that need it. Jobs and lines whose filament weight or material is not known are
listed in `unknown` and are not in the figures.

A `start_print` task carries `blocked_by: "clear_plate:N"` while the plate of the previous print
is still on that bed. `summary` counts the tasks by kind.

**Bed state.** A printer reports "finished" until its next print starts and cannot tell whether
the plate was taken off. Print Farm OS therefore keeps `bed_clear` on each printer: false from
the moment a recorded print starts, true again when someone confirms it:

```bash
curl -s -X POST http://127.0.0.1:8787/api/v1/printers/1/bed-clear \
  -H 'content-type: application/json' -d '{"clear": true}'
```

The planner books a plate change before the next print on a bed that is not clear.

## Products, quotes and orders

A **product** is something the farm sells: a sliced file (or a print time and filament weight
typed in), how many sellable parts one plate yields, and a price per part. The response adds what
the plate takes (`plate`), what one part costs to make (`cost`, with material, electricity,
machine, labour and failure allowance), the price that would leave the farm's target margin
(`suggested_price`) and the margin at the current price (`margin_pct`).

Costs use the farm's own figures only: the average purchase price of its spools of that material,
the measured printer wattage, the machine and labour rates from the settings. When a figure is
missing, `cost.total` is `null` and `cost.missing` says what is missing. Nothing is guessed.

```bash
curl -s -X POST http://127.0.0.1:8787/api/v1/products -H 'content-type: application/json' -d '{
  "name": "Cable clip", "sku": "CLIP-06", "file_id": 1, "parts_per_plate": 24, "unit_price": 0.25
}'
```

An **order** has lines: a product and a quantity, or a free-text charge with a price. Create it
with `"status": "quote"` to make a quote; `GET /orders/{id}/quote.html` is the printable document
(a quote while it is a quote, an order confirmation afterwards). Internal figures (costs, margins
and notes) never appear on it.

`GET /orders/{id}/forecast` answers "when would this be ready?" for a quote or an order with
work left. It plans the queue as it is now with the plates the order still needs added (as if
they were released now) and returns `finish` (when its last plate ends), `due_at`, `late_min`
and `state`, as in the plan's `deliveries`, with `plates_queued`, `plates_printing` and
`plates_to_release`. `filament` lists what the order still needs of each polymer and colour
(`order_g`), with the need of everything queued and accepted including this order (`needed_g`)
against the stock (`stock_g`, `shortfall_g`); `filament_unknown` names plates whose filament use
is not known. A shortage does not change `finish`. Nothing is written. When a date cannot be given, `finish` is `null`,
`problems` says why and `reasons` gives each printer's reason per product. It uses the greedy
plan (`?strategy=` picks which), and other quotes and unreleased orders are not part of it. An
order that is ready, shipped or cancelled, or has nothing to print, answers 409.

```bash
curl -s -X POST http://127.0.0.1:8787/api/v1/orders -H 'content-type: application/json' -d '{
  "reference": "Q-2087", "status": "quote", "customer_name": "Sample Makers Co.",
  "lines": [
    {"product_id": 1, "quantity": 240},
    {"description": "Design adjustment", "quantity": 1, "unit_price": 25}
  ]
}'
# the customer accepts: make it an order, then queue its plates
curl -s -X POST http://127.0.0.1:8787/api/v1/orders/1/status \
  -H 'content-type: application/json' -d '{"status": "open"}'
curl -s -X POST http://127.0.0.1:8787/api/v1/orders/1/release
```

`release` queues one job per product line with `copies` = quantity divided by the parts per
plate, rounded up (240 clips at 24 per plate: 10 plates). From then on the order follows its
jobs: `in_production` when the first plate starts, `ready` when every plate is done.

The order response includes:

- `lines`: per line `amount`, `plates`, `plates_done`, `parts_done`, `released`, `unit_cost`,
  `cost`;
- `totals`: `lines_net`, `adjustment` (when an agreed total `price` overrides the lines), `net`,
  `tax_pct`, `tax_label`, `tax`, `gross`, and `priced` (false while a line has no price);
- `costing`: `estimated_cost`, `estimated_margin_pct`, whether the estimate is `complete`, and
  `actual_cost` over `actual_runs` recorded prints so far;
- `progress`: jobs, plates (`copies`, `copies_done`) and `parts`, `parts_done`;
- `releasable`: true when a product line has no jobs yet.

The tax rate is copied from the settings when the order is created, so changing the farm's rate
later does not reprice existing orders. Lines that are in production cannot change product or
quantity (409); change or cancel their jobs in the queue first. Cancelling an order cancels its
queued jobs. A product that is on an order cannot be deleted (409): deactivate it instead.

## Backups

`GET /backup` returns a zip of the database (a consistent snapshot), the uploaded files and the
TLS pins. It never contains printer access codes (they are in the OS credential store), the API
token or logs. `GET /backups` lists the automatic snapshots taken before each database upgrade.
Restoring is a command, because the server must not be running:
`print-farm-os restore backup.zip`.

## Notifications

`PUT /settings` with `webhook_url`, `webhook_format` (`json`, `discord`, `slack`, `ntfy`),
`notify_min_level` (`info`, `warning`, `error`) and `notify_kinds` (event kinds, or prefixes such
as `print.`, sent whatever their level). `POST /notifications/test` sends one test message with
the saved settings and returns `{"ok", "status", "error", "format"}`.

## Live updates: `WS /api/v1/ws`

The first message is a snapshot: `{"type": "snapshot", "statuses": [PrinterStatus, ...]}`. After
that the server sends:

| `type` | Payload |
|---|---|
| `status` | `status`: a full `PrinterStatus` for one printer |
| `event` | `event`: `{id, ts, level, kind, printer_id, message}` |
| `printer.removed` | `printer_id` |
| `printer.changed` | `printer_id`: the printer's record changed (for example its bed state); fetch it again |

`PrinterStatus` fields: `printer_id`, `link` (`online`, `connecting`, `offline`, `auth_failed`,
`untrusted`, `disabled`), `link_detail`, `activity` (`idle`, `preparing`, `printing`, `paused`,
`finished`, `failed`, `unknown`), `raw_state`, `task_name`, `progress_pct`, `remaining_min`,
`layer`, `total_layers`, `nozzle_c`, `nozzle_target_c`, `bed_c`, `bed_target_c`, `chamber_c`,
`speed_level`, `wifi_dbm`, `active_tray` (`[unit, slot]`, where unit -1 is the external spool),
`ams` (units with `trays`: `material`, `color_hex`, `remaining_pct`, `name`), `external_spool`,
`errors` (`code`, `message`, `severity`), `updated_at` and `simulated`. Any telemetry field the
printer has not reported is `null`.

Event kinds: `printer.online|offline|auth_failed|untrusted|error|added|removed|trust_cleared`,
`printer.bed_cleared|bed_occupied`, `print.started|finished|failed|cancelled|paused|unknown`,
`job.created|done|cancelled`, `spool.low`, `order.created|status|released|deleted`,
`maintenance.done|overdue`, `file.uploaded`, `command.*`, and `demo.*` in the demo only.
