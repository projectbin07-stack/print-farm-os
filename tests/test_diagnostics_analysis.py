"""Stream analysis and the checks built from it, without sockets."""

from __future__ import annotations

import inspect
import re
from datetime import datetime, timezone
from typing import Any

import pytest

from print_farm_os.diagnostics import analysis
from print_farm_os.diagnostics.analysis import (
    FIELDS,
    ams_summary,
    analyze,
    coverage_of_state,
    mapped_keys,
    values_at,
)
from print_farm_os.diagnostics.capture import Session, TlsInfo
from print_farm_os.diagnostics.redact import RedactionError, Redactor
from print_farm_os.diagnostics.report import (
    build_report,
    bundle_members,
    bundle_name,
    render_markdown,
)
from print_farm_os.live.bambu import protocol
from print_farm_os.live.bambu.client import looks_full
from print_farm_os.live.status import Activity
from print_farm_os.sim import SimPrint, SimPrinter

SERIAL = "01P00A451234567"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def sim_frames(steps: int = 12) -> list[tuple[float, dict[str, Any] | None]]:
    """A full report followed by delta reports, as a P1-series printer sends them."""
    sim = SimPrinter(serial=SERIAL, model="p1s", seed=2)
    sim.start_print(SimPrint("part", minutes=20, layers=80, grams=30), tray=(0, 1))
    frames: list[tuple[float, dict[str, Any] | None]] = [(0.0, sim.full_report())]
    sim.mark_full_sent()
    for n in range(1, steps + 1):
        sim.advance(1.0)
        delta = sim.delta_report()
        if delta:
            frames.append((n * 0.5, delta))
    return frames


def test_coverage_table_lists_exactly_what_the_mapping_reads() -> None:
    source = inspect.getsource(protocol)
    read_by_mapping = set(re.findall(r"\.get\(\"([A-Za-z0-9_]+)\"\)", source))
    assert read_by_mapping, "no key lookups found in protocol.py: has its style changed?"
    assert read_by_mapping <= mapped_keys(), (
        "protocol.py reads keys the coverage table does not list: "
        f"{sorted(read_by_mapping - mapped_keys())}"
    )
    for f in FIELDS:
        key = f.path.rsplit(".", 1)[-1].removesuffix("[]")
        assert f'"{key}"' in source, f"{f.path} is listed but protocol.py never reads {key!r}"


def test_values_at_follows_lists() -> None:
    state = {"print": {"ams": {"ams": [{"tray": [{"id": "0"}, {"id": "1"}]}, {"tray": []}]}}}
    assert values_at(state, "print.ams.ams[].tray[].id") == ["0", "1"]
    assert values_at(state, "print.ams.ams[].tray") == [[{"id": "0"}, {"id": "1"}], []]
    assert values_at(state, "print.missing.deeper") == []
    assert values_at({"print": "oops"}, "print.gcode_state") == []


def test_full_and_delta_reports_are_told_apart() -> None:
    sim = SimPrinter(serial=SERIAL)
    assert looks_full(sim.full_report())
    assert not looks_full({"print": {"gcode_state": "RUNNING", "mc_percent": 3}})
    assert not looks_full({"info": {"command": "get_version"}})
    # A state change can carry every core key and still be a delta.
    busy = {
        "print": {
            "gcode_state": "FINISH",
            "mc_percent": 100,
            "mc_remaining_time": 0,
            "nozzle_temper": 200,
            "bed_temper": 60,
            "layer_num": 80,
            "command": "push_status",
        }
    }
    assert not looks_full(busy)


def test_analysis_of_a_simulated_stream_matches_the_app() -> None:
    frames = sim_frames()
    a = analyze(frames, now=NOW)
    assert a.messages == len(frames) and a.full == 1 and a.delta == len(frames) - 1
    assert a.first_report_s == 0.0 and a.first_full_s == 0.0 and a.first_full_keys == 23
    assert a.kinds == {"print/push_status": len(frames)}
    assert a.simulated and not a.replay
    assert not a.merge_errors and not a.mapping_errors and not a.unknown_states
    assert a.states_seen[0] == "PREPARE" and "RUNNING" in a.states_seen
    state: dict[str, Any] = {}
    for _t, message in frames:
        assert message is not None
        protocol.merge(state, message)
    assert a.status == protocol.to_status(0, state, now=NOW)
    assert a.status is not None and a.status.activity == Activity.PRINTING
    cov = a.coverage
    assert cov["missing_core"] == [] and cov["not_understood"] == []
    rows = {r["path"]: r for r in cov["fields"]}
    assert rows["print.subtask_name"]["sample"] == "(withheld)"
    assert rows["print.gcode_state"]["sample"] == "RUNNING"
    assert rows["print.mc_percent"]["types"] == ["int"]
    assert rows["print.flag3"]["present"] is False and rows["print.flag3"]["understood"] is None
    assert cov["unmapped_print_keys"] == ["gcode_file"]
    assert a.ams["units"] == 1 and a.ams["tray_slots"] == 4 and a.ams["active_tray"] == [0, 1]
    assert a.per_minute is not None and a.median_interval_s == 0.5


def test_values_the_mapping_cannot_read_are_reported() -> None:
    odd = {
        "print": {
            "gcode_state": "CALIBRATING",
            "mc_percent": "abc",
            "mc_remaining_time": 12,
            "nozzle_temper": "215.5",
            "bed_temper": None,
            "wifi_signal": "weak",
            "ams": {
                "ams": [{"id": "0", "humidity": "55", "temp": "24", "tray": [{"id": "0"}]}],
                "tray_now": "0",
            },
        }
    }
    a = analyze([(0.0, odd), (1.0, None), (2.0, {"print": {"gcode_state": "RUNNING"}})], now=NOW)
    assert a.non_json == 1 and a.messages == 3
    assert a.unknown_states == ["CALIBRATING"] and a.states_seen == ["CALIBRATING", "RUNNING"]
    assert set(a.coverage["not_understood"]) == {
        "print.mc_percent",
        "print.bed_temper",
        "print.wifi_signal",
        "print.ams.ams[].humidity",
    }
    rows = {r["path"]: r for r in a.coverage["fields"]}
    assert rows["print.mc_percent"]["not_understood_sample"] == "abc"
    assert rows["print.nozzle_temper"]["understood"] is True  # numeric strings are read
    assert any("humidity" in p for p in a.ams["problems"])
    assert a.status is not None and a.status.progress_pct is None


def test_exceptions_in_merge_and_mapping_are_collected(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = sim_frames(3)

    def broken_mapping(*_a: Any, **_k: Any) -> Any:
        raise KeyError("stage")

    monkeypatch.setattr(protocol, "to_status", broken_mapping)
    a = analyze(frames, now=NOW)
    assert len(a.mapping_errors) == 1 and a.mapping_errors[0].startswith("KeyError: 'stage' at ")
    assert "broken_mapping" in a.mapping_errors[0] and a.status is None
    assert not a.merge_errors

    def broken_merge(*_a: Any, **_k: Any) -> Any:
        raise TypeError("unhashable")

    monkeypatch.setattr(protocol, "merge", broken_merge)
    b = analyze(frames, now=NOW)
    assert b.merge_errors and b.merge_errors[0].startswith("TypeError: unhashable at ")
    assert b.state == {}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"fun": "20000000"}, True),
        ({"fun": "1FFFFFFF"}, False),
        ({"flag3": 16}, True),
        ({"flag3": 0}, False),
        ({}, None),
    ],
)
def test_signing_detection(fields: dict[str, Any], expected: bool | None) -> None:
    a = analyze([(0.0, {"print": {"gcode_state": "IDLE", **fields}})], now=NOW)
    assert a.signing_required is expected
    assert analysis.describe_signing(a) == {True: "yes", False: "no", None: "unknown"}[expected]


def test_ams_shapes_that_would_be_skipped() -> None:
    assert ams_summary({"print": {}})["reported"] is False
    assert "expected an object" in ams_summary({"print": {"ams": []}})["problems"][0]
    weird = {
        "print": {
            "ams": {
                "ams": [
                    {"humidity": "3", "tray": []},
                    "junk",
                    {"id": "1", "tray": [{"tray_type": "PLA"}, {"id": "1", "tray_color": "red"}]},
                ],
                "tray_now": "254",
            }
        }
    }
    s = ams_summary(weird)
    assert s["units"] == 1 and s["tray_slots"] == 1 and s["active_tray"] == [-1, 0]
    text = " | ".join(s["problems"])
    assert "no numeric id" in text and "expected an object" in text and "not RRGGBB" in text


def test_coverage_of_a_single_state() -> None:
    cov = coverage_of_state(SimPrinter(serial=SERIAL, model="a1", seed=1).full_report())
    assert cov["missing_core"] == [] and cov["present"] > 25
    assert coverage_of_state({})["missing_core"] == [f.path for f in FIELDS if f.core]


# -- checks and report ------------------------------------------------------------------------


def session(**kw: Any) -> Session:
    tls = TlsInfo(
        version="TLSv1.2",
        cipher="ECDHE-ECDSA-AES256-GCM-SHA384",
        fingerprint="ab" * 32,
        subject_cn=SERIAL,
        issuer="BBL CA, BBL Technologies Co., Ltd",
        self_signed=False,
        not_after="2034-01-01",
        key="RSA 2048",
    )
    base: dict[str, Any] = {
        "started_at": NOW,
        "tcp_ms": 3.0,
        "tls": tls,
        "connack": 0,
        "connack_text": "Success",
        "connected": True,
        "certificate_matches_probe": True,
        "published": [(protocol.request_topic(SERIAL), protocol.pushall())],
        "duration_s": 60.0,
    }
    base.update(kw)
    return Session(**base)


def report_for(s: Session, frames: list[tuple[float, dict[str, Any] | None]]) -> tuple[dict, int]:
    r = Redactor(serial=SERIAL, host="192.168.1.57", secrets=["k9Xw27Qp"])
    return build_report(
        s, analyze(frames, now=NOW), serial=SERIAL, port=8883, model="p1s", seconds=60, redactor=r
    )


def results(report: dict[str, Any]) -> dict[str, str]:
    return {c["id"]: c["result"] for c in report["checks"]}


def test_a_clean_run_passes_and_says_what_it_does_not_cover() -> None:
    report, code = report_for(session(), sim_frames())
    assert code == 0 and report["summary"]["failed"] == 0 and report["summary"]["fatal"] is None
    got = results(report)
    assert {v for k, v in got.items()} <= {"PASS", "INFO"}
    assert got["read_only"] == "PASS" and got["certificate_subject"] == "INFO"
    assert report["read_only"] is True and report["simulated"] is True
    assert report["target"]["serial"] == "(not recorded)"
    assert report["published"] == [
        {
            "topic": "device/SERIAL-REDACTED/request",
            "payload": {"pushing": {"sequence_id": "0", "command": "pushall"}},
        }
    ]
    md = render_markdown(report)
    assert "SIMULATED TARGET" in md and "This is not hardware validation" in md
    assert "Read-only check" in md and "All checks passed." in md
    assert "are not covered by this check" in md
    assert SERIAL not in md and "| `print.gcode_state` | activity | yes |" in md


def test_a_real_looking_run_is_not_labelled_simulated() -> None:
    frames = sim_frames()
    for _t, message in frames:
        assert message is not None
        message["print"].pop("simulated", None)
    report, code = report_for(session(), frames)
    assert code == 0 and report["simulated"] is False
    md = render_markdown(report)
    assert "SIMULATED" not in md and "did not mark its reports as simulated" in md


def test_missing_core_fields_fail_the_run() -> None:
    frames: list[tuple[float, dict[str, Any] | None]] = [
        (0.4, {"print": {"nozzle_temper": 30.0, "command": "push_status"}})
    ]
    report, code = report_for(session(), frames)
    got = results(report)
    assert code == 1
    assert got["full_report"] == "FAIL" and got["core_fields"] == "FAIL"
    assert got["gcode_state"] == "WARN"
    md = render_markdown(report)
    assert "2 checks failed." in md and "does not match what Print Farm OS expects" in md


def test_warnings_alone_do_not_fail_the_run() -> None:
    frames = sim_frames()
    first = frames[0][1]
    assert first is not None
    first["print"]["gcode_state"] = "CALIBRATING"
    first["print"]["fun"] = "20000000"
    report, code = report_for(session(), frames)
    got = results(report)
    assert code == 0 and got["gcode_state"] == "WARN" and report["signing_required"] == "yes"
    md = render_markdown(report)
    assert "All checks passed (1 warning)." in md and "Developer Mode" in md


@pytest.mark.parametrize(
    ("changes", "failed", "fatal"),
    [
        ({"tcp_error": "TimeoutError: timed out", "tls": None, "connected": False}, "tcp", True),
        ({"tls_error": "SSLError: handshake", "tls": None, "connected": False}, "tls", True),
        ({"auth_refused": True, "connected": False, "connack": 135}, "mqtt_auth", True),
        ({"mqtt_error": "no answer", "connected": False}, "mqtt_auth", True),
        (
            {"certificate_matches_probe": False, "connected": False, "mqtt_error": "changed"},
            "certificate_stable",
            True,
        ),
    ],
)
def test_fatal_sessions(changes: dict[str, Any], failed: str, fatal: bool) -> None:
    report, code = report_for(session(**changes, published=[]), [])
    assert code == 2 and bool(report["summary"]["fatal"]) is fatal
    got = results(report)
    assert got[failed] == "FAIL" and list(got)[-1] == failed  # nothing is checked after it
    assert "Could not complete" in render_markdown(report)


def test_anything_but_the_status_request_fails_the_read_only_check() -> None:
    extra = [
        (protocol.request_topic(SERIAL), protocol.pushall()),
        (protocol.request_topic(SERIAL), protocol.print_command("pause", 1)),
    ]
    report, code = report_for(session(published=extra), sim_frames())
    assert code == 1 and results(report)["read_only"] == "FAIL"


def test_details_are_redacted() -> None:
    s = session(
        tcp_error=f"TimeoutError: could not reach 192.168.1.57 ({SERIAL})",
        tls=None,
        connected=False,
    )
    report, _code = report_for(s, [])
    detail = report["checks"][0]["detail"]
    assert "192.168.1.57" not in detail and SERIAL not in detail
    assert "HOST-REDACTED" in detail and "SERIAL-REDACTED" in detail


def test_analysis_does_not_change_the_messages_it_is_given() -> None:
    frames = sim_frames()
    before = repr(frames)
    analyze(frames, now=NOW)
    assert repr(frames) == before


def test_no_report_means_the_simulator_marker_is_unknown() -> None:
    report, code = report_for(session(), [])
    got = results(report)
    assert code == 1 and got["first_report"] == "FAIL" and got["full_report"] == "FAIL"
    marker = next(c for c in report["checks"] if c["id"] == "simulated")
    assert marker["detail"].startswith("unknown")
    md = render_markdown(report)
    assert "whether the target is a simulator is not known" in md and "SIMULATED" not in md


def test_the_bundle_refuses_to_hold_the_serial_or_the_access_code() -> None:
    r = Redactor(serial=SERIAL, host="192.168.1.57", secrets=["k9Xw27Qp"])
    report, _code = report_for(session(), sim_frames())
    clean = bundle_members(report, [{"t": 0.0, "topic": "t", "payload": {}}], "# ok", r)
    assert set(clean) == {"report.md", "report.json", "status.json", "capture.jsonl"}
    for where, leak in (("report", SERIAL), ("capture", "K9XW27QP"), ("markdown", "192.168.1.57")):
        bad_report = {**report, "note": leak} if where == "report" else report
        entries = [{"t": 0.0, "payload": {"x": leak}}] if where == "capture" else []
        # The markdown is scrubbed here as well, so a leak there is repaired, not refused.
        markdown = f"# {leak}" if where == "markdown" else "# ok"
        if where == "markdown":
            members = bundle_members(bad_report, entries, markdown, r)
            assert leak.encode() not in members["report.md"]
            continue
        with pytest.raises(RedactionError) as exc:
            bundle_members(bad_report, entries, markdown, r)
        assert leak not in str(exc.value) and "nothing was written" in str(exc.value)


def test_bundle_name() -> None:
    assert bundle_name("p1s", NOW) == "pfos-validation-p1s-20261210-090000.zip"
    assert bundle_name(None, NOW) == "pfos-validation-unknown-20261210-090000.zip"
    assert bundle_name("../A1 mini", NOW) == "pfos-validation-a1-mini-20261210-090000.zip"
