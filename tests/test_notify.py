"""Webhook delivery against a local HTTP server."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from print_farm_os.live.notify import WebhookNotifier


class _Sink(BaseHTTPRequestHandler):
    received: list[dict[str, Any]] = []

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        _Sink.received.append(json.loads(self.rfile.read(length)))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def _wait(pred, timeout: float = 5.0) -> None:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end and not pred():
        time.sleep(0.02)


def test_warnings_and_errors_are_posted_info_is_not() -> None:
    server = HTTPServer(("127.0.0.1", 0), _Sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/hook"
    n = WebhookNotifier(lambda: url, timeout=2)
    try:
        _Sink.received.clear()
        n.notify({"level": "info", "kind": "print.started", "message": "x"})
        n.notify(
            {
                "level": "error",
                "kind": "print.failed",
                "message": "P1S-1: bracket failed",
                "simulated": True,
            }
        )
        n.notify({"level": "warning", "kind": "spool.low", "message": "low"})
        _wait(lambda: n.sent == 2)
        assert [e["kind"] for e in _Sink.received] == ["print.failed", "spool.low"]
        assert _Sink.received[0]["source"].startswith("print-farm-os")
        assert _Sink.received[0]["simulated"] is True
    finally:
        n.close()
        server.shutdown()


def test_unreachable_endpoint_is_counted_not_raised() -> None:
    n = WebhookNotifier(lambda: "http://127.0.0.1:1/hook", timeout=1)
    try:
        n.notify({"level": "error", "kind": "x", "message": "y"})
        _wait(lambda: n.failed == 1)
        assert n.failed == 1 and n.sent == 0
    finally:
        n.close()


def test_no_url_configured_sends_nothing() -> None:
    n = WebhookNotifier(lambda: "")
    try:
        n.notify({"level": "error", "kind": "x", "message": "y"})
        time.sleep(0.1)
        assert n.sent == 0 and n.failed == 0
    finally:
        n.close()
