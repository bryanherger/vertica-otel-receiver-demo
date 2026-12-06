from __future__ import annotations

import json
import socket
import urllib.request

from vertica_otel.health import HealthServer
from vertica_otel.selfmetrics import SelfMetrics


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_health_endpoints() -> None:
    port = _free_port()
    metrics = SelfMetrics()
    server = HealthServer(
        "127.0.0.1",
        port,
        lambda: (True, {"ready": True}),
        metrics,
    )
    server.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as response:
            payload = json.loads(response.read())
            assert payload["status"] == "ok"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=2) as response:
            payload = json.loads(response.read())
            assert payload["ready"] is True
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=2) as response:
            text = response.read().decode()
            assert "vertica_otel_build_info" in text
    finally:
        server.stop()
