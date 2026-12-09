"""The shared printer/material registry (vendored from gcode-insight)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from gcode_insight import Fact, PrinterSpec, Registry, load_registry


@lru_cache(maxsize=1)
def registry() -> Registry:
    return load_registry()


def printer_spec(model_key: str) -> PrinterSpec | None:
    return registry().printer(model_key)


def _fact(f: Fact[Any] | None) -> dict[str, Any] | None:
    if f is None:
        return None
    return {
        "value": f.value,
        "basis": f.basis,
        "note": f.note,
        "sources": [s.url for s in f.sources],
    }


def model_info(spec: PrinterSpec) -> dict[str, Any]:
    c = spec.connection
    return {
        "key": spec.key,
        "name": spec.full_name,
        "build_volume_mm": list(spec.build_volume_mm),
        "enclosed": spec.enclosed,
        "nozzle_options_mm": list(spec.nozzle_options_mm),
        "ams_max_slots": spec.ams_max_slots,
        "ams_slots_per_unit": spec.ams_slots_per_unit,
        "ams_max_units": spec.ams_max_units,
        "ams_lite_max_units": spec.ams_lite_max_units,
        "connection": {
            "slicer_model_id": _fact(c.slicer_model_id),
            "camera_stream": _fact(c.camera_stream),
            "camera_port": _fact(c.camera_port),
            "chamber_temperature": _fact(c.chamber_temperature),
        },
        "sources": [s.url for s in spec.sources],
    }


def has_chamber_sensor(model_key: str) -> bool:
    """True only when the registry states (with a source) that the report has a chamber temp."""
    spec = printer_spec(model_key)
    fact = spec.connection.chamber_temperature if spec else None
    return bool(fact and fact.value is True)


def model_for_code(code: str) -> PrinterSpec | None:
    """Registry printer whose Bambu Studio model id matches an SSDP DevModel code."""
    code = code.strip()
    for spec in registry().printers:
        f = spec.connection.slicer_model_id
        if f is not None and str(f.value).lower() == code.lower():
            return spec
    if code == "3DPrinter-X1-Carbon":  # community-observed SSDP value for the X1C
        return registry().printer("x1c")
    return None


def base_polymer(name: str) -> str | None:
    return registry().base_polymer(name)
