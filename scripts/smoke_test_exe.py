"""Start the frozen executable, check the API and the web interface answer, then stop it."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def upload(port: int, name: str, data: bytes) -> dict:
    boundary = "pfos-smoke-boundary"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="upload"; filename="{name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + data
        + f"\r\n--{boundary}--\r\n".encode()
    )
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/files",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def cube_stl() -> bytes:
    v = [(x, y, z) for x in (0, 20) for y in (0, 20) for z in (0, 20)]
    faces = [
        (0, 2, 1),
        (1, 2, 3),
        (4, 5, 6),
        (5, 7, 6),
        (0, 1, 4),
        (1, 5, 4),
        (2, 6, 3),
        (3, 6, 7),
        (0, 4, 2),
        (2, 4, 6),
        (1, 3, 5),
        (3, 7, 5),
    ]
    out = bytearray(b"cube".ljust(80, b" ") + struct.pack("<I", len(faces)))
    for f in faces:
        out += struct.pack("<3f", 0, 0, 0)
        for i in f:
            out += struct.pack("<3f", *v[i])
        out += b"\0\0"
    return bytes(out)


def main() -> int:
    exe = str(Path(sys.argv[1]).resolve())
    subprocess.run([exe, "--version"], check=True)
    with tempfile.TemporaryDirectory() as data:
        subprocess.run([exe, "migrate", "--data-dir", data], check=True)
        server = subprocess.Popen(
            [exe, "serve", "--data-dir", data, "--port", "18788", "--no-connect"]
        )
        try:
            for _ in range(90):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:18788/api/v1/health") as r:
                        print("health:", json.load(r))
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                raise SystemExit("executable did not answer")
            with urllib.request.urlopen("http://127.0.0.1:18788/") as r:
                assert '<div id="root">' in r.read().decode()
            # stl-doctor and gcode-insight are bundled and run inside the executable
            with urllib.request.urlopen("http://127.0.0.1:18788/api/v1/registry/printers") as r:
                assert any(p["key"] == "p1s" for p in json.load(r))
            g = upload(18788, "cube.gcode", (ROOT / "tests/fixtures/bambu_cube.gcode").read_bytes())
            assert g["analysis_error"] is None and g["filament_g"], g
            m = upload(18788, "cube.stl", cube_stl())
            assert m["analysis_error"] is None and m["verdict"], m
            print("executable serves the API and the web interface, and analyses uploads")
        finally:
            server.terminate()
            server.wait(15)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
