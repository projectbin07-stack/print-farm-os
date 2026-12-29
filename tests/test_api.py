"""HTTP API through FastAPI's test client."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from print_farm_os.api.app import create_app
from print_farm_os.config import Settings
from print_farm_os.secrets import MemorySecretStore

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        Settings(data_dir=tmp_path, secret_backend="memory", connect_printers=False),
        secrets=MemorySecretStore(),
    )
    with TestClient(app) as c:
        yield c


PRINTER = {
    "name": "P1S-1",
    "model_key": "p1s",
    "connection_kind": "bambu-lan",
    "host": "192.168.1.20",
    "serial": "01P00A000000001",
    "access_code": "secret12",
    "ams_units": 1,
}


def test_health_and_registry(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"
    models = {m["key"]: m for m in client.get("/api/v1/registry/printers").json()}
    assert {"p1s", "a1", "a1-mini"} <= set(models)
    assert models["p1s"]["connection"]["slicer_model_id"]["basis"] == "official"
    assert any(m["key"] == "PETG" for m in client.get("/api/v1/registry/materials").json())


def test_printer_crud_never_returns_the_access_code(client: TestClient) -> None:
    r = client.post("/api/v1/printers", json=PRINTER)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["has_access_code"] and "secret12" not in r.text
    # Without connect_printers the hub does not connect; the status says why.
    assert body["status"]["link"] == "disabled"
    assert "--no-connect" in body["status"]["link_detail"]
    pid = body["id"]
    r = client.put(
        f"/api/v1/printers/{pid}", json={**PRINTER, "access_code": None, "notes": "rack 2"}
    )
    assert r.json()["notes"] == "rack 2" and r.json()["has_access_code"]
    assert "secret12" not in client.get("/api/v1/printers").text
    assert client.delete(f"/api/v1/printers/{pid}").status_code == 204
    assert client.get(f"/api/v1/printers/{pid}").status_code == 404


def test_errors_are_readable(client: TestClient) -> None:
    r = client.post("/api/v1/printers", json={**PRINTER, "nozzle_mm": 0.5})
    assert r.status_code == 400 and "nozzles" in r.json()["detail"]
    r = client.post("/api/v1/printers", json={**PRINTER, "colour": "red"})
    assert r.status_code == 422 and "colour" in r.json()["detail"]
    client.post("/api/v1/printers", json=PRINTER)
    r = client.post("/api/v1/printers", json=PRINTER)
    assert r.status_code == 409


def test_command_without_connection_is_refused(client: TestClient) -> None:
    pid = client.post("/api/v1/printers", json=PRINTER).json()["id"]
    r = client.post(f"/api/v1/printers/{pid}/command", json={"command": "pause"})
    assert r.status_code == 400 and "no live connection" in r.json()["detail"]
    assert (
        client.post(f"/api/v1/printers/{pid}/command", json={"command": "home"}).status_code == 422
    )


def test_file_job_plan_and_reports_flow(client: TestClient) -> None:
    client.post("/api/v1/printers", json={**PRINTER, "connection_kind": "manual"})
    with open(FIXTURES / "p1s-two-colour.gcode.3mf", "rb") as f:
        r = client.post("/api/v1/files", files={"upload": ("two.gcode.3mf", f)})
    assert r.status_code == 201, r.text
    file_id = r.json()["id"]
    assert r.json()["printer_model"] == "p1s"
    assert (
        client.get(f"/api/v1/files/{file_id}")
        .json()["analysis"]["tool"]
        .startswith("gcode-insight")
    )
    r = client.post(
        "/api/v1/jobs",
        json={"name": "two", "file_id": file_id, "copies": 2, "due_at": "2030-01-01T12:00:00Z"},
    )
    assert r.status_code == 201, r.text
    plan = client.post("/api/v1/plan", json={"iterations": 20}).json()
    assert len(plan["assignments"]) == 2, plan
    (delivery,) = plan["deliveries"]  # the job has a due date, far away
    assert (delivery["kind"], delivery["name"], delivery["state"]) == ("job", "two", "on_time")
    assert delivery["plates_planned"] == 2 and delivery["late_min"] < 0
    assert client.get(f"/api/v1/files/{file_id}/download").content[:2] == b"PK"
    csv = client.get("/api/v1/reports/runs.csv?days=7")
    assert csv.headers["content-type"].startswith("text/csv")
    assert "<h1>Print farm report</h1>" in client.get("/api/v1/reports/summary.html").text
    assert client.get("/api/v1/analytics?days=7").json()["totals"]["runs_finished"] == 0


def test_inventory_orders_maintenance_events(client: TestClient) -> None:
    pid = client.post("/api/v1/printers", json=PRINTER).json()["id"]
    sp = client.post("/api/v1/spools", json={"material": "PETG HF", "color_hex": "#0A6CFF"}).json()
    assert sp["material"] == "PETG"
    r = client.post(
        f"/api/v1/spools/{sp['id']}/assign", json={"printer_id": pid, "unit": 0, "slot": 1}
    )
    assert r.json()["ams_slot"] == 1
    o = client.post("/api/v1/orders", json={"reference": "SO-9", "customer_name": "Acme"}).json()
    assert (
        client.post(f"/api/v1/orders/{o['id']}/status", json={"status": "shipped"}).json()["status"]
        == "shipped"
    )
    t = client.post(
        "/api/v1/maintenance/tasks",
        json={"printer_id": pid, "title": "Clean bed", "interval_days": 7},
    ).json()
    assert t["state"] == "ok"
    assert client.post(f"/api/v1/maintenance/tasks/{t['id']}/complete", json={}).status_code == 200
    ev = client.get("/api/v1/events?limit=50").json()
    kinds = [e["kind"] for e in ev["events"]]
    assert {"printer.added", "order.created", "maintenance.done"} <= set(kinds)
    assert client.post("/api/v1/events/acknowledge", json={"ids": None}).status_code == 200


def test_settings_roundtrip(client: TestClient) -> None:
    r = client.put("/api/v1/settings", json={"values": {"currency": "INR", "printer_watts": 110}})
    assert r.json()["currency"] == "INR"
    assert client.put("/api/v1/settings", json={"values": {"nope": 1}}).status_code == 400


def test_spa_fallback_and_unknown_api(client: TestClient) -> None:
    assert client.get("/api/v1/does-not-exist").status_code == 404
    r = client.get("/printers/3")
    assert r.status_code in (200, 404)  # 404 only when the web interface is not built


def test_hostile_host_header_is_rejected(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"host": "attacker.example"})
    assert r.status_code == 400


def test_lan_binding_requires_the_token(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path, host="0.0.0.0", secret_backend="memory", connect_printers=False
        ),
        secrets=MemorySecretStore(),
    )
    token = (tmp_path / "api-token").read_text().strip()
    with TestClient(app) as c:
        assert c.get("/api/v1/health").status_code == 401
        assert c.get("/api/v1/health", headers={"authorization": "Bearer wrong"}).status_code == 401
        assert (
            c.get("/api/v1/health", headers={"authorization": f"Bearer {token}"}).status_code == 200
        )
        r = c.get(f"/?token={token}")
        assert "pfos_token" in r.headers.get("set-cookie", "")
        assert c.get("/api/v1/health").status_code == 200  # cookie now set


def test_websocket_snapshot(client: TestClient) -> None:
    client.post("/api/v1/printers", json=PRINTER)
    with client.websocket_connect("/api/v1/ws") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snapshot" and len(msg["statuses"]) == 1


def test_webhook_receives_warning_events(client: TestClient) -> None:
    import json
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer

    got: list[dict] = []

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        assert (
            client.put("/api/v1/settings", json={"values": {"webhook_url": url}}).status_code == 200
        )
        pid = client.post("/api/v1/printers", json=PRINTER).json()["id"]
        client.delete(f"/api/v1/printers/{pid}/trust")  # records a warning event
        end = time.monotonic() + 5
        while time.monotonic() < end and not got:
            time.sleep(0.02)
        assert [e["kind"] for e in got] == ["printer.trust_cleared"]  # info events not sent
    finally:
        server.shutdown()


def test_a_change_is_committed_before_its_response_is_sent(tmp_path: Path) -> None:
    """A client that acts on "200" at once must find its own change in the database."""
    import sqlite3

    settings = Settings(data_dir=tmp_path, secret_backend="memory", connect_printers=False)
    app = create_app(settings, secrets=MemorySecretStore())
    seen: list[int] = []

    async def watching(scope, receive, send):  # type: ignore[no-untyped-def]
        async def checked_send(message):  # type: ignore[no-untyped-def]
            if message["type"] == "http.response.start" and scope["method"] == "POST":
                # What another connection can read at the moment the answer starts.
                con = sqlite3.connect(settings.db_path)
                seen.append(con.execute("SELECT count(*) FROM orders").fetchone()[0])
                con.close()
            await send(message)

        await app(scope, receive, checked_send if scope["type"] == "http" else send)

    with TestClient(watching) as c:
        assert c.post("/api/v1/orders", json={"reference": "SO-1"}).status_code == 201
        assert c.post("/api/v1/orders", json={"reference": "SO-1"}).status_code == 409
    assert seen == [1, 1]
