"""Start the frozen executable and check that what it bundles really runs inside it.

The API and the web interface answer; uploads are analysed; a product is costed, quoted,
ordered and released to the queue; the work list builds; a backup is written and restored; and
the validation kit's commands are wired in.
"""

from __future__ import annotations

import io
import json
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 18788


def call(method: str, path: str, body: dict | None = None) -> bytes:
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api/v1{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        return r.read()


def production_workflow() -> None:
    """Product -> quote -> order -> queued plates -> work list, inside the executable."""
    product = json.loads(
        call(
            "POST",
            "/products",
            {
                "name": "Smoke clip",
                "parts_per_plate": 24,
                "print_time_min": 95,
                "filament_g": 38,
                "materials": ["PLA:#161616"],
                "unit_price": 0.25,
            },
        )
    )
    assert product["cost"]["complete"] and product["suggested_price"], product
    order = json.loads(
        call(
            "POST",
            "/orders",
            {
                "reference": "Q-SMOKE",
                "status": "quote",
                "lines": [{"product_id": product["id"], "quantity": 100}],
            },
        )
    )
    assert order["lines"][0]["plates"] == 5 and order["totals"]["net"] == 25.0, order
    page = call("GET", f"/orders/{order['id']}/quote.html").decode()
    assert "<h1>Quote</h1>" in page and "Smoke clip" in page
    call("POST", f"/orders/{order['id']}/status", {"status": "open"})
    released = json.loads(call("POST", f"/orders/{order['id']}/release"))
    assert released["lines"][0]["released"], released
    jobs = json.loads(call("GET", "/jobs"))
    assert [(j["name"], j["copies"]) for j in jobs] == [("Smoke clip", 5)], jobs
    board = json.loads(call("GET", "/tasks"))
    assert set(board["summary"]) >= {"clear_plate", "start_print"}, board
    archive = zipfile.ZipFile(io.BytesIO(call("GET", "/backup")))
    assert {"manifest.json", "printfarm.db"} <= set(archive.namelist())
    print("executable costs, quotes, releases, lists the work and writes a backup")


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
    for command in ("validate", "replay", "backup", "restore"):
        subprocess.run([exe, command, "--help"], check=True, stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        data = str(Path(tmp) / "data")
        subprocess.run([exe, "migrate", "--data-dir", data], check=True)
        server = subprocess.Popen(
            [exe, "serve", "--data-dir", data, "--port", str(PORT), "--no-connect"]
        )
        try:
            for _ in range(90):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/v1/health") as r:
                        print("health:", json.load(r))
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                raise SystemExit("executable did not answer")
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/") as r:
                assert '<div id="root">' in r.read().decode()
            # stl-doctor and gcode-insight are bundled and run inside the executable
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/v1/registry/printers") as r:
                assert any(p["key"] == "p1s" for p in json.load(r))
            g = upload(PORT, "cube.gcode", (ROOT / "tests/fixtures/bambu_cube.gcode").read_bytes())
            assert g["analysis_error"] is None and g["filament_g"], g
            m = upload(PORT, "cube.stl", cube_stl())
            assert m["analysis_error"] is None and m["verdict"], m
            print("executable serves the API and the web interface, and analyses uploads")
            production_workflow()
        finally:
            server.terminate()
            server.wait(15)
        # With the server stopped: a backup from the command line restores into a new folder.
        backup = str(Path(tmp) / "backup.zip")
        restored = str(Path(tmp) / "restored")
        subprocess.run([exe, "backup", "--data-dir", data, "--out", backup], check=True)
        subprocess.run([exe, "restore", backup, "--data-dir", restored, "--yes"], check=True)
        assert (Path(restored) / "printfarm.db").is_file()
        print("executable backs up and restores")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
