"""Health and self-metrics HTTP server."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import __version__
from .selfmetrics import SelfMetrics

LOGGER = logging.getLogger(__name__)


class _Handler(BaseHTTPRequestHandler):
    server: Any

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        self._send(
            status,
            json.dumps(payload, indent=2, default=str).encode("utf-8"),
            "application/json",
        )

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self._json(HTTPStatus.OK, {"status": "ok", "version": __version__})
            return
        if path == "/readyz":
            ready, details = self.server.ready_callback()
            self._json(HTTPStatus.OK if ready else HTTPStatus.SERVICE_UNAVAILABLE, details)
            return
        if path == "/metrics":
            body = self.server.metrics.render().encode("utf-8")
            self._send(HTTPStatus.OK, body, "text/plain; version=0.0.4; charset=utf-8")
            return
        if path == "/":
            self._json(
                HTTPStatus.OK,
                {
                    "service": "vertica-otel-receiver",
                    "version": __version__,
                    "endpoints": ["/healthz", "/readyz", "/metrics"],
                },
            )
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def log_message(self, fmt: str, *args: Any) -> None:
        LOGGER.debug("health server: " + fmt, *args)


class HealthServer:
    def __init__(
        self,
        host: str,
        port: int,
        ready_callback: Callable[[], tuple[bool, dict[str, Any]]],
        metrics: SelfMetrics,
    ) -> None:
        self.host = host
        self.port = port
        self.ready_callback = ready_callback
        self.metrics = metrics
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        try:
            self.httpd = ThreadingHTTPServer((self.host, self.port), _Handler)
        except OSError as exc:
            LOGGER.error("cannot start health server on %s:%s: %s", self.host, self.port, exc)
            self.httpd = None
            return
        self.httpd.ready_callback = self.ready_callback  # type: ignore[attr-defined]
        self.httpd.metrics = self.metrics  # type: ignore[attr-defined]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, name="vertica-otel-health", daemon=True
        )
        self.thread.start()
        LOGGER.info("health server listening on http://%s:%s", self.host, self.port)

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=5)
            self.thread = None
