# PyInstaller spec for the portable Windows build: `pyinstaller packaging/print-farm-os.spec`
# Produces dist/print-farm-os/print-farm-os.exe (one folder, no installer, no admin rights).
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
PKG = ROOT / "src" / "print_farm_os"

datas = [
    (str(PKG / "web" / "static"), "print_farm_os/web/static"),
    # Alembic reads migration scripts from the file system.
    (str(PKG / "db" / "migrations"), "print_farm_os/db/migrations"),
]
datas += collect_data_files("gcode_insight")
datas += collect_data_files("printfarm_planner")
datas += collect_data_files("stl_doctor")

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("print_farm_os")
    + collect_submodules("keyring.backends")
    + ["alembic.runtime.migration", "alembic.ddl.sqlite", "sqlalchemy.dialects.sqlite"]
)

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "numpy", "matplotlib", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="print-farm-os", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="print-farm-os")
