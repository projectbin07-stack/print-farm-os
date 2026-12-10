"""One server per data directory.

Two servers on the same database would both connect to every printer and record every print
twice. ``serve`` and ``demo`` hold this lock while they run; ``restore`` takes it so that data
is never swapped under a running server. The lock is an OS file lock: it disappears with the
process, so a crash never leaves a stale one behind.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import IO


class DataDirInUse(RuntimeError):
    """Another Print Farm OS process holds the data directory."""


class DataDirLock:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / "server.lock"
        self.url_path = data_dir / "server.url"
        self._fh: IO[bytes] | None = None

    def acquire(self, url: str | None = None) -> None:
        """Take the lock or raise ``DataDirInUse``. ``url`` is where this server listens."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("a+b")
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fh.close()
            raise DataDirInUse(
                f"another Print Farm OS is using the data directory {self.data_dir}"
            ) from exc
        self._fh = fh
        if url:
            self.url_path.write_text(url + "\n", encoding="utf-8")

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        with contextlib.suppress(OSError):
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()
        self.url_path.unlink(missing_ok=True)

    def holder_url(self) -> str | None:
        """Where the process holding the lock said it listens, if it wrote that down."""
        try:
            return self.url_path.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None

    def __enter__(self) -> DataDirLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
