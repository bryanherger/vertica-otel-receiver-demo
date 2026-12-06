"""Build OTLP protobuf requests from the receiver's internal data model."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import (
    AnyValue,
    ArrayValue,
    InstrumentationScope,
    KeyValue,
    KeyValueList,
)
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord, ResourceLogs, ScopeLogs
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AggregationTemporality,
    Gauge,
    Histogram,
    HistogramDataPoint,
    Metric,
    NumberDataPoint,
    ResourceMetrics,
    ScopeMetrics,
    Sum,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource as ProtoResource

from .. import __version__
from ..models import HistogramValue, LogEvent, MetricPoint, Resource, TelemetryBatch


def _any_value(value: Any) -> AnyValue:
    if isinstance(value, bool):
        return AnyValue(bool_value=value)
    if isinstance(value, int):
        return AnyValue(int_value=value)
    if isinstance(value, float):
        return AnyValue(double_value=value)
    if isinstance(value, bytes):
        return AnyValue(bytes_value=value)
    if isinstance(value, (list, tuple)):
        return AnyValue(
            array_value=ArrayValue(values=[_any_value(item) for item in value])
        )
    if isinstance(value, dict):
        return AnyValue(
            kvlist_value=KeyValueList(
                values=[_key_value(str(key), item) for key, item in value.items()]
            )
        )
    return AnyValue(string_value=str(value))


def _key_value(key: str, value: Any) -> KeyValue:
    return KeyValue(key=key, value=_any_value(value))


def _attributes(attributes: dict[str, Any]) -> list[KeyValue]:
    return [_key_value(key, attributes[key]) for key in sorted(attributes)]


def _proto_resource(resource: Resource) -> ProtoResource:
    return ProtoResource(attributes=_attributes(dict(resource.attributes)))


def _scope() -> InstrumentationScope:
    return InstrumentationScope(name="vertica-otel-receiver", version=__version__)


def _metric_key(point: MetricPoint) -> tuple[Any, ...]:
    return (
        point.name,
        point.unit,
        point.description,
        point.kind,
        point.is_monotonic,
        point.aggregation_temporality,
    )


def _number_point(point: MetricPoint) -> NumberDataPoint:
    timestamp = point.timestamp_ns or time.time_ns()
    value = point.value
    if isinstance(value, HistogramValue):
        raise TypeError("histogram point passed to _number_point")
    result = NumberDataPoint(
        attributes=_attributes(point.attributes),
        time_unix_nano=timestamp,
    )
    if point.start_time_ns is not None:
        result.start_time_unix_nano = point.start_time_ns
    result.as_double = float(value)
    return result


def _histogram_point(point: MetricPoint) -> HistogramDataPoint:
    value = point.value
    if not isinstance(value, HistogramValue):
        raise TypeError("non-histogram point passed to _histogram_point")
    result = HistogramDataPoint(
        attributes=_attributes(point.attributes),
        time_unix_nano=point.timestamp_ns or time.time_ns(),
        count=value.count,
        sum=value.sum,
        bucket_counts=list(value.bucket_counts),
        explicit_bounds=list(value.explicit_bounds),
    )
    if point.start_time_ns is not None:
        result.start_time_unix_nano = point.start_time_ns
    if value.min is not None:
        result.min = value.min
    if value.max is not None:
        result.max = value.max
    return result


def _proto_metric(points: list[MetricPoint]) -> Metric:
    first = points[0]
    metric = Metric(name=first.name, description=first.description, unit=first.unit)
    if first.kind == "histogram":
        metric.histogram.CopyFrom(
            Histogram(
                data_points=[_histogram_point(point) for point in points],
                aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE
                if first.aggregation_temporality == "cumulative"
                else AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
            )
        )
    elif first.kind == "sum":
        metric.sum.CopyFrom(
            Sum(
                data_points=[_number_point(point) for point in points],
                aggregation_temporality=AggregationTemporality.AGGREGATION_TEMPORALITY_CUMULATIVE
                if first.aggregation_temporality == "cumulative"
                else AggregationTemporality.AGGREGATION_TEMPORALITY_DELTA,
                is_monotonic=first.is_monotonic,
            )
        )
    else:
        metric.gauge.CopyFrom(Gauge(data_points=[_number_point(point) for point in points]))
    return metric


def build_metrics_request(batch: TelemetryBatch | Iterable[MetricPoint]) -> ExportMetricsServiceRequest:
    """Group metric points by resource and metric identity into OTLP."""

    points = batch.metrics if isinstance(batch, TelemetryBatch) else list(batch)
    by_resource: dict[tuple[Any, ...], tuple[Resource, list[MetricPoint]]] = {}
    for point in points:
        key = point.resource.key()
        if key not in by_resource:
            by_resource[key] = (point.resource, [])
        by_resource[key][1].append(point)

    resource_metrics: list[ResourceMetrics] = []
    for resource, resource_points in by_resource.values():
        by_metric: dict[tuple[Any, ...], list[MetricPoint]] = defaultdict(list)
        for point in resource_points:
            by_metric[_metric_key(point)].append(point)
        metrics = [_proto_metric(group) for group in by_metric.values()]
        resource_metrics.append(
            ResourceMetrics(
                resource=_proto_resource(resource),
                scope_metrics=[ScopeMetrics(scope=_scope(), metrics=metrics)],
            )
        )
    return ExportMetricsServiceRequest(resource_metrics=resource_metrics)


def build_logs_request(batch: TelemetryBatch | Iterable[LogEvent]) -> ExportLogsServiceRequest:
    """Group log events by resource into OTLP."""

    events = batch.logs if isinstance(batch, TelemetryBatch) else list(batch)
    by_resource: dict[tuple[Any, ...], tuple[Resource, list[LogEvent]]] = {}
    for event in events:
        key = event.resource.key()
        if key not in by_resource:
            by_resource[key] = (event.resource, [])
        by_resource[key][1].append(event)

    resource_logs: list[ResourceLogs] = []
    for resource, resource_events in by_resource.values():
        records: list[LogRecord] = []
        for event in resource_events:
            record = LogRecord(
                time_unix_nano=event.timestamp_ns or time.time_ns(),
                observed_time_unix_nano=event.observed_timestamp_ns
                or event.timestamp_ns
                or time.time_ns(),
                severity_number=event.severity_number,
                severity_text=event.severity_text,
                body=AnyValue(string_value=event.body),
                attributes=_attributes(event.attributes),
            )
            if event.event_name:
                record.event_name = event.event_name
            records.append(record)
        resource_logs.append(
            ResourceLogs(
                resource=_proto_resource(resource),
                scope_logs=[ScopeLogs(scope=_scope(), log_records=records)],
            )
        )
    return ExportLogsServiceRequest(resource_logs=resource_logs)


def message_to_dict(message: Any) -> dict[str, Any]:
    """Convert a protobuf message to a JSON-safe dictionary."""

    return MessageToDict(message, preserving_proto_field_name=True)
