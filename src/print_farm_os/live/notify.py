"""Webhook notifications: warning and error events are POSTed as JSON to the configured URL.

Delivery happens on a worker thread with a short timeout and a bounded queue, so a slow or
unreachable endpoint never delays the live loop. Failures are logged, not retried forever.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .. import __version__

log = logging.getLogger(__name__)
LEVELS = ("warning", "error")


class WebhookNotifier:
    def __init__(self, url_provider: Callable[[], str], timeout: float = 5.0) -> None:
        self._url = url_provider
        self._timeout = timeout
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=200)
        self._thread = threading.Thread(target=self._run, name="webhook", daemon=True)
        self._thread.start()
        self.sent = 0
        self.failed = 0

    def notify(self, event: dict[str, Any]) -> None:
        if event.get("level") not in LEVELS:
            return
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            log.warning("webhook queue full; dropping event %s", event.get("kind"))

    def close(self) -> None:
        self._queue.put(None)
        self._thread.join(timeout=self._timeout + 1)

    def _run(self) -> None:
        while (event := self._queue.get()) is not None:
            url = self._url()
            if not url:
                continue
            body = json.dumps({"source": f"print-farm-os {__version__}", **event}).encode()
            req = urllib.request.Request(
                url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": f"print-farm-os/{__version__}",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    resp.read()
                self.sent += 1
            except (urllib.error.URLError, OSError, ValueError) as exc:
                self.failed += 1
                log.warning("webhook delivery to %s failed: %s", url.split("?")[0], exc)
