"""Query telemetry from ``v_monitor.query_requests``.

This is the differentiating collector in the MVP.  Vertica already records
completed queries in ``v_monitor.query_requests``; the receiver turns that table
into OTLP metrics and emits an OTLP event for long-running queries.  No database
engine changes and no distributed tracing are required.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from ..config import QueryCollectorConfig
from ..models import CollectorResult, LogEvent, MetricPoint, histogram_from_values
from ..otlp.severity import severity_number
from ..vertica_client import VerticaError
from .base import CollectorContext

LOGGER = logging.getLogger(__name__)

SEEN_LIMIT = 50_000


def _dt_ns(value: Any, fallback: int | None = None) -> int:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1_000_000_000)
    if fallback is not None:
        return fallback
    return time.time_ns()


def _iso(value: Any) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value or "")


class QueryCollector:
    name = "queries"

    def __init__(self, config: QueryCollectorConfig):
        self.config = config
        self.interval = config.interval
        self._last_end: datetime | None = None
        self._seen: set[tuple[str, str, int, int]] = set()
        self._completed_long: set[tuple[str, str, int, int]] = set()
        self._active_long: dict[tuple[str, str, int, int], int] = {}
        self._pool_warned = False

    @staticmethod
    def _key(row: dict[str, Any]) -> tuple[str, str, int, int]:
        return (
            str(row.get("node_name") or ""),
            str(row.get("session_id") or ""),
            int(row.get("request_id") or 0),
            int(row.get("statement_id") or 0),
        )

    def _query_completed(
        self,
        context: CollectorContext,
        since: datetime,
        until: datetime,
        *,
        include_resource_pool: bool | None = None,
    ) -> list[dict[str, Any]]:
        limit = int(self.config.max_rows)
        params: tuple[Any, ...]
        request_expr = (
            f"SUBSTR(q.request, 1, {max(0, int(self.config.query_text_max_length))})"
            if self.config.include_query_text
            else "NULL"
        )
        use_pool = (
            self.config.include_resource_pool
            if include_resource_pool is None
            else include_resource_pool
        )
        if use_pool:
            sql = f"""
                SELECT q.node_name, q.user_name, q.session_id, q.request_id,
                       q.transaction_id, q.statement_id, q.request_type, {request_expr} AS request,
                       q.request_label, q.memory_acquired_mb, q.success, q.error_count,
                       q.start_timestamp, q.end_timestamp, q.request_duration_ms,
                       q.is_executing, ra.pool_name AS resource_pool
                FROM v_monitor.query_requests q
                LEFT JOIN (
                    SELECT transaction_id, statement_id, MAX(pool_name) AS pool_name
                    FROM v_monitor.resource_acquisitions
                    WHERE acquisition_timestamp >= %s
                    GROUP BY transaction_id, statement_id
                ) ra
                  ON q.transaction_id = ra.transaction_id
                 AND q.statement_id = ra.statement_id
                WHERE q.end_timestamp IS NOT NULL
                  AND q.end_timestamp > %s
                  AND q.end_timestamp <= %s
                ORDER BY q.end_timestamp
                LIMIT {limit}
            """
            params = (since, since, until)
        else:
            sql = f"""
                SELECT q.node_name, q.user_name, q.session_id, q.request_id,
                       q.transaction_id, q.statement_id, q.request_type, {request_expr} AS request,
                       q.request_label, q.memory_acquired_mb, q.success, q.error_count,
                       q.start_timestamp, q.end_timestamp, q.request_duration_ms,
                       q.is_executing, NULL AS resource_pool
                FROM v_monitor.query_requests q
                WHERE q.end_timestamp IS NOT NULL
                  AND q.end_timestamp > %s
                  AND q.end_timestamp <= %s
                ORDER BY q.end_timestamp
                LIMIT {limit}
            """
            params = (since, until)
        rows = context.client.query(sql, params)
        if len(rows) >= limit:
            LOGGER.warning(
                "query collector reached max_rows=%s; some completed queries may be skipped",
                limit,
            )
        return rows

    def _query_active(self, context: CollectorContext) -> list[dict[str, Any]]:
        request_expr = (
            f"SUBSTR(current_statement, 1, {max(0, int(self.config.query_text_max_length))})"
            if self.config.include_query_text
            else "NULL"
        )
        # v_monitor.sessions is much cheaper than scanning query_requests for
        # is_executing=TRUE.  It gives one active statement per session, which
        # is enough for long-running query events.
        return context.client.query(
            "SELECT node_name, user_name, session_id, NULL AS request_id, statement_id, "
            f"'QUERY' AS request_type, {request_expr} AS request, "
            "NULL AS memory_acquired_mb, statement_start AS start_timestamp "
            "FROM v_monitor.sessions WHERE statement_start IS NOT NULL "
            "ORDER BY statement_start"
        )

    def _attributes(self, row: dict[str, Any]) -> dict[str, Any]:
        attributes: dict[str, Any] = {
            "vertica.query.user": str(row.get("user_name") or ""),
            "vertica.query.type": str(row.get("request_type") or ""),
            "vertica.query.success": bool(row.get("success")),
        }
        pool = str(row.get("resource_pool") or "")
        if pool:
            attributes["vertica.query.resource_pool"] = pool
        label = str(row.get("request_label") or "")
        if label:
            attributes["vertica.query.label"] = label
        return attributes

    def _event(
        self,
        context: CollectorContext,
        row: dict[str, Any],
        *,
        duration_ms: float,
        active: bool,
    ) -> LogEvent:
        node = str(row.get("node_name") or "unknown")
        query_id = (
            f"{row.get('session_id') or ''}:{row.get('request_id') or ''}:"
            f"{row.get('statement_id') or ''}"
        )
        success = bool(row.get("success")) if not active else None
        attributes: dict[str, Any] = {
            "event.name": "vertica.query.long_running",
            "vertica.query.id": query_id,
            "vertica.query.duration_ms": round(duration_ms, 3),
            "vertica.query.duration": round(duration_ms / 1000.0, 6),
            "vertica.query.user": str(row.get("user_name") or ""),
            "vertica.query.type": str(row.get("request_type") or ""),
            "vertica.query.executing": active,
            "vertica.node.name": node,
        }
        if success is not None:
            attributes["vertica.query.success"] = success
        pool = str(row.get("resource_pool") or "")
        if pool:
            attributes["vertica.query.resource_pool"] = pool
        memory = row.get("memory_acquired_mb")
        if memory is not None:
            attributes["vertica.query.memory_mb"] = float(memory)
        if self.config.include_query_text and row.get("request"):
            text = str(row["request"]).replace("\n", " ")
            attributes["vertica.query.text"] = text[: self.config.query_text_max_length]
        state = "still running" if active else "completed"
        body = (
            f"Long-running Vertica query {state}: {query_id} "
            f"({duration_ms / 1000.0:.3f}s)"
        )
        severity = "WARN" if active or success else "ERROR"
        timestamp_ns = (
            time.time_ns()
            if active
            else _dt_ns(row.get("end_timestamp") or row.get("start_timestamp"))
        )
        return LogEvent(
            body=body,
            resource=context.resource_for_node(node),
            timestamp_ns=timestamp_ns,
            severity_text=severity,
            severity_number=severity_number(severity),
            attributes=attributes,
            event_name="vertica.query.long_running",
        )

    def collect(self, context: CollectorContext) -> CollectorResult:
        now = datetime.now(timezone.utc)
        since = (
            self._last_end - _seconds_delta(self.config.overlap)
            if self._last_end is not None
            else now - _seconds_delta(self.config.lookback)
        )
        until = now
        try:
            rows = self._query_completed(context, since, until)
        except VerticaError as exc:
            if not self.config.include_resource_pool:
                raise
            if not self._pool_warned:
                LOGGER.warning(
                    "query resource-pool join failed; retrying without pool attribution: %s", exc
                )
                self._pool_warned = True
            rows = self._query_completed(
                context, since, until, include_resource_pool=False
            )
        active_rows = self._query_active(context)

        new_seen = set(self._seen)
        new_completed_long = set(self._completed_long)
        new_active_long = dict(self._active_long)
        counts: dict[tuple[tuple[str, Any], ...], int] = defaultdict(int)
        errors: dict[tuple[tuple[str, Any], ...], int] = defaultdict(int)
        durations: dict[tuple[tuple[str, Any], ...], list[float]] = defaultdict(list)
        memories: dict[tuple[tuple[str, Any], ...], list[float]] = defaultdict(list)
        attrs_by_key: dict[tuple[tuple[str, Any], ...], dict[str, Any]] = {}
        resource_by_attr: dict[tuple[tuple[str, Any], ...], Any] = {}
        result = CollectorResult()
        since_ns = _dt_ns(since)
        now_ns = time.time_ns()

        for row in rows:
            key = self._key(row)
            if key in new_seen:
                continue
            new_seen.add(key)
            node = str(row.get("node_name") or "unknown")
            resource = context.resource_for_node(node)
            attributes = self._attributes(row)
            attr_key = tuple(sorted(attributes.items()))
            attrs_by_key[attr_key] = attributes
            resource_by_attr[attr_key] = resource
            counts[attr_key] += 1
            success = bool(row.get("success"))
            error_count = int(row.get("error_count") or 0)
            if not success or error_count:
                errors[attr_key] += 1
            duration_ms = row.get("request_duration_ms")
            if duration_ms is None:
                start = row.get("start_timestamp")
                end = row.get("end_timestamp")
                if isinstance(start, datetime) and isinstance(end, datetime):
                    duration_ms = (end - start).total_seconds() * 1000.0
            if duration_ms is not None:
                durations[attr_key].append(max(0.0, float(duration_ms)) / 1000.0)
            memory = row.get("memory_acquired_mb")
            if memory is not None:
                memories[attr_key].append(max(0.0, float(memory)))

            if (
                duration_ms is not None
                and float(duration_ms) >= self.config.long_running_threshold * 1000
                and key not in new_completed_long
            ):
                result.logs.append(
                    self._event(context, row, duration_ms=float(duration_ms), active=False)
                )
                new_completed_long.add(key)

        for attr_key, attributes in attrs_by_key.items():
            resource = resource_by_attr.get(attr_key, context.base_resource)
            result.metrics.append(
                MetricPoint(
                    name="vertica.query.count",
                    value=counts[attr_key],
                    unit="{query}",
                    description="Completed Vertica queries",
                    attributes=attributes,
                    resource=resource,
                    kind="sum",
                    is_monotonic=True,
                    aggregation_temporality="delta",
                    timestamp_ns=now_ns,
                    start_time_ns=since_ns,
                )
            )
            if errors.get(attr_key):
                result.metrics.append(
                    MetricPoint(
                        name="vertica.query.error.count",
                        value=errors[attr_key],
                        unit="{query}",
                        description="Completed Vertica queries with errors",
                        attributes=attributes,
                        resource=resource,
                        kind="sum",
                        is_monotonic=True,
                        aggregation_temporality="delta",
                        timestamp_ns=now_ns,
                        start_time_ns=since_ns,
                    )
                )
            if durations.get(attr_key):
                result.metrics.append(
                    MetricPoint(
                        name="vertica.query.duration",
                        value=histogram_from_values(
                            durations[attr_key], self.config.duration_buckets
                        ),
                        unit="s",
                        description="Vertica query duration",
                        attributes=attributes,
                        resource=resource,
                        kind="histogram",
                        aggregation_temporality="delta",
                        timestamp_ns=now_ns,
                        start_time_ns=since_ns,
                    )
                )
            if memories.get(attr_key):
                memory_values = [value * 1024 * 1024 for value in memories[attr_key]]
                memory_bounds = [value * 1024 * 1024 for value in self.config.memory_buckets_mb]
                result.metrics.append(
                    MetricPoint(
                        name="vertica.query.memory.acquired",
                        value=histogram_from_values(memory_values, memory_bounds),
                        unit="By",
                        description="Memory acquired by Vertica queries",
                        attributes=attributes,
                        resource=resource,
                        kind="histogram",
                        aggregation_temporality="delta",
                        timestamp_ns=now_ns,
                        start_time_ns=since_ns,
                    )
                )

        # Active queries are reported as events only.  This avoids counting a
        # query twice when it is both observed running and later completed.
        for row in active_rows:
            key = self._key(row)
            start = row.get("start_timestamp")
            if not isinstance(start, datetime):
                continue
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            elapsed_ms = max(0.0, (now - start).total_seconds() * 1000.0)
            if elapsed_ms < self.config.long_running_threshold * 1000:
                continue
            last = new_active_long.get(key)
            if last is not None and (now_ns - last) < self.config.long_running_repeat * 1e9:
                continue
            result.logs.append(
                self._event(context, row, duration_ms=elapsed_ms, active=True)
            )
            new_active_long[key] = now_ns

        result.stats = {
            "completed_queries": len(rows),
            "active_queries": len(active_rows),
            "events": len(result.logs),
        }

        def commit() -> None:
            self._last_end = until
            self._seen = _trim_seen(new_seen)
            self._completed_long = _trim_seen(new_completed_long)
            self._active_long = new_active_long

        result.commit = commit
        return result

def _seconds_delta(seconds: float):
    from datetime import timedelta

    return timedelta(seconds=seconds)


def _trim_seen(values: set[Any]) -> set[Any]:
    if len(values) <= SEEN_LIMIT:
        return values
    # Keep an arbitrary but bounded recent subset.  Query IDs are unique, and
    # the overlap window means only recent IDs matter for deduplication.
    return set(list(values)[-SEEN_LIMIT // 2 :])
