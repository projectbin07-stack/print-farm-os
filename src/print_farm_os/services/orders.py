"""Orders: what a customer asked for, its price, and how far production has come.

An order can start as a ``quote``. Its lines name catalogue products (or free-text charges);
releasing an order turns each product line into queue jobs: plates = quantity divided by the
parts one plate yields, rounded up.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Customer, Job, Order, OrderLine, PrintRun, Product
from . import Conflict, NotFound, ServiceError, costing, events
from . import jobs as job_svc
from . import products as product_svc
from . import settings as settings_svc

STATUSES = ("quote", "open", "in_production", "ready", "shipped", "cancelled")
ACTIVE_JOB = ("queued", "printing")


@dataclass
class LineInput:
    quantity: int = 1
    id: int | None = None
    product_id: int | None = None
    description: str = ""
    unit_price: float | None = None


@dataclass
class OrderInput:
    reference: str
    customer_name: str = ""
    customer_email: str = ""
    due_at: datetime | None = None
    price: float | None = None
    notes: str = ""
    # Only read when the order is created: "quote" or "open".
    status: str | None = None
    tax_pct: float | None = None
    valid_until: datetime | None = None
    # None leaves the order's lines alone; a list replaces them.
    lines: list[LineInput] | None = None

    def __post_init__(self) -> None:
        if self.lines is not None:
            raw: list[Any] = list(self.lines)
            self.lines = [x if isinstance(x, LineInput) else LineInput(**x) for x in raw]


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
    if data.tax_pct is not None and not 0 <= data.tax_pct <= 100:
        raise ServiceError("tax_pct must be between 0 and 100")
    for name in ("due_at", "valid_until"):
        value = getattr(data, name)
        if value is not None and value.tzinfo is None:
            raise ServiceError(f"{name} needs a timezone")


def active_jobs(line: OrderLine) -> list[Job]:
    return [j for j in line.jobs if j.status != "cancelled"]


def _sync_lines(s: Session, o: Order, lines: list[LineInput]) -> None:
    existing = {line.id: line for line in o.lines}
    sent = {li.id for li in lines if li.id is not None}
    if sent - set(existing):
        raise ServiceError("a line id does not belong to this order")
    for line in list(o.lines):
        if line.id not in sent:
            if line.jobs:
                raise Conflict(
                    f"line {line.description!r} already has jobs; cancel or delete them first"
                )
            o.lines.remove(line)
    for position, li in enumerate(lines):
        if not 1 <= li.quantity <= 1_000_000:
            raise ServiceError("quantity must be 1-1000000")
        if li.unit_price is not None and li.unit_price < 0:
            raise ServiceError("unit_price cannot be negative")
        product: Product | None = None
        if li.product_id is not None:
            product = s.get(Product, li.product_id)
            if product is None:
                raise NotFound(f"product {li.product_id} not found")
        description = li.description.strip() or (product.name if product else "")
        if not description:
            raise ServiceError("a line without a product needs a description")
        if len(description) > 255:
            raise ServiceError("description must be at most 255 characters")
        price = li.unit_price
        if price is None and product is not None:
            price = product.unit_price
        target = existing.get(li.id) if li.id is not None else None
        if target is None:
            target = OrderLine(product_id=li.product_id, quantity=li.quantity)
            o.lines.append(target)
        elif active_jobs(target) and (
            target.product_id != li.product_id or target.quantity != li.quantity
        ):
            raise Conflict(
                f"line {target.description!r} is in production; change its jobs in the queue, "
                "or cancel them before changing the product or the quantity"
            )
        target.product_id = li.product_id
        target.description = description
        target.quantity = li.quantity
        target.unit_price = price
        target.position = position
    s.flush()


def create(s: Session, data: OrderInput) -> Order:
    _check(data)
    status = data.status or "open"
    if status not in ("quote", "open"):
        raise ServiceError("a new order is a quote or open")
    if s.scalar(select(Order).where(Order.reference == data.reference.strip())):
        raise Conflict(f"order {data.reference} already exists")
    fs = settings_svc.get(s)
    c = _customer(s, data.customer_name, data.customer_email)
    valid_until = data.valid_until
    if valid_until is None and status == "quote":
        valid_until = datetime.now(timezone.utc) + timedelta(days=fs.quote_valid_days)
    o = Order(
        reference=data.reference.strip(),
        customer_id=c.id if c else None,
        status=status,
        due_at=data.due_at,
        price=data.price,
        # The rate is fixed when the order is written, so a later change of the farm's tax
        # setting does not reprice it.
        tax_pct=data.tax_pct if data.tax_pct is not None else fs.tax_pct,
        valid_until=valid_until,
        notes=data.notes,
    )
    s.add(o)
    s.flush()
    if data.lines:
        _sync_lines(s, o, data.lines)
    what = "Quote" if status == "quote" else "Order"
    events.record(s, "order.created", f"{what} {o.reference} created", data={"order_id": o.id})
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
    if data.tax_pct is not None:
        o.tax_pct = data.tax_pct
    if data.valid_until is not None:
        o.valid_until = data.valid_until
    if data.lines is not None:
        _sync_lines(s, o, data.lines)
        refresh_status(s, o)
    return o


def set_status(s: Session, order_id: int, status: str) -> Order:
    if status not in STATUSES:
        raise ServiceError(f"status must be one of {STATUSES}")
    o = get(s, order_id)
    if o.status == status:
        return o
    o.status = status
    if status == "cancelled":
        # Its plates leave the queue. A copy that is printing right now runs to its end.
        for job in o.jobs:
            if job.status in ACTIVE_JOB:
                job_svc.cancel(s, job.id)
    events.record(
        s,
        "order.status",
        f"Order {o.reference} is {'a quote' if status == 'quote' else status.replace('_', ' ')}",
        data={"order_id": o.id, "status": status},
    )
    return o


def delete(s: Session, order_id: int) -> None:
    o = get(s, order_id)
    busy = [j.name for j in o.jobs if j.status in ACTIVE_JOB]
    if busy:
        raise Conflict(
            f"order {o.reference} still has jobs in the queue ({', '.join(busy[:3])}); "
            "cancel the order first"
        )
    events.record(s, "order.deleted", f"Order {o.reference} deleted")
    s.delete(o)


def unreleased(o: Order) -> list[OrderLine]:
    """Product lines that have no jobs in the queue or done yet."""
    return [line for line in o.lines if line.product_id is not None and not active_jobs(line)]


def release(s: Session, order_id: int) -> Order:
    """Queue the plates for every product line that has none yet."""
    o = get(s, order_id)
    if o.status == "quote":
        raise Conflict("this is still a quote: set it to open once the customer accepts it")
    if o.status in ("cancelled", "shipped"):
        raise Conflict(f"order {o.reference} is {o.status}")
    lines = unreleased(o)
    if not lines:
        raise Conflict("every product line of this order is already in the queue")
    problems = []
    for line in lines:
        p = line.product
        if p is None:
            problems.append(f"the product of line {line.description!r} no longer exists")
        elif p.file_id is None and p.print_time_min is None:
            problems.append(f"{p.name} has neither a sliced file nor a print time")
        elif costing.plates_needed(line.quantity, p.parts_per_plate) > 1000:
            problems.append(f"{line.quantity} x {p.name} is more than 1000 plates; split the line")
    if problems:
        raise Conflict("; ".join(problems))
    for line in lines:
        p = line.product
        assert p is not None
        job_svc.create(
            s,
            job_svc.JobInput(
                name=p.name,
                file_id=p.file_id,
                order_id=o.id,
                order_line_id=line.id,
                copies=costing.plates_needed(line.quantity, p.parts_per_plate),
                parts_per_plate=p.parts_per_plate,
                due_at=o.due_at,
                print_time_min=p.print_time_min,
                filament_g=p.filament_g,
                materials=[str(m) for m in p.materials],
                printer_models=[str(m) for m in p.printer_models],
            ),
        )
    s.flush()
    s.refresh(o)
    events.record(
        s,
        "order.released",
        f"Order {o.reference}: {len(lines)} product line(s) released to the queue",
        data={"order_id": o.id},
    )
    refresh_status(s, o)
    return o


def progress(o: Order) -> dict[str, int]:
    active = [j for j in o.jobs if j.status != "cancelled"]
    product_lines = [line for line in o.lines if line.product_id is not None]
    return {
        "jobs": len(active),
        "copies": sum(j.copies for j in active),
        "copies_done": sum(j.copies_done for j in active),
        "parts": sum(line.quantity for line in product_lines),
        "parts_done": sum(parts_done(line) for line in product_lines),
    }


def parts_done(line: OrderLine) -> int:
    made = sum(j.copies_done * j.parts_per_plate for j in active_jobs(line))
    return min(line.quantity, made)


def refresh_status(s: Session, o: Order) -> None:
    """Move an order forward automatically as its jobs progress (never backwards past ready)."""
    if o.status in ("quote", "shipped", "cancelled"):
        return
    p = progress(o)
    if p["copies"] and p["copies_done"] >= p["copies"] and not unreleased(o):
        if o.status != "ready":
            set_status(s, o.id, "ready")
    elif o.status == "open" and (p["copies_done"] or any(j.status == "printing" for j in o.jobs)):
        set_status(s, o.id, "in_production")


def totals(o: Order, fs: settings_svc.FarmSettings) -> dict[str, Any]:
    priced = [line for line in o.lines if line.unit_price is not None]
    lines_net = sum(line.quantity * (line.unit_price or 0.0) for line in priced)
    all_priced = len(priced) == len(o.lines)
    if o.price is not None:
        net, adjustment = o.price, (o.price - lines_net if o.lines else 0.0)
        all_priced = True
    else:
        net, adjustment = lines_net, 0.0
        all_priced = all_priced and bool(o.lines)
    pct = o.tax_pct if o.tax_pct is not None else fs.tax_pct
    tax = net * pct / 100.0
    return {
        "lines_net": round(lines_net, 2),
        "adjustment": round(adjustment, 2),
        "net": round(net, 2),
        "tax_pct": pct,
        "tax_label": fs.tax_label,
        "tax": round(tax, 2),
        "gross": round(net + tax, 2),
        "priced": all_priced,
    }


def _job_plate(job: Job) -> costing.Plate:
    return costing.plate_of(job.file, job.print_time_min, job.filament_g, job.materials)


def _line_dict(
    line: OrderLine, fs: settings_svc.FarmSettings, prices: costing.MaterialPrices
) -> dict[str, Any]:
    jobs = active_jobs(line)
    p = line.product
    per_plate = jobs[0].parts_per_plate if jobs else (p.parts_per_plate if p else None)
    unit_cost: float | None = None
    cost: float | None = None
    if jobs:
        plate_costs = [costing.plate_cost(_job_plate(j), fs, prices)["total"] for j in jobs]
        if all(c is not None for c in plate_costs):
            cost = sum(j.copies * (c or 0.0) for j, c in zip(jobs, plate_costs, strict=True))
    elif p is not None:
        one = costing.plate_cost(product_svc.plate(p), fs, prices)["total"]
        if one is not None:
            cost = costing.plates_needed(line.quantity, p.parts_per_plate) * one
    if cost is not None:
        unit_cost = round(cost / line.quantity, 4)
    if jobs:
        plates: int | None = sum(j.copies for j in jobs)
    elif p is not None:
        plates = costing.plates_needed(line.quantity, p.parts_per_plate)
    else:
        plates = None
    return {
        "id": line.id,
        "product_id": line.product_id,
        "product_name": p.name if p else None,
        "sku": p.sku if p else None,
        "description": line.description,
        "quantity": line.quantity,
        "unit_price": line.unit_price,
        "amount": round(line.quantity * line.unit_price, 2)
        if line.unit_price is not None
        else None,
        "parts_per_plate": per_plate,
        "plates": plates,
        "plates_done": sum(j.copies_done for j in jobs),
        "parts_done": parts_done(line),
        "job_ids": [j.id for j in jobs],
        "released": bool(jobs),
        "unit_cost": unit_cost,
        "cost": round(cost, 2) if cost is not None else None,
    }


def _actual(
    s: Session, o: Order, fs: settings_svc.FarmSettings, prices: costing.MaterialPrices
) -> tuple[float, int]:
    """What the order's finished and failed prints have cost so far."""
    from .analytics import run_material

    job_ids = [j.id for j in o.jobs]
    if not job_ids:
        return 0.0, 0
    total, count = 0.0, 0
    runs = s.scalars(
        select(PrintRun).where(PrintRun.job_id.in_(job_ids), PrintRun.ended_at.is_not(None))
    )
    for run in runs:
        assert run.ended_at is not None
        hours = (run.ended_at - run.started_at).total_seconds() / 3600.0
        material = run_material(run)
        total += costing.run_cost(
            run.filament_g, None if material == "unknown" else material, hours, fs, prices
        )["total"]
        count += 1
    return round(total, 2), count


def to_dict(
    s: Session,
    o: Order,
    fs: settings_svc.FarmSettings | None = None,
    prices: costing.MaterialPrices | None = None,
) -> dict[str, Any]:
    fs = fs or settings_svc.get(s)
    prices = prices or costing.material_prices(s, fs)
    lines = [_line_dict(line, fs, prices) for line in o.lines]
    money = totals(o, fs)
    # Production cost: the lines, plus plates queued for the order without a line.
    loose = [j for j in o.jobs if j.status != "cancelled" and j.order_line_id is None]
    loose_costs = [costing.plate_cost(_job_plate(j), fs, prices)["total"] for j in loose]
    product_lines = [line for line in lines if line["product_id"] is not None]
    complete = all(line["cost"] is not None for line in product_lines) and all(
        c is not None for c in loose_costs
    )
    has_production = bool(product_lines or loose)
    estimated: float | None = None
    if complete and has_production:
        estimated = round(
            sum(line["cost"] or 0.0 for line in product_lines)
            + sum(j.copies * (c or 0.0) for j, c in zip(loose, loose_costs, strict=True)),
            2,
        )
    actual, runs = _actual(s, o, fs, prices)
    return {
        "id": o.id,
        "reference": o.reference,
        "customer_name": o.customer.name if o.customer else "",
        "customer_email": o.customer.email if o.customer else "",
        "status": o.status,
        "due_at": o.due_at.isoformat() if o.due_at else None,
        "price": o.price,
        "tax_pct": money["tax_pct"],
        "valid_until": o.valid_until.isoformat() if o.valid_until else None,
        "notes": o.notes,
        "created_at": o.created_at.isoformat(),
        "lines": lines,
        "totals": money,
        "costing": {
            "estimated_cost": estimated,
            "estimated_margin_pct": costing.margin_pct(money["net"], estimated)
            if money["priced"]
            else None,
            "complete": complete and has_production,
            "actual_cost": actual,
            "actual_runs": runs,
        },
        "progress": progress(o),
        "job_ids": [j.id for j in o.jobs],
        "releasable": o.status in ("open", "in_production", "ready") and bool(unreleased(o)),
    }


def describe_all(s: Session) -> list[dict[str, Any]]:
    fs = settings_svc.get(s)
    prices = costing.material_prices(s, fs)
    return [to_dict(s, o, fs, prices) for o in list_all(s)]
