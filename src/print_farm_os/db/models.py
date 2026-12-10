"""Database schema. Changes to it go through an Alembic migration in ``db/migrations``."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores naive UTC in SQLite and always returns timezone-aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not stored; pass a timezone-aware value")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime(), dict[str, Any]: JSON, list[Any]: JSON}


class Printer(Base):
    __tablename__ = "printers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    # Registry key (``p1s``, ``a1``, ``a1-mini`` ...). Determines build volume and AMS limits.
    model_key: Mapped[str] = mapped_column(String(32))
    # "bambu-lan": LAN MQTT (community protocol). "manual": no connection, status set by hand.
    connection_kind: Mapped[str] = mapped_column(String(16), default="manual")
    host: Mapped[str | None] = mapped_column(String(255), default=None)
    port: Mapped[int | None] = mapped_column(Integer, default=None)
    serial: Mapped[str | None] = mapped_column(String(32), unique=True, default=None)
    has_access_code: Mapped[bool] = mapped_column(Boolean, default=False)
    nozzle_mm: Mapped[float] = mapped_column(Float, default=0.4)
    ams_units: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Hours printed before Print Farm OS started counting, for maintenance intervals.
    base_print_hours: Mapped[float] = mapped_column(Float, default=0.0)
    notes: Mapped[str] = mapped_column(Text, default="")
    # False from the moment a print starts until an operator confirms the plate was removed.
    # Printers report "finished" until their next print; they cannot tell that the bed is clear.
    bed_clear: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    runs: Mapped[list[PrintRun]] = relationship(back_populates="printer")


class Spool(Base):
    __tablename__ = "spools"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Base polymer from the shared registry (PLA, PETG ...); ``variant`` is the product name.
    material: Mapped[str] = mapped_column(String(16))
    variant: Mapped[str] = mapped_column(String(64), default="")
    brand: Mapped[str] = mapped_column(String(64), default="")
    color_hex: Mapped[str] = mapped_column(String(7), default="#808080")
    color_name: Mapped[str] = mapped_column(String(48), default="")
    diameter_mm: Mapped[float] = mapped_column(Float, default=1.75)
    net_weight_g: Mapped[float] = mapped_column(Float, default=1000.0)
    remaining_g: Mapped[float] = mapped_column(Float, default=1000.0)
    cost_per_kg: Mapped[float | None] = mapped_column(Float, default=None)
    # Where it is: a printer's AMS slot, its external holder, or storage.
    printer_id: Mapped[int | None] = mapped_column(
        ForeignKey("printers.id", ondelete="SET NULL"), default=None
    )
    ams_unit: Mapped[int | None] = mapped_column(Integer, default=None)
    ams_slot: Mapped[int | None] = mapped_column(Integer, default=None)
    location: Mapped[str] = mapped_column(String(64), default="")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class PrintFile(Base):
    __tablename__ = "print_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    # "gcode", "gcode.3mf" (sliced project), "3mf" (model only), "stl"
    kind: Mapped[str] = mapped_column(String(16))
    size_bytes: Mapped[int] = mapped_column(Integer)
    stored_name: Mapped[str] = mapped_column(String(80))
    # Summary figures pulled out of the analysis for queries and planning.
    print_time_s: Mapped[float | None] = mapped_column(Float, default=None)
    filament_g: Mapped[float | None] = mapped_column(Float, default=None)
    printer_model: Mapped[str | None] = mapped_column(String(32), default=None)
    analysis: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    analysis_error: Mapped[str | None] = mapped_column(Text, default=None)
    # Whether a plate preview image was found in the file: None until it has been looked for.
    thumbnail: Mapped[bool | None] = mapped_column(Boolean, default=None)
    uploaded_at: Mapped[datetime] = mapped_column(default=utcnow)


class Product(Base):
    """Something the farm sells: one plate (a file or a manual estimate) yields N parts."""

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str | None] = mapped_column(String(48), unique=True, default=None)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    file_id: Mapped[int | None] = mapped_column(
        ForeignKey("print_files.id", ondelete="SET NULL"), default=None
    )
    # Sellable parts one printed plate yields.
    parts_per_plate: Mapped[int] = mapped_column(Integer, default=1)
    # Per plate; override the file's figures, or stand in for them when there is no file.
    print_time_min: Mapped[float | None] = mapped_column(Float, default=None)
    filament_g: Mapped[float | None] = mapped_column(Float, default=None)
    materials: Mapped[list[Any]] = mapped_column(default=list)
    printer_models: Mapped[list[Any]] = mapped_column(default=list)
    # Net selling price of one part.
    unit_price: Mapped[float | None] = mapped_column(Float, default=None)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    file: Mapped[PrintFile | None] = relationship()


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    email: Mapped[str] = mapped_column(String(255), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(64), unique=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), default=None
    )
    # quote -> open -> in_production -> ready -> shipped; or cancelled
    status: Mapped[str] = mapped_column(String(16), default="open")
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    # Agreed net total. None: the total is the sum of the order lines.
    price: Mapped[float | None] = mapped_column(Float, default=None)
    # Tax rate applied to this order, in percent. None: the farm setting at the time of asking.
    tax_pct: Mapped[float | None] = mapped_column(Float, default=None)
    # How long a quote stands.
    valid_until: Mapped[datetime | None] = mapped_column(default=None)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    customer: Mapped[Customer | None] = relationship()
    jobs: Mapped[list[Job]] = relationship(back_populates="order")
    lines: Mapped[list[OrderLine]] = relationship(
        back_populates="order", order_by="OrderLine.position", cascade="all, delete-orphan"
    )


class OrderLine(Base):
    """A quantity of one product (or a free-text charge) on an order."""

    __tablename__ = "order_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), default=None
    )
    description: Mapped[str] = mapped_column(String(255), default="")
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    # Net price of one unit. None: not priced yet.
    unit_price: Mapped[float | None] = mapped_column(Float, default=None)
    position: Mapped[int] = mapped_column(Integer, default=0)

    order: Mapped[Order] = relationship(back_populates="lines")
    product: Mapped[Product | None] = relationship()
    jobs: Mapped[list[Job]] = relationship(back_populates="order_line")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    file_id: Mapped[int | None] = mapped_column(
        ForeignKey("print_files.id", ondelete="SET NULL"), default=None
    )
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"), default=None
    )
    # The order line this job produces parts for, when it was released from an order.
    order_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("order_lines.id", ondelete="SET NULL"), default=None
    )
    # Sellable parts each copy (plate) yields; copied from the product when the job is created.
    parts_per_plate: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    copies: Mapped[int] = mapped_column(Integer, default=1)
    copies_done: Mapped[int] = mapped_column(Integer, default=0)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    # queued -> printing -> done; failed copies return to queued; cancelled
    status: Mapped[str] = mapped_column(String(16), default="queued")
    # Overrides when no file analysis exists: minutes, and spools like ["PLA:#161616"]
    print_time_min: Mapped[float | None] = mapped_column(Float, default=None)
    # Filament per copy in grams, for jobs without a sliced file (or to override its figure).
    filament_g: Mapped[float | None] = mapped_column(Float, default=None)
    materials: Mapped[list[Any]] = mapped_column(default=list)
    # Restrict to these registry printer models; empty means any.
    printer_models: Mapped[list[Any]] = mapped_column(default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    file: Mapped[PrintFile | None] = relationship()
    order: Mapped[Order | None] = relationship(back_populates="jobs")
    order_line: Mapped[OrderLine | None] = relationship(back_populates="jobs")


class PrintRun(Base):
    """One print on one printer, from telemetry or entered by hand."""

    __tablename__ = "print_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    printer_id: Mapped[int] = mapped_column(ForeignKey("printers.id", ondelete="CASCADE"))
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    # The name the printer reports for the running print (subtask_name).
    task_name: Mapped[str] = mapped_column(String(255), default="")
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(default=None)
    # running, success, failed, cancelled
    outcome: Mapped[str] = mapped_column(String(16), default="running")
    failure_reason: Mapped[str] = mapped_column(Text, default="")
    filament_g: Mapped[float | None] = mapped_column(Float, default=None)
    progress_pct: Mapped[float | None] = mapped_column(Float, default=None)
    # "telemetry" when recorded from printer reports, "manual" when entered by an operator.
    source: Mapped[str] = mapped_column(String(16), default="telemetry")
    # True when the telemetry came from the development simulator, not a printer.
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    # Snapshot of the error codes seen during the run (print_error, HMS).
    errors: Mapped[list[Any]] = mapped_column(default=list)

    printer: Mapped[Printer] = relationship(back_populates="runs")
    job: Mapped[Job | None] = relationship()


class MaintenanceTask(Base):
    __tablename__ = "maintenance_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    printer_id: Mapped[int] = mapped_column(ForeignKey("printers.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(128))
    interval_hours: Mapped[float | None] = mapped_column(Float, default=None)
    interval_days: Mapped[int | None] = mapped_column(Integer, default=None)
    last_done_at: Mapped[datetime | None] = mapped_column(default=None)
    last_done_hours: Mapped[float | None] = mapped_column(Float, default=None)
    # Counting starts here until the task is first completed.
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    hours_at_creation: Mapped[float] = mapped_column(Float, default=0.0)
    notes: Mapped[str] = mapped_column(Text, default="")


class MaintenanceLog(Base):
    __tablename__ = "maintenance_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    printer_id: Mapped[int] = mapped_column(ForeignKey("printers.id", ondelete="CASCADE"))
    task_id: Mapped[int | None] = mapped_column(
        ForeignKey("maintenance_tasks.id", ondelete="SET NULL"), default=None
    )
    done_at: Mapped[datetime] = mapped_column(default=utcnow)
    print_hours: Mapped[float] = mapped_column(Float, default=0.0)
    description: Mapped[str] = mapped_column(Text, default="")
    parts_cost: Mapped[float | None] = mapped_column(Float, default=None)


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    # info, warning, error
    level: Mapped[str] = mapped_column(String(8), default="info")
    # e.g. printer.connected, print.started, print.failed, spool.low, job.done
    kind: Mapped[str] = mapped_column(String(48), index=True)
    printer_id: Mapped[int | None] = mapped_column(
        ForeignKey("printers.id", ondelete="SET NULL"), default=None
    )
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)


class Setting(Base):
    __tablename__ = "settings"
    __table_args__ = (UniqueConstraint("key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64))
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
