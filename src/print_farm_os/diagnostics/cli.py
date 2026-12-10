"""Command-line entry points of the validation kit, registered by ``print_farm_os.cli``.

``validate`` checks one real printer without changing anything on it and writes a redacted
report. ``replay`` serves a recorded capture as a simulated printer.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import os
import re
import sys
from pathlib import Path
from typing import Any

from .. import __version__

ACCESS_CODE_ENV = "PFOS_ACCESS_CODE"
_SERIAL = re.compile(r"^[A-Za-z0-9]{6,32}$")


def _say(text: str = "", *, error: bool = False) -> None:
    """Print without failing on a console that cannot show a character."""
    stream = sys.stderr if error else sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    stream.write(text.encode(encoding, errors="replace").decode(encoding, errors="replace") + "\n")
    stream.flush()


def read_access_code() -> str | None:
    """The LAN access code from the environment or a hidden prompt. Never from the command line."""
    code = os.environ.get(ACCESS_CODE_ENV, "").strip()
    if code:
        return code
    if sys.stdin is not None and sys.stdin.isatty():
        return getpass.getpass("LAN access code (not shown, not stored): ").strip() or None
    return None


def cmd_validate(args: argparse.Namespace) -> int:
    from ..services.registry import has_chamber_sensor, printer_spec, registry
    from .redact import RedactionError
    from .report import validate, verdict

    model: str | None = None
    if args.model:
        spec = printer_spec(args.model)
        if spec is None:
            known = ", ".join(sorted(p.key for p in registry().printers))
            _say(f"error: unknown model {args.model!r}; known models: {known}", error=True)
            return 2
        model = spec.key
    if not 1 <= args.seconds <= 3600:
        _say("error: --seconds must be between 1 and 3600", error=True)
        return 2
    if not 1 <= args.port <= 65535:
        _say("error: --port must be between 1 and 65535", error=True)
        return 2
    if not args.host.strip():
        _say("error: --host must not be empty", error=True)
        return 2
    if not _SERIAL.match(args.serial.strip()):
        # The serial becomes part of an MQTT topic; the app applies the same rule.
        _say("error: --serial must be 6-32 letters and digits", error=True)
        return 2
    code = read_access_code()
    if not code:
        _say(
            f"error: no access code. Set the {ACCESS_CODE_ENV} environment variable, or run this "
            "in a terminal to be asked for it. It is never taken from the command line.",
            error=True,
        )
        return 2

    _say(f"Print Farm OS {__version__}: read-only printer check")
    _say(
        f"Model {model or 'not given'}, port {args.port}. The address, serial and access code "
        "are not written to the report."
    )
    _say("Connecting ...")
    try:
        outcome = validate(
            host=args.host.strip(),
            serial=args.serial.strip(),
            access_code=code,
            port=args.port,
            model=model,
            seconds=args.seconds,
            out_dir=Path(args.out),
            keep_names=args.keep_names,
            chamber_sensor=has_chamber_sensor(model) if model else False,
            on_progress=_say,
        )
    except RedactionError as exc:
        _say(f"error: {exc}", error=True)
        return 2
    except OSError as exc:
        _say(f"error: could not write the report: {exc}", error=True)
        return 2
    report = outcome.report
    _say()
    for check in report["checks"]:
        _say(f"[{check['result']:4}] {check['title']}: {check['detail']}")
    s = report["summary"]
    _say()
    if report["replay"]:
        _say("NOTE: the target is a capture replay. This is not hardware validation.")
    elif report["simulated"]:
        _say("NOTE: the target is a simulator. This is not hardware validation.")
    _say(
        f"Result: {verdict(report)} "
        f"({s['passed']} passed, {s['warnings']} warnings, {s['failed']} failed)"
    )
    if outcome.zip_path is not None:
        _say(f"Report: {outcome.zip_path}")
    else:
        _say(
            "No report was written: the printer was not reached. Check that it is switched on, "
            "on this network, and that the address and port are right."
        )
    return outcome.exit_code


async def _serve_replay(server: Any, port: int, source: str) -> None:
    capture = server.capture
    await server.start(port)
    _say(
        f"Replaying {len(capture.frames)} messages spanning {capture.duration_s:.0f} s "
        f"at {server.speed:g}x from {source}" + (" (looping)" if server.loop else "")
    )
    if capture.skipped:
        _say(f"{capture.skipped} lines held no usable report and are skipped.")
    _say("Add it as a printer in Print Farm OS (connection: Bambu LAN):")
    _say(
        f"  host {server.host}   port {server.port}   serial {server.serial}   "
        f"access code {server.access_code}"
    )
    _say(
        "Everything it sends is marked simulated: a replay is a recording, not a live printer. "
        "Playback starts when the app connects. Ctrl+C to stop."
    )
    announced = False
    try:
        while True:
            await asyncio.sleep(0.5)
            if server.finished.is_set() and not announced and not server.loop:
                announced = True
                _say("The capture has been played once. Still serving; reconnect to replay it.")
            if not server.finished.is_set():
                announced = False
    finally:
        await server.stop()


def cmd_replay(args: argparse.Namespace) -> int:
    from ..config import default_data_dir
    from .replay import CaptureError, ReplayServer, load_capture

    path = Path(args.capture)
    try:
        capture = load_capture(path)
        server = ReplayServer(
            capture,
            serial=args.serial,
            access_code=args.access_code,
            speed=args.speed,
            loop=args.loop,
            # Kept between runs so the app's pinned certificate still matches after a restart.
            cert_dir=default_data_dir() / "replay-certs",
            reuse_certificate=True,
        )
    except CaptureError as exc:
        _say(f"error: {exc}", error=True)
        return 2
    try:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(_serve_replay(server, args.port, capture.source))
    except OSError as exc:
        _say(f"error: could not serve on port {args.port}: {exc}", error=True)
        return 2
    return 0


def add_parsers(sub: Any) -> None:
    """Register this package's subcommands on the main parser's subparsers object."""
    v = sub.add_parser(
        "validate",
        help="read-only check of one printer over the LAN; writes a redacted report",
        description=(
            "Check how one real printer answers on the LAN without changing anything on it. "
            "The only message sent is the status request the app also sends. The access code "
            f"comes from the {ACCESS_CODE_ENV} environment variable or a hidden prompt, never "
            "from the command line. Writes a zip that is safe to share."
        ),
    )
    v.add_argument("--host", required=True, help="the printer's IP address or host name")
    v.add_argument("--serial", required=True, help="the printer's serial number")
    v.add_argument("--port", type=int, default=8883)
    v.add_argument("--model", help="registry key of the model (p1s, a1, a1-mini ...)")
    v.add_argument("--seconds", type=float, default=60.0, help="how long to listen (default 60)")
    v.add_argument("--out", default=".", help="directory for the report zip (default: here)")
    v.add_argument(
        "--keep-names",
        action="store_true",
        help="keep the names of prints and files instead of replacing them with placeholders",
    )
    v.set_defaults(fn=cmd_validate)

    r = sub.add_parser(
        "replay",
        help="serve a recorded capture as a simulated printer",
        description=(
            "Serve a capture.jsonl, or a validation zip, as a TLS MQTT printer on this PC. "
            "Everything it sends is marked simulated."
        ),
    )
    r.add_argument("capture", help="capture.jsonl or a pfos-validation-*.zip")
    r.add_argument("--port", type=int, default=18883)
    r.add_argument("--speed", type=float, default=1.0, help="time multiplier (default 1)")
    r.add_argument("--loop", action="store_true", help="start again when the capture ends")
    r.add_argument("--access-code", default="12345678", help="code the replay will accept")
    r.add_argument("--serial", default="00REPLAY0000001", help="serial the replay answers to")
    r.set_defaults(fn=cmd_replay)
