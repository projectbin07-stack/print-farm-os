"""Command line: ``print-farm-os <command>``.

``serve`` runs the server; ``demo`` runs it against simulated printers; ``backup``, ``restore``
and ``migrate`` look after the data; ``discover``, ``validate``, ``simulate`` and ``replay`` are
for setting up and testing printer connections.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import logging.handlers
import sys
import webbrowser
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .config import Settings, default_data_dir
from .lock import DataDirInUse, DataDirLock


def setup_logging(settings: Settings, verbose: bool) -> None:
    settings.ensure_dirs()
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    file = logging.handlers.RotatingFileHandler(
        settings.log_dir / "print-farm-os.log",
        maxBytes=5_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file.setFormatter(fmt)
    root.addHandler(file)
    logging.getLogger("paho").setLevel(logging.WARNING)


async def _serve(app: Any, settings: Settings) -> None:
    import uvicorn

    config = uvicorn.Config(
        app, host=settings.host, port=settings.port, log_level="info", log_config=None
    )
    await uvicorn.Server(config).serve()


def cmd_serve(args: argparse.Namespace) -> int:
    settings = Settings(
        data_dir=Path(args.data_dir) if args.data_dir else default_data_dir(),
        host=args.host,
        port=args.port,
        connect_printers=not args.no_connect,
    )
    shown = "127.0.0.1" if settings.host in ("0.0.0.0", "::") else settings.host
    url = f"http://{shown}:{settings.port}"
    lock = DataDirLock(settings.data_dir)
    try:
        lock.acquire(url)
    except DataDirInUse:
        running = lock.holder_url()
        print(
            f"Print Farm OS is already running with the data directory {settings.data_dir}"
            + (f": {running}" if running else "."),
            file=sys.stderr,
        )
        if args.open and running:
            webbrowser.open(running)  # a second double-click shows the running instance
            return 0
        return 1
    try:
        return _run_server(args, settings, url)
    finally:
        lock.release()


def _run_server(args: argparse.Namespace, settings: Settings, url: str) -> int:
    from .api.app import create_app, load_or_create_token

    setup_logging(settings, args.verbose)
    app = create_app(settings)
    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        token = load_or_create_token(settings)
        print(f"API token (also in {settings.data_dir / 'api-token'}): {token}")
        print(f"Open {url}/?token={token} once in each browser to sign it in.")
    else:
        print(f"Print Farm OS {__version__}: {url}")
    if args.open:
        webbrowser.open(url)
    asyncio.run(_serve(app, settings))
    return 0


DEMO_PRINTERS = [
    # (name, registry model, serial, AMS units, failure rate)
    ("P1S-1", "p1s", "01P00DEMO000001", 1, 0.0),
    ("P1S-2", "p1s", "01P00DEMO000002", 2, 0.15),
    ("A1-1", "a1", "03919DEMO000003", 1, 0.0),
    ("A1-mini-1", "a1-mini", "0309DDEMO000004", 1, 0.1),
]
# Default simulator AMS palette (sim/printer.py): slot -> spool.
DEMO_SLOTS = {"PLA:#161616": 0, "PLA:#FFFFFF": 1, "PETG:#0A6CFF": 2, "PLA:#F2754E": 3}
DEMO_JOBS = [
    # (name, minutes, layers, grams, copies, materials, due in hours)
    ("cable-clip-x24", 95, 160, 38, 6, ["PLA:#161616"], 20),
    ("enclosure-lid", 340, 410, 155, 2, ["PETG:#0A6CFF"], 36),
    ("planter-small", 180, 300, 92, 3, ["PLA:#FFFFFF"], 48),
    ("gear-set-m1", 70, 140, 24, 4, ["PLA:#F2754E"], None),
    ("hinge-pair", 55, 110, 18, 5, ["PLA:#161616"], 30),
]


async def _demo(args: argparse.Namespace) -> None:
    from .api.app import create_app
    from .db import Database, migrate
    from .secrets import MemorySecretStore
    from .services import events, inventory, printers
    from .services import jobs as job_svc
    from .sim import SimFarm, SimPrint, SimPrinter

    data_dir = (
        Path(args.data_dir)
        if args.data_dir
        else default_data_dir().with_name(default_data_dir().name + "-demo")
    )
    settings = Settings(
        data_dir=data_dir, host="127.0.0.1", port=args.port, secret_backend="memory"
    )
    lock = DataDirLock(data_dir)
    try:
        lock.acquire(f"http://127.0.0.1:{args.port}")
    except DataDirInUse as exc:
        raise SystemExit(f"error: {exc}") from exc
    setup_logging(settings, args.verbose)
    if args.reset and settings.db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            Path(str(settings.db_path) + suffix).unlink(missing_ok=True)
        for f in settings.trust_dir.glob("*.sha256"):
            f.unlink()

    sims = [
        SimPrinter(
            serial=serial,
            model=model,
            name=name,
            access_code=f"demo{n:04d}",
            seed=n,
            ams_units=ams,
            failure_rate=fail,
        )
        for n, (name, model, serial, ams, fail) in enumerate(DEMO_PRINTERS, start=1)
    ]
    # Every simulated printer works through the demo jobs' names, so the recorder can match
    # each running print to its job, as it does with prints sent from Bambu Studio.
    # The queues loop, so the demo keeps printing however long it runs.
    for i, sim in enumerate(sims):
        sim.loop_queue = True
        for k in range(len(DEMO_JOBS)):
            name, minutes, layers, grams, *_ = DEMO_JOBS[(i + k) % len(DEMO_JOBS)]
            # Print from the AMS slot holding the job's colour in the simulator's palette.
            spool = DEMO_JOBS[(i + k) % len(DEMO_JOBS)][5][0].upper()
            slot = DEMO_SLOTS.get(spool)
            sim.queue.append(SimPrint(name, minutes, layers, grams, slot=slot))
    farm = SimFarm(sims, speed=args.speed, tick_s=1.0)
    await farm.start()

    secrets = MemorySecretStore()
    settings.ensure_dirs()
    db = Database(settings.db_url)
    migrate(db)
    with db.session() as s:
        existing = {p.serial: p for p in printers.list_all(s)}
        for sim, (name, model, serial, ams, _f) in zip(sims, DEMO_PRINTERS, strict=False):
            port = farm.handles[serial].port
            if serial in existing:
                p = existing[serial]
                p.host, p.port = "127.0.0.1", port
                secrets.set(f"printer/{p.id}/access-code", sim.access_code)
                continue
            printers.create(
                s,
                secrets,
                printers.PrinterInput(
                    name=name,
                    model_key=model,
                    connection_kind="bambu-lan",
                    host="127.0.0.1",
                    port=port,
                    serial=serial,
                    access_code=sim.access_code,
                    ams_units=ams,
                    notes="Simulated printer from `print-farm-os demo`.",
                ),
            )
        if not existing:
            now = datetime.now(timezone.utc)
            for name, minutes, _l, grams, copies, mats, due in DEMO_JOBS:
                job_svc.create(
                    s,
                    job_svc.JobInput(
                        name=name,
                        copies=copies,
                        print_time_min=minutes,
                        filament_g=float(grams),
                        materials=mats,
                        due_at=now + timedelta(hours=due) if due else None,
                    ),
                )
            for mat, hexc, cname, grams in [
                ("PLA", "#161616", "Black", 820),
                ("PLA", "#FFFFFF", "White", 640),
                ("PETG", "#0A6CFF", "Blue", 910),
                ("PLA", "#F2754E", "Orange", 130),
                ("PETG", "#161616", "Black", 1000),
            ]:
                inventory.create(
                    s,
                    inventory.SpoolInput(
                        material=mat,
                        color_hex=hexc,
                        color_name=cname,
                        remaining_g=grams,
                        cost_per_kg=22.0,
                        brand="Demo",
                        location="Shelf A",
                    ),
                )
            events.record(
                s,
                "demo.started",
                "Demo farm created: 4 simulated printers. "
                "All telemetry in this database is synthetic.",
                level="warning",
            )
    db.dispose()

    app = create_app(settings, secrets=secrets, ssdp_port=args.ssdp_port)
    print(
        f"Print Farm OS demo: http://127.0.0.1:{args.port}  "
        f"({len(sims)} simulated printers at {args.speed:g}x; data in {data_dir})"
    )
    print("Everything shown is simulated. Ctrl+C to stop.")
    if args.open:
        webbrowser.open(f"http://127.0.0.1:{args.port}")
    try:
        await _serve(app, replace(settings))
    finally:
        await farm.stop()
        lock.release()


def cmd_demo(args: argparse.Namespace) -> int:
    asyncio.run(_demo(args))
    return 0


async def _simulate(args: argparse.Namespace) -> None:
    from .sim import SimFarm, SimPrinter

    sims = [
        SimPrinter(
            serial=f"01S00SIM{n:07d}",
            model=args.model,
            seed=n,
            access_code=args.access_code,
            ams_units=1,
            failure_rate=args.failure_rate,
        )
        for n in range(1, args.count + 1)
    ]
    farm = SimFarm(sims, host=args.host, speed=args.speed, ssdp_port=args.ssdp_port)
    await farm.start(base_port=args.base_port)
    for sim in sims:
        h = farm.handles[sim.serial]
        print(f"{sim.name}: {args.host}:{h.port} serial {sim.serial} access code {sim.access_code}")
    print("Simulated printers running. Ctrl+C to stop.")
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await farm.stop()


def cmd_simulate(args: argparse.Namespace) -> int:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_simulate(args))
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    from .live.bambu.discovery import discover

    try:
        found = asyncio.run(discover(args.seconds, port=args.port))
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not found:
        print(
            f"No printers heard in {args.seconds:g} s. Printers announce themselves on UDP "
            f"{args.port}; check the firewall and that this PC is on the printers' network."
        )
        return 0
    for d in found:
        print(
            f"{d.serial}  {d.host:15}  {d.model_key or d.model_code or '?':8}  {d.name or ''}"
            f"  ({d.connect_mode or '?'} mode)"
        )
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    from .services import ServiceError, backup

    settings = Settings(data_dir=Path(args.data_dir) if args.data_dir else default_data_dir())
    dest = Path(args.out) if args.out else Path.cwd() / backup.default_name()
    try:
        manifest = backup.write(settings, dest)
    except ServiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"Backup written to {dest} (schema {manifest['schema_revision']}, "
        f"{manifest['files']} files). Printer access codes are not included."
    )
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    from .services import ServiceError, backup

    settings = Settings(data_dir=Path(args.data_dir) if args.data_dir else default_data_dir())
    source = Path(args.backup)
    try:
        manifest = backup.read_manifest(source)
    except ServiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"Backup from {manifest.get('created_at')} (Print Farm OS {manifest.get('version')}, "
        f"schema {manifest.get('schema_revision')}).\n"
        f"It replaces the data in {settings.data_dir}. The current data is kept in a "
        "before-restore-<time> folder there."
    )
    if not args.yes and input("Restore now? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing was changed.")
        return 1
    lock = DataDirLock(settings.data_dir)
    try:
        lock.acquire()
    except DataDirInUse:
        print("error: stop Print Farm OS before restoring; it is using this data.", file=sys.stderr)
        return 1
    try:
        result = backup.restore(settings, source)
    except ServiceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        lock.release()
    print(f"Restored. The database is at schema {result['schema_revision']}.")
    if result["previous_data"]:
        print(f"The previous data is in {result['previous_data']}.")
    print("Printer access codes are not part of a backup: check them in each printer's settings.")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from .db import Database, migrate
    from .db.engine import current_revision

    settings = Settings(data_dir=Path(args.data_dir) if args.data_dir else default_data_dir())
    settings.ensure_dirs()
    db = Database(settings.db_url)
    migrate(db, backup_dir=settings.backup_dir)
    print(f"{settings.db_path}: schema revision {current_revision(db)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="print-farm-os", description=__doc__)
    p.add_argument("--version", action="version", version=f"print-farm-os {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sv = sub.add_parser("serve", help="run the server and web interface")
    sv.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address (default 127.0.0.1; other addresses require the API token)",
    )
    sv.add_argument("--port", type=int, default=8787)
    sv.add_argument("--data-dir", help="data directory (default %%LOCALAPPDATA%%\\PrintFarmOS)")
    sv.add_argument("--no-connect", action="store_true", help="do not connect to printers")
    sv.add_argument("--open", action="store_true", help="open the browser")
    sv.add_argument("-v", "--verbose", action="store_true")
    sv.set_defaults(fn=cmd_serve)

    dm = sub.add_parser("demo", help="run the app against four simulated printers")
    dm.add_argument("--port", type=int, default=8788)
    dm.add_argument(
        "--speed",
        type=float,
        default=60.0,
        help="time multiplier for the simulator (default 60: 1 h per minute)",
    )
    dm.add_argument("--data-dir", help="demo data directory (kept apart from real data)")
    dm.add_argument("--reset", action="store_true", help="start from an empty demo database")
    dm.add_argument("--ssdp-port", type=int, default=2021)
    dm.add_argument("--open", action="store_true")
    dm.add_argument("-v", "--verbose", action="store_true")
    dm.set_defaults(fn=cmd_demo)

    sm = sub.add_parser("simulate", help="run simulated printers only (for development)")
    sm.add_argument("--count", type=int, default=2)
    sm.add_argument("--model", default="p1s", choices=["p1s", "p1p", "a1", "a1-mini", "x1c"])
    sm.add_argument("--host", default="127.0.0.1")
    sm.add_argument("--base-port", type=int, default=18883)
    sm.add_argument("--speed", type=float, default=60.0)
    sm.add_argument("--access-code", default="12345678")
    sm.add_argument("--failure-rate", type=float, default=0.0)
    sm.add_argument(
        "--ssdp-port",
        type=int,
        default=None,
        help="also send SSDP NOTIFY messages to this local UDP port",
    )
    sm.set_defaults(fn=cmd_simulate)

    ds = sub.add_parser("discover", help="list Bambu printers announcing themselves on the LAN")
    ds.add_argument("--seconds", type=float, default=6.0)
    ds.add_argument("--port", type=int, default=2021)
    ds.set_defaults(fn=cmd_discover)

    mg = sub.add_parser("migrate", help="upgrade the database schema")
    mg.add_argument("--data-dir")
    mg.set_defaults(fn=cmd_migrate)

    bk = sub.add_parser("backup", help="write a backup zip (safe while the server runs)")
    bk.add_argument("--data-dir")
    bk.add_argument("--out", help="backup file (default: a dated zip in the current folder)")
    bk.set_defaults(fn=cmd_backup)

    rs = sub.add_parser("restore", help="replace the data with a backup (server must be stopped)")
    rs.add_argument("backup", help="a zip written by `print-farm-os backup` or the web interface")
    rs.add_argument("--data-dir")
    rs.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    rs.set_defaults(fn=cmd_restore)

    from .diagnostics import cli as diagnostics_cli

    diagnostics_cli.add_parsers(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except KeyboardInterrupt:
        return 130
