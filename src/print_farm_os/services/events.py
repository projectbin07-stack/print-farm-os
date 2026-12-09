from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.models import Event

# Called after an event is committed (the live hub broadcasts it). Set by the app.
listeners: list[Callable[[Event], None]] = []


def record(
    s: Session,
    kind: str,
    message: str,
    *,
    level: str = "info",
    printer_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> Event:
    ev = Event(
        ts=datetime.now(timezone.utc),
        kind=kind,
        message=message,
        level=level,
        printer_id=printer_id,
        data=data or {},
    )
    s.add(ev)
    s.flush()
    for fn in listeners:
        fn(ev)
    return ev


def query(
    s: Session,
    *,
    limit: int = 100,
    before_id: int | None = None,
    printer_id: int | None = None,
    level: str | None = None,
    kind_prefix: str | None = None,
    since: datetime | None = None,
    unacknowledged: bool = False,
) -> list[Event]:
    q = select(Event).order_by(Event.id.desc()).limit(min(max(limit, 1), 1000))
    if before_id:
        q = q.where(Event.id < before_id)
    if printer_id:
        q = q.where(Event.printer_id == printer_id)
    if level:
        q = q.where(Event.level == level)
    if kind_prefix:
        q = q.where(Event.kind.startswith(kind_prefix))
    if since:
        q = q.where(Event.ts >= since)
    if unacknowledged:
        q = q.where(Event.acknowledged.is_(False), Event.level != "info")
    return list(s.scalars(q))


def acknowledge(s: Session, ids: list[int] | None) -> int:
    q = select(Event).where(Event.acknowledged.is_(False))
    if ids is not None:
        q = q.where(Event.id.in_(ids))
    n = 0
    for ev in s.scalars(q):
        ev.acknowledged = True
        n += 1
    return n


def unacknowledged_count(s: Session) -> int:
    return int(
        s.scalar(
            select(func.count(Event.id)).where(Event.acknowledged.is_(False), Event.level != "info")
        )
        or 0
    )
