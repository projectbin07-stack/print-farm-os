"""Request bodies. Responses are plain dicts built by the services' ``to_dict`` helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrinterBody(_Body):
    name: str = Field(min_length=1, max_length=64)
    model_key: str
    connection_kind: Literal["bambu-lan", "manual"] = "manual"
    host: str | None = None
    port: int | None = None
    serial: str | None = None
    access_code: str | None = Field(
        default=None,
        description="LAN access code. Write-only: never returned. Omit to keep, empty to remove.",
    )
    nozzle_mm: float = 0.4
    ams_units: int = 0
    enabled: bool = True
    base_print_hours: float = Field(default=0.0, ge=0)
    notes: str = ""


class CommandBody(_Body):
    command: Literal["pause", "resume", "stop"]


class BedClearBody(_Body):
    clear: bool = True


class JobBody(_Body):
    name: str = Field(min_length=1, max_length=128)
    file_id: int | None = None
    order_id: int | None = None
    copies: int = Field(default=1, ge=1, le=1000)
    priority: int = Field(default=0, ge=-1_000_000, le=1_000_000)
    due_at: datetime | None = None
    print_time_min: float | None = None
    filament_g: float | None = Field(default=None, description="grams per copy, if no file")
    materials: list[str] = []
    printer_models: list[str] = []
    notes: str = ""
    parts_per_plate: int | None = Field(
        default=None,
        ge=1,
        description="sellable parts one plate yields (1 for a new job; unchanged on update)",
    )


class SpoolBody(_Body):
    material: str
    variant: str = ""
    brand: str = ""
    color_hex: str = "#808080"
    color_name: str = ""
    diameter_mm: float = 1.75
    net_weight_g: float = 1000.0
    remaining_g: float | None = None
    cost_per_kg: float | None = None
    location: str = ""


class AssignBody(_Body):
    printer_id: int | None = None
    unit: int | None = None
    slot: int | None = None


class ProductBody(_Body):
    name: str = Field(min_length=1, max_length=128)
    sku: str | None = Field(default=None, max_length=48)
    description: str = ""
    file_id: int | None = None
    parts_per_plate: int = Field(default=1, ge=1, description="sellable parts one plate yields")
    print_time_min: float | None = Field(default=None, description="per plate; overrides the file")
    filament_g: float | None = Field(default=None, description="per plate; overrides the file")
    materials: list[str] = []
    printer_models: list[str] = []
    unit_price: float | None = Field(default=None, ge=0, description="net price of one part")
    active: bool = True
    notes: str = ""


class OrderLineBody(_Body):
    id: int | None = Field(default=None, description="send it back to keep an existing line")
    product_id: int | None = None
    description: str = Field(default="", max_length=255)
    quantity: int = Field(default=1, ge=1)
    unit_price: float | None = Field(default=None, ge=0)


class OrderBody(_Body):
    reference: str = Field(min_length=1, max_length=64)
    customer_name: str = ""
    customer_email: str = ""
    due_at: datetime | None = None
    price: float | None = Field(
        default=None, description="agreed net total; omit to use the sum of the lines"
    )
    notes: str = ""
    status: Literal["quote", "open"] | None = Field(
        default=None, description="read when the order is created; default open"
    )
    tax_pct: float | None = Field(default=None, ge=0, le=100)
    valid_until: datetime | None = None
    lines: list[OrderLineBody] | None = Field(
        default=None, description="omit to leave the lines alone; a list replaces them"
    )


class OrderStatusBody(_Body):
    status: Literal["quote", "open", "in_production", "ready", "shipped", "cancelled"]


class TaskBody(_Body):
    printer_id: int
    title: str = Field(min_length=1, max_length=128)
    interval_hours: float | None = None
    interval_days: int | None = None
    notes: str = ""


class CompleteBody(_Body):
    description: str = ""
    parts_cost: float | None = None


class LogBody(_Body):
    printer_id: int
    description: str = Field(min_length=1)
    parts_cost: float | None = None


class RunBody(_Body):
    """A print entered by hand (manual printers, or a print made while offline)."""

    printer_id: int
    job_id: int | None = None
    task_name: str = ""
    started_at: datetime
    ended_at: datetime
    outcome: Literal["success", "failed", "cancelled"]
    failure_reason: str = ""
    filament_g: float | None = Field(default=None, ge=0)


class RunPatch(_Body):
    outcome: Literal["success", "failed", "cancelled", "unknown"] | None = None
    failure_reason: str | None = None
    filament_g: float | None = Field(default=None, ge=0)
    job_id: int | None = None


class AckBody(_Body):
    ids: list[int] | None = None


class PlanBody(_Body):
    strategy: Literal["fill", "edd"] = "fill"
    iterations: int = Field(default=300, ge=0, le=20000)
    time_limit_s: float = Field(default=5.0, gt=0, le=120)
    seed: int = 1


class SettingsBody(_Body):
    values: dict[str, Any]
