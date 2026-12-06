"""OTLP exporters.

Only OTLP is used on the wire.  That is the central design choice of this
project: once telemetry is OTLP, any compatible backend (Grafana, Datadog,
Splunk, CloudWatch through an ADOT collector, Azure Monitor, New Relic, or a
plain OpenTelemetry Collector) can consume Vertica telemetry without a
Vertica-specific integration.
"""

from __future__ import annotations

import gzip
import logging
import random
import time
from typing import Any, Protocol

import requests
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from requests import Response

from .. import __version__
from ..config import AppConfig, OtlpConfig

LOGGER = logging.getLogger(__name__)


class ExportError(RuntimeError):
    """Raised when telemetry could not be delivered."""


class Exporter(Protocol):
    def export_metrics(self, request: ExportMetricsServiceRequest) -> None: ...

    def export_logs(self, request: ExportLogsServiceRequest) -> None: ...

    def close(self) -> None: ...


class NoopExporter:
    """Exporter used by dry-run and tests; records requests in memory."""

    def __init__(self) -> None:
        self.metrics_requests: list[ExportMetricsServiceRequest] = []
        self.logs_requests: list[ExportLogsServiceRequest] = []

    def export_metrics(self, request: ExportMetricsServiceRequest) -> None:
        self.metrics_requests.append(request)

    def export_logs(self, request: ExportLogsServiceRequest) -> None:
        self.logs_requests.append(request)

    def close(self) -> None:
        return None


class OtlpHttpExporter:
    """OTLP/HTTP protobuf exporter with bounded retries."""

    def __init__(self, config: OtlpConfig, *, max_attempts: int = 3):
        if config.protocol != "http/protobuf":
            raise ExportError("OtlpHttpExporter requires otlp.protocol=http/protobuf")
        self.config = config
        self.max_attempts = max(1, max_attempts)
        self.session = requests.Session()
        self.base_url = self._base_url(config.endpoint)
        self.headers = {
            "Content-Type": "application/x-protobuf",
            "User-Agent": f"vertica-otel-receiver/{__version__}",
        }
        self.headers.update(config.resolved_headers())
        self.verify: bool | str = True
        if config.tls.ca_file:
            self.verify = config.tls.ca_file
        elif config.tls.insecure_skip_verify:
            self.verify = False
            requests.packages.urllib3.disable_warnings(  # type: ignore[attr-defined]
                requests.packages.urllib3.exceptions.InsecureRequestWarning  # type: ignore[attr-defined]
            )
        self.cert: tuple[str, str] | str | None = None
        if config.tls.cert_file and config.tls.key_file:
            self.cert = (config.tls.cert_file, config.tls.key_file)
        elif config.tls.cert_file:
            self.cert = config.tls.cert_file

    @staticmethod
    def _base_url(endpoint: str) -> str:
        base = endpoint.rstrip("/")
        for suffix in ("/v1/metrics", "/v1/logs"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
        return base

    def _post(self, path: str, payload: bytes) -> None:
        url = f"{self.base_url}{path}"
        body = payload
        headers = dict(self.headers)
        if self.config.compression == "gzip":
            body = gzip.compress(payload)
            headers["Content-Encoding"] = "gzip"
        last_error: str = "unknown error"
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.session.post(
                    url,
                    data=body,
                    headers=headers,
                    timeout=self.config.timeout,
                    verify=self.verify,
                    cert=self.cert,
                )
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_attempts:
                    time.sleep(self._backoff(attempt))
                    continue
                raise ExportError(f"OTLP HTTP export to {url} failed: {last_error}") from exc

            if 200 <= response.status_code < 300:
                LOGGER.debug("exported %d bytes to %s", len(body), url)
                return
            last_error = self._response_error(response)
            if response.status_code in {408, 425, 429, 500, 502, 503, 504} and attempt < self.max_attempts:
                time.sleep(self._retry_after(response, attempt))
                continue
            raise ExportError(f"OTLP HTTP export to {url} failed: {last_error}")
        raise ExportError(f"OTLP HTTP export to {url} failed: {last_error}")

    @staticmethod
    def _response_error(response: Response) -> str:
        text = response.text[:500].replace("\n", " ")
        return f"HTTP {response.status_code}: {text}"

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(8.0, 0.25 * (2 ** (attempt - 1))) + random.uniform(0, 0.2)

    @staticmethod
    def _retry_after(response: Response, attempt: int) -> float:
        raw = response.headers.get("Retry-After")
        if raw:
            try:
                return min(30.0, max(0.0, float(raw)))
            except ValueError:
                pass
        return OtlpHttpExporter._backoff(attempt)

    def export_metrics(self, request: ExportMetricsServiceRequest) -> None:
        self._post("/v1/metrics", request.SerializeToString())

    def export_logs(self, request: ExportLogsServiceRequest) -> None:
        self._post("/v1/logs", request.SerializeToString())

    def close(self) -> None:
        self.session.close()


class OtlpGrpcExporter:
    """OTLP/gRPC exporter.  Requires the optional ``grpcio`` dependency."""

    def __init__(self, config: OtlpConfig):
        if config.protocol != "grpc":
            raise ExportError("OtlpGrpcExporter requires otlp.protocol=grpc")
        try:
            import grpc
            from opentelemetry.proto.collector.logs.v1 import logs_service_pb2_grpc
            from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2_grpc
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise ExportError(
                "gRPC export requires grpcio; install the 'grpc' extra "
                "(pip install 'vertica-otel-receiver[grpc]')"
            ) from exc
        self._grpc = grpc
        self.config = config
        self.headers = list(config.resolved_headers().items())
        target = config.endpoint
        for prefix in ("http://", "https://"):
            if target.startswith(prefix):
                target = target[len(prefix) :]
        target = target.split("/", 1)[0]
        options = [
            ("grpc.max_send_message_length", 16 * 1024 * 1024),
            ("grpc.max_receive_message_length", 16 * 1024 * 1024),
        ]
        if config.insecure:
            self.channel = grpc.insecure_channel(target, options=options)
        else:
            credentials = grpc.ssl_channel_credentials(
                root_certificates=_read_optional(config.tls.ca_file),
                private_key=_read_optional(config.tls.key_file),
                certificate_chain=_read_optional(config.tls.cert_file),
            )
            self.channel = grpc.secure_channel(target, credentials, options=options)
        self.metrics_stub = metrics_service_pb2_grpc.MetricsServiceStub(self.channel)
        self.logs_stub = logs_service_pb2_grpc.LogsServiceStub(self.channel)
        self.compression = (
            grpc.Compression.Gzip if config.compression == "gzip" else grpc.Compression.NoCompression
        )

    def export_metrics(self, request: ExportMetricsServiceRequest) -> None:
        try:
            self.metrics_stub.Export(
                request,
                timeout=self.config.timeout,
                metadata=self.headers,
                compression=self.compression,
            )
        except self._grpc.RpcError as exc:
            raise ExportError(f"OTLP gRPC metrics export failed: {exc}") from exc

    def export_logs(self, request: ExportLogsServiceRequest) -> None:
        try:
            self.logs_stub.Export(
                request,
                timeout=self.config.timeout,
                metadata=self.headers,
                compression=self.compression,
            )
        except self._grpc.RpcError as exc:
            raise ExportError(f"OTLP gRPC logs export failed: {exc}") from exc

    def close(self) -> None:
        self.channel.close()


def _read_optional(path: str | None) -> bytes | None:
    if not path:
        return None
    with open(path, "rb") as handle:
        return handle.read()


def create_exporter(config: AppConfig) -> Exporter:
    if config.otlp.protocol == "grpc":
        return OtlpGrpcExporter(config.otlp)
    return OtlpHttpExporter(config.otlp)


def request_counts(request: Any) -> tuple[int, int]:
    """Return (resource_count, item_count) for a metrics or logs request."""

    if isinstance(request, ExportMetricsServiceRequest):
        resources = len(request.resource_metrics)
        items = sum(
            len(scope.metrics)
            for resource in request.resource_metrics
            for scope in resource.scope_metrics
        )
        return resources, items
    resources = len(request.resource_logs)
    items = sum(
        len(scope.log_records)
        for resource in request.resource_logs
        for scope in resource.scope_logs
    )
    return resources, items
