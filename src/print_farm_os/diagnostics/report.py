"""Turn a validation session into checks, a report and the zip that is safe to share."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import __version__
from ..live.bambu import protocol
from .analysis import Analysis, analyze, describe_signing
from .capture import Session, run_session
from .redact import Redactor, redact_status

PASS, FAIL, WARN, INFO = "PASS", "FAIL", "WARN", "INFO"
ISSUES_URL = "https://github.com/projectbin07-stack/print-farm-os/issues/new"
SCHEMA = 1


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    result: str
    detail: str


@dataclass
class Outcome:
    exit_code: int
    report: dict[str, Any]
    zip_path: Path | None
    markdown: str


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def build_checks(session: Session, a: Analysis, serial: str, seconds: float) -> list[Check]:
    """The ordered checks of one run. Details may hold raw text: they are redacted by the caller."""
    out: list[Check] = []

    def add(cid: str, title: str, result: str, detail: str) -> None:
        out.append(Check(cid, title, result, detail))

    if session.tcp_error:
        add("tcp", "TCP port reachable", FAIL, f"could not connect: {session.tcp_error}")
        return out
    add("tcp", "TCP port reachable", PASS, f"connected in {session.tcp_ms or 0:.0f} ms")

    tls = session.tls
    if session.tls_error or tls is None:
        add("tls", "TLS handshake", FAIL, session.tls_error or "no TLS information")
        return out
    add(
        "tls",
        "TLS handshake",
        PASS,
        f"{tls.version or 'unknown version'}, cipher {tls.cipher or 'unknown'} "
        "(the app allows TLS 1.2 only)",
    )
    if tls.parse_error:
        add("certificate", "Certificate", WARN, f"could not be parsed: {tls.parse_error}")
    else:
        add(
            "certificate",
            "Certificate",
            INFO,
            f"SHA-256 fingerprint {tls.fingerprint}; key {tls.key}; valid until {tls.not_after}; "
            f"issuer {tls.issuer or 'not stated'}; "
            f"self-signed: {'yes' if tls.self_signed else 'no'}",
        )
        cn = tls.subject_cn
        if cn is None:
            subject = "the certificate has no subject common name"
        elif cn.lower() == serial.lower():
            subject = "the subject common name equals the serial, as the community notes describe"
        else:
            subject = (
                f"the subject common name ({len(cn)} characters) differs from the serial; "
                "the app pins the fingerprint, so this does not affect it"
            )
        add("certificate_subject", "Certificate subject", INFO, subject)

    if session.auth_refused:
        add(
            "mqtt_auth",
            "MQTT sign-in with the access code",
            FAIL,
            f"refused ({session.connack_text}): the access code was not accepted",
        )
        return out
    if session.certificate_matches_probe is False:
        add(
            "certificate_stable",
            "Same certificate on the MQTT session",
            FAIL,
            "the certificate changed between the probe and the MQTT session; the app would "
            "refuse this connection",
        )
        return out
    if not session.connected:
        add(
            "mqtt_auth",
            "MQTT sign-in with the access code",
            FAIL,
            session.mqtt_error or "no connection",
        )
        return out
    add(
        "mqtt_auth", "MQTT sign-in with the access code", PASS, f"accepted ({session.connack_text})"
    )
    add(
        "certificate_stable",
        "Same certificate on the MQTT session",
        PASS,
        "the MQTT session presented the certificate seen in the probe",
    )

    listened = f"{session.duration_s:.0f} s"
    if a.first_report_s is None:
        add("first_report", "First report after subscribing", FAIL, f"none in {listened}")
    else:
        add("first_report", "First report after subscribing", PASS, f"{a.first_report_s:.2f} s")
    if a.first_full_s is None:
        add(
            "full_report",
            "Full report after the status request",
            FAIL,
            f"no full report in {listened}; the app would only ever see partial updates",
        )
    else:
        add(
            "full_report",
            "Full report after the status request",
            PASS,
            f"after {a.first_full_s:.2f} s, with {a.first_full_keys} keys in print",
        )
    if a.messages:
        if a.non_json:
            add(
                "json",
                "Messages are JSON objects",
                WARN,
                f"{a.non_json} of {a.messages} were not; the app ignores those",
            )
        else:
            add("json", "Messages are JSON objects", PASS, f"all {a.messages}")
        add(
            "merge",
            "Report merging (protocol.merge)",
            FAIL if a.merge_errors else PASS,
            "; ".join(a.merge_errors) if a.merge_errors else "no exception",
        )
        add(
            "mapping",
            "Status mapping (protocol.to_status)",
            FAIL if a.mapping_errors else PASS,
            "; ".join(a.mapping_errors) if a.mapping_errors else "no exception",
        )
        cov = a.coverage
        missing = cov.get("missing_core") or []
        if a.first_full_s is None and missing:
            add(
                "core_fields",
                "Core status fields present",
                FAIL,
                "missing (no full report was received): " + ", ".join(missing),
            )
        elif missing:
            add("core_fields", "Core status fields present", FAIL, "missing: " + ", ".join(missing))
        else:
            add("core_fields", "Core status fields present", PASS, "all present")
        bad = cov.get("not_understood") or []
        if bad:
            rows = {r["path"]: r for r in cov["fields"]}
            parts = [
                f"{p} ({rows[p]['not_understood_sample']})"
                if rows[p]["not_understood_sample"]
                else p
                for p in bad
            ]
            add(
                "fields_understood",
                "Reported fields understood",
                WARN,
                "values the mapping drops or cannot read: " + ", ".join(parts),
            )
        else:
            add(
                "fields_understood",
                "Reported fields understood",
                PASS,
                f"all {cov.get('present', 0)} mapped fields that were reported",
            )
        absent = [r["path"] for r in cov["fields"] if not r["present"] and not r["core"]]
        add(
            "fields_absent",
            "Mapped fields not reported",
            INFO,
            ", ".join(absent) if absent else "none: every mapped field was reported",
        )
        if not a.states_seen:
            add("gcode_state", "Print states (gcode_state)", WARN, "no gcode_state was reported")
        elif a.unknown_states:
            add(
                "gcode_state",
                "Print states (gcode_state)",
                WARN,
                f"unknown to the mapping: {', '.join(a.unknown_states)} "
                f"(seen: {', '.join(a.states_seen)}); they show as activity 'unknown'",
            )
        else:
            add("gcode_state", "Print states (gcode_state)", PASS, ", ".join(a.states_seen))
        ams = a.ams
        if not ams.get("reported"):
            add("ams", "AMS section", INFO, "no AMS section in the reports")
        else:
            summary = (
                f"{_plural(ams['units'], 'unit')}, {_plural(ams['tray_slots'], 'tray slot')}, "
                f"{ams['trays_loaded']} loaded"
                + (f" ({', '.join(ams['materials'])})" if ams["materials"] else "")
                + f"; tray_now {ams['tray_now']!r}"
                + (
                    f" = unit {ams['active_tray'][0]} slot {ams['active_tray'][1]}"
                    if ams["active_tray"]
                    else " = no active tray"
                )
            )
            if ams["problems"]:
                add("ams", "AMS section", WARN, summary + "; " + "; ".join(ams["problems"]))
            else:
                add("ams", "AMS section", PASS, summary)
        signing = describe_signing(a)
        note = {
            "yes": "pause, resume and stop from Print Farm OS will be refused unless Developer "
            "Mode is on",
            "no": "the printer does not announce Authorization Control",
            "unknown": "neither flag was reported",
        }[signing]
        add(
            "signing",
            "Signed commands required",
            INFO,
            f"{signing} (fun={a.fun!r}, flag3={a.flag3!r}): {note}",
        )
        rate = f"{a.per_minute:.0f} per minute" if a.per_minute is not None else "rate unknown"
        kinds = ", ".join(f"{k} x{v}" for k, v in sorted(a.kinds.items()))
        add(
            "cadence",
            "Report cadence",
            INFO,
            f"{a.messages} messages in {listened} ({rate}): {a.full} full, {a.delta} partial"
            + (f"; kinds: {kinds}" if kinds else ""),
        )
    if a.simulated:
        marker = "yes: this target marks its reports as simulated"
    else:
        marker = "no" if a.messages else "unknown: no report was received"
    if a.replay:
        marker = "yes: this target is replaying a recorded capture"
    add("simulated", "Simulator marker", INFO, marker)

    requests = [protocol.decode(p) for _t, p in session.published]
    only_status = all(
        isinstance(r, dict) and list(r) == ["pushing"] and r["pushing"].get("command") == "pushall"
        for r in requests
    )
    add(
        "read_only",
        "Only the status request was sent",
        PASS if only_status and len(requests) == 1 else FAIL,
        f"{_plural(len(requests), 'message')} published: "
        + ("the status request (pushall)" if only_status else "unexpected content"),
    )
    if session.closed_early:
        add("connection", "Connection stayed open", WARN, session.closed_early)
    if session.interrupted:
        add("interrupted", "Run completed", WARN, f"interrupted after {listened} of {seconds:g} s")
    return out


def _exit_code(session: Session, checks: list[Check]) -> int:
    if session.fatal:
        return 2
    return 1 if any(c.result == FAIL for c in checks) else 0


def build_report(
    session: Session,
    a: Analysis,
    *,
    serial: str,
    port: int,
    model: str | None,
    seconds: float,
    redactor: Redactor,
) -> tuple[dict[str, Any], int]:
    raw_checks = build_checks(session, a, serial, seconds)
    code = _exit_code(session, raw_checks)
    checks = [asdict(c) | {"detail": redactor.text(c.detail)} for c in raw_checks]
    counts = {r: sum(1 for c in raw_checks if c.result == r) for r in (PASS, WARN, FAIL, INFO)}
    coverage = json.loads(json.dumps(a.coverage)) if a.coverage else {}
    for row in coverage.get("fields", []):
        for key in ("sample", "not_understood_sample"):
            if isinstance(row.get(key), str):
                row[key] = redactor.text(row[key])
    coverage["unmapped_print_keys"] = [
        redactor.text(k) for k in coverage.get("unmapped_print_keys", [])
    ]
    status = redact_status(a.status.to_dict(), redactor) if a.status is not None else None
    published = []
    for topic, payload in session.published:
        published.append(
            {"topic": redactor.topic(topic), "payload": redactor.payload(protocol.decode(payload))}
        )
    report: dict[str, Any] = {
        "tool": f"print-farm-os {__version__}",
        "kind": "hardware-validation",
        "schema": SCHEMA,
        "read_only": True,
        "started_at": session.started_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "listened_s": round(session.duration_s, 1),
        "requested_s": seconds,
        "target": {
            "model": model,
            "host": "(not recorded)",
            "port": port,
            "serial": "(not recorded)",
        },
        "simulated": a.simulated,
        "replay": a.replay,
        "signing_required": describe_signing(a) if a.messages else None,
        "summary": {
            "passed": counts[PASS],
            "warnings": counts[WARN],
            "failed": counts[FAIL],
            "info": counts[INFO],
            "fatal": session.fatal,
            "exit_code": code,
        },
        "checks": checks,
        "messages": a.messages_summary(),
        "field_coverage": coverage,
        "published": published,
        "status": status,
        "redaction": {"names_kept": redactor.keep_names, "replaced": {}},
    }
    return report, code


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def verdict(report: dict[str, Any]) -> str:
    s = report["summary"]
    if s["fatal"]:
        return f"Could not complete: {s['fatal']}."
    if s["failed"]:
        return f"{_plural(s['failed'], 'check')} failed."
    extra = f" ({_plural(s['warnings'], 'warning')})" if s["warnings"] else ""
    return f"All checks passed{extra}."


def _next_steps(report: dict[str, Any]) -> list[str]:
    ids = {c["id"]: c for c in report["checks"]}
    steps: list[str] = []
    if report["simulated"]:
        steps.append(
            "This run was against a simulator or a replay. It shows that the tool works, not "
            "that a printer does. Run it against a real printer to validate hardware."
        )
    if ids.get("tcp", {}).get("result") == FAIL:
        steps.append(
            "The printer was not reachable. Check that it is switched on, that this PC is on "
            "the same network, that the address is right and that nothing blocks TCP port 8883."
        )
    if ids.get("mqtt_auth", {}).get("result") == FAIL:
        steps.append(
            "The sign-in was refused. Read the access code again from the printer's screen "
            "(it changes when LAN access is reset) and check the serial number."
        )
    if report.get("signing_required") == "yes":
        steps.append(
            "The printer asks for signed commands. Monitoring works, but pause, resume and stop "
            "from Print Farm OS need Developer Mode (inside LAN Only Mode) on the printer."
        )
    if report["summary"]["failed"] or report["summary"]["warnings"]:
        steps.append(
            "Something here does not match what Print Farm OS expects. Please share this zip "
            "so the mapping can be corrected: nothing in it identifies you or your network."
        )
    steps.append(
        f"Share the result: open an issue at {ISSUES_URL} , attach this zip, and state the "
        "printer model and the firmware version shown on the printer (this check does not ask "
        "the printer for it)."
    )
    steps.append(
        "To watch this capture run through the app, start `print-farm-os replay <this zip>` and "
        "add the replay as a printer. Replayed telemetry is always labelled simulated."
    )
    steps.append(
        "Pausing, resuming, stopping and starting prints are not covered by this check, which "
        "only reads status."
    )
    return steps


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        "# Print Farm OS printer check",
        "",
        f"- Tool: {report['tool']} (`print-farm-os validate`)",
        f"- Started: {report['started_at']}; listened for {report['listened_s']:g} s",
        f"- Model, as stated by the person running it: {report['target']['model'] or 'not given'}",
        "- **Read-only check.** The only message sent to the printer was the status request "
        "(`pushall`) the app also sends. No print, motion, temperature or file command was sent.",
    ]
    if report["replay"]:
        lines.append(
            "- **REPLAYED CAPTURE.** The target was `print-farm-os replay`, not a printer. "
            "This is not hardware validation."
        )
    elif report["simulated"]:
        lines.append(
            "- **SIMULATED TARGET.** The target marked its reports as simulated. "
            "This is not hardware validation."
        )
    elif report["messages"]["count"]:
        lines.append(
            "- The target did not mark its reports as simulated (the bundled simulator and "
            "replays always do)."
        )
    else:
        lines.append("- No report was received, so whether the target is a simulator is not known.")
    kept = "kept" if report["redaction"]["names_kept"] else "replaced with placeholders"
    lines += [
        f"- Redaction: serial, addresses, ids and secrets are removed; print and file names "
        f"are {kept}.",
        "",
        f"## Result: {verdict(report)}",
        "",
        f"{s['passed']} passed, {s['warnings']} warnings, {s['failed']} failed, "
        f"{s['info']} informational.",
        "",
        "| # | Check | Result | Detail |",
        "|---|---|---|---|",
    ]
    for n, c in enumerate(report["checks"], start=1):
        lines.append(f"| {n} | {_cell(c['title'])} | {c['result']} | {_cell(c['detail'])} |")
    cov = report.get("field_coverage") or {}
    if cov.get("fields"):
        lines += [
            "",
            "## Field coverage",
            "",
            "Every key the status mapping reads, and whether this target reported it.",
            "",
            "| Field | Feeds | Reported | JSON types | Understood | Last value |",
            "|---|---|---|---|---|---|",
        ]
        for r in cov["fields"]:
            understood = {True: "yes", False: "NO", None: ""}[r["understood"]]
            lines.append(
                f"| `{r['path']}` | {r['feeds']} | {'yes' if r['present'] else 'no'} | "
                f"{', '.join(r['types'])} | {understood} | {_cell(r['sample'] or '')} |"
            )
        if cov.get("unmapped_print_keys"):
            lines += [
                "",
                "Keys in `print` that the mapping does not read (names only): "
                + ", ".join(f"`{k}`" for k in cov["unmapped_print_keys"]),
            ]
    if report.get("status"):
        lines += [
            "",
            "## Parsed status",
            "",
            "What Print Farm OS would show for the last state received.",
            "",
            "```json",
            json.dumps(report["status"], indent=2, ensure_ascii=False, default=str),
            "```",
        ]
    lines += ["", "## What to do next", ""]
    lines += [f"- {step}" for step in _next_steps(report)]
    lines += [
        "",
        "## Files in this zip",
        "",
        "- `report.md`: this file. `report.json`: the same results for programs.",
        "- `capture.jsonl`: every message received, redacted, one JSON object per line.",
        "- `status.json`: the parsed status.",
        "",
    ]
    return "\n".join(lines)


def _dump(obj: Any, indent: int | None = None) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=indent, default=str)


def capture_entries(session: Session, redactor: Redactor) -> list[dict[str, Any]]:
    """The capture, redacted: one ``{"t", "topic", "payload"}`` object per message received."""
    entries: list[dict[str, Any]] = []
    for t, topic, payload in session.frames:
        decoded = protocol.decode(payload)
        entry: dict[str, Any] = {"t": round(t, 3), "topic": redactor.topic(topic)}
        if decoded is None:
            entry["undecodable"] = True
            entry["bytes"] = len(payload)
        else:
            entry["payload"] = redactor.payload(decoded)
        entries.append(entry)
    return entries


_SAFE_MODEL = re.compile(r"[^a-z0-9\-]+")


def bundle_name(model: str | None, started_at: datetime) -> str:
    key = _SAFE_MODEL.sub("-", (model or "unknown").lower()).strip("-") or "unknown"
    stamp = started_at.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"pfos-validation-{key}-{stamp}.zip"


def bundle_members(
    report: dict[str, Any], entries: list[dict[str, Any]], markdown: str, redactor: Redactor
) -> dict[str, bytes]:
    """The files of the zip as bytes. Raises ``RedactionError`` instead of returning a leak.

    The raw bytes of every member are searched for the serial, the host and the access code
    after redaction; if one is found, nothing is returned and so nothing is written.
    """
    texts = {
        "report.md": redactor.scrub_literals(markdown),
        "report.json": _dump(report, indent=2) + "\n",
        "status.json": _dump(report.get("status"), indent=2) + "\n",
        "capture.jsonl": "".join(
            json.dumps(e, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
            for e in entries
        ),
    }
    members: dict[str, bytes] = {}
    for member, text in texts.items():
        data = text.encode("utf-8")
        redactor.check_clean(data, member)
        members[member] = data
    return members


def write_bundle(out_dir: Path, name: str, members: dict[str, bytes]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    n = 2
    while path.exists():
        path = out_dir / f"{name[:-4]}-{n}.zip"
        n += 1
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for member, data in members.items():
            z.writestr(member, data)
    path.write_bytes(buf.getvalue())
    return path


def validate(
    *,
    host: str,
    serial: str,
    access_code: str,
    port: int = protocol.MQTT_PORT,
    model: str | None = None,
    seconds: float = 60.0,
    out_dir: Path | None = None,
    keep_names: bool = False,
    chamber_sensor: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> Outcome:
    """Run the read-only check against one printer and write the redacted bundle.

    Returns the exit code (0 no failed check, 1 failed checks, 2 the session could not be
    completed), the report and the path of the zip. No zip is written when the printer could
    not be reached at all. Raises ``RedactionError`` rather than write a file that still holds
    the serial, the address or the access code.
    """
    session = run_session(
        host=host,
        port=port,
        serial=serial,
        access_code=access_code,
        seconds=seconds,
        on_progress=on_progress,
    )
    redactor = Redactor(serial=serial, host=host, secrets=[access_code], keep_names=keep_names)
    frames = [(t, protocol.decode(payload)) for t, _topic, payload in session.frames]
    analysis = analyze(frames, chamber_sensor=chamber_sensor)
    report, code = build_report(
        session, analysis, serial=serial, port=port, model=model, seconds=seconds, redactor=redactor
    )
    entries = capture_entries(session, redactor)
    report["redaction"]["replaced"] = redactor.summary()
    # A last pass over everything that will be written: no key, string or number may still
    # hold the serial, the address or the access code, whatever rule missed it.
    report = redactor.scrub(report)
    entries = [redactor.scrub(e) for e in entries]
    markdown = redactor.scrub_literals(render_markdown(report))
    if session.tcp_error:
        # Nothing was learned about the printer, so there is nothing worth keeping or sharing.
        return Outcome(code, report, None, markdown)
    members = bundle_members(report, entries, markdown, redactor)
    path = write_bundle(out_dir or Path.cwd(), bundle_name(model, session.started_at), members)
    return Outcome(code, report, path, markdown)
