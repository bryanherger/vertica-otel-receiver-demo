"""Small, dependency-light telemetry data model used by collectors and exporters."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any


def _attribute_key(value: Any) -> str:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_attribute_key(item) for item in value) + "]"
    if isinstance(value, Mapping):
        return "{" + ",".join(f"{key}={_attribute_key(item)}" for key, item in value.items()) + "}"
    return repr(value)


@dataclass(frozen=True)
class Resource:
    """An OpenTelemetry resource: attributes that describe the telemetry source."""

    attributes: Mapping[str, Any] = field(default_factory=dict)

    def key(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((key, _attribute_key(value)) for key, value in self.attributes.items()))

    def merged(self, extra: Mapping[str, Any]) -> Resource:
        attributes = dict(self.attributes)
        attributes.update(extra)
        return Resource(attributes)


EMPTY_RESOURCE = Resource({})


@dataclass(frozen=True)
class HistogramValue:
    """A pre-aggregated histogram value."""

    count: int
    sum: float
    bucket_counts: tuple[int, ...]
    explicit_bounds: tuple[float, ...]
    min: float | None = None
    max: float | None = None


@dataclass
class MetricPoint:
    """One metric data point, ready to be placed into OTLP."""

    name: str
    value: float | int | HistogramValue
    unit: str = "1"
    description: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)
    resource: Resource = EMPTY_RESOURCE
    kind: str = "gauge"  # gauge | sum | histogram
    is_monotonic: bool = False
    aggregation_temporality: str = "cumulative"  # cumulative | delta
    timestamp_ns: int = field(default_factory=time.time_ns)
    start_time_ns: int | None = None


@dataclass
class LogEvent:
    """One OTLP log record, optionally carrying an event name."""

    body: str
    resource: Resource = EMPTY_RESOURCE
    timestamp_ns: int = field(default_factory=time.time_ns)
    observed_timestamp_ns: int | None = None
    severity_text: str = "INFO"
    severity_number: int = 9
    attributes: dict[str, Any] = field(default_factory=dict)
    event_name: str | None = None


@dataclass
class TelemetryBatch:
    metrics: list[MetricPoint] = field(default_factory=list)
    logs: list[LogEvent] = field(default_factory=list)

    def add_metric(self, point: MetricPoint) -> None:
        self.metrics.append(point)

    def add_log(self, event: LogEvent) -> None:
        self.logs.append(event)

    def extend(self, other: TelemetryBatch) -> None:
        self.metrics.extend(other.metrics)
        self.logs.extend(other.logs)

    def __bool__(self) -> bool:
        return bool(self.metrics or self.logs)


@dataclass
class CollectorResult:
    """Data produced by a collector plus a callback to commit its read cursor.

    The service calls ``commit`` only after the OTLP export succeeds.  This is
    what makes file tailing and query polling effectively at-least-once without
    silently dropping telemetry when a collector backend is temporarily down.
    """

    metrics: list[MetricPoint] = field(default_factory=list)
    logs: list[LogEvent] = field(default_factory=list)
    commit: Callable[[], None] | None = None
    stats: dict[str, int] = field(default_factory=dict)

    def to_batch(self) -> TelemetryBatch:
        return TelemetryBatch(metrics=list(self.metrics), logs=list(self.logs))


def node_resource(base: Resource, node_name: str, extra: Mapping[str, Any] | None = None) -> Resource:
    """Return a resource for a specific database node.

    ``service.instance.id`` and ``host.name`` are node-scoped in this receiver.
    For a single-node development database the node name is usually the most
    useful instance identifier; for clusters it keeps series from different
    nodes distinct.
    """

    attributes: dict[str, Any] = {
        "service.instance.id": node_name,
        "host.name": node_name,
        "vertica.node.name": node_name,
    }
    if extra:
        attributes.update(extra)
    return base.merged(attributes)


def histogram_from_values(
    values: list[float],
    bounds: list[float],
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> HistogramValue:
    """Build an OTLP-compatible histogram from raw observations."""

    sorted_bounds = sorted(float(item) for item in bounds)
    bucket_counts = [0] * (len(sorted_bounds) + 1)
    for value in values:
        placed = False
        for index, upper in enumerate(sorted_bounds):
            if value <= upper:
                bucket_counts[index] += 1
                placed = True
                break
        if not placed:
            bucket_counts[-1] += 1
    total = float(sum(values)) if values else 0.0
    return HistogramValue(
        count=len(values),
        sum=total,
        bucket_counts=tuple(bucket_counts),
        explicit_bounds=tuple(sorted_bounds),
        min=minimum if minimum is not None else (min(values) if values else None),
        max=maximum if maximum is not None else (max(values) if values else None),
    )
