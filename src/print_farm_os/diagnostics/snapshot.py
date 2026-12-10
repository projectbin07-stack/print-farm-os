"""A redacted picture of one printer's connection, for the "Download diagnostics" button."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .. import __version__
from ..live.status import PrinterStatus
from .analysis import coverage_of_state
from .redact import Redactor, redact_status


def printer_snapshot(
    *,
    printer: dict[str, Any],
    status: PrinterStatus | None,
    connection: Any | None,
    signing_required: bool | None,
    certificate_pinned: bool,
    redactor: Redactor,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Everything useful for diagnosing one printer, safe to attach to a public issue.

    ``printer`` holds id, name, model_key and connection_kind. ``connection`` is the live
    connection object or None; the accessors it may offer (``raw_state``, counters) are read
    if present, so any connection type works.
    """
    raw: dict[str, Any] | None = None
    getter = getattr(connection, "raw_state", None)
    if callable(getter):
        state = getter()
        raw = state if isinstance(state, dict) and state else None
    age_fn = getattr(connection, "last_message_age_s", None)
    age = age_fn() if callable(age_fn) else None

    coverage: dict[str, Any] | None = None
    if raw is not None:
        coverage = coverage_of_state(raw)
        for row in coverage["fields"]:
            for key in ("sample", "not_understood_sample"):
                if isinstance(row.get(key), str):
                    row[key] = redactor.text(row[key])
        coverage["unmapped_print_keys"] = [
            redactor.text(k) for k in coverage["unmapped_print_keys"]
        ]

    name = printer.get("name")
    out: dict[str, Any] = {
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "version": __version__,
        "printer": {
            "id": printer.get("id"),
            "name": redactor.name(name) if isinstance(name, str) and name else name,
            "model_key": printer.get("model_key"),
            "connection_kind": printer.get("connection_kind"),
        },
        "status": redact_status(status.to_dict(), redactor) if status is not None else None,
        "connection": {
            "link": status.link.value if status is not None else None,
            "link_detail": (
                redactor.text(status.link_detail)
                if status is not None and status.link_detail
                else None
            ),
            "signing_required": signing_required,
            "certificate_pinned": certificate_pinned,
            "last_message_age_s": round(age, 1) if isinstance(age, (int, float)) else None,
            "messages_received": int(getattr(connection, "messages_received", 0) or 0),
            "full_reports": int(getattr(connection, "full_reports", 0) or 0),
            "simulated": bool(status.simulated) if status is not None else False,
        },
        "raw": redactor.payload(raw) if raw is not None else None,
        "field_coverage": coverage,
        "redaction": {"names_kept": redactor.keep_names},
    }
    # A last pass over the finished document, then a check of its bytes: the endpoint answers
    # with an error rather than with the serial, the address or the access code.
    result: dict[str, Any] = redactor.scrub(out)
    redactor.check_clean(
        json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"),
        "the diagnostics snapshot",
    )
    return result
