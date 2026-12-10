"""``print-farm-os validate`` end to end against a simulated printer, over real TLS sockets.

A simulator run proves the tool works. It is not hardware validation, and the report says so.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from print_farm_os.cli import build_parser, main
from print_farm_os.diagnostics import capture as capture_module
from print_farm_os.diagnostics.report import validate
from print_farm_os.live.bambu import protocol
from print_farm_os.sim import SimFarm, SimPrint, SimPrinter

SERIAL = "01P00SIM0000042"
CODE = "s3cr3tC0de"
PRINT_NAME = "Customer Bracket v2"


async def start_farm(
    tmp_path: Path, **kw: Any
) -> tuple[SimFarm, SimPrinter, list[tuple[str, bytes]]]:
    p = SimPrinter(serial=SERIAL, model="p1s", access_code=CODE, seed=1, **kw)
    farm = SimFarm([p], speed=600, tick_s=0.05, cert_dir=tmp_path / "certs")
    (tmp_path / "certs").mkdir(exist_ok=True)
    await farm.start()
    # Record everything any client publishes to this "printer", then pass it on.
    seen: list[tuple[str, bytes]] = []
    broker = farm.handles[SERIAL].broker
    forward = broker._on_publish

    def spy(topic: str, payload: bytes) -> None:
        seen.append((topic, payload))
        forward(topic, payload)

    broker._on_publish = spy
    return farm, p, seen


def members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


async def test_validate_writes_a_redacted_bundle_and_sends_only_the_status_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    farm, p, seen = await start_farm(tmp_path)
    p.start_print(SimPrint(PRINT_NAME, minutes=30, layers=120, grams=40), tray=(0, 2))
    port = farm.handles[SERIAL].port
    out = tmp_path / "out"
    monkeypatch.setenv("PFOS_ACCESS_CODE", CODE)
    argv = ["validate", "--host", "127.0.0.1", "--serial", SERIAL, "--port", str(port)]
    argv += ["--model", "P1S", "--seconds", "2", "--out", str(out)]
    try:
        code = await asyncio.to_thread(main, argv)
    finally:
        await farm.stop()
    console = capsys.readouterr()
    assert code == 0, console.out + console.err

    # Read-only: exactly one message reached the printer, and it is the status request.
    assert seen == [(protocol.request_topic(SERIAL), protocol.pushall())]
    assert farm.handles[SERIAL].commands == []

    zips = list(out.glob("pfos-validation-p1s-*.zip"))
    assert len(zips) == 1
    files = members(zips[0])
    assert set(files) == {"report.md", "report.json", "status.json", "capture.jsonl"}

    # The privacy boundary: nothing identifying in any member, nor on the console.
    for name, data in files.items():
        lowered = data.lower()
        for secret in (SERIAL, CODE, "127.0.0.1", PRINT_NAME, "Bracket"):
            assert secret.lower().encode() not in lowered, f"{secret!r} found in {name}"
    for secret in (SERIAL, CODE, PRINT_NAME):
        assert secret not in console.out and secret not in console.err

    report = json.loads(files["report.json"])
    got = {c["id"]: c["result"] for c in report["checks"]}
    assert {v for v in got.values()} <= {"PASS", "INFO"}, got
    for check in ("tcp", "tls", "mqtt_auth", "certificate_stable", "first_report", "full_report"):
        assert got[check] == "PASS"
    for check in ("merge", "mapping", "core_fields", "fields_understood", "gcode_state", "ams"):
        assert got[check] == "PASS"
    assert got["read_only"] == "PASS" and got["signing"] == "INFO"
    assert report["read_only"] is True and report["summary"]["exit_code"] == 0
    assert report["target"] == {
        "model": "p1s",
        "host": "(not recorded)",
        "port": port,
        "serial": "(not recorded)",
    }
    assert report["messages"]["full"] >= 1 and report["messages"]["count"] > 5
    assert report["redaction"]["replaced"]["name"] >= 1

    # A simulator run must never read like hardware validation.
    assert report["simulated"] is True
    md = files["report.md"].decode()
    assert "SIMULATED TARGET" in md and "This is not hardware validation" in md
    assert "NOTE: the target is a simulator. This is not hardware validation." in console.out

    lines = [json.loads(line) for line in files["capture.jsonl"].decode().splitlines()]
    assert len(lines) == report["messages"]["count"]
    assert {line["topic"] for line in lines} == {"device/SERIAL-REDACTED/report"}
    assert lines[0]["payload"]["print"]["subtask_name"] == "name-1"
    assert [line["t"] for line in lines] == sorted(line["t"] for line in lines)
    status = json.loads(files["status.json"])
    assert status["task_name"] == "name-1" and status["activity"] in ("preparing", "printing")
    assert status["simulated"] is True and status["ams"][0]["trays"][2]["material"] == "PETG"


async def test_keep_names_and_signing_required(tmp_path: Path) -> None:
    farm, p, _seen = await start_farm(tmp_path, signing_required=True)
    p.start_print(SimPrint(PRINT_NAME, minutes=30, layers=120, grams=40))
    try:
        outcome = await asyncio.to_thread(
            validate,
            host="127.0.0.1",
            serial=SERIAL,
            access_code=CODE,
            port=farm.handles[SERIAL].port,
            seconds=1.0,
            out_dir=tmp_path,
            keep_names=True,
        )
    finally:
        await farm.stop()
    assert outcome.exit_code == 0 and outcome.zip_path is not None
    assert outcome.zip_path.name.startswith("pfos-validation-unknown-")
    files = members(outcome.zip_path)
    assert PRINT_NAME.encode() in files["capture.jsonl"]  # names kept on request ...
    for data in files.values():  # ... and still nothing that identifies printer or network
        assert SERIAL.encode() not in data and CODE.encode() not in data
        assert b"127.0.0.1" not in data
    assert outcome.report["signing_required"] == "yes"
    assert "Developer Mode" in outcome.markdown
    assert outcome.report["redaction"]["names_kept"] is True


async def test_a_refused_access_code_is_fatal_and_still_reported(tmp_path: Path) -> None:
    farm, _p, seen = await start_farm(tmp_path)
    try:
        outcome = await asyncio.to_thread(
            validate,
            host="127.0.0.1",
            serial=SERIAL,
            access_code="wr0ngC0de",
            port=farm.handles[SERIAL].port,
            model="p1s",
            seconds=1.0,
            out_dir=tmp_path,
        )
        rejected = farm.handles[SERIAL].broker.rejected
    finally:
        await farm.stop()
    assert outcome.exit_code == 2 and rejected == 1
    assert seen == []  # nothing was published without a session
    got = {c["id"]: c["result"] for c in outcome.report["checks"]}
    assert got["tcp"] == "PASS" and got["tls"] == "PASS" and got["mqtt_auth"] == "FAIL"
    assert outcome.report["summary"]["fatal"] == "the printer refused the access code"
    assert outcome.zip_path is not None
    for data in members(outcome.zip_path).values():
        assert b"wr0ngC0de" not in data and SERIAL.encode() not in data
    assert "Read the access code again" in outcome.markdown


def test_an_unreachable_printer_is_fatal_and_leaves_no_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PFOS_ACCESS_CODE", CODE)
    argv = ["validate", "--host", "127.0.0.1", "--serial", SERIAL, "--port", "1"]
    assert main([*argv, "--seconds", "1", "--out", str(tmp_path)]) == 2
    console = capsys.readouterr().out
    assert "[FAIL] TCP port reachable" in console and "No report was written" in console
    assert "127.0.0.1" not in console and SERIAL not in console and CODE not in console
    assert list(tmp_path.iterdir()) == []


def test_the_access_code_never_comes_from_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = build_parser()
    args = parser.parse_args(["validate", "--host", "h", "--serial", "s"])
    assert args.port == 8883 and args.seconds == 60.0 and not args.keep_names
    assert not any("code" in name or "pass" in name for name in vars(args))
    for flag in ("--access-code", "--code", "--password"):
        with pytest.raises(SystemExit):
            parser.parse_args(["validate", "--host", "h", "--serial", "s", flag, "x"])
    capsys.readouterr()

    # Without the environment variable and without a terminal there is nothing to ask.
    monkeypatch.delenv("PFOS_ACCESS_CODE", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert (
        main(["validate", "--host", "127.0.0.1", "--serial", SERIAL, "--out", str(tmp_path)]) == 2
    )
    assert "PFOS_ACCESS_CODE" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--serial", SERIAL, "--model", "ender-3"],
        ["--serial", SERIAL, "--seconds", "0"],
        ["--serial", SERIAL, "--port", "70000"],
        ["--serial", "+"],  # an MQTT wildcard is not a serial
        ["--serial", "short"],
    ],
)
def test_bad_arguments_are_refused_before_connecting(
    extra: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PFOS_ACCESS_CODE", CODE)
    assert main(["validate", "--host", "127.0.0.1", "--out", str(tmp_path), *extra]) == 2
    assert "error:" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_the_session_has_one_publish_call_and_it_is_the_status_request() -> None:
    source = inspect.getsource(capture_module)
    assert source.count(".publish(") == 1
    request = inspect.getsource(capture_module._request_status)
    assert ".publish(" in request and "protocol.pushall()" in request
    assert "print_command" not in source
