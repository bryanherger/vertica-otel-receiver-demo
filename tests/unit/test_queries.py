from __future__ import annotations

from datetime import datetime, timedelta, timezone

from vertica_otel.collectors.base import CollectorContext
from vertica_otel.collectors.queries import QueryCollector
from vertica_otel.config import AppConfig, QueryCollectorConfig
from vertica_otel.models import HistogramValue, Resource
from vertica_otel.selfmetrics import SelfMetrics
from vertica_otel.vertica_client import VerticaError


class FakeClient:
    def __init__(self) -> None:
        now = datetime.now(timezone.utc)
        self.completed = [
            {
                "node_name": "v_eedb_node0001",
                "user_name": "alice",
                "session_id": "v_eedb_node0001-1:0x1",
                "request_id": 1,
                "transaction_id": 10,
                "statement_id": 1,
                "request_type": "QUERY",
                "request": "select 1",
                "request_label": "",
                "memory_acquired_mb": 12.5,
                "success": True,
                "error_count": 0,
                "start_timestamp": now - timedelta(seconds=3),
                "end_timestamp": now - timedelta(seconds=1),
                "request_duration_ms": 2000,
                "is_executing": False,
                "resource_pool": "general",
            },
            {
                "node_name": "v_eedb_node0001",
                "user_name": "alice",
                "session_id": "v_eedb_node0001-1:0x2",
                "request_id": 2,
                "transaction_id": 11,
                "statement_id": 1,
                "request_type": "QUERY",
                "request": "select broken",
                "request_label": "",
                "memory_acquired_mb": 2.0,
                "success": False,
                "error_count": 1,
                "start_timestamp": now - timedelta(seconds=2),
                "end_timestamp": now - timedelta(seconds=1),
                "request_duration_ms": 5000,
                "is_executing": False,
                "resource_pool": "general",
            },
        ]
        self.active = [
            {
                "node_name": "v_eedb_node0001",
                "user_name": "bob",
                "session_id": "v_eedb_node0001-1:0x3",
                "request_id": 3,
                "statement_id": 1,
                "request_type": "QUERY",
                "request": "select pg_sleep(30)",
                "memory_acquired_mb": 1.0,
                "start_timestamp": now - timedelta(seconds=10),
            }
        ]

    def query(self, sql: str, params=None):  # noqa: ANN001
        if "v_monitor.sessions" in sql:
            return list(self.active)
        return list(self.completed)


class FallbackClient(FakeClient):
    def query(self, sql: str, params=None):  # noqa: ANN001
        if "resource_acquisitions" in sql:
            raise VerticaError("relation does not exist")
        rows = super().query(sql, params)
        return [{key: value for key, value in row.items() if key != "resource_pool"} for row in rows]


def _context(client=None) -> CollectorContext:  # noqa: ANN001
    return CollectorContext(
        config=AppConfig(),
        client=client or FakeClient(),  # type: ignore[arg-type]
        base_resource=Resource(
            {"service.name": "vertica", "db.system": "vertica", "db.namespace": "eedb"}
        ),
        self_metrics=SelfMetrics(),
    )


def test_query_collector_falls_back_without_pool_join() -> None:
    collector = QueryCollector(QueryCollectorConfig(include_resource_pool=True))
    context = _context(FallbackClient())
    result = collector.collect(context)
    assert result.metrics
    assert all(
        "vertica.query.resource_pool" not in point.attributes for point in result.metrics
    )


def test_query_collector_metrics_and_events() -> None:
    config = QueryCollectorConfig(
        long_running_threshold=3,
        long_running_repeat=300,
        include_resource_pool=True,
        duration_buckets=[0.1, 0.5, 1, 5, 10],
        memory_buckets_mb=[1, 10, 100],
    )
    collector = QueryCollector(config)
    context = _context()
    result = collector.collect(context)
    names = [point.name for point in result.metrics]
    assert "vertica.query.count" in names
    assert "vertica.query.error.count" in names
    assert "vertica.query.duration" in names
    assert "vertica.query.memory.acquired" in names
    counts = [point for point in result.metrics if point.name == "vertica.query.count"]
    assert sum(point.value for point in counts) == 2
    assert all(point.aggregation_temporality == "delta" for point in counts)
    assert all(point.attributes["vertica.query.resource_pool"] == "general" for point in counts)
    durations = [point for point in result.metrics if point.name == "vertica.query.duration"]
    assert durations
    assert all(isinstance(point.value, HistogramValue) for point in durations)
    assert sum(point.value.count for point in durations) == 2
    assert sum(point.value.sum for point in durations) == 7.0
    assert len(result.logs) == 2
    assert any("still running" in event.body for event in result.logs)
    assert any(event.event_name == "vertica.query.long_running" for event in result.logs)
    assert result.commit is not None
    result.commit()

    # Re-reading the same rows must not duplicate the metric points.
    second = collector.collect(context)
    assert second.metrics == []
    assert second.logs == []
