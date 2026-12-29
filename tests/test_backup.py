"""Backups, restores and the data directory lock."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select

from print_farm_os.cli import main
from print_farm_os.config import Settings
from print_farm_os.db import Database, migrate
from print_farm_os.db.engine import current_revision
from print_farm_os.db.models import Order
from print_farm_os.lock import DataDirInUse, DataDirLock
from print_farm_os.secrets import MemorySecretStore
from print_farm_os.services import ServiceError, backup, orders

from .conftest import add_printer
from .test_migrations import _v010_database


def make_farm(data_dir: Path, reference: str = "SO-1") -> Settings:
    settings = Settings(data_dir=data_dir, secret_backend="memory")
    settings.ensure_dirs()
    db = Database(settings.db_url)
    migrate(db)
    with db.session() as s:
        add_printer(s, MemorySecretStore())
        orders.create(s, orders.OrderInput(reference=reference))
    db.dispose()
    (settings.files_dir / "abc.gcode").write_text("G28\n", encoding="ascii")
    (settings.files_dir / ".upload-partial").write_text("x", encoding="ascii")
    (settings.trust_dir / "SERIAL.sha256").write_text("ff" * 32, encoding="ascii")
    (settings.data_dir / "api-token").write_text("secret-token", encoding="ascii")
    return settings


def references(settings: Settings) -> list[str]:
    db = Database(settings.db_url)
    try:
        with db.session() as s:
            return [o.reference for o in s.scalars(select(Order))]
    finally:
        db.dispose()


def test_backup_holds_database_files_and_fingerprints_but_no_secrets(tmp_path: Path) -> None:
    settings = make_farm(tmp_path / "data")
    dest = tmp_path / "out" / "backup.zip"
    manifest = backup.write(settings, dest)
    assert manifest["app"] == "print-farm-os" and manifest["schema_revision"] == "0002"
    with zipfile.ZipFile(dest) as z:
        names = set(z.namelist())
        assert names == {"manifest.json", "printfarm.db", "files/abc.gcode", "trust/SERIAL.sha256"}
        assert json.loads(z.read("manifest.json"))["files"] == 2
        raw = b"".join(z.read(n) for n in names)
    assert b"secret-token" not in raw  # the API token is not part of a backup
    # The snapshot inside is a complete database.
    with zipfile.ZipFile(dest) as z:
        z.extract("printfarm.db", tmp_path / "x")
    con = sqlite3.connect(tmp_path / "x" / "printfarm.db")
    try:
        assert con.execute("SELECT reference FROM orders").fetchall() == [("SO-1",)]
    finally:
        con.close()


def test_restore_swaps_the_data_and_keeps_the_previous_copy(tmp_path: Path) -> None:
    settings = make_farm(tmp_path / "data", "SO-OLD")
    dest = tmp_path / "backup.zip"
    backup.write(settings, dest)

    # The farm moves on after the backup...
    db = Database(settings.db_url)
    with db.session() as s:
        orders.create(s, orders.OrderInput(reference="SO-NEW"))
    db.dispose()
    (settings.files_dir / "later.gcode").write_text("G1\n", encoding="ascii")
    assert references(settings) == ["SO-OLD", "SO-NEW"]

    result = backup.restore(settings, dest)
    assert references(settings) == ["SO-OLD"]
    assert sorted(p.name for p in settings.files_dir.iterdir()) == ["abc.gcode"]
    assert (settings.trust_dir / "SERIAL.sha256").exists()
    # ...and nothing was deleted: the replaced data sits in a dated folder.
    previous = Path(result["previous_data"])
    assert previous.parent == settings.data_dir and previous.name.startswith("before-restore-")
    assert (previous / "files" / "later.gcode").exists()
    con = sqlite3.connect(previous / "printfarm.db")
    try:
        assert len(con.execute("SELECT reference FROM orders").fetchall()) == 2
    finally:
        con.close()
    assert not list(settings.data_dir.glob(".restore-*"))


def test_restoring_a_0_1_0_backup_migrates_it(tmp_path: Path) -> None:
    old = tmp_path / "old"
    old.mkdir()
    _v010_database(old / "printfarm.db").dispose()
    dest = tmp_path / "v010.zip"
    assert backup.write(Settings(data_dir=old), dest)["schema_revision"] == "0001"

    target = Settings(data_dir=tmp_path / "new", secret_backend="memory")
    result = backup.restore(target, dest)
    assert result["schema_revision"] == "0002" and result["previous_data"] is None
    assert references(target) == ["SO-1"]
    db = Database(target.db_url)
    try:
        assert current_revision(db) == "0002"
    finally:
        db.dispose()


def _zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def test_restore_refuses_archives_that_are_not_clean_backups(tmp_path: Path) -> None:
    settings = make_farm(tmp_path / "data")
    good = tmp_path / "good.zip"
    backup.write(settings, good)
    with zipfile.ZipFile(good) as z:
        base = {n: z.read(n) for n in z.namelist()}

    cases = {
        "traversal": {**base, "../evil.txt": b"x"},
        "absolute": {**base, "/etc/passwd": b"x"},
        "drive": {**base, "C:/evil.txt": b"x"},
        "stray": {**base, "logs/print-farm-os.log": b"x"},
        "no-manifest": {k: v for k, v in base.items() if k != "manifest.json"},
        "no-database": {k: v for k, v in base.items() if k != "printfarm.db"},
        "other-app": {**base, "manifest.json": b'{"app": "something-else"}'},
        "bad-database": {**base, "printfarm.db": b"this is not sqlite"},
    }
    for name, members in cases.items():
        with pytest.raises(ServiceError):
            backup.restore(settings, _zip(tmp_path / f"{name}.zip", members))
    not_a_zip = tmp_path / "note.zip"
    not_a_zip.write_text("hello", encoding="ascii")
    with pytest.raises(ServiceError, match="cannot read"):
        backup.restore(settings, not_a_zip)
    # After every refusal the farm's data is untouched and nothing was written outside it.
    assert references(settings) == ["SO-1"]
    assert not (tmp_path / "evil.txt").exists()
    assert not list(settings.data_dir.glob("before-restore-*"))
    assert not list(settings.data_dir.glob(".restore-*"))


def test_a_backup_from_a_newer_version_is_refused(tmp_path: Path) -> None:
    settings = make_farm(tmp_path / "data")
    good = tmp_path / "good.zip"
    backup.write(settings, good)
    with zipfile.ZipFile(good) as z:
        members = {n: z.read(n) for n in z.namelist()}
    db_file = tmp_path / "future.db"
    db_file.write_bytes(members["printfarm.db"])
    con = sqlite3.connect(db_file)
    con.execute("UPDATE alembic_version SET version_num = '9999'")
    con.commit()
    con.close()
    members["printfarm.db"] = db_file.read_bytes()
    with pytest.raises(ServiceError, match="newer Print Farm OS"):
        backup.restore(settings, _zip(tmp_path / "future.zip", members))
    assert references(settings) == ["SO-1"]


def test_only_one_process_may_hold_a_data_directory(tmp_path: Path) -> None:
    first = DataDirLock(tmp_path)
    first.acquire("http://127.0.0.1:8787")
    second = DataDirLock(tmp_path)
    try:
        with pytest.raises(DataDirInUse):
            second.acquire()
        assert second.holder_url() == "http://127.0.0.1:8787"
    finally:
        first.release()
    assert second.holder_url() is None
    with second:  # free again once released
        pass
    first.release()  # releasing twice is harmless


def test_cli_backup_and_restore(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings = make_farm(tmp_path / "data", "SO-CLI")
    out = tmp_path / "b.zip"
    assert main(["backup", "--data-dir", str(settings.data_dir), "--out", str(out)]) == 0
    assert "access codes are not included" in capsys.readouterr().out

    empty = tmp_path / "empty"
    assert main(["backup", "--data-dir", str(empty), "--out", str(tmp_path / "x.zip")]) == 1
    assert "no database" in capsys.readouterr().err

    target = tmp_path / "restored"
    # While a server holds the data directory, restore refuses and changes nothing.
    with DataDirLock(target):
        assert main(["restore", str(out), "--data-dir", str(target), "--yes"]) == 1
    assert "stop Print Farm OS" in capsys.readouterr().err
    assert not (target / "printfarm.db").exists()

    assert main(["restore", str(out), "--data-dir", str(target), "--yes"]) == 0
    assert "Restored" in capsys.readouterr().out
    assert references(Settings(data_dir=target)) == ["SO-CLI"]
    assert main(["restore", str(tmp_path / "missing.zip"), "--data-dir", str(target)]) == 1


def test_restore_asks_before_replacing_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = make_farm(tmp_path / "data")
    out = tmp_path / "b.zip"
    backup.write(settings, out)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert main(["restore", str(out), "--data-dir", str(settings.data_dir)]) == 1
    assert "Nothing was changed" in capsys.readouterr().out
    assert not list(settings.data_dir.glob("before-restore-*"))


def _zip_with(tmp_path: Path, settings: Settings, **replace: bytes) -> Path:
    """A real backup with some members replaced or added."""
    good = tmp_path / "good.zip"
    backup.write(settings, good)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as out:
        for name in src.namelist():
            if name not in replace:
                out.writestr(name, src.read(name))
        for name, data in replace.items():
            out.writestr(name, data)
    return bad


def test_restore_refuses_an_empty_or_foreign_database_before_touching_anything(
    tmp_path: Path,
) -> None:
    settings = make_farm(tmp_path / "data")
    foreign = tmp_path / "foreign.db"
    con = sqlite3.connect(foreign)
    con.execute("CREATE TABLE printers (id INTEGER)")
    con.commit()
    con.close()
    for payload in (b"", foreign.read_bytes()):
        bad = _zip_with(tmp_path, settings, **{"printfarm.db": payload})
        with pytest.raises(ServiceError, match="empty or is not a Print Farm OS database"):
            backup.restore(settings, bad)
        assert references(settings) == ["SO-1"]
    assert not list(settings.data_dir.glob("before-restore-*"))
    assert not list(settings.data_dir.glob(".restore-*"))


def test_restore_refuses_an_incomplete_backup(tmp_path: Path) -> None:
    settings = make_farm(tmp_path / "data")
    good = tmp_path / "good.zip"
    backup.write(settings, good)
    short = tmp_path / "short.zip"
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(short, "w") as out:
        for name in src.namelist():
            if not name.startswith("files/"):
                out.writestr(name, src.read(name))
    with pytest.raises(ServiceError, match="incomplete: it lists 2 files and holds 1"):
        backup.restore(settings, short)


def test_a_backup_that_fails_half_way_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_farm(tmp_path / "data")
    dest = tmp_path / "backup.zip"
    real = zipfile.ZipFile.write

    def failing(
        self: zipfile.ZipFile, filename: object, arcname: object = None, **kw: object
    ) -> None:
        if str(arcname).startswith("files/"):
            raise OSError("disk full")
        real(self, filename, arcname, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(zipfile.ZipFile, "write", failing)
    with pytest.raises(OSError, match="disk full"):
        backup.write(settings, dest)
    assert not dest.exists() and not list(tmp_path.glob("*.part"))


def test_a_restore_that_cannot_move_the_data_puts_everything_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    source = make_farm(tmp_path / "source", reference="FROM-BACKUP")
    archive = tmp_path / "backup.zip"
    backup.write(source, archive)
    settings = make_farm(tmp_path / "data")
    real = shutil.move

    def locked(src: str, dst: str) -> object:
        # The files folder is held open by another program, as Windows would report it.
        if Path(src) == settings.files_dir:
            raise PermissionError("[WinError 32] the file is being used by another process")
        return real(src, dst)

    monkeypatch.setattr(shutil, "move", locked)
    with pytest.raises(ServiceError, match="nothing was changed"):
        backup.restore(settings, archive)
    monkeypatch.undo()

    assert references(settings) == ["SO-1"]
    assert (settings.files_dir / "abc.gcode").exists()
    assert (settings.trust_dir / "SERIAL.sha256").exists()
    assert not list(settings.data_dir.glob("before-restore-*"))
    # With the folder free again the same restore works.
    backup.restore(settings, archive)
    assert references(settings) == ["FROM-BACKUP"]
