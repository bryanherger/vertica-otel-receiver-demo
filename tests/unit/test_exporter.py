from __future__ import annotations

from typing import Any

import pytest

from vertica_otel.config import OtlpConfig
from vertica_otel.models import MetricPoint, Resource, TelemetryBatch
from vertica_otel.otlp.builder import build_metrics_request
from vertica_otel.otlp.exporter import ExportError, NoopExporter, OtlpGrpcExporter, OtlpHttpExporter


class FakeResponse:
    def __init__(self, status_code: int, text: str = "", headers: dict[str, str] | None = None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


def test_http_exporter_posts_protobuf(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_post(url: str, **kwargs: Any) -> FakeResponse:
        calls.append({"url": url, **kwargs})
        return FakeResponse(200)

    exporter = OtlpHttpExporter(OtlpConfig(endpoint="http://collector:4318"))
    monkeypatch.setattr(exporter.session, "post", fake_post)
    request = build_metrics_request(
        TelemetryBatch(
            metrics=[
                MetricPoint(
                    name="vertica.node.count",
                    value=1,
                    resource=Resource({"service.name": "vertica"}),
                )
            ]
        )
    )
    exporter.export_metrics(request)
    assert calls[0]["url"] == "http://collector:4318/v1/metrics"
    assert calls[0]["headers"]["Content-Type"] == "application/x-protobuf"
    assert calls[0]["data"]
    exporter.close()


def test_http_exporter_retries_server_error(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = [FakeResponse(500, "boom"), FakeResponse(200)]
    calls: list[int] = []

    def fake_post(url: str, **kwargs: Any) -> FakeResponse:
        calls.append(1)
        return responses.pop(0)

    exporter = OtlpHttpExporter(OtlpConfig(endpoint="http://collector:4318"))
    monkeypatch.setattr(exporter.session, "post", fake_post)
    monkeypatch.setattr("vertica_otel.otlp.exporter.time.sleep", lambda _: None)
    exporter.export_metrics(build_metrics_request([]))
    assert len(calls) == 2
    exporter.close()


def test_http_exporter_raises_after_client_error(monkeypatch: pytest.MonkeyPatch) -> None:
    exporter = OtlpHttpExporter(OtlpConfig(endpoint="http://collector:4318"))
    monkeypatch.setattr(exporter.session, "post", lambda *args, **kwargs: FakeResponse(400, "bad"))
    with pytest.raises(ExportError, match="HTTP 400"):
        exporter.export_metrics(build_metrics_request([]))
    exporter.close()


def test_grpc_exporter_can_be_constructed() -> None:
    exporter = OtlpGrpcExporter(
        OtlpConfig(protocol="grpc", endpoint="http://localhost:4317", insecure=True)
    )
    exporter.close()


def test_noop_exporter_records_requests() -> None:
    exporter = NoopExporter()
    request = build_metrics_request([])
    exporter.export_metrics(request)
    assert exporter.metrics_requests == [request]
    exporter.close()
