# Hardware validation kit

Print Farm OS talks to Bambu Lab printers over a LAN interface that Bambu Lab does not document
(see [bambu-protocol.md](bambu-protocol.md)). Until someone runs it against a real printer and
shares the result, nothing here is validated on hardware.

**Status of this kit:** it has been tested against the bundled simulator only, over real TLS
sockets on one PC. It has **not** been run against a real printer yet. Every cell of the
[validation matrix](#validation-matrix) below reads "not yet tested", and only a shared report
from a real printer changes one.

The kit has three parts:

| Part | What it is for |
|---|---|
| `print-farm-os validate` | A read-only check of one printer. Writes a redacted zip you can share. |
| `print-farm-os replay` | Serves the capture from such a zip as a simulated printer, so the app and its tests can run against recorded telemetry. |
| `GET /api/v1/printers/{id}/diagnostics` | A redacted snapshot of one printer's connection from a running app. |

## Safety: exactly what is sent to the printer

`validate` only reads. This is everything it sends, and the same list is at the top of
`src/print_farm_os/diagnostics/capture.py`:

1. A TCP connection and a TLS handshake to read the certificate.
2. A second TCP connection and TLS handshake for MQTT.
3. MQTT `CONNECT` with the user `bblp` and the access code, as the app does.
4. MQTT `SUBSCRIBE` to the printer's report topic, `device/<serial>/report`.
5. **One** MQTT `PUBLISH` to `device/<serial>/request`: the status request
   `{"pushing": {"sequence_id": "0", "command": "pushall"}}`, which the app also sends when it
   connects.
6. MQTT keep-alive pings while it listens, then `DISCONNECT`.

It does not start, pause, resume or stop a print. It sends no motion, temperature, fan, light or
calibration command. It does not upload, download or delete files, does not open the camera, and
does not ask for the firmware version. It does not contact Bambu Lab's cloud or any other host.
`report.json` lists what was published, and the check "Only the status request was sent" fails if
that list is anything but the one status request. A test asserts that the capture module contains
exactly one `publish` call.

Two things to know before you run it:

- **The access code goes to whatever answers at the address you give.** The check has no earlier
  certificate fingerprint to compare with, so, like the app's first connection to a printer, it
  signs in to the device at that address. Make sure the address is your printer's.
- The status request is the one the community documentation says not to send more often than
  every five minutes on some models. `validate` sends it once per run; do not run it in a loop.

## What you need

- A PC on the same network as the printer, with Print Farm OS 0.2.0 or later. With the Python
  package the command is `print-farm-os`. With the portable Windows build, run
  `.\print-farm-os.exe` from its folder in its place.
- The printer's **IP address**, **serial number** and **LAN access code**.

Where a P1S, an A1 or an A1 mini shows these is not written here, because this project has not
checked it against Bambu Lab's documentation or against a printer: **see the printer's network
settings screen (unverified).** `print-farm-os discover` prints the address and serial of printers
that announce themselves on the LAN; that relies on community-documented behaviour and is also
not yet verified on hardware.

What Bambu Lab documents about LAN Only Mode, Developer Mode and Authorization Control is quoted
with its sources in [bambu-protocol.md](bambu-protocol.md). Which of these modes a printer must be
in for the sign-in to succeed has not been verified by this project on hardware; if the sign-in is
refused, the report says so, and that result is worth sharing too.

## Run the check

The steps are the same for every model; only `--model` differs.

| Printer | Command |
|---|---|
| P1S | `print-farm-os validate --host <ip> --serial <serial> --model p1s` |
| A1 | `print-farm-os validate --host <ip> --serial <serial> --model a1` |
| A1 mini | `print-farm-os validate --host <ip> --serial <serial> --model a1-mini` |

1. Open PowerShell in a folder where the report may be written.
2. Run the command for your printer. It asks for the access code:

   ```text
   LAN access code (not shown, not stored):
   ```

   Type it and press Enter. Nothing is echoed.
3. Wait for it to finish (60 seconds by default). It prints one line per check, the result and
   the path of the zip.

A printer that is printing gives the most useful capture, because progress, layers and the AMS
change while the check listens. An idle printer is still worth checking.

For scripts, the access code can come from the environment instead of the prompt:

```powershell
$env:PFOS_ACCESS_CODE = '<access code>'
print-farm-os validate --host 192.168.1.50 --serial 01P00A000000000 --model p1s
Remove-Item Env:PFOS_ACCESS_CODE
```

There is deliberately **no command-line option for the access code**: it would end up in the
shell history and in process listings. The code is used for the MQTT sign-in and to search the
output for itself; it is never written to the report, the capture, the console or a log.

### Options

```text
print-farm-os validate --host H --serial S [--port 8883] [--model KEY] [--seconds 60]
                       [--out DIR] [--keep-names]
```

| Option | Meaning |
|---|---|
| `--host` | The printer's IP address or host name. An IP address is recommended. |
| `--serial` | The printer's serial number, 6 to 32 letters and digits (it is part of the MQTT topic). |
| `--port` | MQTT over TLS port, default 8883. |
| `--model` | Registry key: `p1s`, `p1p`, `x1c`, `a1`, `a1-mini`. It names the zip and tells the parsed status whether the model's chamber temperature is a real measurement. |
| `--seconds` | How long to listen, 1 to 3600, default 60. |
| `--out` | Folder for the zip, default the current folder. |
| `--keep-names` | Keep the names of prints and files, and cloud ids, instead of placeholders. |

Exit codes: `0` no check failed; `1` at least one check failed; `2` the session could not be
completed (the printer was not reached, TLS failed, the access code was refused) or the arguments
were wrong. When the printer was not reached at all, no zip is written.

### The checks

| Check | What it tells you |
|---|---|
| TCP port reachable | The address and port answer. FAIL ends the run. |
| TLS handshake | The handshake works with TLS 1.2, the only version the app uses. Shows the cipher. |
| Certificate | SHA-256 fingerprint, key type, expiry, issuer, whether it is self-signed (INFO). |
| Certificate subject | Whether the subject common name equals the serial (INFO). The name itself is not shown. |
| MQTT sign-in with the access code | The CONNACK answer. A refusal ends the run. |
| Same certificate on the MQTT session | The MQTT session presented the certificate seen in the probe, as the app requires. |
| First report after subscribing | Seconds until the first message. |
| Full report after the status request | Whether and when a full state arrived. Without one the app would only see partial updates. |
| Messages are JSON objects | Anything else is ignored by the app (WARN). |
| Report merging / Status mapping | Any exception in the app's own `protocol.merge` or `protocol.to_status` is a FAIL, with the exception and where it was raised. |
| Core status fields present | `gcode_state`, `mc_percent`, `mc_remaining_time`, `nozzle_temper`, `bed_temper`. |
| Reported fields understood | Values the mapping drops or cannot read, with one sample each (WARN). |
| Mapped fields not reported | Keys the mapping reads that this printer did not send (INFO). |
| Print states | `gcode_state` values seen; ones the mapping does not know are a WARN. |
| AMS section | Units, tray slots, loaded materials, the active tray, and entries the mapping would skip. |
| Signed commands required | yes / no / unknown, from `fun` or `flag3` (INFO). Community finding. |
| Report cadence | Messages per minute, full against partial reports, message kinds (INFO). |
| Simulator marker | Whether the target marked its reports as simulated. |
| Only the status request was sent | FAIL if anything else was published. |
| Connection stayed open / Run completed | Shown only when the printer closed the connection early or the run was interrupted with Ctrl+C (WARN). |

`report.md` also holds a table of **every key the status mapping reads**: whether it was reported,
its JSON types, whether the value was understood, and its last value. A test keeps that table in
step with `protocol.py`.

### What is in the zip

`pfos-validation-<model or unknown>-<UTC date-time>.zip` holds:

| File | Content |
|---|---|
| `report.md` | The results table, field coverage, the parsed status and what to do next. |
| `report.json` | The same for programs. |
| `capture.jsonl` | Every message received, redacted: `{"t": seconds since subscribing, "topic": ..., "payload": {...}}` per line. |
| `status.json` | The status Print Farm OS would show for the last state received. |

The report header states the tool version, that the check is read-only, and whether the target
identified itself as a simulator or a replay. A run against the simulator or a replay says
"This is not hardware validation" and never counts as one.

## What is redacted

Redaction is on by default and happens before anything is written. The analysis runs on the
original messages in memory; only redacted data leaves the process.

Replaced:

| What | Becomes |
|---|---|
| The printer's serial, wherever it appears: topics, values, keys, text, any letter case | `SERIAL-REDACTED` |
| The address you gave with `--host` | `HOST-REDACTED` |
| The access code, wherever it appears; values under keys that look like a token, password, key or access code | `REDACTED` |
| Other serials (`sn` of modules and AMS units) | `serial-1`, `serial-2`, ... |
| IP addresses in text; integers under `ip`-like keys (as in `net.info[].ip`) | `ip-1`, ...; the integer becomes `0` |
| Host names under network keys (`host`, `server`, `domain`, ...) | `host-1`, ... |
| Device names (`dev_name`, `printer_name`, ...) | `device-1`, ... |
| MAC addresses, e-mail addresses | `mac-1`, `email-1`, ... |
| URLs, including `rtsp_url` | scheme kept, the rest dropped: `rtsps://url-1` |
| Wi-Fi names | `ssid-1`, ... |
| User identifiers (user id, nickname, account, e-mail) | `user-1`, ... |
| Hardware ids: RFID tag ids, UUIDs, certificates | `id-1`, ... |
| Time zone, region, coordinates and other place keys | `place-1`, ... |
| Print and file names (`subtask_name`, `gcode_file`, ...); a known file extension is kept | `name-1`, `name-2.gcode.3mf`, ... |
| Cloud ids (`task_id`, `subtask_id`, `project_id`, `profile_id`, design and model ids, `md5`) | `id-1`, ... |

Placeholders are stable within one capture: the same input always becomes the same placeholder,
so equal names stay equal and partial reports still merge. `--keep-names` keeps print and file
names and cloud ids; everything else is still replaced.

Kept, because diagnosis needs it: state strings, numbers, temperatures, progress, layers, AMS tray
types, colours and remaining amounts, error and HMS codes, Wi-Fi signal strength, firmware
versions and module names, and the certificate's SHA-256 fingerprint, issuer and expiry date.

After redaction, the raw bytes of every file are searched once more for the serial, the address
and the access code. If one is found, the command stops with an error and writes nothing.

Limits you should know:

- The rules work on key names and on what values look like. A value that identifies you under a
  key the rules do not know, in a shape they do not recognise, would be kept. **Read `report.md`
  and skim `capture.jsonl` before you share them.**
- The certificate fingerprint is unique to your printer. It is kept on purpose.
- The zip is not encrypted.

## Share the result

Open an issue at <https://github.com/projectbin07-stack/print-farm-os/issues/new>, attach the zip
and state:

- the printer model;
- the firmware version shown on the printer (the check does not ask the printer for it);
- whether the printer was printing, and whether LAN Only Mode or Developer Mode was on.

A report from a real printer is what fills the matrix below and what lets a wrong mapping be
corrected with a regression test, because the capture can be replayed.

## Replay a capture

```text
print-farm-os replay CAPTURE [--port 18883] [--speed 1.0] [--loop]
                     [--access-code 12345678] [--serial 00REPLAY0000001]
```

`CAPTURE` is a `capture.jsonl` file or a validation zip.

```powershell
print-farm-os replay .\pfos-validation-p1s-20261210-090000.zip --speed 10 --loop
```

It starts a TLS MQTT server on `127.0.0.1` and prints the values to add it as a printer in Print
Farm OS with the connection kind Bambu LAN: host, port, serial and access code.

- **Everything it sends is marked** `"simulated": true` and `"replay": true` inside `print`, so
  every status, print run and report derived from a replay is labelled simulated. A replay is a
  recording, not a live printer.
- Playback starts when a client subscribes, with the capture's timing divided by `--speed`. When
  it has ended it starts again for the next connection; `--loop` starts it again by itself.
- A status request is answered with the state merged so far (or the capture's first full report
  when nothing has been played yet).
- Pause, resume and stop are ignored: a recording cannot be controlled.
- The certificate is kept in `replay-certs` in the data folder, so the fingerprint the app
  pinned still matches after a restart.

Running `validate` against a replay works and is a quick way to try the kit without a printer.
Its report is headed "REPLAYED CAPTURE ... This is not hardware validation".

## Diagnostics from a running app

```text
GET /api/v1/printers/{printer_id}/diagnostics[?keep_names=true]
```

```powershell
curl.exe http://127.0.0.1:8787/api/v1/printers/1/diagnostics -o diagnostics.json
```

Returns one JSON document with the same redaction as above (the printer's own name is replaced
too, unless `keep_names` is set):

| Key | Content |
|---|---|
| `generated_at`, `version` | When, and which Print Farm OS. |
| `printer` | `id`, `name`, `model_key`, `connection_kind`. |
| `status` | The parsed status, or `null`. |
| `connection` | `link`, `link_detail`, `signing_required`, `certificate_pinned`, `last_message_age_s`, `messages_received`, `full_reports`, `simulated`. |
| `raw` | The last merged raw report, redacted, or `null` without a live connection. |
| `field_coverage` | The same structure as in `report.json`, for the last state, or `null`. |

Unknown printers answer `404`. It reads what the app already holds and sends nothing to the
printer.

## Validation matrix

A cell is filled only from a shared report of a run against a **real** printer, with the firmware
version and the date. Simulator and replay runs never count.

| Check | P1S | A1 | A1 mini |
|---|---|---|---|
| TCP port reachable | not yet tested | not yet tested | not yet tested |
| TLS handshake (TLS 1.2) | not yet tested | not yet tested | not yet tested |
| Certificate subject equals the serial | not yet tested | not yet tested | not yet tested |
| MQTT sign-in with the access code | not yet tested | not yet tested | not yet tested |
| Same certificate on the MQTT session | not yet tested | not yet tested | not yet tested |
| First report after subscribing | not yet tested | not yet tested | not yet tested |
| Full report after the status request | not yet tested | not yet tested | not yet tested |
| Report merging without exception | not yet tested | not yet tested | not yet tested |
| Status mapping without exception | not yet tested | not yet tested | not yet tested |
| Core status fields present | not yet tested | not yet tested | not yet tested |
| Reported fields understood | not yet tested | not yet tested | not yet tested |
| Print states known to the mapping | not yet tested | not yet tested | not yet tested |
| AMS section parsed | not yet tested | not yet tested | not yet tested |
| Signed commands detection | not yet tested | not yet tested | not yet tested |
| Report cadence recorded | not yet tested | not yet tested | not yet tested |
| Capture replays through the app | not yet tested | not yet tested | not yet tested |

Not covered by this kit, and so not in the matrix: pause, resume and stop, starting a print,
discovery, and the camera.
