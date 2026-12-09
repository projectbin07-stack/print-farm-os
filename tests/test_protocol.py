"""Report merging and mapping, against the community-documented message shapes."""

from __future__ import annotations

import json

import pytest

from print_farm_os.live.bambu import protocol
from print_farm_os.live.status import Activity, Link

from .conftest import T0

FULL = {
    "print": {
        "gcode_state": "RUNNING",
        "mc_percent": 42,
        "mc_remaining_time": 73,
        "layer_num": 50,
        "total_layer_num": 200,
        "nozzle_temper": 219.6,
        "nozzle_target_temper": 220,
        "bed_temper": 64.9,
        "bed_target_temper": 65,
        "chamber_temper": 5,
        "subtask_name": "bracket",
        "spd_lvl": 2,
        "wifi_signal": "-52dBm",
        "print_error": 0,
        "hms": [],
        "ams": {
            "ams": [
                {
                    "id": "0",
                    "humidity": "4",
                    "temp": "0.0",
                    "tray": [
                        {
                            "id": "0",
                            "tray_type": "PLA",
                            "tray_color": "161616FF",
                            "remain": 80,
                            "tray_sub_brands": "PLA Basic",
                        },
                        {"id": "1", "tray_type": "PETG", "tray_color": "0A6CFFFF", "remain": -1},
                        {"id": "2"},
                        {"id": "3", "tray_type": "PLA", "tray_color": "zzzzzz", "remain": 101},
                    ],
                }
            ],
            "tray_now": "1",
        },
        "vt_tray": {"id": "254", "tray_type": "", "tray_color": "00000000", "remain": -1},
    }
}


def status(state: dict, **kw):  # type: ignore[no-untyped-def]
    return protocol.to_status(1, state, now=T0, **kw)


def test_full_report_maps_every_field() -> None:
    st = status(json.loads(json.dumps(FULL)))
    assert st.link == Link.ONLINE and st.activity == Activity.PRINTING
    assert (st.progress_pct, st.remaining_min, st.layer, st.total_layers) == (42, 73, 50, 200)
    assert (st.nozzle_c, st.nozzle_target_c, st.bed_c, st.bed_target_c) == (219.6, 220, 64.9, 65)
    assert st.task_name == "bracket" and st.speed_level == 2 and st.wifi_dbm == -52
    assert st.active_tray == (0, 1)
    assert st.errors == ()
    assert not st.simulated


def test_ams_values_that_mean_unknown_stay_none() -> None:
    st = status(json.loads(json.dumps(FULL)))
    unit = st.ams[0]
    assert unit.temperature_c is None  # AMS lite reports "0.0": no sensor
    assert unit.humidity_level == 4
    t0, t1, t2, t3 = unit.trays
    assert (t0.material, t0.color_hex, t0.remaining_pct, t0.name) == (
        "PLA",
        "#161616",
        80,
        "PLA Basic",
    )
    assert t1.remaining_pct is None  # -1: the AMS cannot estimate it
    assert t2.material is None and t2.color_hex is None  # empty slot
    assert t3.color_hex is None and t3.remaining_pct is None  # malformed colour, out of range


def test_chamber_temperature_only_where_the_registry_says_it_is_real() -> None:
    assert status(FULL).chamber_c is None
    assert status(FULL, chamber_sensor=True).chamber_c == 5


def test_missing_fields_are_none_not_zero() -> None:
    st = status({"print": {"gcode_state": "IDLE"}})
    assert st.activity == Activity.IDLE
    for field in (
        "progress_pct",
        "remaining_min",
        "layer",
        "total_layers",
        "nozzle_c",
        "bed_c",
        "wifi_dbm",
        "task_name",
        "active_tray",
    ):
        assert getattr(st, field) is None, field
    assert st.ams == ()


@pytest.mark.parametrize(
    ("raw", "activity"),
    [
        ("IDLE", Activity.IDLE),
        ("PREPARE", Activity.PREPARING),
        ("SLICING", Activity.PREPARING),
        ("RUNNING", Activity.PRINTING),
        ("PAUSE", Activity.PAUSED),
        ("FINISH", Activity.FINISHED),
        ("FAILED", Activity.FAILED),
        ("running", Activity.PRINTING),
        ("SOMETHING", Activity.UNKNOWN),
    ],
)
def test_gcode_states(raw: str, activity: Activity) -> None:
    st = status({"print": {"gcode_state": raw}})
    assert st.activity == activity and st.raw_state == raw


@pytest.mark.parametrize(
    ("now", "tray"), [("255", None), ("254", (-1, 0)), ("0", (0, 0)), ("6", (1, 2)), ("x", None)]
)
def test_tray_now(now: str, tray: tuple[int, int] | None) -> None:
    assert status({"print": {"ams": {"ams": [], "tray_now": now}}}).active_tray == tray


def test_errors_print_error_and_hms() -> None:
    st = status(
        {
            "print": {
                "print_error": 0x0C004003,
                "hms": [
                    {"attr": 0x0C000300, "code": 0x00020001},
                    {"attr": 0x05000200, "code": 0x00040002},
                ],
            }
        }
    )
    codes = [(e.code, e.severity) for e in st.errors]
    assert codes == [
        ("0C004003", "error"),
        ("HMS_0C00_0300_0002_0001", "error"),
        ("HMS_0500_0200_0004_0002", "warning"),
    ]


def test_merge_partial_updates_like_a_p1() -> None:
    state: dict = {}
    protocol.merge(state, json.loads(json.dumps(FULL)))
    protocol.merge(state, {"print": {"mc_percent": 43, "nozzle_temper": 220.1}})
    st = status(state)
    assert st.progress_pct == 43 and st.nozzle_c == 220.1
    assert st.layer == 50 and st.task_name == "bracket"  # untouched fields survive


def test_merge_ams_by_unit_and_tray_id() -> None:
    state: dict = {}
    protocol.merge(state, json.loads(json.dumps(FULL)))
    # A delta carrying one tray of one unit, and a second unit appearing.
    protocol.merge(
        state,
        {
            "print": {
                "ams": {
                    "ams": [
                        {"id": "0", "tray": [{"id": "0", "remain": 79}]},
                        {
                            "id": "1",
                            "humidity": "2",
                            "tray": [{"id": "0", "tray_type": "ABS", "tray_color": "FF0000FF"}],
                        },
                    ]
                }
            }
        },
    )
    st = status(state)
    assert len(st.ams) == 2
    assert st.ams[0].trays[0].remaining_pct == 79 and st.ams[0].trays[0].material == "PLA"
    assert st.ams[0].trays[1].material == "PETG"
    assert st.ams[1].trays[0].material == "ABS"
    # A tray reported with only its id has been emptied.
    protocol.merge(state, {"print": {"ams": {"ams": [{"id": "0", "tray": [{"id": "0"}]}]}}})
    assert status(state).ams[0].trays[0].material is None


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"fun": "3EC18FFF9CFF"}, False),
        ({"fun": "20000000"}, True),
        ({"fun": "", "flag3": 16}, True),
        ({"flag3": 0}, False),
        ({}, None),
    ],
)
def test_signing_required(fields: dict, expected: bool | None) -> None:
    assert protocol.signing_required({"print": fields}) is expected


def test_commands_and_topics() -> None:
    assert json.loads(protocol.pushall()) == {"pushing": {"sequence_id": "0", "command": "pushall"}}
    assert json.loads(protocol.print_command("pause", 7)) == {
        "print": {"sequence_id": "7", "command": "pause", "param": ""}
    }
    with pytest.raises(ValueError):
        protocol.print_command("home", 1)
    assert protocol.report_topic("S") == "device/S/report"
    assert protocol.request_topic("S") == "device/S/request"


def test_decode_rejects_non_objects() -> None:
    assert protocol.decode(b"[1]") is None
    assert protocol.decode(b"\xff") is None
    assert protocol.decode(b'{"a":1}') == {"a": 1}


def test_simulator_reports_are_marked() -> None:
    assert status({"print": {"gcode_state": "IDLE", "simulated": True}}).simulated
