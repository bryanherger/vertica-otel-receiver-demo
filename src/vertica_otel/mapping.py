"""Mapping Prometheus metrics and labels to OpenTelemetry conventions.

The mapping is data-driven through ``metadata/metrics.yaml``.  A small built-in
mapping is also included so the receiver still works if the metadata file is not
installed.  Unknown Vertica metrics receive a deterministic ``vertica.*`` name
and a unit inferred from common suffixes.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .config import ConfigError
from .models import HistogramValue, MetricPoint, Resource
from .prometheus import ParsedPrometheus


@dataclass(frozen=True)
class MetricSpec:
    name: str
    unit: str = "1"
    description: str = ""
    kind: str = "auto"  # auto | gauge | sum | histogram
    transform: str = "identity"
    scale: float = 1.0
    monotonic: bool = True


@dataclass
class MetricMappingFile:
    metrics: dict[str, MetricSpec] = field(default_factory=dict)
    label_map: dict[str, str] = field(default_factory=dict)
    prefix: str = "vertica"


_DEFAULT_LABEL_MAP = {
    "node_name": "vertica.node.name",
    "node": "vertica.node.name",
    "host_name": "host.name",
    "host": "host.name",
    "pool_name": "vertica.pool.name",
    "resource_pool": "vertica.pool.name",
    "subcluster_name": "vertica.subcluster",
    "database_name": "vertica.database",
    "db_name": "vertica.database",
    "storage_location": "vertica.storage.location",
    "storage_name": "vertica.storage.location",
    "projection_name": "vertica.projection.name",
    "table_name": "vertica.table.name",
    "schema_name": "vertica.schema.name",
    "user_name": "vertica.user.name",
    "request_type": "vertica.query.type",
    "query_type": "vertica.query.type",
    "success": "vertica.query.success",
    "error": "vertica.query.error",
    "is_internal": "vertica.pool.internal",
    "component": "vertica.component",
    "severity": "vertica.severity",
}


_DEFAULT_METRICS: dict[str, MetricSpec] = {
    # Resource-pool metrics.  These names follow the naming used by the
    # /v1/metrics endpoint in recent Vertica releases.
    "vertica_resource_pool_memory_size_actual_kb": MetricSpec(
        "vertica.resource_pool.memory.usage",
        unit="By",
        description="Actual memory size of the resource pool",
        transform="kilobytes_to_bytes",
    ),
    "vertica_resource_pool_memory_inuse_kb": MetricSpec(
        "vertica.resource_pool.memory.in_use",
        unit="By",
        description="Memory currently in use by the resource pool",
        transform="kilobytes_to_bytes",
    ),
    "vertica_resource_pool_memory_borrowed_kb": MetricSpec(
        "vertica.resource_pool.memory.borrowed",
        unit="By",
        description="Memory borrowed by the resource pool",
        transform="kilobytes_to_bytes",
    ),
    "vertica_resource_pool_query_running": MetricSpec(
        "vertica.resource_pool.query.running",
        unit="{query}",
        description="Queries currently running in the resource pool",
    ),
    "vertica_resource_pool_memory_max_kb": MetricSpec(
        "vertica.resource_pool.memory.limit",
        unit="By",
        description="Maximum memory configured for the resource pool",
        transform="kilobytes_to_bytes",
    ),
    # Query metrics.
    "vertica_query_total": MetricSpec(
        "vertica.query.count",
        unit="{query}",
        description="Queries completed by Vertica",
        kind="sum",
    ),
    "vertica_query_active": MetricSpec(
        "vertica.query.active",
        unit="{query}",
        description="Queries currently running",
    ),
    "vertica_query_duration": MetricSpec(
        "vertica.query.duration",
        unit="s",
        description="Query execution duration",
        transform="milliseconds_to_seconds",
    ),
    # Node / storage metrics.
    "vertica_node_count": MetricSpec("vertica.node.count", unit="{node}"),
    "vertica_node_up": MetricSpec("vertica.node.up", unit="1"),
    "vertica_node_down": MetricSpec("vertica.node.down", unit="{node}"),
    "vertica_ros_containers": MetricSpec("vertica.ros.containers", unit="{container}"),
    "vertica_ros_rows": MetricSpec("vertica.ros.rows", unit="{row}"),
    "vertica_depot_usage_bytes": MetricSpec(
        "vertica.depot.usage", unit="By", description="Depot space used"
    ),
    "vertica_storage_used_bytes": MetricSpec(
        "system.filesystem.usage", unit="By", description="Storage used"
    ),
    "vertica_storage_total_bytes": MetricSpec(
        "system.filesystem.limit", unit="By", description="Storage capacity"
    ),
    "vertica_cpu_usage_percent": MetricSpec(
        "system.cpu.utilization",
        unit="1",
        description="CPU utilization",
        transform="percent_to_ratio",
    ),
    "vertica_memory_usage_percent": MetricSpec(
        "system.memory.utilization",
        unit="1",
        description="Memory utilization",
        transform="percent_to_ratio",
    ),
    "vertica_disk_usage_percent": MetricSpec(
        "system.filesystem.utilization",
        unit="1",
        description="Filesystem utilization",
        transform="percent_to_ratio",
    ),
    # Session / connection metrics.
    "vertica_session_active": MetricSpec("vertica.session.active", unit="{session}"),
    "vertica_session_total": MetricSpec("vertica.session.total", unit="{session}"),
    "vertica_connection_active": MetricSpec("vertica.connection.active", unit="{connection}"),
    "vertica_connection_total": MetricSpec("vertica.connection.total", unit="{connection}"),
}


def _load_spec(raw: Any, name: str) -> MetricSpec:
    if not isinstance(raw, dict):
        raise ConfigError(f"metric mapping for {name!r} must be a mapping")
    unknown = set(raw) - {"name", "unit", "description", "kind", "transform", "scale", "monotonic"}
    if unknown:
        raise ConfigError(f"unknown key(s) for metric {name!r}: {', '.join(sorted(unknown))}")
    metric_name = raw.get("name")
    if not isinstance(metric_name, str) or not metric_name:
        raise ConfigError(f"metric mapping for {name!r} requires a name")
    kind = str(raw.get("kind", "auto")).lower()
    if kind not in {"auto", "gauge", "sum", "histogram"}:
        raise ConfigError(f"metric mapping for {name!r} has invalid kind {kind!r}")
    transform = str(raw.get("transform", "identity")).lower()
    allowed_transforms = {
        "identity",
        "bytes",
        "kilobytes_to_bytes",
        "megabytes_to_bytes",
        "gigabytes_to_bytes",
        "milliseconds_to_seconds",
        "microseconds_to_seconds",
        "percent_to_ratio",
    }
    if transform not in allowed_transforms:
        raise ConfigError(f"metric mapping for {name!r} has invalid transform {transform!r}")
    return MetricSpec(
        name=metric_name,
        unit=str(raw.get("unit", "1")),
        description=str(raw.get("description", "")),
        kind=kind,
        transform=transform,
        scale=float(raw.get("scale", 1.0)),
        monotonic=bool(raw.get("monotonic", True)),
    )


def load_mapping(path: Path | None) -> MetricMappingFile:
    """Load a mapping file, falling back to the built-in mapping."""

    mapping = MetricMappingFile(
        metrics=dict(_DEFAULT_METRICS), label_map=dict(_DEFAULT_LABEL_MAP)
    )
    if path is None:
        return mapping
    if not path.exists():
        raise ConfigError(f"metric mapping file does not exist: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid metric mapping YAML {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("metric mapping root must be a mapping")
    unknown = set(raw) - {"version", "prefix", "label_map", "metrics"}
    if unknown:
        raise ConfigError(f"unknown key(s) in metric mapping: {', '.join(sorted(unknown))}")
    if "prefix" in raw:
        if not isinstance(raw["prefix"], str):
            raise ConfigError("metric mapping prefix must be a string")
        mapping.prefix = raw["prefix"]
    label_map = raw.get("label_map") or {}
    if not isinstance(label_map, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in label_map.items()
    ):
        raise ConfigError("metric mapping label_map must map strings to strings")
    mapping.label_map.update(label_map)
    metrics = raw.get("metrics") or {}
    if not isinstance(metrics, dict):
        raise ConfigError("metric mapping metrics must be a mapping")
    for name, spec in metrics.items():
        if not isinstance(name, str):
            raise ConfigError("metric mapping names must be strings")
        mapping.metrics[name] = _load_spec(spec, name)
    return mapping


def _sanitize_name(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9_.-]+", "_", value)
    value = re.sub(r"_+", "_", value).strip("._-")
    return value


def _infer_suffix(name: str) -> tuple[str, str, float]:
    """Return (cleaned_name, unit, scale) from common Prometheus suffixes."""

    lowered = name.lower()
    suffixes = [
        ("_kilobytes", "By", 1024.0, 10),
        ("_kbytes", "By", 1024.0, 7),
        ("_kb", "By", 1024.0, 3),
        ("_megabytes", "By", 1024.0**2, 10),
        ("_mbytes", "By", 1024.0**2, 7),
        ("_mb", "By", 1024.0**2, 3),
        ("_gigabytes", "By", 1024.0**3, 10),
        ("_gb", "By", 1024.0**3, 3),
        ("_bytes", "By", 1.0, 6),
        ("_milliseconds", "s", 0.001, 13),
        ("_msec", "s", 0.001, 5),
        ("_ms", "s", 0.001, 3),
        ("_microseconds", "s", 1e-6, 13),
        ("_usec", "s", 1e-6, 5),
        ("_us", "s", 1e-6, 3),
        ("_seconds", "s", 1.0, 8),
        ("_sec", "s", 1.0, 4),
        ("_percent", "1", 0.01, 8),
        ("_percentage", "1", 0.01, 11),
    ]
    for suffix, unit, scale, length in suffixes:
        if lowered.endswith(suffix):
            return name[: -length], unit, scale
    return name, "1", 1.0


class MetricMapper:
    """Convert parsed Prometheus samples into OTLP metric points."""

    def __init__(self, mapping: MetricMappingFile, *, include_labels: bool = True):
        self.mapping = mapping
        self.include_labels = include_labels

    @classmethod
    def from_path(cls, path: Path | None, *, include_labels: bool = True) -> MetricMapper:
        return cls(load_mapping(path), include_labels=include_labels)

    def _spec_for(self, raw_name: str) -> MetricSpec:
        spec = self.mapping.metrics.get(raw_name)
        if spec is not None:
            return spec
        cleaned, unit, scale = _infer_suffix(raw_name)
        if cleaned.startswith("vertica_"):
            cleaned = cleaned[len("vertica_") :]
        elif cleaned.startswith("vertica."):
            cleaned = cleaned[len("vertica.") :]
        normalized = _sanitize_name(cleaned).replace("_", ".")
        if not normalized:
            normalized = _sanitize_name(raw_name)
        name = f"{self.mapping.prefix}.{normalized}" if normalized else self.mapping.prefix
        transform = "identity"
        if unit == "By" and scale != 1.0:
            transform = "custom"
        elif unit == "s" and scale == 0.001:
            transform = "milliseconds_to_seconds"
        elif unit == "s" and scale == 1e-6:
            transform = "microseconds_to_seconds"
        elif unit == "1" and scale == 0.01:
            transform = "percent_to_ratio"
        return MetricSpec(
            name=name,
            unit=unit,
            description=f"Vertica metric {raw_name}",
            transform=transform,
            scale=scale,
        )

    @staticmethod
    def _apply_transform(value: float, spec: MetricSpec) -> float:
        if spec.transform == "kilobytes_to_bytes":
            return value * 1024.0
        if spec.transform == "megabytes_to_bytes":
            return value * 1024.0**2
        if spec.transform == "gigabytes_to_bytes":
            return value * 1024.0**3
        if spec.transform == "milliseconds_to_seconds":
            return value / 1000.0
        if spec.transform == "microseconds_to_seconds":
            return value / 1_000_000.0
        if spec.transform == "percent_to_ratio":
            return value / 100.0
        if spec.transform == "bytes":
            return value
        return value * spec.scale

    def _kind_for(self, raw_name: str, spec: MetricSpec, prom_type: str | None) -> str:
        if spec.kind in {"gauge", "sum"}:
            return spec.kind
        if prom_type == "counter" or raw_name.endswith("_total"):
            return "sum"
        return "gauge"

    def _resource_for(
        self, labels: dict[str, str], base: Resource, resource_for_node: Callable[[str], Resource]
    ) -> tuple[Resource, dict[str, Any]]:
        node = (
            labels.get("node_name")
            or labels.get("node")
            or labels.get("host_name")
            or labels.get("host")
        )
        resource = resource_for_node(node) if node else base
        attributes: dict[str, Any] = {}
        for key, value in labels.items():
            if key in {"node_name", "node", "host_name", "host", "__name__"}:
                continue
            if value == "":
                continue
            mapped = self.mapping.label_map.get(key)
            if mapped is None:
                if not self.include_labels:
                    continue
                mapped = f"vertica.label.{_sanitize_name(key).replace('_', '.')}"
            attributes[mapped] = value
        return resource, attributes

    def map_parsed(
        self,
        parsed: ParsedPrometheus,
        base: Resource,
        resource_for_node: Callable[[str], Resource],
        *,
        default_timestamp_ns: int | None = None,
    ) -> list[MetricPoint]:
        points: list[MetricPoint] = []
        points.extend(self._map_histograms(parsed, base, resource_for_node, default_timestamp_ns))
        points.extend(self._map_simple(parsed, base, resource_for_node, default_timestamp_ns))
        return points

    def _map_histograms(
        self,
        parsed: ParsedPrometheus,
        base: Resource,
        resource_for_node: Callable[[str], Resource],
        default_timestamp_ns: int | None,
    ) -> list[MetricPoint]:
        groups: dict[tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]] = {}
        for sample in parsed.samples:
            base_name: str | None = None
            suffix = ""
            for candidate in ("_bucket", "_sum", "_count"):
                if sample.name.endswith(candidate):
                    candidate_base = sample.name[: -len(candidate)]
                    if parsed.types.get(candidate_base) in {"histogram", "summary"}:
                        base_name = candidate_base
                        suffix = candidate
                        break
            if base_name is None:
                continue
            labels = dict(sample.labels)
            if suffix == "_bucket":
                labels.pop("le", None)
            key = (base_name, tuple(sorted(labels.items())))
            group = groups.setdefault(key, {"labels": labels, "buckets": {}, "sum": None, "count": None})
            if suffix == "_bucket":
                le = sample.labels.get("le")
                if le is not None:
                    try:
                        group["buckets"][float(le)] = int(sample.value)
                    except ValueError:
                        continue
            elif suffix == "_sum":
                group["sum"] = sample.value
            else:
                group["count"] = int(sample.value)

        result: list[MetricPoint] = []
        for (base_name, _), group in groups.items():
            count = group["count"]
            if count is None and group["buckets"]:
                # The +Inf bucket is the count if _count is absent.
                count = int(max(group["buckets"].values(), default=0))
            if count is None:
                continue
            buckets = sorted((le, value) for le, value in group["buckets"].items() if math.isfinite(le))
            explicit_bounds: list[float] = []
            bucket_counts: list[int] = []
            previous = 0
            for le, cumulative in buckets:
                explicit_bounds.append(le)
                bucket_counts.append(max(0, cumulative - previous))
                previous = max(previous, cumulative)
            bucket_counts.append(max(0, int(count) - previous))
            spec = self._spec_for(base_name)
            resource, attributes = self._resource_for(
                group["labels"], base, resource_for_node
            )
            timestamp = default_timestamp_ns or time.time_ns()
            raw_sum = float(group["sum"] if group["sum"] is not None else 0.0)
            transformed_sum = self._apply_transform(raw_sum, spec)
            transformed_bounds = tuple(
                self._apply_transform(bound, spec) for bound in explicit_bounds
            )
            result.append(
                MetricPoint(
                    name=spec.name,
                    value=HistogramValue(
                        count=int(count),
                        sum=transformed_sum,
                        bucket_counts=tuple(bucket_counts),
                        explicit_bounds=transformed_bounds,
                    ),
                    unit=spec.unit,
                    description=spec.description,
                    attributes=attributes,
                    resource=resource,
                    kind="histogram",
                    aggregation_temporality="cumulative",
                    timestamp_ns=timestamp,
                    start_time_ns=None,
                )
            )
        return result

    def _map_simple(
        self,
        parsed: ParsedPrometheus,
        base: Resource,
        resource_for_node: Callable[[str], Resource],
        default_timestamp_ns: int | None,
    ) -> list[MetricPoint]:
        result: list[MetricPoint] = []
        for sample in parsed.samples:
            if sample.name.endswith(("_bucket", "_sum", "_count")):
                candidate = sample.name.rsplit("_", 1)[0]
                if parsed.types.get(candidate) in {"histogram", "summary"}:
                    continue
            prom_type = parsed.types.get(sample.name)
            if prom_type is None:
                # A base metric type may be declared without the suffix.
                prom_type = parsed.types.get(sample.name.removesuffix("_total"))
            spec = self._spec_for(sample.name)
            kind = self._kind_for(sample.name, spec, prom_type)
            resource, attributes = self._resource_for(sample.labels, base, resource_for_node)
            value = self._apply_transform(sample.value, spec)
            timestamp_ns = (
                sample.timestamp_ms * 1_000_000
                if sample.timestamp_ms is not None
                else (default_timestamp_ns or time.time_ns())
            )
            result.append(
                MetricPoint(
                    name=spec.name,
                    value=value,
                    unit=spec.unit,
                    description=spec.description,
                    attributes=attributes,
                    resource=resource,
                    kind=kind,
                    is_monotonic=bool(spec.monotonic and kind == "sum"),
                    aggregation_temporality="cumulative",
                    timestamp_ns=timestamp_ns,
                )
            )
        return result
