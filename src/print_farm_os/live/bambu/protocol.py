"""Bambu Lab LAN MQTT messages: merging reports and mapping them to ``PrinterStatus``.

Community protocol (see ``docs/bambu-protocol.md``). Pure functions with no I/O, so every rule
here is unit-tested without a printer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ..status import Activity, AmsTray, AmsUnit, Link, PrinterError, PrinterStatus

MQTT_PORT = 8883
USERNAME = "bblp"

GCODE_STATES: dict[str, Activity] = {
    "IDLE": Activity.IDLE,
    "INIT": Activity.PREPARING,
    "SLICING": Activity.PREPARING,
    "PREPARE": Activity.PREPARING,
    "RUNNING": Activity.PRINTING,
    "PAUSE": Activity.PAUSED,
    "FINISH": Activity.FINISHED,
    "FAILED": Activity.FAILED,
}

EXTERNAL_SPOOL = -1
SIGNING_FUN_BIT = 0x20000000
SIGNING_FLAG3_BIT = 0x10
COMMANDS = ("pause", "resume", "stop")


def report_topic(serial: str) -> str:
    return f"device/{serial}/report"


def request_topic(serial: str) -> str:
    return f"device/{serial}/request"


def pushall(sequence_id: int = 0) -> bytes:
    return _dump({"pushing": {"sequence_id": str(sequence_id), "command": "pushall"}})


def print_command(command: str, sequence_id: int) -> bytes:
    if command not in COMMANDS:
        raise ValueError(f"unsupported command {command!r}; expected one of {COMMANDS}")
    return _dump({"print": {"sequence_id": str(sequence_id), "command": command, "param": ""}})


def _dump(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode()


def decode(payload: bytes) -> dict[str, Any] | None:
    """A report message as a dict, or None when it is not a JSON object."""
    try:
        obj = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def merge(state: dict[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
    """Merge a (possibly partial) report into the cached state, in place, and return it.

    P1-series printers send only changed fields, so nested objects are merged key by key.
    The AMS unit list is merged by unit ``id`` and the tray list by tray ``id``, because a
    delta may carry one unit or tray. A tray that arrives with only its ``id`` is an empty
    slot and replaces what was there.
    """
    for key, value in update.items():
        current = state.get(key)
        if key == "ams" and isinstance(value, list) and isinstance(current, list):
            state[key] = _merge_by_id(current, value, nested="tray")
        elif key == "tray" and isinstance(value, list) and isinstance(current, list):
            state[key] = _merge_by_id(current, value, nested=None)
        elif isinstance(value, Mapping) and isinstance(current, dict):
            merge(current, value)
        elif isinstance(value, Mapping):
            state[key] = merge({}, value)
        else:
            state[key] = value
    return state


def _merge_by_id(current: list[Any], update: list[Any], nested: str | None) -> list[Any]:
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in current:
        if isinstance(item, dict) and "id" in item:
            by_id[str(item["id"])] = item
            order.append(str(item["id"]))
    for item in update:
        if not isinstance(item, dict) or "id" not in item:
            continue
        key = str(item["id"])
        if key not in by_id:
            order.append(key)
            by_id[key] = merge({}, item)
        elif nested is None and set(item) == {"id"}:
            by_id[key] = dict(item)  # tray emptied
        else:
            merge(by_id[key], item)
    return [by_id[k] for k in order]


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def _int(v: Any) -> int | None:
    n = _num(v)
    return int(n) if n is not None else None


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v != "" else None


def _hex(v: Any) -> int | None:
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if isinstance(v, str) and v:
        try:
            return int(v, 16)
        except ValueError:
            return None
    return None


_COLOR = re.compile(r"^[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")
_DBM = re.compile(r"^\s*(-?\d+)\s*dBm\s*$", re.IGNORECASE)


def _color(v: Any) -> str | None:
    if isinstance(v, str) and _COLOR.match(v):
        return "#" + v[:6].upper()
    return None


def _tray(unit: int, raw: Mapping[str, Any]) -> AmsTray | None:
    slot = _int(raw.get("id"))
    if slot is None:
        return None
    remain = _int(raw.get("remain"))
    return AmsTray(
        unit=unit,
        slot=slot,
        material=_str(raw.get("tray_type")),
        color_hex=_color(raw.get("tray_color")),
        remaining_pct=remain if remain is not None and 0 <= remain <= 100 else None,
        name=_str(raw.get("tray_sub_brands")),
    )


def _ams(raw: Any) -> tuple[tuple[AmsUnit, ...], tuple[int, int] | None]:
    if not isinstance(raw, Mapping):
        return (), None
    units: list[AmsUnit] = []
    for u in raw.get("ams") or []:
        if not isinstance(u, Mapping):
            continue
        uid = _int(u.get("id"))
        if uid is None:
            continue
        temp = _num(u.get("temp"))
        humidity = _int(u.get("humidity"))
        trays = tuple(
            t for t in (_tray(uid, x) for x in u.get("tray") or [] if isinstance(x, Mapping)) if t
        )
        units.append(
            AmsUnit(
                unit=uid,
                # The AMS lite reports "0.0": no sensor, not a freezing AMS.
                temperature_c=temp if temp else None,
                humidity_level=humidity if humidity is not None and 1 <= humidity <= 5 else None,
                trays=trays,
            )
        )
    now = _int(raw.get("tray_now"))
    active: tuple[int, int] | None = None
    if now == 254:
        active = (EXTERNAL_SPOOL, 0)
    elif now is not None and 0 <= now < 254:
        active = (now // 4, now % 4)
    return tuple(units), active


def _errors(p: Mapping[str, Any]) -> tuple[PrinterError, ...]:
    errors: list[PrinterError] = []
    code = _int(p.get("print_error"))
    if code:
        errors.append(PrinterError(f"{code:08X}", f"print error {code:08X}"))
    for h in p.get("hms") or []:
        if not isinstance(h, Mapping):
            continue
        attr, c = _int(h.get("attr")), _int(h.get("code"))
        if attr is None or c is None:
            continue
        hms = f"HMS_{attr >> 16:04X}_{attr & 0xFFFF:04X}_{c >> 16:04X}_{c & 0xFFFF:04X}"
        # HMS level is the high 16 bits of code in community decoders: 1 fatal, 2 serious,
        # 3 common, 4 info. Treat 4 as a warning and everything else as an error.
        severity = "warning" if (c >> 16) == 4 else "error"
        errors.append(PrinterError(hms, hms.replace("_", " ", 1), severity))
    return tuple(errors)


def signing_required(state: Mapping[str, Any]) -> bool | None:
    """Whether the printer refuses unsigned control commands (Authorization Control).

    None when the report carries neither flag. Community finding (HA ``models.py``).
    """
    p = state.get("print")
    if not isinstance(p, Mapping):
        return None
    fun = _hex(p.get("fun"))
    if fun is not None:
        return bool(fun & SIGNING_FUN_BIT)
    flag3 = _int(p.get("flag3"))
    if flag3 is not None:
        return bool(flag3 & SIGNING_FLAG3_BIT)
    return None


def to_status(
    printer_id: int,
    state: Mapping[str, Any],
    *,
    now: datetime,
    chamber_sensor: bool = False,
    simulated: bool = False,
) -> PrinterStatus:
    """Map a merged report to a ``PrinterStatus``. Missing fields stay ``None``."""
    p = state.get("print")
    p = p if isinstance(p, Mapping) else {}
    raw_state = _str(p.get("gcode_state"))
    activity = (
        GCODE_STATES.get(raw_state.upper(), Activity.UNKNOWN) if raw_state else Activity.UNKNOWN
    )
    ams, active = _ams(p.get("ams"))
    ext_raw = p.get("vt_tray")
    external = _tray(EXTERNAL_SPOOL, {**ext_raw, "id": 0}) if isinstance(ext_raw, Mapping) else None
    wifi = p.get("wifi_signal")
    m = _DBM.match(wifi) if isinstance(wifi, str) else None
    pct = _num(p.get("mc_percent"))
    total_layers = _int(p.get("total_layer_num"))
    return PrinterStatus(
        printer_id=printer_id,
        link=Link.ONLINE,
        activity=activity,
        raw_state=raw_state,
        task_name=_str(p.get("subtask_name")),
        progress_pct=pct if pct is not None and 0 <= pct <= 100 else None,
        remaining_min=_num(p.get("mc_remaining_time")),
        layer=_int(p.get("layer_num")),
        total_layers=total_layers if total_layers else None,
        nozzle_c=_num(p.get("nozzle_temper")),
        nozzle_target_c=_num(p.get("nozzle_target_temper")),
        bed_c=_num(p.get("bed_temper")),
        bed_target_c=_num(p.get("bed_target_temper")),
        chamber_c=_num(p.get("chamber_temper")) if chamber_sensor else None,
        speed_level=_int(p.get("spd_lvl")),
        wifi_dbm=int(m.group(1)) if m else None,
        active_tray=active,
        ams=ams,
        external_spool=external,
        errors=_errors(p),
        updated_at=now,
        # The bundled simulator marks its reports; real printers never send this field.
        simulated=simulated or p.get("simulated") is True,
    )
