from __future__ import annotations

import math
from pathlib import Path

import pytest

from vertica_otel.prometheus import PrometheusParseError, parse_prometheus

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_parse_prometheus_fixture() -> None:
    parsed = parse_prometheus((FIXTURES / "prometheus_metrics.txt").read_text(encoding="utf-8"))
    assert parsed.types["vertica_query_total"] == "counter"
    assert parsed.types["vertica_query_duration_seconds"] == "histogram"
    assert parsed.help["vertica_query_total"] == "Completed queries"
    sample = next(item for item in parsed.samples if item.name == "vertica_resource_pool_memory_size_actual_kb")
    assert sample.labels["node_name"] == "v_eedb_node0001"
    assert sample.labels["pool_name"] == "general"
    assert sample.value == 1024
    custom = next(item for item in parsed.samples if item.name == "vertica_custom_metric")
    assert custom.labels["message"] == 'a"b'
    assert math.isnan(custom.value)
    bob = next(
        item
        for item in parsed.samples
        if item.name == "vertica_query_total" and item.labels.get("user_name") == "bob"
    )
    assert bob.value == 5
    assert bob.timestamp_ms is None


def test_parse_prometheus_reports_malformed_lines() -> None:
    parsed = parse_prometheus(
        "# TYPE foo gauge\n"
        "foo{label=\"ok\"} 1\n"
        "foo{broken} 2\n"
        "bar 3\n"
    )
    assert len(parsed.samples) == 2
    assert parsed.warnings
    assert any("broken" in warning or "expected" in warning for warning in parsed.warnings)


def test_parse_prometheus_rejects_unusable_input() -> None:
    with pytest.raises(PrometheusParseError):
        parse_prometheus("this is not a metric line\n")
