"""REST endpoints under /api/v1. Thin: validation in schemas, logic in services."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from .. import __version__
from ..services import (
    NotFound,
    ServiceError,
    analytics,
    events,
    inventory,
    maintenance,
    orders,
    planning,
    runs,
)
from ..services import files as file_svc
from ..services import jobs as job_svc
from ..services import printers as printer_svc
from ..services import settings as settings_svc
from ..services.registry import model_info, registry
from . import schemas

router = APIRouter(prefix="/api/v1")


def state(request: Request) -> Any:
    return request.app.state.pfos


def db_session(request: Request) -> Iterator[Session]:
    with state(request).db.session() as s:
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
def list_files(s: Session = DB) -> list[dict[str, Any]]:
    return [file_svc.summary(f) for f in file_svc.list_all(s)]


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


@router.post("/files/{file_id}/reanalyze", tags=["files"])
def reanalyze(file_id: int, request: Request, s: Session = DB) -> dict[str, Any]:
    pf = file_svc.get(s, file_id)
    file_svc.analyze(pf, state(request).settings.files_dir)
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
    return job_svc.to_dict(job_svc.update(s, job_id, job_svc.JobInput(**body.model_dump())))


@router.post("/jobs/{job_id}/cancel", tags=["jobs"])
def cancel_job(job_id: int, s: Session = DB) -> dict[str, Any]:
    return job_svc.to_dict(job_svc.cancel(s, job_id))


@router.delete("/jobs/{job_id}", status_code=204, tags=["jobs"])
def delete_job(job_id: int, s: Session = DB) -> None:
    job_svc.delete(s, job_id)


@router.post("/plan", tags=["jobs"])
def make_plan(body: schemas.PlanBody, request: Request, s: Session = DB) -> dict[str, Any]:
    return planning.plan(
        s,
        state(request).hub.statuses(),
        now(),
        strategy=body.strategy,
        iterations=body.iterations,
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


# -- orders -------------------------------------------------------------------------------------


@router.get("/orders", tags=["orders"])
def list_orders(s: Session = DB) -> list[dict[str, Any]]:
    return [orders.to_dict(o) for o in orders.list_all(s)]


@router.post("/orders", status_code=201, tags=["orders"])
def create_order(body: schemas.OrderBody, s: Session = DB) -> dict[str, Any]:
    return orders.to_dict(orders.create(s, orders.OrderInput(**body.model_dump())))


@router.put("/orders/{order_id}", tags=["orders"])
def update_order(order_id: int, body: schemas.OrderBody, s: Session = DB) -> dict[str, Any]:
    return orders.to_dict(orders.update(s, order_id, orders.OrderInput(**body.model_dump())))


@router.post("/orders/{order_id}/status", tags=["orders"])
def order_status(order_id: int, body: schemas.OrderStatusBody, s: Session = DB) -> dict[str, Any]:
    return orders.to_dict(orders.set_status(s, order_id, body.status))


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
