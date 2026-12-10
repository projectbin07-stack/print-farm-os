"""What a stream of report messages says about how well the status mapping fits a printer.

Pure functions over decoded messages: no sockets, no files. ``FIELDS`` lists every key that
``live/bambu/protocol.py`` reads; a test keeps the two in step, so a key added to the mapping
without a coverage entry fails the suite.
"""

from __future__ import annotations

import copy
import statistics
import traceback
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..live.bambu import protocol
from ..live.bambu.client import looks_full
from ..live.bambu.protocol import _DBM, _color, _hex, _int, _num
from ..live.status import PrinterStatus

Accepts = Callable[[Any], bool]


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, (list, tuple)):
        return "array"
    return type(value).__name__


def _is_num(v: Any) -> bool:
    return _num(v) is not None


def _is_int(v: Any) -> bool:
    return _int(v) is not None


def _is_str(v: Any) -> bool:
    return isinstance(v, str)


def _is_percent(v: Any) -> bool:
    n = _num(v)
    return n is not None and 0 <= n <= 100


def _is_humidity_index(v: Any) -> bool:
    n = _int(v)
    return n is not None and 1 <= n <= 5


def _is_dbm(v: Any) -> bool:
    return isinstance(v, str) and _DBM.match(v) is not None


def _is_color(v: Any) -> bool:
    return _color(v) is not None


def _is_hex(v: Any) -> bool:
    return _hex(v) is not None


def _is_object(v: Any) -> bool:
    return isinstance(v, Mapping)


def _is_array(v: Any) -> bool:
    return isinstance(v, list)


@dataclass(frozen=True)
class Field:
    """One key the status mapping reads. ``path`` uses ``[]`` for "each item of this list"."""

    path: str
    feeds: str
    accepts: Accepts
    core: bool = False  # without it the dashboard has no usable status
    private: bool = False  # its value is never shown in a report
    note: str = ""


_TRAY = "print.ams.ams[].tray[]"
FIELDS: tuple[Field, ...] = (
    Field("print.gcode_state", "activity", _is_str, core=True),
    Field("print.subtask_name", "task_name", _is_str, private=True),
    Field("print.mc_percent", "progress_pct", _is_percent, core=True),
    Field("print.mc_remaining_time", "remaining_min", _is_num, core=True),
    Field("print.layer_num", "layer", _is_int),
    Field("print.total_layer_num", "total_layers", _is_int),
    Field("print.nozzle_temper", "nozzle_c", _is_num, core=True),
    Field("print.nozzle_target_temper", "nozzle_target_c", _is_num),
    Field("print.bed_temper", "bed_c", _is_num, core=True),
    Field("print.bed_target_temper", "bed_target_c", _is_num),
    Field(
        "print.chamber_temper",
        "chamber_c",
        _is_num,
        note="used only for models whose registry entry says the value is a real measurement",
    ),
    Field("print.spd_lvl", "speed_level", _is_int),
    Field("print.wifi_signal", "wifi_dbm", _is_dbm),
    Field("print.print_error", "errors", _is_int),
    Field("print.hms", "errors", _is_array),
    Field("print.hms[].attr", "errors", _is_int),
    Field("print.hms[].code", "errors", _is_int),
    Field("print.ams", "ams", _is_object),
    Field("print.ams.ams", "ams", _is_array),
    Field("print.ams.ams[].id", "ams[].unit", _is_int),
    Field(
        "print.ams.ams[].humidity",
        "ams[].humidity_level",
        _is_humidity_index,
        note="a 1-5 index; other values are dropped",
    ),
    Field("print.ams.ams[].temp", "ams[].temperature_c", _is_num),
    Field("print.ams.ams[].tray", "ams[].trays", _is_array),
    Field(f"{_TRAY}.id", "tray.slot", _is_int),
    Field(f"{_TRAY}.tray_type", "tray.material", _is_str),
    Field(f"{_TRAY}.tray_color", "tray.color_hex", _is_color),
    Field(f"{_TRAY}.remain", "tray.remaining_pct", _is_int),
    Field(f"{_TRAY}.tray_sub_brands", "tray.name", _is_str),
    Field("print.ams.tray_now", "active_tray", _is_int),
    Field("print.vt_tray", "external_spool", _is_object),
    Field("print.vt_tray.tray_type", "external_spool.material", _is_str),
    Field("print.vt_tray.tray_color", "external_spool.color_hex", _is_color),
    Field("print.vt_tray.remain", "external_spool.remaining_pct", _is_int),
    Field("print.vt_tray.tray_sub_brands", "external_spool.name", _is_str),
    Field("print.fun", "signing_required", _is_hex, note="hex capability flags"),
    Field("print.flag3", "signing_required", _is_int, note="read when fun is absent"),
    Field(
        "print.simulated",
        "simulated",
        lambda v: isinstance(v, bool),
        note="sent only by the bundled simulator and by capture replays",
    ),
)
# Keys of ``print`` that carry the message itself rather than printer state.
_TRANSPORT_KEYS = frozenset({"command", "msg", "sequence_id", "replay"})


def values_at(obj: Any, path: str) -> list[Any]:
    """Every value found at ``path`` (``a.b[].c``) in ``obj``."""
    current: list[Any] = [obj]
    for part in path.split("."):
        many = part.endswith("[]")
        key = part[:-2] if many else part
        found: list[Any] = []
        for node in current:
            if not isinstance(node, Mapping) or key not in node:
                continue
            value = node[key]
            if not many:
                found.append(value)
            elif isinstance(value, list):
                found.extend(value)
        current = found
    return current


def _sample(value: Any) -> str:
    if isinstance(value, Mapping):
        return f"object with {len(value)} keys"
    if isinstance(value, list):
        return f"array of {len(value)}"
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


@dataclass
class _Stats:
    types: set[str] = field(default_factory=set)
    accepted: int = 0
    rejected: int = 0
    rejected_sample: str | None = None


class CoverageTracker:
    """Collects, message by message, which mapped fields appear and whether they are understood."""

    def __init__(self) -> None:
        self._stats: dict[str, _Stats] = {f.path: _Stats() for f in FIELDS}

    def observe(self, message: Mapping[str, Any]) -> None:
        for f in FIELDS:
            st = self._stats[f.path]
            for value in values_at(message, f.path):
                st.types.add(json_type(value))
                if f.accepts(value):
                    st.accepted += 1
                else:
                    st.rejected += 1
                    if st.rejected_sample is None and not f.private:
                        st.rejected_sample = _sample(value)

    def result(self, state: Mapping[str, Any]) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for f in FIELDS:
            st = self._stats[f.path]
            values = values_at(state, f.path)
            present = bool(values) or bool(st.types)
            sample: str | None = None
            if values and not f.private:
                sample = _sample(values[-1])
            elif values:
                sample = "(withheld)"
            rows.append(
                {
                    "path": f.path,
                    "feeds": f.feeds,
                    "core": f.core,
                    "present": present,
                    "types": sorted(st.types),
                    "understood": (st.rejected == 0) if present else None,
                    "not_understood_sample": st.rejected_sample,
                    "sample": sample,
                    "note": f.note,
                }
            )
        p = state.get("print")
        mapped = {f.path.split(".")[1] for f in FIELDS if f.path.count(".") == 1}
        unmapped = (
            sorted(str(k) for k in p if k not in mapped and k not in _TRANSPORT_KEYS)
            if isinstance(p, Mapping)
            else []
        )
        return {
            "fields": rows,
            "present": sum(1 for r in rows if r["present"]),
            "absent": sum(1 for r in rows if not r["present"]),
            "not_understood": [r["path"] for r in rows if r["understood"] is False],
            "missing_core": [r["path"] for r in rows if r["core"] and not r["present"]],
            "unmapped_print_keys": unmapped,
        }


def coverage_of_state(state: Mapping[str, Any]) -> dict[str, Any]:
    """Field coverage of one merged state (used when there is no message stream to look at)."""
    tracker = CoverageTracker()
    tracker.observe(state)
    return tracker.result(state)


def ams_summary(state: Mapping[str, Any]) -> dict[str, Any]:
    """Shape of the AMS section and anything in it the mapping would skip."""
    p = state.get("print")
    raw = p.get("ams") if isinstance(p, Mapping) else None
    out: dict[str, Any] = {
        "reported": raw is not None,
        "units": 0,
        "tray_slots": 0,
        "trays_loaded": 0,
        "materials": [],
        "tray_now": None,
        "active_tray": None,
        "problems": [],
    }
    if raw is None:
        return out
    problems: list[str] = out["problems"]
    if not isinstance(raw, Mapping):
        problems.append(f"print.ams is {json_type(raw)}, expected an object")
        return out
    units = raw.get("ams")
    if units is not None and not isinstance(units, list):
        problems.append(f"print.ams.ams is {json_type(units)}, expected an array")
        units = []
    materials: set[str] = set()
    for n, unit in enumerate(units or []):
        if not isinstance(unit, Mapping):
            problems.append(f"AMS entry {n} is {json_type(unit)}, expected an object")
            continue
        if _int(unit.get("id")) is None:
            problems.append(f"AMS entry {n} has no numeric id; the mapping skips it")
            continue
        out["units"] += 1
        if "humidity" in unit and not _is_humidity_index(unit.get("humidity")):
            problems.append(
                f"AMS {unit.get('id')} humidity is {unit.get('humidity')!r}, outside the 1-5 "
                "index the mapping expects; it is shown as not reported"
            )
        trays = unit.get("tray")
        if trays is not None and not isinstance(trays, list):
            problems.append(f"AMS {unit.get('id')} tray is {json_type(trays)}, expected an array")
            continue
        for m, tray in enumerate(trays or []):
            if not isinstance(tray, Mapping) or _int(tray.get("id")) is None:
                problems.append(f"AMS {unit.get('id')} tray {m} has no numeric id; skipped")
                continue
            out["tray_slots"] += 1
            if isinstance(tray.get("tray_type"), str) and tray["tray_type"]:
                out["trays_loaded"] += 1
                materials.add(tray["tray_type"])
            if tray.get("tray_color") not in (None, "") and not _is_color(tray.get("tray_color")):
                problems.append(
                    f"AMS {unit.get('id')} tray {tray.get('id')} colour "
                    f"{tray.get('tray_color')!r} is not RRGGBB[AA]"
                )
    out["materials"] = sorted(materials)
    out["tray_now"] = raw.get("tray_now")
    try:
        _units, active = protocol._ams(raw)
    except Exception as exc:  # reported by the mapping check as well
        problems.append(f"mapping the AMS section raised {type(exc).__name__}: {exc}")
        active = None
    out["active_tray"] = list(active) if active else None
    return out


def _excerpt(exc: BaseException) -> str:
    frames = traceback.extract_tb(exc.__traceback__)
    where = ""
    if frames:
        last = frames[-1]
        name = last.filename.replace("\\", "/").rsplit("/", 1)[-1]
        where = f" at {name}:{last.lineno} in {last.name}"
    return f"{type(exc).__name__}: {exc}{where}"


@dataclass
class Analysis:
    messages: int = 0
    non_json: int = 0
    full: int = 0
    delta: int = 0
    kinds: Counter[str] = field(default_factory=Counter)
    first_report_s: float | None = None
    first_full_s: float | None = None
    first_full_keys: int | None = None
    span_s: float = 0.0
    median_interval_s: float | None = None
    states_seen: list[str] = field(default_factory=list)
    unknown_states: list[str] = field(default_factory=list)
    merge_errors: list[str] = field(default_factory=list)
    mapping_errors: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    status: PrinterStatus | None = None
    coverage: dict[str, Any] = field(default_factory=dict)
    ams: dict[str, Any] = field(default_factory=dict)
    simulated: bool = False
    replay: bool = False
    signing_required: bool | None = None
    fun: Any = None
    flag3: Any = None

    @property
    def per_minute(self) -> float | None:
        if self.messages < 2 or self.span_s <= 0:
            return None
        return (self.messages - 1) / self.span_s * 60.0

    def messages_summary(self) -> dict[str, Any]:
        return {
            "count": self.messages,
            "full": self.full,
            "delta": self.delta,
            "not_json_objects": self.non_json,
            "kinds": dict(sorted(self.kinds.items())),
            "span_s": round(self.span_s, 3),
            "per_minute": round(self.per_minute, 1) if self.per_minute is not None else None,
            "median_interval_s": (
                round(self.median_interval_s, 3) if self.median_interval_s is not None else None
            ),
        }


def _kind(message: Mapping[str, Any]) -> str:
    for key, value in message.items():
        if isinstance(value, Mapping):
            command = value.get("command")
            return f"{key}/{command}" if isinstance(command, str) and command else str(key)
    return "other"


def analyze(
    frames: Iterable[tuple[float, Mapping[str, Any] | None]],
    *,
    chamber_sensor: bool = False,
    now: datetime | None = None,
) -> Analysis:
    """Run the app's own merge and mapping over ``(seconds, decoded message or None)`` frames.

    ``None`` stands for a payload that was not a JSON object. Exceptions raised by the merge or
    the mapping are collected, not propagated: finding them is the point of a validation run.
    """
    a = Analysis()
    tracker = CoverageTracker()
    when = now or datetime.now(timezone.utc)
    times: list[float] = []
    states: list[str] = []
    for t, message in frames:
        a.messages += 1
        times.append(t)
        if a.first_report_s is None:
            a.first_report_s = t
        if message is None:
            a.non_json += 1
            continue
        a.kinds[_kind(message)] += 1
        if looks_full(message):
            a.full += 1
            if a.first_full_s is None:
                a.first_full_s = t
                p = message.get("print")
                a.first_full_keys = len(p) if isinstance(p, Mapping) else None
        elif isinstance(message.get("print"), Mapping):
            a.delta += 1
        p = message.get("print")
        if isinstance(p, Mapping):
            if p.get("simulated") is True:
                a.simulated = True
            if p.get("replay") is True:
                a.replay = True
            gs = p.get("gcode_state")
            if isinstance(gs, str) and gs and gs not in states:
                states.append(gs)
        tracker.observe(message)
        try:
            # A copy: the merge keeps references to what it is given and updates them later.
            protocol.merge(a.state, copy.deepcopy(message))
        except Exception as exc:
            text = _excerpt(exc)
            if text not in a.merge_errors and len(a.merge_errors) < 5:
                a.merge_errors.append(text)
            continue
        try:
            a.status = protocol.to_status(0, a.state, now=when, chamber_sensor=chamber_sensor)
            a.signing_required = protocol.signing_required(a.state)
        except Exception as exc:
            text = _excerpt(exc)
            if text not in a.mapping_errors and len(a.mapping_errors) < 5:
                a.mapping_errors.append(text)
    if times:
        a.span_s = max(times) - min(times)
        gaps = [b - c for b, c in zip(times[1:], times[:-1], strict=False)]
        a.median_interval_s = statistics.median(gaps) if gaps else None
    a.states_seen = states
    a.unknown_states = [s for s in states if s.upper() not in protocol.GCODE_STATES]
    a.coverage = tracker.result(a.state)
    a.ams = ams_summary(a.state)
    p = a.state.get("print")
    if isinstance(p, Mapping):
        a.fun, a.flag3 = p.get("fun"), p.get("flag3")
    return a


def mapped_keys() -> set[str]:
    """Last path segment of every coverage field (what ``.get("...")`` calls should match)."""
    return {f.path.rsplit(".", 1)[-1].removesuffix("[]") for f in FIELDS} | {"print"}


def describe_signing(a: Analysis) -> str:
    if a.signing_required is True:
        return "yes"
    if a.signing_required is False:
        return "no"
    return "unknown"


def decode_frames(
    frames: Sequence[tuple[float, bytes]],
) -> list[tuple[float, dict[str, Any] | None]]:
    return [(t, protocol.decode(payload)) for t, payload in frames]
