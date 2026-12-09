"""Synthetic printers for development and tests. Never a substitute for hardware validation."""

from .farm import SimFarm, SimHandle
from .printer import SimPrint, SimPrinter, SimTray

__all__ = ["SimFarm", "SimHandle", "SimPrint", "SimPrinter", "SimTray"]
