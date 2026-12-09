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
| System | `GET /health`, `GET /registry/printers`, `GET /registry/materials`, `GET/PUT /settings` |
| Printers | `GET/POST /printers`, `GET/PUT/DELETE /printers/{id}`, `POST /printers/{id}/command` (`pause`/`resume`/`stop`), `DELETE /printers/{id}/trust`, `POST /discovery?seconds=6` |
| Files | `GET/POST /files` (multipart field `upload`), `GET/DELETE /files/{id}`, `GET /files/{id}/download`, `POST /files/{id}/reanalyze` |
| Jobs | `GET/POST /jobs`, `GET/PUT/DELETE /jobs/{id}`, `POST /jobs/{id}/cancel`, `POST /plan` |
| Runs | `GET/POST /runs`, `PATCH /runs/{id}` (correct an outcome, failure reason or filament) |
| Inventory | `GET/POST /spools`, `PUT /spools/{id}`, `POST /spools/{id}/assign`, `POST /spools/{id}/archive`, `GET /inventory/stock` |
| Orders | `GET/POST /orders`, `PUT /orders/{id}`, `POST /orders/{id}/status` |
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

## Live updates: `WS /api/v1/ws`

The first message is a snapshot: `{"type": "snapshot", "statuses": [PrinterStatus, ...]}`. After
that the server sends:

| `type` | Payload |
|---|---|
| `status` | `status`: a full `PrinterStatus` for one printer |
| `event` | `event`: `{id, ts, level, kind, printer_id, message}` |
| `printer.removed` | `printer_id` |

`PrinterStatus` fields: `printer_id`, `link` (`online`, `connecting`, `offline`, `auth_failed`,
`untrusted`, `disabled`), `link_detail`, `activity` (`idle`, `preparing`, `printing`, `paused`,
`finished`, `failed`, `unknown`), `raw_state`, `task_name`, `progress_pct`, `remaining_min`,
`layer`, `total_layers`, `nozzle_c`, `nozzle_target_c`, `bed_c`, `bed_target_c`, `chamber_c`,
`speed_level`, `wifi_dbm`, `active_tray` (`[unit, slot]`, where unit -1 is the external spool),
`ams` (units with `trays`: `material`, `color_hex`, `remaining_pct`, `name`), `external_spool`,
`errors` (`code`, `message`, `severity`), `updated_at` and `simulated`. Any telemetry field the
printer has not reported is `null`.

Event kinds: `printer.online|offline|auth_failed|untrusted|error|added|removed|trust_cleared`,
`print.started|finished|failed|cancelled|paused|unknown`, `job.created|done|cancelled`,
`spool.low`, `order.created|status`, `maintenance.done|overdue`, `file.uploaded`, `command.*`.
