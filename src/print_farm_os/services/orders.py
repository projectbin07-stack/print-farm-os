from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Customer, Order
from . import Conflict, NotFound, ServiceError, events

STATUSES = ("open", "in_production", "ready", "shipped", "cancelled")


@dataclass
class OrderInput:
    reference: str
    customer_name: str = ""
    customer_email: str = ""
    due_at: datetime | None = None
    price: float | None = None
    notes: str = ""


def get(s: Session, order_id: int) -> Order:
    o = s.get(Order, order_id)
    if o is None:
        raise NotFound(f"order {order_id} not found")
    return o


def list_all(s: Session) -> list[Order]:
    return list(s.scalars(select(Order).order_by(Order.due_at.is_(None), Order.due_at, Order.id)))


def _customer(s: Session, name: str, email: str) -> Customer | None:
    name = name.strip()
    if not name:
        return None
    c = s.scalar(select(Customer).where(Customer.name == name))
    if c is None:
        c = Customer(name=name, email=email.strip())
        s.add(c)
        s.flush()
    elif email and not c.email:
        c.email = email.strip()
    return c


def _check(data: OrderInput) -> None:
    if not data.reference.strip() or len(data.reference) > 64:
        raise ServiceError("reference must be 1-64 characters")
    if data.price is not None and data.price < 0:
        raise ServiceError("price cannot be negative")
    if data.due_at is not None and data.due_at.tzinfo is None:
        raise ServiceError("due_at needs a timezone")


def create(s: Session, data: OrderInput) -> Order:
    _check(data)
    if s.scalar(select(Order).where(Order.reference == data.reference.strip())):
        raise Conflict(f"order {data.reference} already exists")
    c = _customer(s, data.customer_name, data.customer_email)
    o = Order(
        reference=data.reference.strip(),
        customer_id=c.id if c else None,
        due_at=data.due_at,
        price=data.price,
        notes=data.notes,
    )
    s.add(o)
    s.flush()
    events.record(s, "order.created", f"Order {o.reference} created", data={"order_id": o.id})
    return o


def update(s: Session, order_id: int, data: OrderInput) -> Order:
    o = get(s, order_id)
    _check(data)
    clash = s.scalar(select(Order).where(Order.reference == data.reference.strip()))
    if clash is not None and clash is not o:
        raise Conflict(f"order {data.reference} already exists")
    c = _customer(s, data.customer_name, data.customer_email)
    o.reference = data.reference.strip()
    o.customer_id = c.id if c else None
    o.due_at, o.price, o.notes = data.due_at, data.price, data.notes
    return o


def set_status(s: Session, order_id: int, status: str) -> Order:
    if status not in STATUSES:
        raise ServiceError(f"status must be one of {STATUSES}")
    o = get(s, order_id)
    o.status = status
    events.record(
        s,
        "order.status",
        f"Order {o.reference} is {status.replace('_', ' ')}",
        data={"order_id": o.id},
    )
    return o


def progress(o: Order) -> dict[str, int]:
    active = [j for j in o.jobs if j.status != "cancelled"]
    return {
        "jobs": len(active),
        "copies": sum(j.copies for j in active),
        "copies_done": sum(j.copies_done for j in active),
    }


def refresh_status(s: Session, o: Order) -> None:
    """Move an order forward automatically as its jobs progress (never backwards past ready)."""
    if o.status in ("shipped", "cancelled"):
        return
    p = progress(o)
    if p["copies"] and p["copies_done"] >= p["copies"]:
        if o.status != "ready":
            set_status(s, o.id, "ready")
    elif o.status == "open" and (p["copies_done"] or any(j.status == "printing" for j in o.jobs)):
        set_status(s, o.id, "in_production")


def to_dict(o: Order) -> dict[str, Any]:
    return {
        "id": o.id,
        "reference": o.reference,
        "customer_name": o.customer.name if o.customer else "",
        "customer_email": o.customer.email if o.customer else "",
        "status": o.status,
        "due_at": o.due_at.isoformat() if o.due_at else None,
        "price": o.price,
        "notes": o.notes,
        "created_at": o.created_at.isoformat(),
        "progress": progress(o),
        "job_ids": [j.id for j in o.jobs],
    }
