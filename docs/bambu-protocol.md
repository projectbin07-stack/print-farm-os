# Bambu Lab LAN interface: what Print Farm OS relies on

Bambu Lab publishes **no** MQTT, FTP or camera specification. Only the network ports, LAN Only
Mode, Developer Mode and the 2025 Authorization Control change are documented by Bambu Lab.
Everything else below is **community reverse engineering**, and a firmware update can change it.
Print Farm OS labels each fact with its basis and uses only what is listed here.

All sources were read on 2026-12-09. Community sources are pinned to a commit:

- **OBA**: OpenBambuAPI, `https://github.com/Doridian/OpenBambuAPI/blob/cc383a2c96576a9f53391c879acfb8dca5c534e4/`
- **HA**: ha-bambulab pybambu, `https://github.com/greghesp/ha-bambulab/blob/834aed1b6b8d023dc1785103833137fba86e70f5/custom_components/bambu_lab/pybambu/`
- **Ports**: Bambu Lab wiki, <https://wiki.bambulab.com/en/general/printer-network-ports> (official)

## Status: what is and is not validated

| Area | Implemented | Validated against |
|---|---|---|
| MQTT connect, subscribe, pushall, report parsing | yes | the bundled simulator only; **not yet against a real printer** |
| Pause / resume / stop | yes | simulator only |
| SSDP discovery listener | yes | simulator only |
| Starting a print (FTPS upload + `project_file`) | **no** | sources disagree on fields (see below) |
| Camera | **no** | — |

Hardware validation on the P1S, A1 and A1 mini is tracked as a release requirement in the README; until
it is done, Print Farm OS does not claim compatibility with any printer.

## Firmware Authorization Control (official)

Announced 16 Jan 2025 (<https://blog.bambulab.com/firmware-update-introducing-new-authorization-control-system-2/>).
First firmware with it: X1/X1C 01.08.05.00, P1P/P1S 01.08.02.00, A1 and A1 mini 01.05.00.00 (Bambu
Lab firmware release histories on the wiki). With it, the printer rejects control commands from
unauthorised software, including starting prints and motion/temperature control. **MQTT status
pushes are unaffected** (<https://wiki.bambulab.com/en/software/third-party-integration>).

**Developer Mode** exists only inside **LAN Only Mode**; it disables Authorization Control and
"will open the MQTT channel, live stream, and FTP"
(<https://wiki.bambulab.com/en/knowledge-sharing/enable-developer-mode>). In practice:

- Monitoring works with LAN Only Mode and the access code.
- Pause / resume / stop from Print Farm OS needs Developer Mode on current firmware.

Print Farm OS reports whether the printer says signing is required (community: hex `print.fun`
bit `0x20000000`, or `flag3` bit `0x10` where `fun` is empty; HA `models.py`) so the UI can
explain why a command was refused instead of failing silently.

## MQTT (community, port official)

- Port **8883** (official, Ports wiki), TLS, MQTT 3.1.1 (HA), username `bblp`, password = LAN access code (OBA `mqtt.md`).
- The printer's certificate is issued by a Bambu Lab CA with CN = serial (OBA `tls.md`). Print Farm OS
  does not bundle that CA. It pins the certificate's SHA-256 fingerprint on first successful
  connection (trust on first use) and refuses to connect if it changes; see `docs/security.md`.
- TLS is capped at 1.2: HA notes newer firmware hangs on TLS 1.3.
- Subscribe `device/{SERIAL}/report`; publish to `device/{SERIAL}/request` (OBA, HA).
- `{"pushing":{"sequence_id":"0","command":"pushall"}}` requests the full state (HA form; OBA adds
  `version` and `push_target`). P1-series printers then send only **changed fields**, so reports
  are merged into a cached state (OBA). OBA advises not to pushall more than every 5 minutes on the
  P1P; Print Farm OS sends one on connect and then at most every 5 minutes.
- Commands: `{"print":{"sequence_id":"<n>","command":"pause"|"resume"|"stop","param":""}}` (OBA).

### Fields used from `print`

| Field | Type | Meaning | Print Farm OS field |
|---|---|---|---|
| `gcode_state` | string, upper case | IDLE, PREPARE, RUNNING, PAUSE, FINISH, FAILED, (INIT, SLICING) | `activity` |
| `mc_percent` | int | progress % | `progress_pct` |
| `mc_remaining_time` | int, **minutes** | time left | `remaining_min` |
| `layer_num`, `total_layer_num` | int | layers | `layer`, `total_layers` |
| `nozzle_temper`, `nozzle_target_temper` | float °C | | `nozzle_c`, `nozzle_target_c` |
| `bed_temper`, `bed_target_temper` | float °C | | `bed_c`, `bed_target_c` |
| `chamber_temper` | float °C | used only for models whose registry entry says the report carries a usable chamber temperature (X1C) | `chamber_c` |
| `subtask_name` | string | name of the running print | `task_name` |
| `print_error` | int | non-zero is an error code | `errors` |
| `hms` | list of `{attr:int, code:int}` | HMS code `HMS_AAAA_AAAA_CCCC_CCCC` | `errors` |
| `wifi_signal` | string, e.g. `-45dBm` | | `wifi_dbm` |
| `spd_lvl` | int 1–4 | silent, standard, sport, ludicrous | `speed_level` |

The A1 reports a `chamber_temper` although it has no chamber sensor (HA mock data), which is why
the registry's `chamber_temperature` fact gates it.

### AMS (community)

`print.ams.ams[]`: `id`, `humidity` (a **1–5 index**, not %), `temp`, `tray[]`. Each tray:
`id`, `tray_type`, `tray_color` (`RRGGBBAA`), `remain` (%, negative = unknown), `tray_sub_brands`.
An empty slot has only `id`. `ams.tray_now`: `"255"` none, `"254"` external spool, else
`unit*4 + slot`. `vt_tray` is the external spool. The A1's AMS lite uses the same shape and reports
`temp:"0.0"`, which Print Farm OS treats as not reported.

## SSDP discovery

Official: discovery uses UDP ports 1990 and 2021, SSDP (Ports wiki). Community (gist copying a real
printer reply, <https://gist.github.com/Alex-Schaefer/72a9e2491a42da2ef99fb87601955cc3>): the printer
sends `NOTIFY` messages to UDP 2021 with `Location: <ip>`, `USN: <serial>`, `DevModel.bambu.com`,
`DevName.bambu.com`, `DevConnect.bambu.com` (`lan`/`cloud`), `DevBind.bambu.com`. The model code in
`DevModel.bambu.com` is matched to registry printers through `slicer_model_id`; this match is
community-sourced (C11 P1P, C12 P1S, N1 A1 mini, N2S A1, `3DPrinter-X1-Carbon` X1C).

## Not implemented, and why

- **Starting prints remotely.** Needs FTPS upload (port 990) and the `project_file` command. OBA and HA
  disagree on field spelling (`bed_levelling`/`bed_leveling`) and the `ams_mapping` layout, and no
  source documents the upload path. Until it is checked on real hardware, Print Farm OS dispatches a
  job by telling the operator which printer and plate to send from Bambu Studio, then **matches the
  running print by its `subtask_name`**.
- **Camera.** P1/A1 send JPEG frames over TLS port 6000; X1 uses RTSPS on 322 (ports official, format
  OBA `video.md`). Planned after hardware validation.
