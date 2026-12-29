"""Webhook notifications: selected events are POSTed to one URL, in one of four formats.

- ``json``: the event as a JSON object (for your own scripts and automation tools);
- ``discord``: a Discord webhook message with one embed;
- ``slack``: a Slack incoming-webhook message (also accepted by Mattermost and others);
- ``ntfy``: a plain-text ntfy.sh publish, with title, priority and tags in headers.

Delivery happens on a worker thread with a short timeout and a bounded queue, so a slow or
unreachable endpoint never delays the live loop. Failures are logged, not retried forever.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import logging
import queue
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .. import __version__

log = logging.getLogger(__name__)
LEVEL_RANK = {"info": 0, "warning": 1, "error": 2}
_TITLES = {"error": "Error", "warning": "Warning", "info": "Update"}
_DISCORD_COLOURS = {"error": 0xD64545, "warning": 0xD99A1F, "info": 0x3B82F6}
_NTFY_PRIORITY = {"error": "4", "warning": "3", "info": "2"}
_NTFY_TAGS = {"error": "rotating_light", "warning": "warning", "info": "printer"}


@dataclass(frozen=True)
class NotifyConfig:
    url: str = ""
    format: str = "json"
    min_level: str = "warning"
    # Event kinds (prefixes) that are sent even when they are below ``min_level``.
    kinds: tuple[str, ...] = ()


def wanted(cfg: NotifyConfig, event: dict[str, Any]) -> bool:
    """Whether ``event`` should be delivered under ``cfg``."""
    level = LEVEL_RANK.get(str(event.get("level")), 0)
    if level >= LEVEL_RANK.get(cfg.min_level, 1):
        return True
    kind = str(event.get("kind") or "")
    return any(kind.startswith(prefix) for prefix in cfg.kinds if prefix)


def _text(event: dict[str, Any]) -> str:
    message = str(event.get("message") or "")
    # A message from the simulator must never read like one from a real printer.
    return f"{message} (simulated)" if event.get("simulated") else message


def render(fmt: str, event: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    """The request body and headers for one event in the given format."""
    level = str(event.get("level") or "info")
    kind = str(event.get("kind") or "event")
    title = f"{_TITLES.get(level, 'Update')} · {kind}"
    source = f"Print Farm OS {__version__}"
    if fmt == "discord":
        embed: dict[str, Any] = {
            "title": title,
            "description": _text(event)[:4000],
            "color": _DISCORD_COLOURS.get(level, _DISCORD_COLOURS["info"]),
            "footer": {"text": source},
        }
        if event.get("ts"):
            embed["timestamp"] = event["ts"]
        body: Any = {"username": "Print Farm OS", "embeds": [embed]}
        return json.dumps(body).encode(), {"Content-Type": "application/json"}
    if fmt == "slack":
        body = {"text": f"*{title}*\n{_text(event)}"}
        return json.dumps(body).encode(), {"Content-Type": "application/json"}
    if fmt == "ntfy":
        headers = {
            "Content-Type": "text/plain; charset=utf-8",
            # Header values must be Latin-1; the kind is ASCII, the message goes in the body.
            "Title": f"Print Farm OS: {kind}",
            "Priority": _NTFY_PRIORITY.get(level, "3"),
            "Tags": _NTFY_TAGS.get(level, "printer"),
        }
        return _text(event).encode(), headers
    return json.dumps({"source": f"print-farm-os {__version__}", **event}).encode(), {
        "Content-Type": "application/json"
    }


def deliver(cfg: NotifyConfig, event: dict[str, Any], timeout: float = 5.0) -> int:
    """POST one event now. Returns the HTTP status; raises ``OSError`` or ``ValueError``."""
    body, headers = render(cfg.format, event)
    req = urllib.request.Request(
        cfg.url,
        data=body,
        method="POST",
        headers={**headers, "User-Agent": f"print-farm-os/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()
        return int(resp.status)


# What a delivery can raise: the network, a reply that is not HTTP (BadStatusLine), and a URL
# http.client refuses (InvalidURL) are not all OSError.
DELIVERY_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, ValueError)


def _host_of(url: str) -> str:
    """The scheme and host of a webhook URL for the log. Discord and Slack webhook URLs carry
    their secret token in the path, so the path is never logged."""
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.hostname or '?'}"


def send_test(cfg: NotifyConfig, timeout: float = 5.0) -> dict[str, Any]:
    """Deliver one clearly-marked test message and report how it went."""
    event = {
        "id": None,
        "ts": None,
        "level": "info",
        "kind": "notification.test",
        "printer_id": None,
        "message": "Test notification from Print Farm OS. Notifications are set up correctly.",
        "simulated": False,
    }
    try:
        status = deliver(cfg, event, timeout)
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "error": f"HTTP {exc.code} {exc.reason}"}
    except DELIVERY_ERRORS as exc:
        reason = getattr(exc, "reason", None) or exc
        return {"ok": False, "status": None, "error": str(reason) or type(exc).__name__}
    return {"ok": True, "status": status, "error": None}


class WebhookNotifier:
    def __init__(self, config: Callable[[], NotifyConfig], timeout: float = 5.0) -> None:
        self._config = config
        self._timeout = timeout
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=200)
        self._thread = threading.Thread(target=self._run, name="webhook", daemon=True)
        self._thread.start()
        self.sent = 0
        self.failed = 0

    def notify(self, event: dict[str, Any]) -> None:
        cfg = self._config()
        if not cfg.url or not wanted(cfg, event):
            return
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            log.warning("webhook queue full; dropping event %s", event.get("kind"))

    def close(self) -> None:
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            # Shutting down with a full queue: what is waiting is dropped, not delivered.
            with contextlib.suppress(queue.Empty):
                while True:
                    self._queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(None)
        self._thread.join(timeout=self._timeout + 1)

    def _run(self) -> None:
        while (event := self._queue.get()) is not None:
            cfg = self._config()
            if not cfg.url:
                continue
            try:
                deliver(cfg, event, self._timeout)
                self.sent += 1
            except DELIVERY_ERRORS as exc:
                self.failed += 1
                log.warning("webhook delivery to %s failed: %s", _host_of(cfg.url), exc)
            except Exception:
                # Whatever a server or a URL does, the thread that delivers must outlive it.
                self.failed += 1
                log.exception("webhook delivery to %s failed", _host_of(cfg.url))
