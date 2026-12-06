from __future__ import annotations

from vertica_otel.selfmetrics import SelfMetrics


def test_self_metrics_render() -> None:
    metrics = SelfMetrics()
    metrics.increment("vertica_otel_collector_runs_total", {"collector": "inventory"})
    metrics.increment("vertica_otel_collector_runs_total", {"collector": "inventory"})
    metrics.set_gauge("vertica_otel_ready", 1)
    text = metrics.render()
    assert 'vertica_otel_collector_runs_total{collector="inventory"} 2' in text
    assert "vertica_otel_ready 1" in text
    assert "vertica_otel_build_info" in text
