"""Runtime configuration.

Everything is local: the database, uploaded files and logs live in one data directory.
On Windows that is ``%LOCALAPPDATA%\\PrintFarmOS``; elsewhere ``~/.local/share/print-farm-os``.
``PFOS_DATA_DIR`` overrides it (tests and portable installs use this).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


def default_data_dir() -> Path:
    env = os.environ.get("PFOS_DATA_DIR")
    if env:
        return Path(env).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "PrintFarmOS"
    xdg = os.environ.get("XDG_DATA_HOME")
    return Path(xdg) / "print-farm-os" if xdg else Path.home() / ".local/share/print-farm-os"


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    host: str = "127.0.0.1"
    port: int = 8787
    # Connect to the printers stored in the database when the server starts.
    connect_printers: bool = True
    # Where secrets (printer access codes) go: "keyring" (OS credential store) or "memory".
    secret_backend: str = "keyring"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "printfarm.db"

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.db_path.as_posix()}"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def trust_dir(self) -> Path:
        """Pinned TLS certificate fingerprints of printers (trust on first use)."""
        return self.data_dir / "trust"

    @property
    def backup_dir(self) -> Path:
        """Database snapshots taken automatically before a schema migration."""
        return self.data_dir / "backups"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.files_dir, self.log_dir, self.trust_dir):
            d.mkdir(parents=True, exist_ok=True)
