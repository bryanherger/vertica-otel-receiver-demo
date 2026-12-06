from __future__ import annotations

from vertica_otel.models import HistogramValue, LogEvent, MetricPoint, Resource, TelemetryBatch
from vertica_otel.otlp.builder import build_logs_request, build_metrics_request, message_to_dict


def _resource() -> Resource:
    return Resource({"service.name": "vertica", "db.system": "vertica", "host.name": "n1"})


def test_build_metrics_request_groups_and_encodes() -> None:
    resource = _resource()
    batch = TelemetryBatch(
        metrics=[
            MetricPoint(
                name="vertica.query.count",
                value=3,
                unit="{query}",
                description="queries",
                attributes={"vertica.query.user": "alice"},
                resource=resource,
                kind="sum",
                is_monotonic=True,
                aggregation_temporality="delta",
            ),
            MetricPoint(
                name="vertica.query.count",
                value=4,
                unit="{query}",
                description="queries",
                attributes={"vertica.query.user": "bob"},
                resource=resource,
                kind="sum",
                is_monotonic=True,
                aggregation_temporality="delta",
            ),
            MetricPoint(
                name="system.memory.usage",
                value=123.0,
                unit="By",
                resource=resource,
            ),
            MetricPoint(
                name="vertica.query.duration",
                value=HistogramValue(
                    count=2,
                    sum=0.3,
                    bucket_counts=(1, 1),
                    explicit_bounds=(0.1,),
                ),
                unit="s",
                resource=resource,
                kind="histogram",
                aggregation_temporality="delta",
            ),
        ]
    )
    request = build_metrics_request(batch)
    assert len(request.resource_metrics) == 1
    metrics = request.resource_metrics[0].scope_metrics[0].metrics
    assert len(metrics) == 3
    count = next(metric for metric in metrics if metric.name == "vertica.query.count")
    assert len(count.sum.data_points) == 2
    assert count.sum.is_monotonic is True
    # Delta is the explicit choice for query counts.
    from opentelemetry.proto.metrics.v1.metrics_pb2 import AggregationTemporality

    assert count.sum.aggregation_temporality == AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA
    histogram = next(metric for metric in metrics if metric.name == "vertica.query.duration")
    assert histogram.histogram.data_points[0].count == 2
    assert list(histogram.histogram.data_points[0].bucket_counts) == [1, 1]
    assert message_to_dict(request)["resource_metrics"]


def test_build_logs_request_encodes_event_name() -> None:
    event = LogEvent(
        body="Long-running query",
        resource=_resource(),
        timestamp_ns=123456789,
        severity_text="WARN",
        severity_number=13,
        attributes={"event.name": "vertica.query.long_running"},
        event_name="vertica.query.long_running",
    )
    request = build_logs_request([event])
    record = request.resource_logs[0].scope_logs[0].log_records[0]
    assert record.body.string_value == "Long-running query"
    assert record.severity_text == "WARN"
    assert record.severity_number == 13
    assert record.event_name == "vertica.query.long_running"
    assert record.time_unix_nano == 123456789
