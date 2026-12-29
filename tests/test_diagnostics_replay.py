"""``print-farm-os replay``: a recorded capture served as a printer, over real TLS sockets.

Replayed telemetry is a recording. Every message is marked simulated, so nothing the app
derives from a replay can pass for a live printer.
"""

from __future__ import annotations

import asyncio
import json
import threading
import zipfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from print_farm_os.cli import build_parser, main
from print_farm_os.diagnostics.cli import _serve_replay
from print_farm_os.diagnostics.replay import (
    DEFAULT_ACCESS_CODE,
    DEFAULT_SERIAL,
    Capture,
    CaptureError,
    ReplayServer,
    load_capture,
    mark,
    parse_capture,
)
from print_farm_os.diagnostics.report import validate
from print_farm_os.live.bambu import protocol
from print_farm_os.live.bambu.client import BambuConnection, looks_full
from print_farm_os.live.status import Link, PrinterStatus
from print_farm_os.live.trust import TrustStore, fetch_fingerprint
from print_farm_os.sim import SimFarm, SimPrint, SimPrinter

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
REAL_SERIAL = "01P00SIM0000077"
CODE = "s3cr3tC0de"


class Recorder:
    def __init__(self) -> None:
        self.statuses: list[PrinterStatus] = []
        self.lock = threading.Lock()

    def __call__(self, s: PrinterStatus) -> None:
        with self.lock:
            self.statuses.append(s)

    def reports(self) -> list[PrinterStatus]:
        """Statuses built from a report (not the bare link changes around them)."""
        with self.lock:
            return [s for s in self.statuses if s.link == Link.ONLINE and s.raw_state is not None]


async def wait(pred: Callable[[], bool], timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if pred():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


def write_capture(path: Path, steps: int = 12, dt: float = 0.02) -> list[dict[str, Any]]:
    """A capture file as ``validate`` writes it, with no simulator marker: as from a printer."""
    sim = SimPrinter(serial=REAL_SERIAL, model="p1s", seed=3)
    sim.start_print(SimPrint("part", minutes=20, layers=80, grams=30), tray=(0, 1))
    payloads = [sim.full_report()]
    sim.mark_full_sent()
    for _ in range(steps):
        sim.advance(1.0)
        delta = sim.delta_report()
        if delta:
            payloads.append(delta)
    for payload in payloads:
        payload["print"].pop("simulated", None)
    with path.open("w", encoding="utf-8") as f:
        for n, payload in enumerate(payloads):
            entry = {"t": round(n * dt, 3), "topic": "device/SERIAL-REDACTED/report"}
            f.write(json.dumps({**entry, "payload": payload}) + "\n")
    return payloads


def expected_statuses(capture: Capture, printer_id: int = 7) -> list[PrinterStatus]:
    """What the app's own merge and mapping make of the capture, message by message."""
    state: dict[str, Any] = {}
    out = []
    for frame in capture.frames:
        protocol.merge(state, mark(frame.payload))
        out.append(protocol.to_status(printer_id, state, now=NOW))
    return out


def distinct(statuses: list[PrinterStatus]) -> list[PrinterStatus]:
    out: list[PrinterStatus] = []
    for s in statuses:
        if not out or out[-1] != s:
            out.append(s)
    return out


def connect(server: ReplayServer, tmp_path: Path, rec: Recorder) -> BambuConnection:
    conn = BambuConnection(
        printer_id=7,
        host="127.0.0.1",
        port=server.port,
        serial=server.serial,
        access_code=server.access_code,
        trust=TrustStore(tmp_path / "trust"),
        on_status=rec,
        clock=lambda: NOW,  # the connection is not told it is simulated: the payloads say so
    )
    conn.start()
    return conn


# -- capture files ----------------------------------------------------------------------------


def test_parse_capture_orders_frames_and_skips_what_is_not_a_report() -> None:
    text = "\n".join(
        [
            json.dumps({"t": 0.5, "topic": "x", "payload": {"print": {"mc_percent": 2}}}),
            "",
            json.dumps({"t": 0.1, "topic": "x", "payload": {"print": {"mc_percent": 1}}}),
            json.dumps({"t": 0.7, "topic": "x", "undecodable": True, "bytes": 12}),
            json.dumps({"topic": "x", "payload": '{"print": {"mc_percent": 3}}'}),
            json.dumps(["not", "an", "entry"]),
        ]
    )
    capture = parse_capture(text, "demo")
    assert [f.payload["print"]["mc_percent"] for f in capture.frames] == [1, 2, 3]
    # The entry without a time is placed one second after the line before it (0.7).
    assert [f.t for f in capture.frames] == [0.1, 0.5, 1.7]
    assert capture.skipped == 2 and capture.duration_s == pytest.approx(1.6)
    with pytest.raises(CaptureError, match="line 2 is not JSON"):
        parse_capture('{"t": 0, "payload": {}}\n{oops', "demo")
    with pytest.raises(CaptureError, match="holds no report messages"):
        parse_capture('{"t": 0, "undecodable": true}\n', "demo")


def test_load_capture_reads_a_jsonl_file_or_a_validation_zip(tmp_path: Path) -> None:
    jsonl = tmp_path / "capture.jsonl"
    payloads = write_capture(jsonl)
    assert [f.payload for f in load_capture(jsonl).frames] == payloads
    bundle = tmp_path / "pfos-validation-p1s-20261210-090000.zip"
    with zipfile.ZipFile(bundle, "w") as z:
        z.writestr("report.md", "# report")
        z.writestr("capture.jsonl", jsonl.read_bytes())
    from_zip = load_capture(bundle)
    assert [f.payload for f in from_zip.frames] == payloads
    assert from_zip.source == f"{bundle.name}:capture.jsonl"
    empty = tmp_path / "other.zip"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("report.md", "# report")
    with pytest.raises(CaptureError, match=r"contains no capture\.jsonl"):
        load_capture(empty)
    with pytest.raises(CaptureError, match="does not exist"):
        load_capture(tmp_path / "missing.jsonl")
    binary = tmp_path / "photo.jpg"
    binary.write_bytes(b"\xff\xd8\xff\xe0" + bytes(range(256)))
    with pytest.raises(CaptureError, match="not a text capture"):
        load_capture(binary)


def test_every_replayed_payload_is_marked_and_the_capture_is_left_alone() -> None:
    original = {"print": {"gcode_state": "RUNNING"}}
    marked = mark(original)
    assert marked == {"print": {"gcode_state": "RUNNING", "simulated": True, "replay": True}}
    assert original == {"print": {"gcode_state": "RUNNING"}}
    # A message without a print section still ends up labelled once it is merged.
    assert mark({"info": {"command": "get_version"}})["print"] == {
        "simulated": True,
        "replay": True,
    }
    state = protocol.merge({}, mark({"info": {"command": "get_version"}}))
    assert protocol.to_status(1, state, now=NOW).simulated


def test_replay_refuses_values_the_app_would_not_accept(tmp_path: Path) -> None:
    capture = load_capture(_capture_file(tmp_path))
    for kwargs, message in (
        ({"serial": "x"}, "serial must be"),
        ({"access_code": "no spaces"}, "access code must be"),
        ({"speed": 0.0}, "speed must be"),
    ):
        with pytest.raises(CaptureError, match=message):
            ReplayServer(capture, **kwargs)  # type: ignore[arg-type]


def _capture_file(tmp_path: Path) -> Path:
    path = tmp_path / "capture.jsonl"
    write_capture(path)
    return path


# -- through the real client ------------------------------------------------------------------


async def test_the_app_sees_what_the_capture_holds_and_all_of_it_is_simulated(
    tmp_path: Path,
) -> None:
    capture = load_capture(_capture_file(tmp_path))
    assert looks_full(capture.frames[0].payload)
    assert not any("simulated" in f.payload["print"] for f in capture.frames)
    server = ReplayServer(capture, speed=4.0, cert_dir=tmp_path / "certs")
    await server.start()
    rec = Recorder()
    conn = connect(server, tmp_path, rec)
    expected = expected_statuses(capture)
    try:
        await asyncio.wait_for(server.finished.wait(), 10)
        await wait(lambda: bool(rec.reports()) and rec.reports()[-1] == expected[-1])
        got = rec.reports()
        # Same statuses, in the same order, as the app's mapping makes of the capture itself.
        assert distinct(got) == distinct(expected)
        assert len(distinct(expected)) > 5
        assert all(s.simulated for s in got)  # although the capture never said so
        assert expected[-1].task_name == "part" and expected[-1].active_tray == (0, 1)

        # After the end: a status request is answered with the merged final state, and a
        # control command changes nothing, because a recording cannot be controlled.
        sent = server.sent
        await asyncio.to_thread(conn.send, "pause")
        assert conn.request_full_state(force=True)
        await wait(lambda: server.sent == sent + 1)
        await wait(lambda: conn.messages_received == server.sent)
        assert rec.reports()[-1] == expected[-1]
        assert conn.raw_state()["print"]["replay"] is True
        assert server.cycles == 1
    finally:
        await asyncio.to_thread(conn.stop)
        await server.stop()


async def test_playback_restarts_for_a_new_connection_and_can_loop(tmp_path: Path) -> None:
    capture = load_capture(_capture_file(tmp_path))
    final = expected_statuses(capture)[-1]
    server = ReplayServer(capture, speed=20.0, cert_dir=tmp_path / "certs")
    await server.start()
    try:
        for cycle in (1, 2):
            rec = Recorder()
            conn = connect(server, tmp_path, rec)
            try:
                await wait(lambda n=cycle: server.cycles == n and server.finished.is_set())
                await wait(lambda r=rec: bool(r.reports()) and r.reports()[-1] == final)
            finally:
                await asyncio.to_thread(conn.stop)
    finally:
        await server.stop()

    looping = ReplayServer(capture, speed=50.0, loop=True, cert_dir=tmp_path / "certs2")
    await looping.start()
    rec = Recorder()
    conn = connect(looping, tmp_path / "second", rec)
    try:
        await wait(lambda: looping.cycles >= 2)
        assert not looping.finished.is_set()
        # A new cycle starts from the capture's first report again.
        first = expected_statuses(capture)[0]
        assert sum(1 for s in distinct(rec.reports()) if s == first) >= 2
    finally:
        await asyncio.to_thread(conn.stop)
        await looping.stop()


async def test_the_replay_certificate_survives_a_restart_when_asked_to(tmp_path: Path) -> None:
    capture = load_capture(_capture_file(tmp_path))

    async def fingerprint(reuse: bool) -> str:
        server = ReplayServer(capture, cert_dir=tmp_path / "certs", reuse_certificate=reuse)
        port = await server.start()
        try:
            return await asyncio.to_thread(fetch_fingerprint, "127.0.0.1", port)
        finally:
            await server.stop()

    first = await fingerprint(True)
    assert await fingerprint(True) == first  # the app's pinned fingerprint still matches
    assert await fingerprint(False) != first


async def test_a_validation_zip_replays_and_validating_the_replay_says_so(tmp_path: Path) -> None:
    # 1. Capture: the read-only check against a simulated printer.
    sim = SimPrinter(serial=REAL_SERIAL, model="p1s", access_code=CODE, seed=1)
    farm = SimFarm([sim], speed=600, tick_s=0.05, cert_dir=tmp_path / "sim")
    (tmp_path / "sim").mkdir()
    await farm.start()
    sim.start_print(SimPrint("Customer Bracket v2", minutes=30, layers=120, grams=40), tray=(0, 2))
    try:
        first = await asyncio.to_thread(
            validate,
            host="127.0.0.1",
            serial=REAL_SERIAL,
            access_code=CODE,
            port=farm.handles[REAL_SERIAL].port,
            model="p1s",
            seconds=1.0,
            out_dir=tmp_path / "out",
        )
    finally:
        await farm.stop()
    assert first.exit_code == 0 and first.zip_path is not None

    # 2. Replay the zip and connect the app's real client to it.
    capture = load_capture(first.zip_path)
    assert len(capture.frames) == first.report["messages"]["count"] and capture.skipped == 0
    server = ReplayServer(capture, speed=20.0, cert_dir=tmp_path / "certs")
    port = await server.start()
    rec = Recorder()
    conn = connect(server, tmp_path, rec)
    final = expected_statuses(capture)[-1]
    try:
        await asyncio.wait_for(server.finished.wait(), 10)
        await wait(lambda: bool(rec.reports()) and rec.reports()[-1] == final)
        assert final.task_name == "name-1"  # the capture was redacted before it was written
        assert final.simulated and final.ams[0].trays[2].material == "PETG"
        assert all(s.simulated for s in rec.reports())
    finally:
        await asyncio.to_thread(conn.stop)

    # 3. The check run against the replay must say it looked at a recording.
    try:
        second = await asyncio.to_thread(
            validate,
            host="127.0.0.1",
            serial=DEFAULT_SERIAL,
            access_code=DEFAULT_ACCESS_CODE,
            port=port,
            model="p1s",
            seconds=1.0,
            out_dir=tmp_path / "out2",
        )
    finally:
        await server.stop()
    assert second.exit_code == 0, second.markdown
    assert second.report["replay"] is True and second.report["simulated"] is True
    assert "REPLAYED CAPTURE" in second.markdown
    assert "This is not hardware validation" in second.markdown


# -- command line -----------------------------------------------------------------------------


def test_replay_arguments_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args = build_parser().parse_args(["replay", "capture.jsonl"])
    assert (args.port, args.speed, args.loop) == (18883, 1.0, False)
    assert (args.access_code, args.serial) == (DEFAULT_ACCESS_CODE, DEFAULT_SERIAL)
    monkeypatch.setenv("PFOS_DATA_DIR", str(tmp_path / "data"))
    assert main(["replay", str(tmp_path / "missing.jsonl")]) == 2
    assert "does not exist" in capsys.readouterr().err
    capture = _capture_file(tmp_path)
    assert main(["replay", str(capture), "--speed", "0"]) == 2
    assert "speed must be" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()  # nothing is written before the replay starts


async def test_replay_command_says_how_to_add_it_and_serves(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = load_capture(_capture_file(tmp_path))
    server = ReplayServer(capture, speed=20.0, cert_dir=tmp_path / "certs")
    task = asyncio.create_task(_serve_replay(server, 0, capture.source))
    rec = Recorder()
    conn: BambuConnection | None = None
    try:
        await wait(lambda: server.port != 0)
        conn = connect(server, tmp_path, rec)
        await wait(lambda: server.finished.is_set() and bool(rec.reports()))
        await asyncio.sleep(0.6)  # the command notices the end on its next look
    finally:
        if conn is not None:
            await asyncio.to_thread(conn.stop)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    out = capsys.readouterr().out
    assert f"Replaying {len(capture.frames)} messages" in out
    assert f"host 127.0.0.1   port {server.port}   serial {DEFAULT_SERIAL}" in out
    assert f"access code {DEFAULT_ACCESS_CODE}" in out
    assert "marked simulated" in out and "not a live printer" in out
    assert "played once" in out
