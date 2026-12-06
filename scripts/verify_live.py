#!/usr/bin/env python3
"""End-to-end live verification without an external OTLP collector.

Starts a tiny OTLP/HTTP receiver in-process, runs one collection against the
configured Vertica database, and decodes the captured protobuf requests.

Usage:
    python scripts/verify_live.py --config config/vertica-otel-local.yaml
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest

from vertica_otel.config import load_config
from vertica_otel.service import VerticaOtelService


class CaptureHandler(BaseHTTPRequestHandler):
    captures: list[tuple[str, bytes]] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.captures.append((self.path, body))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config/vertica-otel-local.yaml")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    config = load_config(Path(args.config))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), CaptureHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    config.otlp.endpoint = f"http://127.0.0.1:{port}"
    config.otlp.protocol = "http/protobuf"
    config.otlp.compression = "none"
    service = VerticaOtelService(config)
    try:
        summary = service.collect_once(export=True)
    finally:
        service.close()
        server.shutdown()
        server.server_close()

    metric_names: set[str] = set()
    log_events: list[str] = []
    for path, body in CaptureHandler.captures:
        if path.endswith("/v1/metrics"):
            request = ExportMetricsServiceRequest.FromString(body)
            for resource_metrics in request.resource_metrics:
                for scope in resource_metrics.scope_metrics:
                    metric_names.update(metric.name for metric in scope.metrics)
        elif path.endswith("/v1/logs"):
            request = ExportLogsServiceRequest.FromString(body)
            for resource_logs in request.resource_logs:
                for scope in resource_logs.scope_logs:
                    for record in scope.log_records:
                        name = record.event_name or record.body.string_value
                        log_events.append(name)

    print(
        json.dumps(
            {
                "summary": summary.as_dict(),
                "otlp_requests": len(CaptureHandler.captures),
                "metric_names": sorted(metric_names),
                "log_events": log_events[:20],
            },
            indent=2,
            default=str,
        )
    )
    return 0 if not summary.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
