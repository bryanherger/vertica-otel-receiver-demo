from __future__ import annotations

import math
from pathlib import Path

from vertica_otel.mapping import MetricMapper, load_mapping
from vertica_otel.models import HistogramValue, Resource
from vertica_otel.prometheus import parse_prometheus

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _base() -> Resource:
    return Resource({"service.name": "vertica", "db.system": "vertica", "db.namespace": "eedb"})


def test_known_metric_is_renamed_and_scaled() -> None:
    parsed = parse_prometheus((FIXTURES / "prometheus_metrics.txt").read_text(encoding="utf-8"))
    mapper = MetricMapper.from_path(ROOT / "metadata" / "metrics.yaml")
    points = mapper.map_parsed(parsed, _base(), lambda node: _base().merged({"host.name": node}))
    pool = next(point for point in points if point.name == "vertica.resource_pool.memory.usage")
    assert pool.unit == "By"
    assert pool.value == 1024 * 1024
    assert pool.attributes["vertica.pool.name"] == "general"
    assert pool.attributes["vertica.pool.internal"] == "false"
    assert pool.resource.attributes["host.name"] == "v_eedb_node0001"


def test_counter_and_percent_mapping() -> None:
    parsed = parse_prometheus(
        "# TYPE vertica_query_total counter\n"
        "vertica_query_total{node_name=\"n1\",success=\"true\"} 9\n"
        "# TYPE vertica_cpu_usage_percent gauge\n"
        "vertica_cpu_usage_percent{node_name=\"n1\"} 25\n"
    )
    mapper = MetricMapper.from_path(None)
    points = mapper.map_parsed(parsed, _base(), lambda node: _base())
    counter = next(point for point in points if point.name == "vertica.query.count")
    assert counter.kind == "sum"
    assert counter.is_monotonic is True
    assert counter.value == 9
    cpu = next(point for point in points if point.name == "system.cpu.utilization")
    assert cpu.value == 0.25


def test_histogram_mapping() -> None:
    parsed = parse_prometheus(
        "# TYPE vertica_query_duration_seconds histogram\n"
        "vertica_query_duration_seconds_bucket{node_name=\"n1\",le=\"0.1\"} 3\n"
        "vertica_query_duration_seconds_bucket{node_name=\"n1\",le=\"0.5\"} 7\n"
        "vertica_query_duration_seconds_bucket{node_name=\"n1\",le=\"+Inf\"} 10\n"
        "vertica_query_duration_seconds_sum{node_name=\"n1\"} 2.5\n"
        "vertica_query_duration_seconds_count{node_name=\"n1\"} 10\n"
    )
    mapper = MetricMapper.from_path(None)
    points = mapper.map_parsed(parsed, _base(), lambda node: _base())
    histogram = next(point for point in points if point.kind == "histogram")
    assert histogram.name == "vertica.query.duration"
    assert isinstance(histogram.value, HistogramValue)
    assert histogram.value.count == 10
    assert histogram.value.sum == 2.5
    assert histogram.value.bucket_counts == (3, 4, 3)
    assert histogram.value.explicit_bounds == (0.1, 0.5)


def test_histogram_units_are_transformed() -> None:
    parsed = parse_prometheus(
        "# TYPE vertica_query_requests_time_ms histogram\n"
        "vertica_query_requests_time_ms_bucket{node_name=\"n1\",le=\"1000\"} 1\n"
        "vertica_query_requests_time_ms_bucket{node_name=\"n1\",le=\"+Inf\"} 2\n"
        "vertica_query_requests_time_ms_sum{node_name=\"n1\"} 2500\n"
        "vertica_query_requests_time_ms_count{node_name=\"n1\"} 2\n"
    )
    mapper = MetricMapper.from_path(ROOT / "metadata" / "metrics.yaml")
    points = mapper.map_parsed(parsed, _base(), lambda node: _base())
    point = next(point for point in points if point.name == "vertica.query.duration")
    assert point.unit == "s"
    assert isinstance(point.value, HistogramValue)
    assert point.value.explicit_bounds == (1.0,)
    assert point.value.sum == 2.5
    assert point.value.count == 2


def test_unknown_metric_gets_deterministic_name() -> None:
    mapper = MetricMapper.from_path(None)
    spec = mapper._spec_for("vertica_magic_widgets_kb")
    assert spec.name == "vertica.magic.widgets"
    assert spec.unit == "By"
    assert spec.transform == "custom"
    assert spec.scale == 1024


def test_label_mapping_and_include_labels_false() -> None:
    parsed = parse_prometheus(
        "vertica_custom{node_name=\"n1\",pool_name=\"general\",unknown=\"value\"} 1\n"
    )
    mapper = MetricMapper.from_path(None, include_labels=False)
    points = mapper.map_parsed(parsed, _base(), lambda node: _base())
    assert points[0].attributes == {"vertica.pool.name": "general"}
    mapper_with_labels = MetricMapper.from_path(None, include_labels=True)
    points = mapper_with_labels.map_parsed(parsed, _base(), lambda node: _base())
    assert points[0].attributes["vertica.label.unknown"] == "value"


def test_nan_is_preserved() -> None:
    parsed = parse_prometheus("vertica_custom{node_name=\"n1\"} NaN\n")
    mapper = MetricMapper.from_path(None)
    points = mapper.map_parsed(parsed, _base(), lambda node: _base())
    assert math.isnan(float(points[0].value))


def test_mapping_file_loading() -> None:
    mapping = load_mapping(ROOT / "metadata" / "metrics.yaml")
    assert mapping.metrics["vertica_query_total"].name == "vertica.query.count"
    assert mapping.label_map["node_name"] == "vertica.node.name"
