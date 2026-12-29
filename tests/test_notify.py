"""Webhook formats and delivery, against a local HTTP server."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from print_farm_os.live.notify import NotifyConfig, WebhookNotifier, render, send_test, wanted

FAILED = {
    "id": 7,
    "ts": "2026-12-10T08:00:00+00:00",
    "level": "error",
    "kind": "print.failed",
    "printer_id": 1,
    "message": "P1S-1: bracket failed (0300400C)",
    "simulated": False,
}


class _Sink(BaseHTTPRequestHandler):
    received: list[tuple[dict[str, str], bytes]] = []
    status = 204

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        _Sink.received.append((dict(self.headers.items()), self.rfile.read(length)))
        self.send_response(_Sink.status)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def sink() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _Sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Sink.received.clear()
    _Sink.status = 204
    yield f"http://127.0.0.1:{server.server_address[1]}/hook"
    server.shutdown()
    server.server_close()


def _wait(pred: Callable[[], bool], timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end and not pred():
        time.sleep(0.02)


def test_default_config_sends_warnings_and_errors_only() -> None:
    cfg = NotifyConfig(url="http://x")
    assert wanted(cfg, {"level": "error", "kind": "print.failed"})
    assert wanted(cfg, {"level": "warning", "kind": "spool.low"})
    assert not wanted(cfg, {"level": "info", "kind": "print.finished"})


def test_extra_kinds_are_sent_below_the_minimum_level() -> None:
    cfg = NotifyConfig(url="http://x", min_level="error", kinds=("print.finished", "order."))
    assert wanted(cfg, {"level": "info", "kind": "print.finished"})
    assert wanted(cfg, {"level": "info", "kind": "order.status"})
    assert not wanted(cfg, {"level": "info", "kind": "print.started"})
    assert not wanted(cfg, {"level": "warning", "kind": "spool.low"})
    assert wanted(cfg, {"level": "error", "kind": "printer.error"})
    assert wanted(NotifyConfig(url="http://x", min_level="info"), {"level": "info", "kind": "x"})


def test_json_format_is_the_event_with_its_source() -> None:
    body, headers = render("json", FAILED)
    data = json.loads(body)
    assert headers["Content-Type"] == "application/json"
    assert data["kind"] == "print.failed" and data["source"].startswith("print-farm-os ")
    assert data["simulated"] is False


def test_discord_format_is_one_embed() -> None:
    body, headers = render("discord", FAILED)
    data = json.loads(body)
    assert headers["Content-Type"] == "application/json"
    (embed,) = data["embeds"]
    assert data["username"] == "Print Farm OS"
    assert embed["title"] == "Error · print.failed"
    assert embed["description"] == "P1S-1: bracket failed (0300400C)"
    assert embed["color"] == 0xD64545 and embed["timestamp"] == FAILED["ts"]
    # Discord rejects a null timestamp: it is left out when the event has none.
    assert "timestamp" not in json.loads(render("discord", {**FAILED, "ts": None})[0])["embeds"][0]


def test_slack_format_is_text() -> None:
    data = json.loads(render("slack", {**FAILED, "level": "warning", "kind": "spool.low"})[0])
    assert data == {"text": "*Warning · spool.low*\nP1S-1: bracket failed (0300400C)"}


def test_ntfy_format_is_plain_text_with_latin1_headers() -> None:
    event = {**FAILED, "message": "Träger fehlgeschlagen ✗"}
    body, headers = render("ntfy", event)
    assert body.decode("utf-8") == "Träger fehlgeschlagen ✗"
    assert headers["Title"] == "Print Farm OS: print.failed"
    assert headers["Priority"] == "4" and headers["Tags"] == "rotating_light"
    for value in headers.values():
        value.encode("latin-1")  # urllib refuses header values outside Latin-1


@pytest.mark.parametrize("fmt", ["json", "discord", "slack", "ntfy"])
def test_simulated_events_say_so_in_every_format(fmt: str) -> None:
    body, _ = render(fmt, {**FAILED, "simulated": True})
    text = body.decode("utf-8")
    assert "(simulated)" in text or json.loads(text).get("simulated") is True


def test_notifier_filters_then_posts_in_the_configured_format(sink: str) -> None:
    cfg = NotifyConfig(url=sink, format="discord", kinds=("job.done",))
    n = WebhookNotifier(lambda: cfg, timeout=2)
    try:
        n.notify({"level": "info", "kind": "print.started", "message": "x"})
        n.notify(FAILED)
        n.notify({"level": "info", "kind": "job.done", "message": "clip: all 4 done"})
        _wait(lambda: n.sent == 2)
        assert n.sent == 2 and n.failed == 0
        titles = [json.loads(body)["embeds"][0]["title"] for _h, body in _Sink.received]
        assert titles == ["Error · print.failed", "Update · job.done"]
        assert _Sink.received[0][0]["User-Agent"].startswith("print-farm-os/")
    finally:
        n.close()


def test_config_changes_apply_to_the_next_event(sink: str) -> None:
    state: dict[str, Any] = {"cfg": NotifyConfig(url="")}
    n = WebhookNotifier(lambda: state["cfg"], timeout=2)
    try:
        n.notify(FAILED)  # no URL yet: nothing is queued
        state["cfg"] = NotifyConfig(url=sink, format="slack")
        n.notify(FAILED)
        _wait(lambda: n.sent == 1)
        assert n.sent == 1 and len(_Sink.received) == 1
        assert json.loads(_Sink.received[0][1])["text"].startswith("*Error · print.failed*")
    finally:
        n.close()


def test_unreachable_endpoint_is_counted_not_raised() -> None:
    cfg = NotifyConfig(url="http://127.0.0.1:1/hook")
    n = WebhookNotifier(lambda: cfg, timeout=1)
    try:
        n.notify({"level": "error", "kind": "x", "message": "y"})
        _wait(lambda: n.failed == 1)
        assert n.failed == 1 and n.sent == 0
    finally:
        n.close()


def test_send_test_reports_success_and_http_errors(sink: str) -> None:
    ok = send_test(NotifyConfig(url=sink, format="ntfy"), timeout=2)
    assert ok == {"ok": True, "status": 204, "error": None}
    headers, body = _Sink.received[0]
    assert headers["Title"] == "Print Farm OS: notification.test"
    assert b"Test notification" in body

    _Sink.status = 404
    bad = send_test(NotifyConfig(url=sink), timeout=2)
    assert bad["ok"] is False and bad["status"] == 404 and "404" in bad["error"]

    down = send_test(NotifyConfig(url="http://127.0.0.1:1/hook"), timeout=1)
    assert down["ok"] is False and down["status"] is None and down["error"]


class _NotHttp(BaseHTTPRequestHandler):
    def handle(self) -> None:  # answers with something that is not HTTP
        self.rfile.readline()
        self.wfile.write(b"SSH-2.0-OpenSSH_9.6\r\n")


def test_the_worker_survives_replies_and_urls_that_are_not_http(sink: str) -> None:
    server = HTTPServer(("127.0.0.1", 0), _NotHttp)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bad = f"http://127.0.0.1:{server.server_address[1]}/hook"
    state = {"cfg": NotifyConfig(url=bad)}
    n = WebhookNotifier(lambda: state["cfg"], timeout=2)
    try:
        n.notify(FAILED)
        _wait(lambda: n.failed == 1)
        state["cfg"] = NotifyConfig(url="http://127.0.0.1:1/a b")  # http.client refuses it
        n.notify(FAILED)
        _wait(lambda: n.failed == 2)
        assert n.failed == 2
        # The thread is still there for the next event.
        state["cfg"] = NotifyConfig(url=sink)
        n.notify(FAILED)
        _wait(lambda: n.sent == 1)
        assert n.sent == 1
        assert send_test(NotifyConfig(url=bad), timeout=2)["ok"] is False
        assert send_test(NotifyConfig(url="http://127.0.0.1:1/a b"), timeout=2)["ok"] is False
    finally:
        n.close()
        server.shutdown()
        server.server_close()


def test_close_returns_when_the_queue_is_full() -> None:
    gate = threading.Event()
    cfg = NotifyConfig(url="http://127.0.0.1:1/hook")

    def config() -> NotifyConfig:
        gate.wait(5)  # the worker is stuck on the first event
        return cfg

    n = WebhookNotifier(lambda: cfg, timeout=1)
    n._config = config
    while not n._queue.full():
        n._queue.put_nowait(FAILED)
    started = time.monotonic()
    closer = threading.Thread(target=n.close, daemon=True)
    closer.start()
    gate.set()
    closer.join(10)
    assert not closer.is_alive() and time.monotonic() - started < 10
