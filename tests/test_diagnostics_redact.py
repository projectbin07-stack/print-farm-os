"""The privacy boundary of the validation kit: what is replaced, and what must survive."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from typing import Any

import pytest

from print_farm_os.diagnostics.analysis import FIELDS
from print_farm_os.diagnostics.redact import (
    HOST_PLACEHOLDER,
    SECRET_PLACEHOLDER,
    SERIAL_PLACEHOLDER,
    RedactionError,
    Redactor,
    redact_status,
)
from print_farm_os.live.bambu import protocol
from print_farm_os.sim import SimPrint, SimPrinter

SERIAL = "01P00A451234567"
CODE = "k9Xw27Qp"
HOST = "192.168.1.57"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def real_looking_report() -> dict[str, Any]:
    """A simulator report with the kinds of extra fields community captures show."""
    sim = SimPrinter(serial=SERIAL, model="p1s", seed=4)
    sim.start_print(SimPrint("Acme Corp bracket v3", minutes=30, layers=100, grams=20), tray=(0, 1))
    sim.advance(6.0)
    report = sim.full_report()
    p = report["print"]
    p.update(
        {
            "subtask_name": "Acme Corp bracket v3",
            "gcode_file": "/data/Metadata/Acme Corp bracket v3.gcode.3mf",
            "task_id": "418822013",
            "subtask_id": "418822014",
            "project_id": "98765432",
            "profile_id": "0",
            "net": {"conf": 0, "info": [{"ip": 3232235833, "mask": 4294967040}]},
            "ipcam": {
                "ipcam_dev": "1",
                "ipcam_record": "enable",
                "rtsp_url": f"rtsps://{HOST}/streaming/live/1",
                "tutk_server": "disable",
            },
            "upload": {
                "status": "idle",
                "oss_url": "https://bucket.example.com/u/123/model.3mf?X-Signature=abcdef012345",
                "message": f"uploaded from {HOST} by device {SERIAL}",
            },
            "upgrade_state": {"ota_new_version_number": "01.07.00.00", "status": "IDLE"},
            "wifi_ssid": "HomeNetwork-5G",
            "user_id": "1029384756",
            "nickname": "alexsample",
        }
    )
    p["ams"]["ams"][0]["tray"][0].update(
        {"tag_uid": "A1B2C3D4E5F60708", "tray_uuid": "8D0C2A6E3F1B4C5D9E7F0A1B2C3D4E5F"}
    )
    p["ams"]["ams"][0]["tray"][1].update(
        {"tag_uid": "0000000000000000", "tray_uuid": "00000000000000000000000000000000"}
    )
    return report


def redactor(**kw: Any) -> Redactor:
    return Redactor(serial=SERIAL, host=HOST, secrets=[CODE], **kw)


def test_the_serial_goes_wherever_it_appears() -> None:
    r = redactor()
    assert r.topic(f"device/{SERIAL}/report") == f"device/{SERIAL_PLACEHOLDER}/report"
    out = r.payload(
        {
            "sn": SERIAL,
            "info": {"module": [{"name": "ota", "sn": SERIAL.lower()}]},
            "note": f"printer {SERIAL} says hello",
            SERIAL: {"nested": [SERIAL, {"deep": f"x{SERIAL}y"}]},
        }
    )
    text = json.dumps(out)
    assert SERIAL.lower() not in text.lower()
    assert out["sn"] == SERIAL_PLACEHOLDER
    assert out["info"]["module"][0]["sn"] == SERIAL_PLACEHOLDER
    assert out[SERIAL_PLACEHOLDER]["nested"][1]["deep"] == f"x{SERIAL_PLACEHOLDER}y"


def test_what_the_status_mapping_reads_is_untouched() -> None:
    raw = real_looking_report()
    red = redactor().payload(copy.deepcopy(raw))
    before = protocol.to_status(1, protocol.merge({}, raw), now=NOW, chamber_sensor=True)
    after = protocol.to_status(1, protocol.merge({}, red), now=NOW, chamber_sensor=True)
    assert after.task_name == "name-1"  # the only mapped value that changes
    assert after.with_(task_name=before.task_name) == before
    assert protocol.signing_required(red) == protocol.signing_required(raw)
    # Nothing the coverage table lists is stored under a key the redactor treats as sensitive.
    r = redactor()
    for f in FIELDS:
        key = f.path.rsplit(".", 1)[-1].removesuffix("[]")
        if key != "subtask_name":
            assert r._category(key, parent=None) is None, key


def test_addresses_ids_and_secrets_in_a_report() -> None:
    red = redactor().payload(real_looking_report())
    p = red["print"]
    text = json.dumps(red)
    for secret in (SERIAL, HOST, "Acme", "bracket", "HomeNetwork", "alexsample", "1029384756"):
        assert secret not in text, secret
    for secret in ("418822013", "98765432", "A1B2C3D4E5F60708", "bucket.example.com", "abcdef0"):
        assert secret not in text, secret
    assert p["net"]["info"][0] == {"ip": 0, "mask": 4294967040}  # the type and the mask stay
    assert p["ipcam"]["rtsp_url"] == "rtsps://url-1"
    assert p["ipcam"]["tutk_server"].startswith("host-")
    assert p["upload"]["oss_url"].startswith("https://url-")
    assert p["upload"]["message"] == f"uploaded from {HOST_PLACEHOLDER} by device SERIAL-REDACTED"
    assert p["wifi_ssid"] == "ssid-1" and p["user_id"] == "user-1" and p["nickname"] == "user-2"
    ids = [p["task_id"], p["subtask_id"], p["project_id"]]
    assert all(i.startswith("id-") for i in ids) and len(set(ids)) == 3
    assert p["profile_id"] == "0"  # "no profile" carries nothing to protect
    trays = p["ams"]["ams"][0]["tray"]
    assert trays[0]["tag_uid"].startswith("id-") and trays[0]["tray_uuid"].startswith("id-")
    assert trays[1]["tag_uid"] == "0000000000000000"  # no RFID tag: left readable
    # What a reader needs for diagnosis is still there.
    assert p["upgrade_state"]["ota_new_version_number"] == "01.07.00.00"
    assert p["wifi_signal"].endswith("dBm") and p["gcode_state"] == "RUNNING"
    assert trays[0]["tray_type"] == "PLA" and trays[0]["tray_color"] == "161616FF"


def test_names_are_stable_placeholders_and_keep_their_extension() -> None:
    r = redactor()
    first = r.payload({"print": {"subtask_name": "Lamp", "gcode_file": "/sd/Lamp.gcode.3mf"}})
    again = r.payload({"print": {"subtask_name": "Lamp", "mc_percent": 5}})
    other = r.payload({"print": {"subtask_name": "Vase", "gcode_file": ""}})
    assert first["print"] == {"subtask_name": "name-1", "gcode_file": "name-2.gcode.3mf"}
    assert again["print"]["subtask_name"] == "name-1"  # a later delta still names the same print
    assert other["print"] == {"subtask_name": "name-3", "gcode_file": ""}  # empty stays empty
    assert r.name("Lamp") == "name-1"


def test_keep_names_keeps_names_but_nothing_else() -> None:
    red = redactor(keep_names=True).payload(real_looking_report())
    p = red["print"]
    assert p["subtask_name"] == "Acme Corp bracket v3"
    assert p["gcode_file"].endswith("Acme Corp bracket v3.gcode.3mf")
    assert p["task_id"] == "418822013"
    text = json.dumps(red)
    for secret in (SERIAL, HOST, "HomeNetwork", "alexsample", "bucket.example.com"):
        assert secret not in text, secret


def test_module_names_are_kept_but_other_names_are_not() -> None:
    red = redactor().payload(
        {
            "info": {
                "command": "get_version",
                "module": [
                    {"name": "ota", "sw_ver": "01.04.02.00", "sn": "00M00A123456789"},
                    {"name": "ams/0", "sw_ver": "00.00.06.40", "sn": "006A0B123456789"},
                ],
            },
            "name": "Workshop printer",
            "dev_name": "Workshop P1S",
        }
    )
    modules = red["info"]["module"]
    assert [m["name"] for m in modules] == ["ota", "ams/0"]
    assert [m["sw_ver"] for m in modules] == ["01.04.02.00", "00.00.06.40"]
    assert [m["sn"] for m in modules] == ["serial-1", "serial-2"]
    assert red["name"] == "name-1" and red["dev_name"] == "device-1"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("reach me at 10.0.0.7 or 10.0.0.7", "reach me at ip-1 or ip-1"),
        ("firmware 01.04.02.00 is not an address", "firmware 01.04.02.00 is not an address"),
        ("999.1.1.1 is not one either", "999.1.1.1 is not one either"),
        ("mac AA:BB:CC:dd:ee:0f seen", "mac mac-1 seen"),
        ("mail someone@example.org now", "mail email-1 now"),
        ("see http://10.1.2.3:8080/a/b?token=xyz for more", "see http://url-1 for more"),
        ("link-local fe80::1ff:fe23:4567:890a here", "link-local ip-1 here"),
        ("started 12:30:45, took 00:05:10", "started 12:30:45, took 00:05:10"),
        (f"code {CODE} and host {HOST}", f"code {SECRET_PLACEHOLDER} and host {HOST_PLACEHOLDER}"),
    ],
)
def test_free_text(text: str, expected: str) -> None:
    assert redactor().text(text) == expected


def test_secrets_by_key_and_by_value() -> None:
    red = redactor().payload(
        {
            "system": {"command": "get_access_code", "access_code": CODE},
            "auth": {"token": "eyJhbGciOi", "ttcode": "T-123", "passwd": "hunter2"},
            "echo": f"the code is {CODE}",
            "empty_token": "",
        }
    )
    assert red["system"]["access_code"] == SECRET_PLACEHOLDER
    assert red["auth"] == {
        "token": SECRET_PLACEHOLDER,
        "ttcode": SECRET_PLACEHOLDER,
        "passwd": SECRET_PLACEHOLDER,
    }
    assert red["echo"] == f"the code is {SECRET_PLACEHOLDER}"
    assert red["empty_token"] == ""


def test_numbers_that_spell_an_all_digit_code_are_zeroed() -> None:
    r = Redactor(serial="123456789012345", secrets=["20241201"])
    red = r.payload(
        {"stamp": 20241201, "long": 9920241201, "ratio": 0.5, "count": 123456789012345, "sn": 77}
    )
    assert red == {"stamp": 0, "long": 0, "ratio": 0.5, "count": 0, "sn": "serial-1"}
    assert "20241201" not in json.dumps(red)


def test_redaction_is_idempotent() -> None:
    r = redactor()
    once = r.payload(real_looking_report())
    twice = r.payload(copy.deepcopy(once))
    assert twice == once
    fresh = redactor().payload(copy.deepcopy(once))
    assert fresh == once  # placeholders are recognised, not renumbered


def test_leak_check_names_the_kind_and_never_the_value() -> None:
    r = redactor()
    assert r.leaks(b'{"ok": true}') == []
    dirty = f'{{"a": "{SERIAL.lower()}", "b": "{CODE}"}}'.encode()
    assert r.leaks(dirty) == ["serial", "secret"]
    with pytest.raises(RedactionError) as exc:
        r.check_clean(dirty, "capture.jsonl")
    message = str(exc.value)
    assert "serial" in message and SERIAL.lower() not in message.lower() and CODE not in message
    assert r.leaks(r.scrub_literals(dirty.decode()).encode()) == []


def test_status_dict_is_redacted_like_a_capture() -> None:
    r = redactor()
    r.payload({"print": {"subtask_name": "Acme widget"}})
    status = {
        "task_name": "Acme widget",
        "link_detail": f"cannot reach {HOST}:8883: timed out",
        "errors": [
            {"code": "0300400C", "message": f"print error on {SERIAL}", "severity": "error"}
        ],
        "nozzle_c": 215.0,
    }
    out = redact_status(status, r)
    assert out["task_name"] == "name-1"
    assert out["link_detail"] == f"cannot reach {HOST_PLACEHOLDER}:8883: timed out"
    assert out["errors"][0] == {
        "code": "0300400C",
        "message": f"print error on {SERIAL_PLACEHOLDER}",
        "severity": "error",
    }
    assert out["nozzle_c"] == 215.0


def test_summary_counts_what_was_replaced() -> None:
    r = redactor()
    r.payload(real_looking_report())
    counts = r.summary()
    assert counts["name"] == 2 and counts["serial"] >= 1 and counts["url"] == 2
    assert counts["ip"] >= 1 and counts["ssid"] == 1 and counts["user"] == 2


def test_a_short_host_name_is_matched_as_a_whole_token_only() -> None:
    r = Redactor(serial=SERIAL, host="a1", secrets=[CODE])
    red = r.payload(
        {"print": {"tray_color": "A1B2C3FF", "note": "reached a1 at a1:8883 (not a12)", "x": "A1"}}
    )
    assert red["print"]["tray_color"] == "A1B2C3FF"  # the colour is not a host
    assert (
        red["print"]["note"] == f"reached {HOST_PLACEHOLDER} at {HOST_PLACEHOLDER}:8883 (not a12)"
    )
    assert red["print"]["x"] == HOST_PLACEHOLDER
    assert r.leaks(b"colour A1B2C3FF") == [] and r.leaks(b"host a1.") == ["host"]


def test_secrets_are_found_in_any_letter_case() -> None:
    r = redactor()
    assert r.text(f"upper {CODE.upper()} lower {CODE.lower()}") == (
        f"upper {SECRET_PLACEHOLDER} lower {SECRET_PLACEHOLDER}"
    )
    assert r.leaks(CODE.upper().encode()) == ["secret"]


def test_places_and_certificates_are_replaced() -> None:
    red = redactor().payload(
        {
            "time_zone": "Asia/Kolkata",
            "region": "IN",
            "device_cert": "MIIB...",
            "ip_address": 3232235833,
            "lat": 12.97,
            "flat": 1,  # not a place: "lat" must be a whole word
        }
    )
    assert red == {
        "time_zone": "place-1",
        "region": "place-2",
        "device_cert": "id-1",
        "ip_address": 0,
        "lat": "place-3",
        "flat": 1,
    }


def test_scrub_removes_literals_from_a_finished_document_and_keeps_it_valid() -> None:
    r = Redactor(serial=SERIAL, host=HOST, secrets=["20241201"])
    document = {
        "target": {"host": "(not recorded)", "port": 8883},  # no key rules: "host" stays a key
        f"key {SERIAL}": [f"x{SERIAL.lower()}y", {"n": 20241201, "ok": True, "none": None}],
        "detail": f"cannot reach {HOST}:8883",
        "ratio": 0.5,
    }
    out = r.scrub(document)
    assert out == {
        "target": {"host": "(not recorded)", "port": 8883},
        f"key {SERIAL_PLACEHOLDER}": [
            f"x{SERIAL_PLACEHOLDER}y",
            {"n": 0, "ok": True, "none": None},
        ],
        "detail": f"cannot reach {HOST_PLACEHOLDER}:8883",
        "ratio": 0.5,
    }
    assert r.leaks(json.dumps(out).encode()) == []
    assert document["detail"].startswith("cannot reach 192")  # the input is not changed


def test_an_address_at_the_end_of_a_sentence_is_replaced() -> None:
    out = redactor().text("download failed from 10.11.12.13. Retrying 10.11.12.14...")
    assert "10.11.12" not in out and out.count("ip-") == 2
    # A dotted number longer than an address is still not one.
    assert redactor().text("build 1.2.3.4.5") == "build 1.2.3.4.5"


def test_only_version_keys_keep_dotted_numbers() -> None:
    red = redactor().payload(
        {"print": {"sw_ver": "01.07.00.00", "cover": "10.0.0.9", "driver_note": "at 10.0.0.8"}}
    )["print"]
    assert red["sw_ver"] == "01.07.00.00"
    assert "10.0.0" not in json.dumps(red)


def test_keys_are_recognised_in_any_naming_style() -> None:
    red = redactor().payload(
        {
            "print": {
                "macAddress": "AA:BB:CC:DD:EE:FF",
                "ownerId": "418822013",
                "accountId": "u-55",
                "amsSn": "00A00B123456789",
                "user-id": "98765432",
                "user.id": "alexsample",
                "accessCode": "hunter22",
            }
        }
    )["print"]
    text = json.dumps(red)
    for value in ("AA:BB", "418822013", "u-55", "00A00B123456789", "98765432", "alexsample"):
        assert value not in text, value
    assert red["accessCode"] == SECRET_PLACEHOLDER


def test_a_value_that_only_looks_like_a_placeholder_is_still_replaced() -> None:
    red = redactor().payload(
        {"print": {"hostname": "host-7.myhome.example", "nickname": "user-424242"}}
    )["print"]
    assert "myhome" not in json.dumps(red) and "424242" not in json.dumps(red)
