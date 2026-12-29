"""Timings of what the interface asks for most often, on a farm larger than the demo.

    python scripts/benchmark.py [--printers 12] [--products 30] [--orders 120]

Builds a throw-away database (manual printers, so no connection is involved), releases every
second order to the queue and times the services behind the polled endpoints. The figures in
docs/architecture.md come from this script; they depend on the machine, so compare runs on
one machine only.
"""

from __future__ import annotations

import argparse
import statistics
import tempfile
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from print_farm_os.db import Database, migrate
from print_farm_os.live.status import PrinterStatus
from print_farm_os.secrets import MemorySecretStore
from print_farm_os.services import jobs as job_svc
from print_farm_os.services import orders, planning, printers, tasks
from print_farm_os.services import products as product_svc

MODELS = ("p1s", "a1", "a1-mini")
SPOOLS = ("PLA:#161616", "PETG:#0A6CFF", "PLA:#FFFFFF")


def build(db: Database, now: datetime, n_printers: int, n_products: int, n_orders: int) -> str:
    with db.session() as s:
        secrets = MemorySecretStore()
        for i in range(n_printers):
            printers.create(
                s,
                secrets,
                printers.PrinterInput(
                    name=f"P{i + 1:02d}", model_key=MODELS[i % len(MODELS)], ams_units=1
                ),
            )
        catalogue = [
            product_svc.create(
                s,
                product_svc.ProductInput(
                    name=f"Part {i}",
                    sku=f"SKU-{i}",
                    parts_per_plate=1 + i % 12,
                    print_time_min=40 + 13 * i,
                    filament_g=10 + 4 * i,
                    materials=[SPOOLS[i % len(SPOOLS)]],
                    unit_price=2.0 + i,
                ),
            )
            for i in range(n_products)
        ]
        for n in range(n_orders):
            order = orders.create(
                s,
                orders.OrderInput(
                    reference=f"SO-{n}",
                    customer_name=f"Customer {n % 25}",
                    due_at=now + timedelta(hours=6 + n),
                    lines=[
                        orders.LineInput(
                            10 + (n * k) % 40, product_id=catalogue[(n + k) % n_products].id
                        )
                        for k in range(1, 4)
                    ],
                ),
            )
            if n % 2 == 0:
                orders.release(s, order.id)
        queued = [j for j in job_svc.list_all(s) if j.status == "queued"]
        return (
            f"{n_printers} printers, {n_products} products, {n_orders} orders, "
            f"{len(queued)} queued jobs, {sum(j.copies for j in queued)} plates to print"
        )


def timed(db: Database, label: str, fn: Callable[[Session], Any], repeat: int) -> None:
    times = []
    for _ in range(repeat):
        with db.session() as s:
            started = time.perf_counter()
            fn(s)
            times.append((time.perf_counter() - started) * 1000)
    print(f"  {label:<44} median {statistics.median(times):6.0f} ms   max {max(times):6.0f} ms")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--printers", type=int, default=12)
    ap.add_argument("--products", type=int, default=30)
    ap.add_argument("--orders", type=int, default=120)
    ap.add_argument("--repeat", type=int, default=9)
    args = ap.parse_args()
    now = datetime.now(timezone.utc)
    statuses: dict[int, PrinterStatus] = {}  # manual printers have no live status
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(f"sqlite:///{(Path(tmp) / 'bench.db').as_posix()}")
        try:
            migrate(db)
            print(build(db, now, args.printers, args.products, args.orders))
            timed(
                db, "work list (GET /tasks)", lambda s: tasks.build(s, statuses, now), args.repeat
            )
            timed(db, "order list (GET /orders)", orders.describe_all, args.repeat)
            timed(db, "catalogue (GET /products)", product_svc.describe_all, args.repeat)
            timed(
                db,
                "one order (GET /orders/1)",
                lambda s: orders.to_dict(s, orders.get(s, 1)),
                args.repeat,
            )
            timed(
                db,
                "whole plan, greedy only",
                lambda s: planning.plan(s, statuses, now, iterations=0),
                3,
            )
            with db.session() as s:
                waiting = next(
                    o.id for o in orders.list_all(s) if o.status == "open" and orders.unreleased(o)
                )
            timed(
                db,
                f"order forecast (GET /orders/{waiting}/forecast)",
                lambda s: planning.order_forecast(s, statuses, now, waiting),
                3,
            )
            timed(
                db,
                "whole plan with search (POST /plan)",
                lambda s: planning.plan(s, statuses, now),
                3,
            )
        finally:
            db.dispose()


if __name__ == "__main__":
    main()
