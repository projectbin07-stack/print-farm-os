"""A synthetic Bambu-style printer for development and tests.

The report shape follows the community protocol notes in ``docs/bambu-protocol.md``. Values
are produced by a simple model (temperatures approach their targets, progress advances with
simulated time, AMS trays lose filament), seeded so tests are repeatable. Nothing here is a
measurement of a real printer; reports carry ``"simulated": true`` so they can never be
mistaken for one.
"""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field
from typing import Any

MODEL_CODES = {"p1s": "C12", "p1p": "C11", "a1": "N2S", "a1-mini": "N1", "x1c": "BL-P001"}
AMS_LITE_MODELS = {"a1", "a1-mini"}


@dataclass
class SimTray:
    material: str = ""
    color: str = ""  # RRGGBBAA
    grams: float = 1000.0
    net_grams: float = 1000.0
    brand: str = ""

    def report(self, slot: int) -> dict[str, Any]:
        if not self.material:
            return {"id": str(slot)}
        return {
            "id": str(slot),
            "tray_type": self.material,
            "tray_color": self.color,
            "tray_sub_brands": self.brand,
            "remain": max(0, round(100 * self.grams / self.net_grams)),
        }


@dataclass
class SimPrint:
    name: str
    minutes: float
    layers: int
    grams: float
    fail_at: float | None = None  # progress fraction at which it fails
    slot: int | None = None  # AMS slot to print from (unit chosen by the printer); None: random


@dataclass
class SimPrinter:
    serial: str
    model: str = "p1s"
    name: str = ""
    access_code: str = "12345678"
    seed: int = 0
    ams_units: int = 1
    failure_rate: float = 0.0
    trays: list[list[SimTray]] = field(default_factory=list)
    state: str = "IDLE"
    print_job: SimPrint | None = None
    elapsed_min: float = 0.0
    prepare_left_min: float = 0.0
    nozzle: float = 25.0
    bed: float = 24.0
    nozzle_target: float = 0.0
    bed_target: float = 0.0
    tray_now: int = 255
    print_error: int = 0
    hms: list[dict[str, int]] = field(default_factory=list)
    signing_required: bool = False
    queue: list[SimPrint] = field(default_factory=list)
    idle_gap_min: float = 2.0  # minutes on the bed before the next queued print starts
    loop_queue: bool = False  # put each started print back at the end of the queue
    _idle_for: float = 0.0
    _last_report: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self._wifi_base = 40 + sum(map(ord, self.serial)) % 15
        if not self.trays and self.ams_units:
            palette = [
                ("PLA", "161616FF", "PLA Basic"),
                ("PLA", "FFFFFFFF", "PLA Basic"),
                ("PETG", "0A6CFFFF", "PETG HF"),
                ("PLA", "F2754EFF", "PLA Matte"),
            ]
            self.trays = [
                [
                    SimTray(m, c, 1000.0 - 150.0 * ((u + s) % 3), 1000.0, b)
                    for s, (m, c, b) in enumerate(palette)
                ]
                for u in range(self.ams_units)
            ]
        self.name = self.name or f"sim-{self.serial[-4:]}"

    # -- control ----------------------------------------------------------------------------

    def start_print(self, job: SimPrint, tray: tuple[int, int] = (0, 0)) -> None:
        if self.state in ("PREPARE", "RUNNING", "PAUSE"):
            raise RuntimeError("printer is busy")
        if job.fail_at is None and self.failure_rate and self.rng.random() < self.failure_rate:
            job.fail_at = self.rng.uniform(0.05, 0.9)
        self.print_job = job
        self.state = "PREPARE"
        self.prepare_left_min = 3.0
        self.elapsed_min = 0.0
        self.print_error = 0
        self.hms = []
        unit, slot = tray
        self.tray_now = unit * 4 + slot if self.ams_units else 254
        self.nozzle_target = 220.0
        self.bed_target = 65.0 if self.model not in AMS_LITE_MODELS else 60.0

    def command(self, cmd: str) -> bool:
        if cmd == "pause" and self.state == "RUNNING":
            self.state = "PAUSE"
            self.nozzle_target = 0.0
            return True
        if cmd == "resume" and self.state == "PAUSE":
            self.state = "RUNNING"
            self.nozzle_target = 220.0
            return True
        if cmd == "stop" and self.state in ("PREPARE", "RUNNING", "PAUSE"):
            self.state = "FAILED"
            self.print_error = 0x0300400C  # "print was cancelled" class code; synthetic
            self._cool()
            return True
        return False

    def clear_plate(self) -> None:
        if self.state in ("FINISH", "FAILED"):
            self.state = "IDLE"
            self.print_job = None
            self.print_error = 0
            self.hms = []

    # -- model --------------------------------------------------------------------------------

    def _cool(self) -> None:
        self.nozzle_target = 0.0
        self.bed_target = 0.0
        self.tray_now = 255

    def advance(self, minutes: float) -> None:
        # Temperatures approach targets with a first-order lag (time constant ~1.5 min).
        ambient = 25.0
        k = min(1.0, minutes / 1.5)
        self.nozzle += ((self.nozzle_target or ambient) - self.nozzle) * k
        self.bed += ((self.bed_target or ambient - 1) - self.bed) * k
        job = self.print_job
        if self.state == "PREPARE" and job:
            self.prepare_left_min -= minutes
            if self.prepare_left_min <= 0:
                self.state = "RUNNING"
        elif self.state == "RUNNING" and job:
            before = self.elapsed_min
            self.elapsed_min = min(job.minutes, self.elapsed_min + minutes)
            used = job.grams * (self.elapsed_min - before) / job.minutes
            self._consume(used)
            frac = self.elapsed_min / job.minutes
            if job.fail_at is not None and frac >= job.fail_at:
                self.state = "FAILED"
                self.print_error = 0x0C004003  # synthetic first-layer-style error code
                self.hms = [{"attr": 0x0C000300, "code": 0x00020001}]
                self._cool()
            elif self.elapsed_min >= job.minutes:
                self.state = "FINISH"
                self._cool()
        elif self.state in ("FINISH", "FAILED", "IDLE") and self.queue:
            self._idle_for += minutes
            if self._idle_for >= self.idle_gap_min:
                self._idle_for = 0.0
                self.clear_plate()
                nxt = self.queue.pop(0)
                if self.loop_queue:
                    self.queue.append(
                        SimPrint(nxt.name, nxt.minutes, nxt.layers, nxt.grams, slot=nxt.slot)
                    )
                unit = self.rng.randrange(max(1, self.ams_units))
                slot = nxt.slot if nxt.slot is not None else self.rng.randrange(4)
                self.start_print(nxt, (unit, slot))

    def _consume(self, grams: float) -> None:
        if self.tray_now == 254 or not self.ams_units:
            return
        unit, slot = divmod(self.tray_now, 4)
        if unit < len(self.trays) and slot < len(self.trays[unit]):
            tray = self.trays[unit][slot]
            tray.grams = max(0.0, tray.grams - grams)

    # -- reports ------------------------------------------------------------------------------

    def full_report(self) -> dict[str, Any]:
        job = self.print_job
        frac = (self.elapsed_min / job.minutes) if job else 0.0
        layers = job.layers if job else 0
        running = self.state in ("RUNNING", "PAUSE")
        remaining = round(job.minutes - self.elapsed_min) if job and self.state != "IDLE" else 0
        p: dict[str, Any] = {
            "command": "push_status",
            "msg": 0,
            "sequence_id": "0",
            "gcode_state": self.state,
            "mc_percent": int(100 * frac) if job else 0,
            "mc_remaining_time": remaining if self.state not in ("FINISH", "FAILED") else 0,
            "layer_num": int(layers * frac) if running or self.state == "FINISH" else 0,
            "total_layer_num": layers,
            "subtask_name": job.name if job else "",
            "gcode_file": f"/data/Metadata/{job.name}.gcode" if job else "",
            "nozzle_temper": round(self.nozzle, 1),
            "nozzle_target_temper": self.nozzle_target,
            "bed_temper": round(self.bed, 1),
            "bed_target_temper": self.bed_target,
            # A1-series report a chamber value without having a sensor (community mock data).
            "chamber_temper": 5.0
            if self.model in AMS_LITE_MODELS
            else round(25 + (self.bed - 25) * 0.3, 1),
            "print_error": self.print_error,
            "hms": copy.deepcopy(self.hms),
            "spd_lvl": 2,
            "wifi_signal": f"-{self._wifi_base + self.rng.randrange(0, 2)}dBm",
            "fun": format(0x20000000 if self.signing_required else 0, "X"),
            "simulated": True,
        }
        if self.ams_units:
            lite = self.model in AMS_LITE_MODELS
            p["ams"] = {
                "ams": [
                    {
                        "id": str(u),
                        "humidity": str(2 + u % 3),
                        "temp": "0.0" if lite else "26.5",
                        "tray": [t.report(s) for s, t in enumerate(unit)],
                    }
                    for u, unit in enumerate(self.trays)
                ],
                "tray_now": str(self.tray_now),
            }
        p["vt_tray"] = {"id": "254", "tray_type": "", "tray_color": "00000000", "remain": -1}
        return {"print": p}

    def delta_report(self) -> dict[str, Any] | None:
        """Only fields that changed since the last report, like a P1-series printer."""
        full = self.full_report()
        last = self._last_report
        self._last_report = copy.deepcopy(full)
        if not last:
            return full
        changed = {k: v for k, v in full["print"].items() if last.get("print", {}).get(k) != v}
        if not changed:
            return None
        changed["command"] = "push_status"
        return {"print": changed}

    def mark_full_sent(self) -> None:
        self._last_report = copy.deepcopy(self.full_report())
