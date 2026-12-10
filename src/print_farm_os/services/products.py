"""The product catalogue: what the farm sells, how it is printed and what it costs to make."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import OrderLine, Product
from . import Conflict, NotFound, ServiceError, costing
from . import files as file_svc
from . import settings as settings_svc
from .jobs import _SPOOL
from .registry import printer_spec


@dataclass
class ProductInput:
    name: str
    sku: str | None = None
    description: str = ""
    file_id: int | None = None
    parts_per_plate: int = 1
    print_time_min: float | None = None
    filament_g: float | None = None
    materials: list[str] = field(default_factory=list)
    printer_models: list[str] = field(default_factory=list)
    unit_price: float | None = None
    active: bool = True
    notes: str = ""


def get(s: Session, product_id: int) -> Product:
    p = s.get(Product, product_id)
    if p is None:
        raise NotFound(f"product {product_id} not found")
    return p


def list_all(s: Session, include_inactive: bool = False) -> list[Product]:
    q = select(Product).order_by(Product.name, Product.id)
    if not include_inactive:
        q = q.where(Product.active.is_(True))
    return list(s.scalars(q))


def _validate(s: Session, data: ProductInput, current: Product | None) -> str | None:
    if not data.name.strip() or len(data.name) > 128:
        raise ServiceError("name must be 1-128 characters")
    sku = (data.sku or "").strip() or None
    if sku is not None:
        if len(sku) > 48:
            raise ServiceError("sku must be at most 48 characters")
        clash = s.scalar(select(Product).where(Product.sku == sku))
        if clash is not None and clash is not current:
            raise Conflict(f"sku {sku} is already used by {clash.name}")
    if not 1 <= data.parts_per_plate <= 100_000:
        raise ServiceError("parts_per_plate must be 1-100000")
    if data.file_id is not None:
        file_svc.get(s, data.file_id)
    if data.print_time_min is not None and data.print_time_min <= 0:
        raise ServiceError("print_time_min must be positive")
    if data.filament_g is not None and not 0 < data.filament_g <= 20_000:
        raise ServiceError("filament_g must be between 0 and 20000")
    if data.unit_price is not None and data.unit_price < 0:
        raise ServiceError("unit_price cannot be negative")
    for m in data.materials:
        if not _SPOOL.match(m):
            raise ServiceError(f"material {m!r} must look like PLA or PLA:#161616")
    for key in data.printer_models:
        if printer_spec(key) is None:
            raise ServiceError(f"unknown printer model {key!r}")
    return sku


def _apply(p: Product, data: ProductInput, sku: str | None) -> None:
    p.sku = sku
    p.name = data.name.strip()
    p.description = data.description
    p.file_id = data.file_id
    p.parts_per_plate = data.parts_per_plate
    p.print_time_min = data.print_time_min
    p.filament_g = data.filament_g
    p.materials = list(data.materials)
    p.printer_models = [spec.key for k in data.printer_models if (spec := printer_spec(k))]
    p.unit_price = data.unit_price
    p.active = data.active
    p.notes = data.notes


def create(s: Session, data: ProductInput) -> Product:
    sku = _validate(s, data, None)
    p = Product(name=data.name.strip())
    _apply(p, data, sku)
    s.add(p)
    s.flush()
    return p


def update(s: Session, product_id: int, data: ProductInput) -> Product:
    p = get(s, product_id)
    _apply(p, data, _validate(s, data, p))
    s.flush()
    return p


def delete(s: Session, product_id: int) -> None:
    p = get(s, product_id)
    used = s.scalar(select(OrderLine).where(OrderLine.product_id == p.id))
    if used is not None:
        raise Conflict(
            f"{p.name} is on order {used.order.reference}; deactivate the product instead"
        )
    s.delete(p)


def plate(p: Product) -> costing.Plate:
    return costing.plate_of(p.file, p.print_time_min, p.filament_g, p.materials)


def to_dict(
    p: Product,
    fs: settings_svc.FarmSettings,
    prices: costing.MaterialPrices,
) -> dict[str, Any]:
    pl = plate(p)
    cost = costing.part_cost(pl, p.parts_per_plate, fs, prices)
    return {
        "id": p.id,
        "sku": p.sku,
        "name": p.name,
        "description": p.description,
        "file_id": p.file_id,
        "file_name": p.file.filename if p.file else None,
        "has_thumbnail": bool(p.file is not None and p.file.thumbnail),
        "parts_per_plate": p.parts_per_plate,
        "print_time_min": p.print_time_min,
        "filament_g": p.filament_g,
        "materials": p.materials,
        "printer_models": p.printer_models,
        "unit_price": p.unit_price,
        "active": p.active,
        "notes": p.notes,
        "created_at": p.created_at.isoformat(),
        "plate": pl.to_dict(),
        "cost": cost,
        "suggested_price": costing.suggested_price(cost["total"], fs),
        "margin_pct": costing.margin_pct(p.unit_price, cost["total"]),
    }


def describe(s: Session, p: Product) -> dict[str, Any]:
    fs = settings_svc.get(s)
    return to_dict(p, fs, costing.material_prices(s, fs))


def describe_all(s: Session, include_inactive: bool = False) -> list[dict[str, Any]]:
    fs = settings_svc.get(s)
    prices = costing.material_prices(s, fs)
    return [to_dict(p, fs, prices) for p in list_all(s, include_inactive)]
