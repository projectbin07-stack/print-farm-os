"""The simulator model itself (deterministic, no sockets)."""

from __future__ import annotations

from print_farm_os.sim import SimPrint, SimPrinter


def run(p: SimPrinter, minutes: float, step: float = 1.0) -> None:
    t = 0.0
    while t < minutes:
        p.advance(step)
        t += step


def test_print_lifecycle_and_filament_use() -> None:
    p = SimPrinter(serial="S1", seed=1)
    before = p.trays[0][0].grams
    p.start_print(SimPrint("a", minutes=30, layers=60, grams=20), tray=(0, 0))
    assert p.state == "PREPARE"
    run(p, 5)
    assert p.state == "RUNNING"
    run(p, 40)
    assert p.state == "FINISH"
    assert abs(p.trays[0][0].grams - (before - 20)) < 1e-6
    assert p.full_report()["print"]["simulated"] is True


def test_delta_reports_only_carry_changes() -> None:
    p = SimPrinter(serial="S2", seed=2)
    assert "gcode_state" in p.delta_report()["print"]  # first report is full
    p.advance(0.0)
    d = p.delta_report()
    assert d is None or "gcode_state" not in d["print"]


def test_looping_queue_keeps_printing() -> None:
    p = SimPrinter(serial="S3", seed=3, loop_queue=True, idle_gap_min=0.5)
    p.queue = [SimPrint("a", 5, 10, 1), SimPrint("b", 5, 10, 1)]
    names = []
    for _ in range(400):
        p.advance(0.25)
        if p.print_job and (not names or names[-1] != p.print_job.name):
            names.append(p.print_job.name)
    assert names[:5] == ["a", "b", "a", "b", "a"]


def test_seeded_failures_are_repeatable() -> None:
    def outcomes(seed: int) -> list[str]:
        p = SimPrinter(serial="S4", seed=seed, failure_rate=0.5, idle_gap_min=0.5)
        p.queue = [SimPrint(f"j{i}", 10, 10, 1) for i in range(10)]
        out = []
        for _ in range(2000):
            prev = p.state
            p.advance(0.25)
            if p.state != prev and p.state in ("FINISH", "FAILED"):
                out.append(p.state)
        return out

    assert outcomes(7) == outcomes(7)
    assert "FAILED" in outcomes(7) and "FINISH" in outcomes(7)


def test_pause_resume_stop() -> None:
    p = SimPrinter(serial="S5")
    p.start_print(SimPrint("a", 100, 10, 1))
    run(p, 5)
    assert p.command("pause") and p.state == "PAUSE"
    assert not p.command("pause")
    assert p.command("resume") and p.state == "RUNNING"
    assert p.command("stop") and p.state == "FAILED"
