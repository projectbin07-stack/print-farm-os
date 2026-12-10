"""Install a built wheel into a fresh venv, start the server and check it answers.

Usage: python scripts/smoke_test.py dist/print_farm_os-*.whl
Checks: the CLI runs with all its commands, migrations apply, /api/v1/health answers, the web
interface is served, and a backup is written.
"""

from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import venv
from pathlib import Path


def main() -> int:
    wheel = sorted(glob.glob(sys.argv[1]))[-1]
    # Windows may still hold the server log open for a moment after shutdown.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        venv.create(root / "venv", with_pip=True)
        bindir = root / "venv" / ("Scripts" if os.name == "nt" else "bin")
        py = bindir / ("python.exe" if os.name == "nt" else "python")
        subprocess.run([py, "-m", "pip", "install", "-q", wheel], check=True)
        exe = bindir / ("print-farm-os.exe" if os.name == "nt" else "print-farm-os")
        subprocess.run([exe, "--version"], check=True)
        for command in ("validate", "replay", "backup", "restore", "demo"):
            subprocess.run([exe, command, "--help"], check=True, stdout=subprocess.DEVNULL)
        data = root / "data"
        subprocess.run([exe, "migrate", "--data-dir", str(data)], check=True)
        server = subprocess.Popen(
            [exe, "serve", "--data-dir", str(data), "--port", "18787", "--no-connect"]
        )
        try:
            for _ in range(60):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:18787/api/v1/health") as r:
                        health = json.load(r)
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                raise SystemExit("server did not answer")
            print("health:", health)
            with urllib.request.urlopen("http://127.0.0.1:18787/") as r:
                page = r.read().decode()
            assert '<div id="root">' in page, "web interface not served"
            print("web interface served")
        finally:
            server.terminate()
            server.wait(10)
        backup = root / "backup.zip"
        subprocess.run([exe, "backup", "--data-dir", str(data), "--out", str(backup)], check=True)
        assert backup.stat().st_size > 0, "no backup written"
        print("backup written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
