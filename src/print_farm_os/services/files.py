"""Uploaded print files: stored by content hash and analysed with the existing print tools.

- ``.gcode`` and sliced ``.gcode.3mf`` go through gcode-insight (time, filament, layers, model).
- ``.stl`` and model-only ``.3mf`` go through stl-doctor (mesh checks, size, volume).
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Job, PrintFile
from . import Conflict, NotFound, ServiceError, events
from .registry import registry

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 512 * 1024 * 1024
_UNSAFE = re.compile(r"[^\w.\- ()+]")
# Fields of the gcode-insight analysis that are too large to keep per file.
_DROP = ("layers", "tool_change_events")


def classify(filename: str, head: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".gcode") or lower.endswith(".gco") or lower.endswith(".g"):
        return "gcode"
    if lower.endswith(".stl"):
        return "stl"
    if lower.endswith(".3mf"):
        return "3mf"  # refined to gcode.3mf after looking inside
    raise ServiceError("supported files are .gcode, .gcode.3mf, .3mf and .stl")


def _has_plate_gcode(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return any(
                n.startswith("Metadata/plate_") and n.endswith(".gcode") for n in z.namelist()
            )
    except zipfile.BadZipFile as exc:
        raise ServiceError("this .3mf file is not a valid archive") from exc


def safe_name(filename: str) -> str:
    base = Path(filename.replace("\\", "/")).name
    cleaned = _UNSAFE.sub("_", base).strip(" .")
    return cleaned[:200] or "upload"


def store(s: Session, files_dir: Path, filename: str, stream: BinaryIO) -> tuple[PrintFile, bool]:
    """Save an upload. Returns (file, created); an identical file is not stored twice."""
    name = safe_name(filename)
    kind = classify(name, b"")
    files_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    fd, tmp_name = tempfile.mkstemp(dir=files_dir, prefix=".upload-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise ServiceError("file is larger than 512 MB")
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise ServiceError("file is empty")
        sha = digest.hexdigest()
        existing = s.scalar(select(PrintFile).where(PrintFile.sha256 == sha))
        if existing is not None:
            tmp.unlink()
            return existing, False
        if kind == "3mf" and _has_plate_gcode(tmp):
            kind = "gcode.3mf"
        suffix = ".gcode.3mf" if kind == "gcode.3mf" else "." + kind
        stored = f"{sha[:32]}{suffix}"
        tmp.replace(files_dir / stored)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    pf = PrintFile(filename=name, sha256=sha, kind=kind, size_bytes=size, stored_name=stored)
    s.add(pf)
    s.flush()
    analyze(pf, files_dir)
    events.record(s, "file.uploaded", f"Uploaded {name}", data={"file_id": pf.id, "kind": kind})
    return pf, True


def analyze(pf: PrintFile, files_dir: Path) -> None:
    path = files_dir / pf.stored_name
    pf.analysis_error = None
    try:
        if pf.kind in ("gcode", "gcode.3mf"):
            _analyze_gcode(pf, path)
        else:
            _analyze_mesh(pf, path)
    except Exception as exc:  # analysis problems are recorded, the upload is kept
        log.warning("analysis of %s failed: %s", pf.filename, exc)
        pf.analysis_error = f"{type(exc).__name__}: {exc}"


def _analyze_gcode(pf: PrintFile, path: Path) -> None:
    from gcode_insight import __version__ as gi_version
    from gcode_insight import analyze_file

    result = analyze_file(path)
    data = result.to_dict()
    for k in _DROP:
        data.pop(k, None)
    data["tool"] = f"gcode-insight {gi_version}"
    meta = result.metadata
    pf.analysis = data
    pf.print_time_s = meta.estimated_time_s or result.estimated_time_s or None
    pf.filament_g = (sum(meta.filament_used_g) if meta.filament_used_g else None) or (
        result.mass_g or None
    )
    if meta.printer_model:
        spec = registry().printer(meta.printer_model)
        pf.printer_model = spec.key if spec else None


def _analyze_mesh(pf: PrintFile, path: Path) -> None:
    # stl-doctor's CLI entry takes explicit output streams, so it runs in-process (also in the
    # frozen Windows build, where there is no separate Python to start). Exit codes: 0 pass or
    # warnings, 2 errors found; both come with a JSON report.
    from stl_doctor import __version__ as sd_version
    from stl_doctor.cli import main as stl_doctor_main

    out, err = io.StringIO(), io.StringIO()
    code = stl_doctor_main(["check", str(path), "--json", "--no-thin-walls"], out, err)
    if not out.getvalue().strip():
        raise RuntimeError(err.getvalue().strip() or f"stl-doctor exited {code}")
    report = json.loads(out.getvalue())
    report["tool"] = f"stl-doctor {sd_version}"
    pf.analysis = report


def get(s: Session, file_id: int) -> PrintFile:
    pf = s.get(PrintFile, file_id)
    if pf is None:
        raise NotFound(f"file {file_id} not found")
    return pf


def list_all(s: Session) -> list[PrintFile]:
    return list(s.scalars(select(PrintFile).order_by(PrintFile.uploaded_at.desc())))


def delete(s: Session, files_dir: Path, file_id: int) -> None:
    pf = get(s, file_id)
    used = s.scalar(select(Job).where(Job.file_id == pf.id, Job.status.in_(("queued", "printing"))))
    if used is not None:
        raise Conflict(f"file is used by active job {used.name!r}")
    (files_dir / pf.stored_name).unlink(missing_ok=True)
    s.delete(pf)


def path_of(pf: PrintFile, files_dir: Path) -> Path:
    return files_dir / pf.stored_name


def summary(pf: PrintFile) -> dict[str, Any]:
    a = pf.analysis or {}
    meta = a.get("metadata") or {}
    out: dict[str, Any] = {
        "id": pf.id,
        "filename": pf.filename,
        "kind": pf.kind,
        "size_bytes": pf.size_bytes,
        "sha256": pf.sha256,
        "print_time_s": pf.print_time_s,
        "filament_g": pf.filament_g,
        "printer_model": pf.printer_model,
        "uploaded_at": pf.uploaded_at.isoformat(),
        "analysis_error": pf.analysis_error,
        "tool": a.get("tool"),
    }
    if pf.kind in ("gcode", "gcode.3mf") and a:
        out.update(
            layers=a.get("layer_count"),
            materials=meta.get("filament_type") or [],
            colors=meta.get("filament_colour") or [],
            filament_g_by_tool=meta.get("filament_used_g") or [],
            slicer=" ".join(x for x in (meta.get("slicer"), meta.get("slicer_version")) if x)
            or None,
            nozzle_mm=meta.get("nozzle_diameter"),
            time_source=meta.get("estimated_time_source") or ("gcode-insight model" if a else None),
            warnings=a.get("warnings") or [],
        )
    elif a:
        out.update(verdict=a.get("verdict"), findings=len(a.get("findings") or []))
    return out


def copy_out(pf: PrintFile, files_dir: Path, dest: Path) -> None:
    shutil.copyfile(path_of(pf, files_dir), dest)
