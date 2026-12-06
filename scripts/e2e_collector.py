#!/usr/bin/env python3
"""End-to-end test: receiver -> real OpenTelemetry Collector -> upstream OTLP sink.

This is the test to run when you want proof that the receiver produces valid
OTLP data and that a Collector can decode it and hand it off to another
consumer.  It does not require any vendor account or a pre-installed Collector:
pass the path to an ``otelcol`` or ``otelcol-contrib`` binary.

The script:

1. Starts a local OTLP/HTTP sink (the "upstream consumer").
2. Starts a real Collector with an ``otlp`` receiver, ``debug`` exporter, and
   ``otlphttp`` exporter pointing at the sink.
3. Runs one receiver collection with its OTLP endpoint pointed at the Collector.
4. Decodes the payloads the Collector forwarded to the sink and validates the
   Vertica resource and metric names.

Example:
    python scripts/e2e_collector.py \
        --config config/vertica-otel-local.yaml \
        --otelcol /path/to/otelcol

Exit code 0 means the Collector accepted the data and forwarded a valid OTLP
request to the upstream sink.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest

from vertica_otel.config import load_config
from vertica_otel.service import VerticaOtelService


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class UpstreamSink:
    def __init__(self, port: int):
        self.port = port
        self.requests: list[tuple[str, dict[str, str], bytes]] = []
        sink = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length)
                sink.requests.append((self.path, dict(self.headers.items()), body))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def wait_for_path(self, suffix: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(path.endswith(suffix) for path, _, _ in self.requests):
                return True
            time.sleep(0.1)
        return False

    def wait_for_metrics(self, timeout: float) -> bool:
        return self.wait_for_path("/v1/metrics", timeout)


def collector_config(http_port: int, grpc_port: int, upstream_port: int) -> str:
    return f"""receivers:
  otlp:
    protocols:
      http:
        endpoint: 127.0.0.1:{http_port}
      grpc:
        endpoint: 127.0.0.1:{grpc_port}
exporters:
  debug:
    verbosity: normal
  otlphttp/upstream:
    endpoint: http://127.0.0.1:{upstream_port}
    encoding: proto
service:
  telemetry:
    metrics:
      level: none
  pipelines:
    metrics:
      receivers: [otlp]
      exporters: [debug, otlphttp/upstream]
    logs:
      receivers: [otlp]
      exporters: [debug, otlphttp/upstream]
"""


def wait_for_port(port: int, timeout: float, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Collector exited early with code {process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"Collector did not listen on 127.0.0.1:{port} within {timeout}s")


def decode_body(headers: dict[str, str], body: bytes) -> bytes:
    if headers.get("Content-Encoding", "").lower() == "gzip":
        return gzip.decompress(body)
    return body


def validate_metrics_request(body: bytes) -> dict[str, Any]:
    request = ExportMetricsServiceRequest.FromString(body)
    resources: list[dict[str, Any]] = []
    metric_names: set[str] = set()
    vertica_resource: dict[str, Any] | None = None
    for resource_metrics in request.resource_metrics:
        attrs = {
            item.key: _any_value_to_python(item.value)
            for item in resource_metrics.resource.attributes
        }
        resources.append(attrs)
        if attrs.get("db.system") == "vertica":
            vertica_resource = attrs
        for scope in resource_metrics.scope_metrics:
            metric_names.update(metric.name for metric in scope.metrics)
    if vertica_resource is None:
        raise AssertionError("forwarded metrics did not contain db.system=vertica")
    required = {"vertica.node.up", "vertica.node.count"}
    missing = required - metric_names
    if missing:
        raise AssertionError(f"forwarded metrics missing expected names: {sorted(missing)}")
    if len(resources) < 1:
        raise AssertionError("forwarded metrics had no resources")
    return {
        "resources": resources,
        "metric_names": sorted(metric_names),
        "vertica_resource": vertica_resource,
    }


def validate_logs_request(body: bytes) -> dict[str, Any]:
    request = ExportLogsServiceRequest.FromString(body)
    records: list[dict[str, Any]] = []
    for resource_logs in request.resource_logs:
        attrs = {
            item.key: _any_value_to_python(item.value)
            for item in resource_logs.resource.attributes
        }
        for scope in resource_logs.scope_logs:
            for record in scope.log_records:
                records.append(
                    {
                        "resource": attrs,
                        "body": _any_value_to_python(record.body),
                        "severity_text": record.severity_text,
                        "event_name": record.event_name,
                    }
                )
    if not records:
        raise AssertionError("forwarded logs request had no records")
    return {"records": records}


def _any_value_to_python(value: Any) -> Any:
    kind = value.WhichOneof("value")
    if kind is None:
        return None
    return getattr(value, kind)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config/vertica-otel-local.yaml")
    parser.add_argument(
        "--otelcol",
        default=os.environ.get("OTELCOL_BIN", ""),
        help="Path to an otelcol or otelcol-contrib binary (or set OTELCOL_BIN)",
    )
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()
    if not args.otelcol:
        print("error: --otelcol is required (or set OTELCOL_BIN)", file=sys.stderr)
        return 2
    otelcol = Path(args.otelcol).expanduser()
    if not otelcol.exists():
        print(f"error: Collector binary not found: {otelcol}", file=sys.stderr)
        return 2

    config = load_config(args.config)
    upstream_port = free_port()
    collector_http_port = free_port()
    collector_grpc_port = free_port()
    sink = UpstreamSink(upstream_port)
    sink.start()

    with tempfile.TemporaryDirectory(prefix="vertica-otel-e2e-") as temp_dir:
        collector_config_path = Path(temp_dir) / "collector.yaml"
        collector_log_path = Path(temp_dir) / "collector.log"
        collector_config_path.write_text(
            collector_config(collector_http_port, collector_grpc_port, upstream_port),
            encoding="utf-8",
        )
        log_handle = collector_log_path.open("w", encoding="utf-8")
        process = subprocess.Popen(
            [str(otelcol), "--config", str(collector_config_path)],
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            wait_for_port(collector_http_port, 20, process)
            config.otlp.endpoint = f"http://127.0.0.1:{collector_http_port}"
            config.otlp.protocol = "http/protobuf"
            config.otlp.compression = "none"
            service = VerticaOtelService(config)
            try:
                summary = service.collect_once(export=True)
            finally:
                service.close()

            if summary.errors:
                raise RuntimeError("receiver collection/export errors: " + "; ".join(summary.errors))
            if not sink.wait_for_metrics(args.timeout):
                raise RuntimeError("Collector did not forward a metrics request to the upstream sink")
            if summary.logs and not sink.wait_for_path("/v1/logs", 15.0):
                raise RuntimeError("Collector did not forward a logs request to the upstream sink")

            payloads = []
            metrics_payloads = 0
            for path, headers, body in sink.requests:
                decoded = decode_body(headers, body)
                if path.endswith("/v1/metrics"):
                    metrics_payloads += 1
                    payloads.append(
                        {"path": path, **validate_metrics_request(decoded)}
                    )
                elif path.endswith("/v1/logs"):
                    payloads.append({"path": path, **validate_logs_request(decoded)})

            if metrics_payloads == 0:
                raise RuntimeError("no metrics payloads reached the upstream sink")

            # The Collector's debug exporter should have decoded the data
            # without an error.  Look for a metric name in its output.
            log_text = collector_log_path.read_text(encoding="utf-8", errors="replace")
            if "vertica.node.up" not in log_text:
                raise RuntimeError(
                    "Collector debug output did not contain Vertica metrics; see " + str(collector_log_path)
                )

            print(
                json.dumps(
                    {
                        "ok": True,
                        "collector": str(otelcol),
                        "collector_http_port": collector_http_port,
                        "upstream_port": upstream_port,
                        "receiver_summary": summary.as_dict(),
                        "upstream_requests": [
                            {
                                "path": path,
                                "content_type": headers.get("Content-Type", ""),
                                "content_encoding": headers.get("Content-Encoding", ""),
                                "bytes": len(body),
                            }
                            for path, headers, body in sink.requests
                        ],
                        "validated": payloads,
                    },
                    indent=2,
                    default=str,
                )
            )
            return 0
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            log_handle.close()
            sink.stop()


if __name__ == "__main__":
    raise SystemExit(main())
