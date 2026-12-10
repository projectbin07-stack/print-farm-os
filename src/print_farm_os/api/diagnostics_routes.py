"""Diagnostics endpoints (redacted printer snapshots), included by the app factory."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from ..db.models import Printer
from ..diagnostics.redact import RedactionError, Redactor
from ..diagnostics.snapshot import printer_snapshot
from ..secrets import SecretStoreError, printer_secret_key
from ..services import NotFound

router = APIRouter(prefix="/api/v1")


@router.get("/printers/{printer_id}/diagnostics", tags=["printers"])
def printer_diagnostics(
    printer_id: int,
    request: Request,
    keep_names: bool = Query(
        False, description="keep print, file and printer names instead of placeholders"
    ),
) -> dict[str, Any]:
    """A redacted snapshot of one printer's connection, safe to attach to a public issue.

    Holds the parsed status, the last merged raw report and which mapped fields the printer
    sends. The serial, addresses, ids and anything secret are replaced before the response is
    built; names of prints, files and the printer are placeholders unless ``keep_names`` is set.
    """
    st = request.app.state.pfos
    with st.db.session() as s:
        p = s.get(Printer, printer_id)
        if p is None:
            raise NotFound(f"printer {printer_id} not found")
        info = {
            "id": p.id,
            "name": p.name,
            "model_key": p.model_key,
            "connection_kind": p.connection_kind,
        }
        serial, host, has_code = p.serial, p.host, p.has_access_code
    secrets: list[str] = []
    if has_code:
        try:
            code = st.secrets.get(printer_secret_key(printer_id))
        except SecretStoreError:
            code = None
        if code:
            secrets.append(code)
    redactor = Redactor(serial=serial, host=host, secrets=secrets, keep_names=keep_names)
    try:
        return printer_snapshot(
            printer=info,
            status=st.hub.status(printer_id),
            connection=st.hub.connection(printer_id),
            signing_required=st.hub.signing_required(printer_id),
            certificate_pinned=bool(serial) and st.trust.pinned(serial) is not None,
            redactor=redactor,
        )
    except RedactionError as exc:  # names what was found, never the value
        raise HTTPException(status_code=500, detail=str(exc)) from exc
