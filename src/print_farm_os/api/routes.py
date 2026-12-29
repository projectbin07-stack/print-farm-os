"""REST endpoints under /api/v1. Thin: validation in schemas, logic in services."""

from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response
from starlette.websockets import WebSocketDisconnect

from .. import __version__
from ..services import (
    NotFound,
    ServiceError,
    analytics,
    backup,
    documents,
    events,
    inventory,
    maintenance,
    materials,
    orders,
    planning,
    runs,
    tasks,
)
from ..services import files as file_svc
from ..services import jobs as job_svc
from ..services import printers as printer_svc
from ..services import products as product_svc
from ..services import settings as settings_svc
from ..services.registry import model_info, registry
from . import schemas


class CommitBeforeAnswering(APIRoute):
    """Commits the request's database session before its response is sent.

    A dependency's clean-up runs after the response has gone out, so a session committed
    there lets a client that reacts at once to "200" (the web interface reloading a list,
    a script making its next call) read the state from before its own change. Committing
    here also turns a failed commit into an error response instead of a success.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def commit_then_answer(request: Request) -> Response:
            response = await handle(request)
            session = getattr(request.state, "db_session", None)
            if session is not None:
                await run_in_threadpool(session.commit)
            return response

        return commit_then_answer


router = APIRouter(prefix="/api/v1", route_class=CommitBeforeAnswering)


def state(request: Request) -> Any:
    return request.app.state.pfos


def db_session(request: Request) -> Iterator[Session]:
    with state(request).db.session() as s:
        request.state.db_session = s
        yield s


DB = Depends(db_session)


def now() -> datetime:
    return datetime.now(timezone.utc)


# -- system -------------------------------------------------------------------------------------


@router.get("/health", tags=["system"])
def health(request: Request) -> dict[str, Any]:
    st = state(request)
    return {
        "status": "ok",
        "version": __version__,
        "data_dir": str(st.settings.data_dir),
        "secret_backend": st.settings.secret_backend,
    }


@router.get("/registry/printers", tags=["system"])
def registry_printers() -> list[dict[str, Any]]:
    return [model_info(p) for p in registry().printers]


@router.get("/registry/materials", tags=["system"])
def registry_materials() -> list[dict[str, Any]]:
    return [
        {"key": m.key, "name": m.name, "aliases": list(m.aliases), "density_g_cm3": m.density_g_cm3}
        for m in registry().materials
    ]


@router.get("/settings", tags=["system"])
def get_settings(s: Session = DB) -> dict[str, Any]:
    return asdict(settings_svc.get(s))


@router.put("/settings", tags=["system"])
def put_settings(body: schemas.SettingsBody, request: Request, s: Session = DB) -> dict[str, Any]:
    result = asdict(settings_svc.update(s, body.values))
    s.commit()
    state(request).hub.refresh_settings()
    return result


@router.post("/notifications/test", tags=["system"])
async def test_notification(request: Request) -> dict[str, Any]:
    """Send one test message to the saved webhook, in the saved format."""
    hub = state(request).hub
    if not hub.notify_config.url:
        raise ServiceError("set a webhook URL and save the settings first")
    result: dict[str, Any] = await hub.test_notification()
    return result


@router.get("/backup", tags=["system"])
def download_backup(request: Request) -> FileResponse:
    """A zip with a consistent database snapshot, the uploaded files and the pinned
    certificate fingerprints. Printer access codes are not included."""
    fd, name = tempfile.mkstemp(prefix="pfos-backup-", suffix=".zip")
    os.close(fd)
    try:
        backup.write(state(request).settings, Path(name))
    except BaseException:
        os.unlink(name)
        raise
    return FileResponse(
        name,
        media_type="application/zip",
        filename=backup.default_name(),
        background=BackgroundTask(os.unlink, name),
    )


@router.get("/backups", tags=["system"])
def list_backups(request: Request) -> dict[str, Any]:
    """Database snapshots written automatically before schema migrations."""
    settings = state(request).settings
    return {"dir": str(settings.backup_dir), "automatic": backup.automatic(settings)}


# -- printers -----------------------------------------------------------------------------------


def _printer_out(request: Request, s: Session, p: Any) -> dict[str, Any]:
    d = printer_svc.to_dict(p)
    hub = state(request).hub
    st = hub.status(p.id)
    d["status"] = st.to_dict() if st else None
    d["signing_required"] = hub.signing_required(p.id)
    d["print_hours"] = round(printer_svc.print_hours(s, p.id), 2)
    return d


@router.get("/printers", tags=["printers"])
def list_printers(request: Request, s: Session = DB) -> list[dict[str, Any]]:
    return [_printer_out(request, s, p) for p in printer_svc.list_all(s)]


@router.post("/printers", status_code=201, tags=["printers"])
async def create_printer(request: Request, body: schemas.PrinterBody) -> dict[str, Any]:
    st = state(request)
    with st.db.session() as s:
        p = printer_svc.create(s, st.secrets, printer_svc.PrinterInput(**body.model_dump()))
        pid = p.id
    await st.hub.reload_printer(pid)
    with st.db.session() as s:
        return _printer_out(request, s, printer_svc.get(s, pid))


@router.get("/printers/{printer_id}", tags=["printers"])
def get_printer(printer_id: int, request: Request, s: Session = DB) -> dict[str, Any]:
    return _printer_out(request, s, printer_svc.get(s, printer_id))


@router.put("/printers/{printer_id}", tags=["printers"])
async def update_printer(
    printer_id: int, request: Request, body: schemas.PrinterBody
) -> dict[str, Any]:
    st = state(request)
    with st.db.session() as s:
        printer_svc.update(s, st.secrets, printer_id, printer_svc.PrinterInput(**body.model_dump()))
    await st.hub.reload_printer(printer_id)
    with st.db.session() as s:
        return _printer_out(request, s, printer_svc.get(s, printer_id))


@router.delete("/printers/{printer_id}", status_code=204, tags=["printers"])
async def delete_printer(printer_id: int, request: Request) -> None:
    st = state(request)
    with st.db.session() as s:
        printer_svc.delete(s, st.secrets, printer_id)
    await st.hub.reload_printer(printer_id)


@router.post("/printers/{printer_id}/command", tags=["printers"])
async def printer_command(
    printer_id: int, body: schemas.CommandBody, request: Request
) -> dict[str, Any]:
    hub = state(request).hub
    if hub.signing_required(printer_id):
        raise ServiceError(
            "this printer requires signed commands (Authorization Control). Enable Developer "
            "Mode in LAN Only Mode on the printer to control it from Print Farm OS."
        )
    try:
        seq = await hub.command(printer_id, body.command)
    except ConnectionError as exc:
        raise ServiceError(str(exc)) from exc
    return {"sent": body.command, "sequence_id": seq}


@router.post("/printers/{printer_id}/bed-clear", tags=["printers"])
def bed_clear(
    printer_id: int, body: schemas.BedClearBody, request: Request, s: Session = DB
) -> dict[str, Any]:
    """Confirm that the finished plate was removed (``clear: false`` undoes it).

    Printers report "finished" until their next print and cannot tell that the bed is empty,
    so an operator says so; the planner and the task board use it.
    """
    status = state(request).hub.statuses().get(printer_id)
    p = printer_svc.set_bed_clear(
        s, printer_id, body.clear, task_name=status.task_name if status else None
    )
    s.commit()
    state(request).hub.printer_changed(printer_id)
    return _printer_out(request, s, p)


@router.delete("/printers/{printer_id}/trust", tags=["printers"])
async def clear_trust(printer_id: int, request: Request) -> dict[str, Any]:
    """Forget the pinned TLS certificate, for example after a mainboard replacement."""
    st = state(request)
    with st.db.session() as s:
        p = printer_svc.get(s, printer_id)
        cleared = bool(p.serial) and st.trust.clear(p.serial)
        events.record(
            s,
            "printer.trust_cleared",
            f"Cleared pinned certificate of {p.name}",
            level="warning",
            printer_id=p.id,
        )
    await st.hub.reload_printer(printer_id)
    return {"cleared": cleared}


@router.post("/discovery", tags=["printers"])
async def discover(request: Request, seconds: float = Query(6.0, ge=1, le=30)) -> dict[str, Any]:
    from ..live.bambu.discovery import discover as run_discovery

    st = state(request)
    try:
        found = await run_discovery(seconds, port=st.ssdp_port)
    except OSError as exc:
        raise ServiceError(str(exc)) from exc
    with st.db.session() as s:
        known = {p.serial: p.id for p in printer_svc.list_all(s) if p.serial}
    return {
        "seconds": seconds,
        "printers": [{**d.to_dict(), "printer_id": known.get(d.serial)} for d in found],
    }


# -- files --------------------------------------------------------------------------------------


@router.get("/files", tags=["files"])
def list_files(request: Request, s: Session = DB) -> list[dict[str, Any]]:
    files = file_svc.list_all(s)
    for f in files:
        file_svc.ensure_thumbnail(f, state(request).settings.files_dir)
    return [file_svc.summary(f) for f in files]


@router.post("/files", status_code=201, tags=["files"])
def upload_file(
    request: Request, upload: UploadFile = File(...), s: Session = DB
) -> dict[str, Any]:
    pf, created = file_svc.store(
        s, state(request).settings.files_dir, upload.filename or "upload", upload.file
    )
    return {**file_svc.summary(pf), "created": created}


@router.get("/files/{file_id}", tags=["files"])
def get_file(file_id: int, s: Session = DB) -> dict[str, Any]:
    pf = file_svc.get(s, file_id)
    return {**file_svc.summary(pf), "analysis": pf.analysis}


@router.get("/files/{file_id}/download", tags=["files"])
def download_file(file_id: int, request: Request, s: Session = DB) -> FileResponse:
    pf = file_svc.get(s, file_id)
    path = file_svc.path_of(pf, state(request).settings.files_dir)
    if not path.exists():
        raise NotFound("the stored file is missing from the data directory")
    return FileResponse(path, filename=pf.filename)


@router.get("/files/{file_id}/thumbnail", tags=["files"])
def file_thumbnail(file_id: int, request: Request, s: Session = DB) -> FileResponse:
    """The plate preview the slicer stored in the file, as PNG."""
    files_dir = state(request).settings.files_dir
    pf = file_svc.get(s, file_id)
    path = file_svc.thumbnail_path(pf, files_dir)
    if not file_svc.ensure_thumbnail(pf, files_dir) or not path.exists():
        raise NotFound("this file has no preview image")
    return FileResponse(
        path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.post("/files/{file_id}/reanalyze", tags=["files"])
def reanalyze(file_id: int, request: Request, s: Session = DB) -> dict[str, Any]:
    files_dir = state(request).settings.files_dir
    pf = file_svc.get(s, file_id)
    file_svc.analyze(pf, files_dir)
    pf.thumbnail = file_svc.extract_thumbnail(pf, files_dir)
    return file_svc.summary(pf)


@router.delete("/files/{file_id}", status_code=204, tags=["files"])
def delete_file(file_id: int, request: Request, s: Session = DB) -> None:
    file_svc.delete(s, state(request).settings.files_dir, file_id)


# -- jobs ---------------------------------------------------------------------------------------


@router.get("/jobs", tags=["jobs"])
def list_jobs(status: str | None = None, s: Session = DB) -> list[dict[str, Any]]:
    return [job_svc.to_dict(j) for j in job_svc.list_all(s, status)]


@router.post("/jobs", status_code=201, tags=["jobs"])
def create_job(body: schemas.JobBody, s: Session = DB) -> dict[str, Any]:
    return job_svc.to_dict(job_svc.create(s, job_svc.JobInput(**body.model_dump())))


@router.get("/jobs/{job_id}", tags=["jobs"])
def get_job(job_id: int, s: Session = DB) -> dict[str, Any]:
    job = job_svc.get(s, job_id)
    return {**job_svc.to_dict(job), "runs": [runs.to_dict(r) for r in job_svc.runs_of(s, job_id)]}


@router.put("/jobs/{job_id}", tags=["jobs"])
def update_job(job_id: int, body: schemas.JobBody, s: Session = DB) -> dict[str, Any]:
    job = job_svc.update(s, job_id, job_svc.JobInput(**body.model_dump()))
    _order_follows(s, job.order_id)
    return job_svc.to_dict(job)


@router.post("/jobs/{job_id}/cancel", tags=["jobs"])
def cancel_job(job_id: int, s: Session = DB) -> dict[str, Any]:
    job = job_svc.cancel(s, job_id)
    _order_follows(s, job.order_id)
    return job_svc.to_dict(job)


@router.delete("/jobs/{job_id}", status_code=204, tags=["jobs"])
def delete_job(job_id: int, s: Session = DB) -> None:
    order_id = job_svc.get(s, job_id).order_id
    job_svc.delete(s, job_id)
    _order_follows(s, order_id)


def _order_follows(s: Session, order_id: int | None) -> None:
    """A change to a job in the queue can change what its order's status should be."""
    if order_id is not None:
        s.flush()
        order = orders.get(s, order_id)
        s.refresh(order)
        orders.refresh_status(s, order)


@router.get("/tasks", tags=["jobs"])
def operator_tasks(request: Request, s: Session = DB) -> dict[str, Any]:
    """The operator's work list: plates to clear, prints to start, printers needing attention."""
    return tasks.build(s, state(request).hub.statuses(), now())


@router.post("/plan", tags=["jobs"])
def make_plan(body: schemas.PlanBody, request: Request, s: Session = DB) -> dict[str, Any]:
    return planning.plan(
        s,
        state(request).hub.statuses(),
        now(),
        strategy=body.strategy,
        iterations=body.iterations,
        time_limit_s=body.time_limit_s,
        seed=body.seed,
    )


# -- runs ---------------------------------------------------------------------------------------


@router.get("/runs", tags=["runs"])
def list_runs(
    printer_id: int | None = None,
    job_id: int | None = None,
    outcome: str | None = None,
    limit: int = 200,
    s: Session = DB,
) -> list[dict[str, Any]]:
    return [
        runs.to_dict(r)
        for r in runs.list_runs(
            s, printer_id=printer_id, job_id=job_id, outcome=outcome, limit=limit
        )
    ]


@router.post("/runs", status_code=201, tags=["runs"])
def add_run(body: schemas.RunBody, s: Session = DB) -> dict[str, Any]:
    return runs.to_dict(runs.add_manual(s, **body.model_dump()))


@router.patch("/runs/{run_id}", tags=["runs"])
def patch_run(run_id: int, body: schemas.RunPatch, s: Session = DB) -> dict[str, Any]:
    return runs.to_dict(runs.patch(s, run_id, **body.model_dump()))


# -- inventory ----------------------------------------------------------------------------------


@router.get("/spools", tags=["inventory"])
def list_spools(include_archived: bool = False, s: Session = DB) -> list[dict[str, Any]]:
    return [inventory.to_dict(sp) for sp in inventory.list_all(s, include_archived)]


@router.post("/spools", status_code=201, tags=["inventory"])
def create_spool(body: schemas.SpoolBody, s: Session = DB) -> dict[str, Any]:
    return inventory.to_dict(inventory.create(s, inventory.SpoolInput(**body.model_dump())))


@router.put("/spools/{spool_id}", tags=["inventory"])
def update_spool(spool_id: int, body: schemas.SpoolBody, s: Session = DB) -> dict[str, Any]:
    return inventory.to_dict(
        inventory.update(s, spool_id, inventory.SpoolInput(**body.model_dump()))
    )


@router.post("/spools/{spool_id}/assign", tags=["inventory"])
def assign_spool(spool_id: int, body: schemas.AssignBody, s: Session = DB) -> dict[str, Any]:
    return inventory.to_dict(inventory.assign(s, spool_id, body.printer_id, body.unit, body.slot))


@router.post("/spools/{spool_id}/archive", tags=["inventory"])
def archive_spool(spool_id: int, s: Session = DB) -> dict[str, Any]:
    return inventory.to_dict(inventory.archive(s, spool_id))


@router.get("/inventory/stock", tags=["inventory"])
def stock(s: Session = DB) -> list[dict[str, Any]]:
    return inventory.stock_by_material(s)


@router.get("/inventory/requirements", tags=["inventory"])
def filament_requirements(s: Session = DB) -> dict[str, Any]:
    """Filament the queue and the accepted orders need, per material and colour, against
    the stock: ``queued_g`` for plates in the queue, ``unreleased_g`` for order lines not
    released yet, and what is short. Jobs whose filament is not known are in ``unknown``."""
    return materials.requirements(s)


# -- orders -------------------------------------------------------------------------------------


@router.get("/products", tags=["products"])
def list_products(include_inactive: bool = False, s: Session = DB) -> list[dict[str, Any]]:
    return product_svc.describe_all(s, include_inactive)


@router.post("/products", status_code=201, tags=["products"])
def create_product(body: schemas.ProductBody, s: Session = DB) -> dict[str, Any]:
    p = product_svc.create(s, product_svc.ProductInput(**body.model_dump()))
    return product_svc.describe(s, p)


@router.get("/products/{product_id}", tags=["products"])
def get_product(product_id: int, s: Session = DB) -> dict[str, Any]:
    return product_svc.describe(s, product_svc.get(s, product_id))


@router.put("/products/{product_id}", tags=["products"])
def update_product(product_id: int, body: schemas.ProductBody, s: Session = DB) -> dict[str, Any]:
    p = product_svc.update(s, product_id, product_svc.ProductInput(**body.model_dump()))
    return product_svc.describe(s, p)


@router.delete("/products/{product_id}", status_code=204, tags=["products"])
def delete_product(product_id: int, s: Session = DB) -> None:
    product_svc.delete(s, product_id)


@router.get("/orders", tags=["orders"])
def list_orders(s: Session = DB) -> list[dict[str, Any]]:
    return orders.describe_all(s)


@router.post("/orders", status_code=201, tags=["orders"])
def create_order(body: schemas.OrderBody, s: Session = DB) -> dict[str, Any]:
    return orders.to_dict(s, orders.create(s, orders.OrderInput(**body.model_dump())))


@router.get("/orders/{order_id}", tags=["orders"])
def get_order(order_id: int, s: Session = DB) -> dict[str, Any]:
    return orders.to_dict(s, orders.get(s, order_id))


@router.put("/orders/{order_id}", tags=["orders"])
def update_order(order_id: int, body: schemas.OrderBody, s: Session = DB) -> dict[str, Any]:
    o = orders.update(s, order_id, orders.OrderInput(**body.model_dump()))
    return orders.to_dict(s, o)


@router.delete("/orders/{order_id}", status_code=204, tags=["orders"])
def delete_order(order_id: int, s: Session = DB) -> None:
    orders.delete(s, order_id)


@router.post("/orders/{order_id}/status", tags=["orders"])
def order_status(order_id: int, body: schemas.OrderStatusBody, s: Session = DB) -> dict[str, Any]:
    return orders.to_dict(s, orders.set_status(s, order_id, body.status))


@router.post("/orders/{order_id}/release", tags=["orders"])
def release_order(order_id: int, s: Session = DB) -> dict[str, Any]:
    """Queue the plates of every product line that has none yet (plates = quantity divided by
    the parts per plate, rounded up)."""
    return orders.to_dict(s, orders.release(s, order_id))


@router.get("/orders/{order_id}/forecast", tags=["orders"])
def forecast_order(
    order_id: int, request: Request, strategy: str = "fill", s: Session = DB
) -> dict[str, Any]:
    """When the order's last plate would end if the plates it still needs were released
    now, from a plan of the current queue with them added. Nothing is written. Works for
    a quote: it is the date that can be promised today."""
    return planning.order_forecast(
        s, state(request).hub.statuses(), now(), order_id, strategy=strategy
    )


@router.get("/orders/{order_id}/quote.html", tags=["orders"], response_class=HTMLResponse)
def order_document(order_id: int, s: Session = DB) -> HTMLResponse:
    """A printable quote (while the order is a quote) or order confirmation."""
    return HTMLResponse(documents.order_document(s, orders.get(s, order_id)))


# -- maintenance --------------------------------------------------------------------------------


@router.get("/maintenance", tags=["maintenance"])
def maintenance_overview(s: Session = DB) -> list[dict[str, Any]]:
    return maintenance.overview(s)


@router.post("/maintenance/tasks", status_code=201, tags=["maintenance"])
def create_task(body: schemas.TaskBody, s: Session = DB) -> dict[str, Any]:
    t = maintenance.create_task(s, maintenance.TaskInput(**body.model_dump()))
    return maintenance.status_of(s, t)


@router.post("/maintenance/tasks/{task_id}/complete", tags=["maintenance"])
def complete_task(task_id: int, body: schemas.CompleteBody, s: Session = DB) -> dict[str, Any]:
    maintenance.complete(s, task_id, body.description, body.parts_cost)
    return maintenance.status_of(s, maintenance.get_task(s, task_id))


@router.delete("/maintenance/tasks/{task_id}", status_code=204, tags=["maintenance"])
def delete_task(task_id: int, s: Session = DB) -> None:
    maintenance.delete_task(s, task_id)


@router.get("/maintenance/logs", tags=["maintenance"])
def maintenance_logs(printer_id: int | None = None, s: Session = DB) -> list[dict[str, Any]]:
    return [
        {
            "id": m.id,
            "printer_id": m.printer_id,
            "task_id": m.task_id,
            "done_at": m.done_at.isoformat(),
            "print_hours": round(m.print_hours, 1),
            "description": m.description,
            "parts_cost": m.parts_cost,
        }
        for m in maintenance.logs(s, printer_id)
    ]


@router.post("/maintenance/logs", status_code=201, tags=["maintenance"])
def add_log(body: schemas.LogBody, s: Session = DB) -> dict[str, Any]:
    m = maintenance.log_entry(s, body.printer_id, body.description, body.parts_cost)
    return {
        "id": m.id,
        "printer_id": m.printer_id,
        "done_at": m.done_at.isoformat(),
        "print_hours": round(m.print_hours, 1),
        "description": m.description,
        "parts_cost": m.parts_cost,
    }


# -- events -------------------------------------------------------------------------------------


@router.get("/events", tags=["events"])
def list_events(
    limit: int = 100,
    before_id: int | None = None,
    printer_id: int | None = None,
    level: str | None = None,
    kind: str | None = None,
    unacknowledged: bool = False,
    s: Session = DB,
) -> dict[str, Any]:
    rows = events.query(
        s,
        limit=limit,
        before_id=before_id,
        printer_id=printer_id,
        level=level,
        kind_prefix=kind,
        unacknowledged=unacknowledged,
    )
    return {
        "unacknowledged": events.unacknowledged_count(s),
        "events": [
            {
                "id": e.id,
                "ts": e.ts.isoformat(),
                "level": e.level,
                "kind": e.kind,
                "printer_id": e.printer_id,
                "message": e.message,
                "data": e.data,
                "acknowledged": e.acknowledged,
            }
            for e in rows
        ],
    }


@router.post("/events/acknowledge", tags=["events"])
def ack_events(body: schemas.AckBody, s: Session = DB) -> dict[str, int]:
    return {"acknowledged": events.acknowledge(s, body.ids)}


# -- analytics and reports ----------------------------------------------------------------------


@router.get("/analytics", tags=["analytics"])
def get_analytics(days: int = Query(30, ge=1, le=366), s: Session = DB) -> dict[str, Any]:
    return analytics.summary(s, days)


@router.get("/reports/runs.csv", tags=["analytics"], response_class=PlainTextResponse)
def runs_csv(days: int = Query(30, ge=1, le=366), s: Session = DB) -> PlainTextResponse:
    return PlainTextResponse(
        analytics.runs_csv(s, days),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="print-runs-{days}d.csv"'},
    )


@router.get("/reports/summary.html", tags=["analytics"], response_class=HTMLResponse)
def report_html(days: int = Query(30, ge=1, le=366), s: Session = DB) -> HTMLResponse:
    return HTMLResponse(analytics.report_html(s, days))


# -- live stream --------------------------------------------------------------------------------


@router.websocket("/ws")
async def live(ws: WebSocket) -> None:
    """Status updates and events as JSON messages: ``{"type": "status"|"event"|..., ...}``."""
    await ws.accept()
    hub = ws.app.state.pfos.hub
    q = hub.subscribe()
    try:
        await ws.send_json(
            {"type": "snapshot", "statuses": [s.to_dict() for s in hub.statuses().values()]}
        )
        while True:
            receive = asyncio.ensure_future(ws.receive_text())
            send = asyncio.ensure_future(q.get())
            done, _ = await asyncio.wait({receive, send}, return_when=asyncio.FIRST_COMPLETED)
            if receive in done:
                send.cancel()
                receive.result()  # raises WebSocketDisconnect when the client leaves
                continue
            receive.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await receive
            await ws.send_text(send.result())
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(q)
