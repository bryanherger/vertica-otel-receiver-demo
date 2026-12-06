"""Long-running collection service and one-shot collection orchestration."""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from . import __version__
from .collectors import InventoryCollector, LogCollector, PrometheusCollector, QueryCollector
from .collectors.base import Collector, CollectorContext
from .config import AppConfig
from .health import HealthServer
from .models import Resource, TelemetryBatch
from .otlp.builder import build_logs_request, build_metrics_request
from .otlp.exporter import Exporter, ExportError, create_exporter
from .selfmetrics import SelfMetrics
from .vertica_client import VerticaClient

LOGGER = logging.getLogger(__name__)


@dataclass
class CollectionSummary:
    collectors: dict[str, int] = field(default_factory=dict)
    metrics: int = 0
    logs: int = 0
    exported: bool = False
    errors: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class VerticaOtelService:
    def __init__(self, config: AppConfig, exporter: Exporter | None = None):
        self.config = config
        self.client = VerticaClient(config.vertica)
        self.self_metrics = SelfMetrics()
        self.exporter = exporter
        self._owns_exporter = exporter is None
        self.base_resource = Resource({})
        self.collectors: list[Collector] = []
        self.context: CollectorContext | None = None
        self.health: HealthServer | None = None
        self._stop = threading.Event()
        self._last_collection_ok = False
        self._last_export_ok = False
        self._last_success_time = 0.0
        self._last_export_time = 0.0
        self._collector_status: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ setup
    def initialize(self) -> None:
        """Connect to Vertica, discover resource attributes, and build collectors."""

        self.client.connect()
        info = self.client.discover()
        nodes = info.get("nodes") or []
        first_node = str(nodes[0].get("node_name")) if nodes else ""
        instance_id = self.config.service.instance_id or first_node or socket.gethostname()
        version = str(info.get("version") or "unknown")
        database = str(info.get("database_name") or self.config.vertica.database)
        attributes: dict[str, Any] = {
            "service.name": self.config.service.name,
            "service.version": __version__,
            "service.instance.id": instance_id,
            "deployment.environment.name": self.config.service.environment,
            "telemetry.sdk.name": "vertica-otel-receiver",
            "telemetry.sdk.language": "python",
            "telemetry.sdk.version": __version__,
            "db.system": "vertica",
            "db.name": database,
            "db.namespace": database,
            "vertica.version": version,
            "vertica.mode": str(info.get("mode") or "unknown"),
            "vertica.cluster": database,
            "host.name": socket.gethostname(),
        }
        subcluster = ""
        for node in nodes:
            if str(node.get("node_name")) == first_node:
                subcluster = str(node.get("subcluster_name") or "")
                break
        if subcluster:
            attributes["vertica.subcluster"] = subcluster
        self.base_resource = Resource(attributes)
        self.context = CollectorContext(
            config=self.config,
            client=self.client,
            base_resource=self.base_resource,
            self_metrics=self.self_metrics,
        )
        self.collectors = []
        if self.config.collectors.prometheus.enabled:
            self.collectors.append(
                PrometheusCollector(
                    self.config.collectors.prometheus, self.config.vertica.metrics_endpoint
                )
            )
        if self.config.collectors.inventory.enabled:
            self.collectors.append(InventoryCollector(self.config.collectors.inventory))
        if self.config.collectors.queries.enabled:
            self.collectors.append(QueryCollector(self.config.collectors.queries))
        if self.config.collectors.logs.enabled and self.config.collectors.logs.files:
            self.collectors.append(LogCollector(self.config.collectors.logs))
        LOGGER.info(
            "initialized receiver for %s at %s:%s (version=%s, mode=%s, nodes=%s)",
            database,
            self.config.vertica.host,
            self.config.vertica.port,
            version,
            info.get("mode"),
            len(nodes),
        )

    def _ensure_exporter(self) -> Exporter:
        if self.exporter is None:
            self.exporter = create_exporter(self.config)
        return self.exporter

    # --------------------------------------------------------------- lifecycle
    def start_health_server(self) -> None:
        if not self.config.service.health.enabled:
            return
        self.health = HealthServer(
            self.config.service.health.host,
            self.config.service.health.port,
            self._ready_status,
            self.self_metrics,
        )
        self.health.start()

    def _ready_status(self) -> tuple[bool, dict[str, Any]]:
        ready = self._last_collection_ok and self._last_export_ok
        return ready, {
            "ready": ready,
            "database": self.base_resource.attributes.get("db.namespace", ""),
            "vertica_version": self.base_resource.attributes.get("vertica.version", ""),
            "last_success_timestamp": self._last_success_time,
            "last_export_timestamp": self._last_export_time,
            "collectors": self._collector_status,
        }

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        if self.health is not None:
            self.health.stop()
        for collector in self.collectors:
            close = getattr(collector, "close", None)
            if close is not None:
                with contextlib.suppress(Exception):
                    close()
        if self._owns_exporter and self.exporter is not None:
            self.exporter.close()
        self.client.close()

    def run(self) -> None:
        next_run: dict[str, float] = {}
        try:
            self.initialize()
            self._ensure_exporter()
            self.start_health_server()
            next_run = {collector.name: 0.0 for collector in self.collectors}
            LOGGER.info(
                "starting collection loop with %d collector(s): %s",
                len(self.collectors),
                ", ".join(collector.name for collector in self.collectors) or "none",
            )
            while not self._stop.is_set():
                now = time.monotonic()
                due = [
                    collector
                    for collector in self.collectors
                    if now >= next_run.get(collector.name, 0.0)
                ]
                if due:
                    self._run_collectors(due)
                    for collector in due:
                        next_run[collector.name] = time.monotonic() + collector.interval
                self._stop.wait(0.25)
        finally:
            self.close()

    def _run_collectors(self, collectors: list[Collector]) -> None:
        assert self.context is not None
        batch = TelemetryBatch()
        results: list[Any] = []
        successes = 0
        for collector in collectors:
            started = time.monotonic()
            self.self_metrics.increment(
                "vertica_otel_collector_runs_total", {"collector": collector.name}
            )
            try:
                result = collector.collect(self.context)
            except Exception as exc:
                self._collector_status[collector.name] = {
                    "ok": False,
                    "error": str(exc),
                    "duration_ms": round((time.monotonic() - started) * 1000, 2),
                }
                self.self_metrics.increment(
                    "vertica_otel_collector_errors_total", {"collector": collector.name}
                )
                LOGGER.error("collector %s failed: %s", collector.name, exc)
                continue
            successes += 1
            batch.extend(result.to_batch())
            results.append(result)
            self._collector_status[collector.name] = {
                "ok": True,
                "metrics": len(result.metrics),
                "logs": len(result.logs),
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
            }
            self.self_metrics.increment(
                "vertica_otel_collector_success_total", {"collector": collector.name}
            )
            self.self_metrics.increment(
                "vertica_otel_collected_metrics_total",
                {"collector": collector.name},
                len(result.metrics),
            )
            self.self_metrics.increment(
                "vertica_otel_collected_logs_total",
                {"collector": collector.name},
                len(result.logs),
            )
        if not batch:
            self._commit_results(results)
            self._last_collection_ok = successes > 0
            self._last_export_ok = successes > 0
            if successes > 0:
                self._last_success_time = time.time()
            self._set_readiness_gauges()
            return
        try:
            self._export_batch(batch)
        except ExportError as exc:
            self.self_metrics.increment("vertica_otel_export_errors_total")
            self.self_metrics.set_gauge("vertica_otel_ready", 0)
            self._last_export_ok = False
            LOGGER.error("OTLP export failed; collector cursors were not committed: %s", exc)
            self._set_readiness_gauges()
            return
        self._commit_results(results)
        self._last_collection_ok = True
        self._last_export_ok = True
        self._last_success_time = time.time()
        self._last_export_time = self._last_success_time
        self._set_readiness_gauges()
        LOGGER.info(
            "exported %d metric point(s) and %d log(s)",
            len(batch.metrics),
            len(batch.logs),
        )

    @staticmethod
    def _commit_results(results: list[Any]) -> None:
        for result in results:
            if result.commit is not None:
                try:
                    result.commit()
                except Exception as exc:
                    LOGGER.error("could not commit collector checkpoint: %s", exc)

    def _export_batch(self, batch: TelemetryBatch) -> None:
        exporter = self._ensure_exporter()
        for start in range(0, len(batch.metrics), self.config.otlp.batch_max_metrics):
            metric_chunk = batch.metrics[start : start + self.config.otlp.batch_max_metrics]
            request = build_metrics_request(metric_chunk)
            exporter.export_metrics(request)
            self.self_metrics.increment(
                "vertica_otel_exported_metrics_total", value=len(metric_chunk)
            )
        for start in range(0, len(batch.logs), self.config.otlp.batch_max_logs):
            log_chunk = batch.logs[start : start + self.config.otlp.batch_max_logs]
            request = build_logs_request(log_chunk)
            exporter.export_logs(request)
            self.self_metrics.increment(
                "vertica_otel_exported_logs_total", value=len(log_chunk)
            )

    def _set_readiness_gauges(self) -> None:
        ready = self._last_collection_ok and self._last_export_ok
        self.self_metrics.set_gauge("vertica_otel_ready", 1 if ready else 0)
        self.self_metrics.set_gauge(
            "vertica_otel_last_success_timestamp_seconds", self._last_success_time
        )
        self.self_metrics.set_gauge(
            "vertica_otel_last_export_timestamp_seconds", self._last_export_time
        )
        self.self_metrics.set_gauge(
            "vertica_otel_vertica_up", 1 if self.client.ping() else 0
        )

    # ------------------------------------------------------------ one-shot use
    def collect_once(self, *, export: bool = True, dry_run: bool = False) -> CollectionSummary:
        self.initialize()
        if export and not dry_run:
            self._ensure_exporter()
        assert self.context is not None
        summary = CollectionSummary()
        batch = TelemetryBatch()
        results: list[Any] = []
        for collector in self.collectors:
            try:
                result = collector.collect(self.context)
            except Exception as exc:
                summary.errors.append(f"{collector.name}: {exc}")
                LOGGER.error("collector %s failed: %s", collector.name, exc)
                continue
            summary.collectors[collector.name] = len(result.metrics) + len(result.logs)
            summary.metrics += len(result.metrics)
            summary.logs += len(result.logs)
            summary.stats[collector.name] = result.stats
            batch.extend(result.to_batch())
            results.append(result)
        if dry_run or not export:
            summary.exported = False
            return summary
        if batch:
            try:
                self._export_batch(batch)
            except ExportError as exc:
                summary.errors.append(str(exc))
                return summary
        self._commit_results(results)
        summary.exported = True
        return summary

    def discover_summary(self) -> dict[str, Any]:
        if not self.base_resource.attributes:
            self.initialize()
        info = self.client.discover()
        info["resource"] = dict(self.base_resource.attributes)
        return info
