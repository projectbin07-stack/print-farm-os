"""``GET /api/v1/printers/{id}/diagnostics``: the redacted snapshot behind "Download diagnostics"."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from print_farm_os import __version__
from print_farm_os.api.app import create_app
from print_farm_os.config import Settings
from print_farm_os.diagnostics.redact import RedactionError, Redactor
from print_farm_os.diagnostics.snapshot import printer_snapshot
from print_farm_os.live.bambu import protocol
from print_farm_os.secrets import MemorySecretStore
from print_farm_os.sim import SimFarm, SimPrint, SimPrinter

SERIAL = "01P00SIM0000055"
CODE = "s3cr3tC0de"
HOST = "192.168.1.20"
PRINT_NAME = "Customer Bracket v2"
PRINTER = {
    "name": "Rack 2 left",
    "model_key": "p1s",
    "connection_kind": "bambu-lan",
    "host": HOST,
    "serial": SERIAL,
    "access_code": CODE,
    "ams_units": 1,
}


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        Settings(data_dir=tmp_path, secret_backend="memory", connect_printers=False),
        secrets=MemorySecretStore(),
    )
    with TestClient(app) as c:
        yield c


def test_unknown_printer_is_404(client: TestClient) -> None:
    r = client.get("/api/v1/printers/999/diagnostics")
    assert r.status_code == 404 and "999" in r.json()["detail"]


def test_a_printer_without_a_connection_still_answers(client: TestClient) -> None:
    pid = client.post("/api/v1/printers", json=PRINTER).json()["id"]
    r = client.get(f"/api/v1/printers/{pid}/diagnostics")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) >= {
        "generated_at",
        "version",
        "printer",
        "status",
        "connection",
        "raw",
        "field_coverage",
    }
    assert body["version"] == __version__
    assert body["printer"] == {
        "id": pid,
        "name": "name-1",
        "model_key": "p1s",
        "connection_kind": "bambu-lan",
    }
    assert body["raw"] is None and body["field_coverage"] is None
    assert body["status"]["link"] == "disabled"
    assert body["connection"] == {
        "link": "disabled",
        "link_detail": "printer connections are off (--no-connect)",
        "signing_required": None,
        "certificate_pinned": False,
        "last_message_age_s": None,
        "messages_received": 0,
        "full_reports": 0,
        "simulated": False,
    }
    for secret in (SERIAL, CODE, HOST, "Rack 2"):
        assert secret not in r.text, secret
    kept = client.get(f"/api/v1/printers/{pid}/diagnostics", params={"keep_names": "true"})
    assert kept.json()["printer"]["name"] == "Rack 2 left"
    assert SERIAL not in kept.text and CODE not in kept.text and HOST not in kept.text


def test_a_manual_printer_has_nothing_to_hide_or_show(client: TestClient) -> None:
    body = {"name": "Old Ender", "model_key": "p1s", "connection_kind": "manual"}
    pid = client.post("/api/v1/printers", json=body).json()["id"]
    r = client.get(f"/api/v1/printers/{pid}/diagnostics")
    assert r.status_code == 200
    assert r.json()["raw"] is None and r.json()["connection"]["link"] == "disabled"


async def test_a_live_printer_snapshot_is_redacted(tmp_path: Path) -> None:
    sim = SimPrinter(serial=SERIAL, model="p1s", access_code=CODE, seed=1)
    (tmp_path / "sim").mkdir()
    farm = SimFarm([sim], speed=600, tick_s=0.05, cert_dir=tmp_path / "sim")
    await farm.start()
    sim.start_print(SimPrint(PRINT_NAME, minutes=30, layers=120, grams=40), tray=(0, 2))
    app = create_app(
        Settings(data_dir=tmp_path / "data", secret_backend="memory"), secrets=MemorySecretStore()
    )
    transport = httpx.ASGITransport(app=app)
    body: dict[str, Any] = {}
    text = ""
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as c,
        ):
            printer = {**PRINTER, "host": "127.0.0.1", "port": farm.handles[SERIAL].port}
            created = await c.post("/api/v1/printers", json=printer)
            assert created.status_code == 201, created.text
            url = f"/api/v1/printers/{created.json()['id']}/diagnostics"
            for _ in range(200):
                r = await c.get(url)
                assert r.status_code == 200, r.text
                body, text = r.json(), r.text
                if (
                    body["raw"]
                    and body["status"]["task_name"]
                    and body["connection"]["full_reports"]
                ):
                    break
                await asyncio.sleep(0.05)
    finally:
        await farm.stop()

    connection = body["connection"]
    assert connection["link"] == "online" and connection["simulated"] is True
    assert connection["certificate_pinned"] is True and connection["signing_required"] is False
    assert connection["messages_received"] >= 1 and connection["full_reports"] >= 1
    assert 0 <= connection["last_message_age_s"] < 5
    # The raw report is there for diagnosis, with the name of the print replaced consistently.
    raw = body["raw"]["print"]
    assert raw["gcode_state"] in ("PREPARE", "RUNNING") and raw["simulated"] is True
    assert raw["subtask_name"].startswith("name-")
    assert body["status"]["task_name"] == raw["subtask_name"]
    assert raw["ams"]["ams"][0]["tray"][2]["tray_type"] == "PETG"
    assert body["status"]["ams"][0]["trays"][2]["color_hex"] == "#0A6CFF"
    coverage = body["field_coverage"]
    assert coverage["missing_core"] == [] and coverage["not_understood"] == []
    rows = {row["path"]: row for row in coverage["fields"]}
    assert (
        rows["print.gcode_state"]["present"]
        and rows["print.subtask_name"]["sample"] == "(withheld)"
    )
    for secret in (SERIAL, CODE, "127.0.0.1", PRINT_NAME, "Bracket", "Rack 2"):
        assert secret.lower() not in text.lower(), secret


class FakeConnection:
    """A connection whose last report holds what a real printer may send and the app must hide."""

    messages_received = 3
    full_reports = 1

    def raw_state(self) -> dict[str, Any]:
        state = SimPrinter(serial=SERIAL, model="a1", seed=2).full_report()
        state["print"].update(
            {
                "subtask_name": PRINT_NAME,
                "net": {"info": [{"ip": 3232235796, "mask": 4294967040}]},
                "ipcam": {"rtsp_url": f"rtsps://{HOST}/streaming/live/1"},
                "upgrade_state": {"sn": SERIAL, "ota_new_version_number": "01.07.00.00"},
                "note": f"access code {CODE}",
            }
        )
        del state["print"]["simulated"]
        return state

    def last_message_age_s(self) -> float:
        return 1.234


def test_snapshot_of_a_report_with_identifying_fields() -> None:
    conn = FakeConnection()
    state = protocol.merge({}, conn.raw_state())
    now = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    status = protocol.to_status(4, state, now=now)
    out = printer_snapshot(
        printer={"id": 4, "name": "Bench A1", "model_key": "a1", "connection_kind": "bambu-lan"},
        status=status,
        connection=conn,
        signing_required=None,
        certificate_pinned=True,
        redactor=Redactor(serial=SERIAL, host=HOST, secrets=[CODE]),
        now=now,
    )
    assert out["generated_at"] == "2026-12-10T09:00:00+00:00"
    assert out["connection"]["last_message_age_s"] == 1.2
    assert out["connection"]["messages_received"] == 3 and out["connection"]["simulated"] is False
    p = out["raw"]["print"]
    assert p["net"]["info"][0]["ip"] == 0 and p["ipcam"]["rtsp_url"] == "rtsps://url-1"
    assert p["upgrade_state"] == {"sn": "SERIAL-REDACTED", "ota_new_version_number": "01.07.00.00"}
    assert p["note"] == "access code REDACTED"
    assert out["status"]["task_name"] == p["subtask_name"] != PRINT_NAME
    text = str(out)
    for secret in (SERIAL, CODE, HOST, PRINT_NAME, "Bench"):
        assert secret not in text, secret


def test_snapshot_refuses_rather_than_leaks() -> None:
    class Blind(Redactor):
        """A redactor whose rules all fail, leaving only the final check."""

        def payload(self, obj: Any) -> Any:
            return obj

        def scrub(self, obj: Any) -> Any:
            return obj

    with pytest.raises(RedactionError, match="serial"):
        printer_snapshot(
            printer={"id": 1, "name": "x", "model_key": "a1", "connection_kind": "bambu-lan"},
            status=None,
            connection=FakeConnection(),
            signing_required=None,
            certificate_pinned=False,
            redactor=Blind(serial=SERIAL, host=HOST, secrets=[CODE]),
        )
