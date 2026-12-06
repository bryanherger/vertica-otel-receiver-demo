from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from vertica_otel.collectors.base import CollectorContext
from vertica_otel.collectors.prometheus import PrometheusCollector
from vertica_otel.config import (
    AppConfig,
    MetricsEndpointConfig,
    PrometheusCollectorConfig,
)
from vertica_otel.models import Resource
from vertica_otel.selfmetrics import SelfMetrics

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ROOT = Path(__file__).resolve().parents[2]


class Handler(BaseHTTPRequestHandler):
    body = (FIXTURES / "prometheus_metrics.txt").read_bytes()

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):  # noqa: ANN002
        return


def test_prometheus_collector_fetches_and_maps() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        config = AppConfig()
        config.source_path = ROOT / "config" / "test.yaml"
        context = CollectorContext(
            config=config,
            client=None,  # type: ignore[arg-type]
            base_resource=Resource({"service.name": "vertica"}),
            self_metrics=SelfMetrics(),
        )
        collector = PrometheusCollector(
            PrometheusCollectorConfig(
                metric_mapping=str(ROOT / "metadata" / "metrics.yaml"),
                max_series=1000,
                exclude_metrics=["vertica_custom_metric"],
            ),
            MetricsEndpointConfig(
                enabled=True,
                url=f"http://127.0.0.1:{port}/v1/metrics",
                auth_type="none",
                verify_tls=False,
            ),
        )
        result = collector.collect(context)
        assert result.stats["samples"] > 0
        assert any(point.name == "vertica.resource_pool.memory.usage" for point in result.metrics)
        assert any(point.name == "vertica.query.duration" for point in result.metrics)
        assert not any(point.name == "vertica.custom.metric" for point in result.metrics)
        collector.close()
    finally:
        server.shutdown()
        server.server_close()
