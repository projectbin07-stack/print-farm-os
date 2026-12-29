"""Backups: one zip holding a consistent database snapshot, the uploaded files (with their
preview images) and the pinned printer certificate fingerprints.

Printer access codes are not in a backup: they live in the operating system's credential
store. After restoring on another PC, enter them again in each printer's settings.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from .. import __version__
from ..config import Settings
from ..db import Database, migrate
from ..db.engine import head_revision, snapshot
from . import ServiceError

MANIFEST = "manifest.json"
DB_MEMBER = "printfarm.db"
INCLUDED_DIRS = ("files", "trust")
# Already-compressed formats are stored as they are.
_STORED = (".3mf", ".png", ".zip")


def default_name(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"print-farm-os-backup-{now:%Y%m%d-%H%M%S}.zip"


def _revision_of(db_file: Path) -> str | None:
    con = sqlite3.connect(db_file)
    try:
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.DatabaseError:
        return None
    finally:
        con.close()
    return row[0] if row else None


def write(settings: Settings, dest: Path) -> dict[str, Any]:
    """Write a backup of the data directory to ``dest``. Safe while the server is running."""
    if not settings.db_path.exists():
        raise ServiceError(f"there is no database to back up in {settings.data_dir}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / DB_MEMBER
        snapshot(settings.db_path, snap)
        members: list[tuple[Path, str]] = []
        for name in INCLUDED_DIRS:
            base = settings.data_dir / name
            if base.is_dir():
                members.extend(
                    (f, f.relative_to(settings.data_dir).as_posix())
                    for f in sorted(base.rglob("*"))
                    if f.is_file() and not f.name.startswith(".upload-")
                )
        manifest = {
            "app": "print-farm-os",
            "version": __version__,
            "schema_revision": _revision_of(snap),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": len(members),
            "includes": [DB_MEMBER, *INCLUDED_DIRS],
            "excludes": "printer access codes (kept in the OS credential store), logs",
        }
        # Written beside the destination and renamed when complete, so a backup that failed
        # half-way never looks like a backup.
        part = dest.with_name(dest.name + ".part")
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(MANIFEST, json.dumps(manifest, indent=2))
                z.write(snap, DB_MEMBER)
                for path, arcname in members:
                    kind = zipfile.ZIP_STORED if path.suffix.lower() in _STORED else None
                    z.write(path, arcname, compress_type=kind)
            part.replace(dest)
        finally:
            part.unlink(missing_ok=True)
    return manifest


def _check_member(name: str) -> None:
    pure = PurePosixPath(name)
    unsafe = (
        "\\" in name or ":" in name or pure.is_absolute() or ".." in pure.parts or not pure.parts
    )
    allowed = name in (MANIFEST, DB_MEMBER) or pure.parts[0] in INCLUDED_DIRS
    if unsafe or not allowed:
        raise ServiceError(f"backup contains an unexpected entry: {name!r}")


def read_manifest(source: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(source) as z:
            names = z.namelist()
            if MANIFEST not in names or DB_MEMBER not in names:
                raise ServiceError("this file is not a Print Farm OS backup")
            for name in names:
                if not name.endswith("/"):
                    _check_member(name)
            manifest = json.loads(z.read(MANIFEST))
            payload = [n for n in names if not n.endswith("/") and n not in (MANIFEST, DB_MEMBER)]
    except (zipfile.BadZipFile, json.JSONDecodeError, OSError) as exc:
        raise ServiceError(f"cannot read the backup: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("app") != "print-farm-os":
        raise ServiceError("this file is not a Print Farm OS backup")
    expected = manifest.get("files")
    if isinstance(expected, int) and expected != len(payload):
        raise ServiceError(
            f"the backup is incomplete: it lists {expected} files and holds {len(payload)}"
        )
    return manifest


def _swap_in(settings: Settings, staging: Path, aside: Path) -> list[str]:
    """Move the current data aside and the staged data in; undo both if either fails.

    On Windows a file that another program holds open (a slicer, a preview, a virus scanner)
    cannot be moved. Without the undo, the database would already be aside when that
    happens, and the next start would create an empty farm.
    """
    moved: list[str] = []
    placed: list[str] = []
    try:
        for name in (DB_MEMBER, DB_MEMBER + "-wal", DB_MEMBER + "-shm", *INCLUDED_DIRS):
            current = settings.data_dir / name
            if current.exists():
                aside.mkdir(parents=True, exist_ok=True)
                shutil.move(str(current), str(aside / name))
                moved.append(name)
        for name in (DB_MEMBER, *INCLUDED_DIRS):
            staged = staging / name
            if staged.exists():
                shutil.move(str(staged), str(settings.data_dir / name))
                placed.append(name)
    except OSError as exc:
        undone = True
        for name in placed:
            target = settings.data_dir / name
            try:
                shutil.rmtree(target) if target.is_dir() else target.unlink(missing_ok=True)
            except OSError:
                undone = False
        for name in moved:
            try:
                target = settings.data_dir / name
                if target.is_dir():  # a folder that could only be moved in part
                    shutil.copytree(aside / name, target, dirs_exist_ok=True)
                    shutil.rmtree(aside / name)
                else:
                    shutil.move(str(aside / name), str(target))
            except OSError:
                undone = False
        if undone:
            with contextlib.suppress(OSError):
                aside.rmdir()
            raise ServiceError(
                f"the restore could not replace the current data ({exc}); nothing was changed. "
                "Close programs that have files of the data directory open and try again"
            ) from exc
        raise ServiceError(
            f"the restore stopped half-way ({exc}) and could not be undone completely: "
            f"the previous data is in {aside}"
        ) from exc
    return moved


def restore(settings: Settings, source: Path) -> dict[str, Any]:
    """Replace the data directory's contents with a backup.

    The current database, files and fingerprints are moved to ``before-restore-<time>`` inside
    the data directory, never deleted. The caller must hold the data directory lock (no server
    may be running). An older backup is migrated to the current schema afterwards; a backup
    from a newer version is refused.
    """
    manifest = read_manifest(source)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    staging = settings.data_dir / f".restore-{stamp}"
    aside = settings.data_dir / f"before-restore-{stamp}"
    try:
        with zipfile.ZipFile(source) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                target = staging / PurePosixPath(info.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out)
        staged_db = staging / DB_MEMBER
        con = sqlite3.connect(staged_db)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise ServiceError(f"the database in the backup is damaged: {exc}") from exc
        finally:
            con.close()
        if not ok or ok[0] != "ok":
            raise ServiceError("the database in the backup is damaged")
        revision = _revision_of(staged_db)
        if revision is None:
            raise ServiceError(
                "the database in the backup is empty or is not a Print Farm OS database"
            )
        for name in INCLUDED_DIRS:
            if (staging / name).exists() and not (staging / name).is_dir():
                raise ServiceError(f"backup contains an unexpected entry: {name!r}")
        probe = Database(f"sqlite:///{staged_db.as_posix()}")
        try:
            from alembic.script import ScriptDirectory

            from ..db.engine import _alembic_config

            known = {
                r.revision
                for r in ScriptDirectory.from_config(_alembic_config(probe.url)).walk_revisions()
            }
            head = head_revision(probe)
        finally:
            probe.dispose()
        if revision not in known:
            raise ServiceError(
                f"this backup was made by a newer Print Farm OS (schema {revision}); "
                f"this version understands up to {head}. Update Print Farm OS first."
            )

        moved = _swap_in(settings, staging, aside)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    settings.ensure_dirs()
    db = Database(settings.db_url)
    try:
        migrate(db, backup_dir=settings.backup_dir)
        final = head_revision(db)
    finally:
        db.dispose()
    return {
        "backup": manifest,
        "previous_data": str(aside) if moved else None,
        "schema_revision": final,
    }


def automatic(settings: Settings) -> list[dict[str, Any]]:
    """Snapshots written automatically before schema migrations, newest first."""
    if not settings.backup_dir.is_dir():
        return []
    out = []
    for f in sorted(settings.backup_dir.glob("*.db"), reverse=True):
        st = f.stat()
        out.append(
            {
                "name": f.name,
                "size_bytes": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
            }
        )
    return out
