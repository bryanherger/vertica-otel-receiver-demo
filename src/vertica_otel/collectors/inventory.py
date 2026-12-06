"""Inventory and system-table metrics.

Prometheus exposition is excellent for time series, but it cannot express all of
the inventory information Vertica exposes through system tables.  This collector
polls a small, stable set of ``v_catalog`` and ``v_monitor`` views and emits
node, resource-pool, host, and query-status metrics.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..config import InventoryCollectorConfig
from ..models import CollectorResult, MetricPoint
from ..vertica_client import VerticaError
from .base import CollectorContext

LOGGER = logging.getLogger(__name__)



def _num(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _iso(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


class InventoryCollector:
    name = "inventory"

    def __init__(self, config: InventoryCollectorConfig):
        self.config = config
        self.interval = config.interval

    def _safe_query(
        self, context: CollectorContext, sql: str, section: str
    ) -> list[dict[str, Any]]:
        try:
            return context.client.query(sql)
        except VerticaError as exc:
            LOGGER.warning("inventory collector: %s unavailable: %s", section, exc)
            context.self_metrics.increment(
                "vertica_otel_collector_errors_total", {"collector": self.name, "section": section}
            )
            return []

    def collect(self, context: CollectorContext) -> CollectorResult:
        result = CollectorResult()
        stats: dict[str, int] = {}
        now = time.time_ns()

        def add(
            name: str,
            value: float | int,
            *,
            resource: Any = None,
            unit: str = "1",
            description: str = "",
            attributes: dict[str, Any] | None = None,
            kind: str = "gauge",
            monotonic: bool = False,
            temporality: str = "cumulative",
        ) -> None:
            result.metrics.append(
                MetricPoint(
                    name=name,
                    value=value,
                    unit=unit,
                    description=description,
                    attributes=attributes or {},
                    resource=resource or context.base_resource,
                    kind=kind,
                    is_monotonic=monotonic,
                    aggregation_temporality=temporality,
                    timestamp_ns=now,
                )
            )

        # ---- Nodes ---------------------------------------------------------
        nodes = self._safe_query(
            context,
            "SELECT node_name, node_id, node_state, is_primary, is_readonly, subcluster_name, "
            "node_address, export_address, node_type, build_info, last_msg_from_node_at, "
            "node_down_since FROM v_catalog.nodes ORDER BY node_name",
            "v_catalog.nodes",
        )
        if nodes:
            stats["nodes"] = len(nodes)
            up = 0
            for node in nodes:
                node_name = str(node.get("node_name", "unknown"))
                state = str(node.get("node_state", "UNKNOWN"))
                is_up = state.upper() == "UP"
                up += int(is_up)
                resource = context.resource_for_node(node_name)
                add(
                    "vertica.node.info",
                    1,
                    resource=resource,
                    description="Vertica node inventory information",
                    attributes={
                        "vertica.node.state": state,
                        "vertica.node.primary": bool(node.get("is_primary")),
                        "vertica.node.readonly": bool(node.get("is_readonly")),
                        "vertica.node.subcluster": str(node.get("subcluster_name") or ""),
                        "vertica.node.address": str(node.get("node_address") or ""),
                        "vertica.node.export_address": str(node.get("export_address") or ""),
                        "vertica.node.type": str(node.get("node_type") or ""),
                        "vertica.node.build_info": str(node.get("build_info") or ""),
                        "vertica.node.down_since": _iso(node.get("node_down_since")),
                    },
                )
                add(
                    "vertica.node.up",
                    1 if is_up else 0,
                    resource=resource,
                    description="Whether the Vertica node is up",
                )
            add(
                "vertica.node.count",
                len(nodes),
                unit="{node}",
                description="Number of nodes known to the cluster",
            )
            add(
                "vertica.node.up.count",
                up,
                unit="{node}",
                description="Number of nodes currently up",
            )
            add(
                "vertica.node.down.count",
                len(nodes) - up,
                unit="{node}",
                description="Number of nodes currently down",
            )

        # ---- Database identity --------------------------------------------
        databases = self._safe_query(
            context,
            "SELECT database_name, owner_name, start_time, export_subnet "
            "FROM v_catalog.databases",
            "v_catalog.databases",
        )
        for database in databases:
            add(
                "vertica.database.info",
                1,
                description="Vertica database inventory information",
                attributes={
                    "vertica.database.owner": str(database.get("owner_name") or ""),
                    "vertica.database.start_time": _iso(database.get("start_time")),
                    "vertica.database.export_subnet": str(database.get("export_subnet") or ""),
                },
            )

        # ---- Subclusters (available in Eon clusters) ----------------------
        subclusters = self._safe_query(
            context,
            "SELECT subcluster_name, is_default, is_primary, control_set_size "
            "FROM v_catalog.subclusters ORDER BY subcluster_name",
            "v_catalog.subclusters",
        )
        for subcluster in subclusters:
            name = str(subcluster.get("subcluster_name") or "unknown")
            add(
                "vertica.subcluster.info",
                1,
                description="Vertica subcluster inventory information",
                attributes={
                    "vertica.subcluster": name,
                    "vertica.subcluster.default": bool(subcluster.get("is_default")),
                    "vertica.subcluster.primary": bool(subcluster.get("is_primary")),
                    "vertica.subcluster.control_set_size": _int(
                        subcluster.get("control_set_size")
                    ),
                },
            )

        # ---- Resource pools ------------------------------------------------
        pools = self._safe_query(
            context,
            "SELECT node_name, pool_name, is_internal, memory_size_kb, memory_size_actual_kb, "
            "memory_inuse_kb, general_memory_borrowed_kb, max_memory_size_kb, "
            "max_query_memory_size_kb, running_query_count, planned_concurrency, max_concurrency "
            "FROM v_monitor.resource_pool_status ORDER BY node_name, pool_name",
            "v_monitor.resource_pool_status",
        )
        for pool in pools:
            node_name = str(pool.get("node_name") or "unknown")
            resource = context.resource_for_node(node_name)
            attributes = {
                "vertica.pool.name": str(pool.get("pool_name") or ""),
                "vertica.pool.internal": bool(pool.get("is_internal")),
            }
            add(
                "vertica.resource_pool.memory.size",
                _num(pool.get("memory_size_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Configured resource pool memory size",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.memory.usage",
                _num(pool.get("memory_size_actual_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Actual resource pool memory size",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.memory.in_use",
                _num(pool.get("memory_inuse_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Resource pool memory currently in use",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.memory.borrowed",
                _num(pool.get("general_memory_borrowed_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Memory borrowed from the general pool",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.memory.limit",
                _num(pool.get("max_memory_size_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Maximum resource pool memory",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.query.running",
                _int(pool.get("running_query_count")),
                resource=resource,
                unit="{query}",
                description="Queries currently running in the resource pool",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.concurrency.planned",
                _int(pool.get("planned_concurrency")),
                resource=resource,
                unit="{thread}",
                description="Planned resource pool concurrency",
                attributes=attributes,
            )
            add(
                "vertica.resource_pool.concurrency.max",
                _int(pool.get("max_concurrency")),
                resource=resource,
                unit="{thread}",
                description="Maximum resource pool concurrency",
                attributes=attributes,
            )
        if pools:
            stats["resource_pools"] = len(pools)

        # ---- Host resources ------------------------------------------------
        if self.config.include_host_resources:
            hosts = self._safe_query(
                context,
                "SELECT host_name, total_memory_bytes, total_memory_free_bytes, "
                "total_swap_memory_bytes, total_swap_memory_free_bytes, processor_core_count, "
                "processor_count, opened_file_count, open_files_limit, disk_space_total_mb, "
                "disk_space_used_mb, disk_space_free_mb, epoch "
                "FROM v_monitor.host_resources ORDER BY host_name",
                "v_monitor.host_resources",
            )
            for host in hosts:
                host_name = str(host.get("host_name") or "unknown")
                resource = context.base_resource.merged(
                    {"host.name": host_name, "vertica.host.name": host_name}
                )
                total_memory = _num(host.get("total_memory_bytes"))
                free_memory = _num(host.get("total_memory_free_bytes"))
                memory_used = max(0.0, total_memory - free_memory)
                add(
                    "system.memory.limit",
                    total_memory,
                    resource=resource,
                    unit="By",
                    description="Total physical memory",
                )
                add(
                    "system.memory.usage",
                    memory_used,
                    resource=resource,
                    unit="By",
                    description="Used physical memory",
                )
                add(
                    "system.memory.utilization",
                    memory_used / total_memory if total_memory else 0.0,
                    resource=resource,
                    unit="1",
                    description="Physical memory utilization ratio",
                )
                total_swap = _num(host.get("total_swap_memory_bytes"))
                free_swap = _num(host.get("total_swap_memory_free_bytes"))
                add(
                    "system.swap.limit",
                    total_swap,
                    resource=resource,
                    unit="By",
                    description="Total swap space",
                )
                add(
                    "system.swap.usage",
                    max(0.0, total_swap - free_swap),
                    resource=resource,
                    unit="By",
                    description="Used swap space",
                )
                total_disk = _num(host.get("disk_space_total_mb")) * 1024 * 1024
                used_disk = _num(host.get("disk_space_used_mb")) * 1024 * 1024
                add(
                    "system.filesystem.limit",
                    total_disk,
                    resource=resource,
                    unit="By",
                    description="Total filesystem capacity",
                )
                add(
                    "system.filesystem.usage",
                    used_disk,
                    resource=resource,
                    unit="By",
                    description="Used filesystem space",
                )
                add(
                    "system.filesystem.utilization",
                    used_disk / total_disk if total_disk else 0.0,
                    resource=resource,
                    unit="1",
                    description="Filesystem utilization ratio",
                )
                add(
                    "system.cpu.logical.count",
                    _int(host.get("processor_count")),
                    resource=resource,
                    unit="{cpu}",
                    description="Logical CPU count",
                )
                add(
                    "system.cpu.physical.count",
                    _int(host.get("processor_core_count")),
                    resource=resource,
                    unit="{core}",
                    description="Physical CPU core count",
                )
                add(
                    "vertica.host.open_files",
                    _int(host.get("opened_file_count")),
                    resource=resource,
                    unit="{file}",
                    description="Open file handles on the host",
                )
                add(
                    "vertica.host.open_files.limit",
                    _int(host.get("open_files_limit")),
                    resource=resource,
                    unit="{file}",
                    description="Open file handle limit",
                )
                add(
                    "vertica.host.epoch",
                    _int(host.get("epoch")),
                    resource=resource,
                    unit="{epoch}",
                    description="Current host epoch",
                )
            if hosts:
                stats["hosts"] = len(hosts)

        # ---- Per-node process resources -----------------------------------
        node_resources = self._safe_query(
            context,
            "SELECT node_name, host_name, process_resident_set_size_bytes, "
            "process_size_bytes, process_data_memory_size_bytes, process_dirty_memory_size_bytes, "
            "process_shared_memory_size_bytes, process_text_memory_size_bytes, "
            "process_library_memory_size_bytes, node_port, data_port "
            "FROM v_monitor.node_resources ORDER BY node_name",
            "v_monitor.node_resources",
        )
        for node in node_resources:
            node_name = str(node.get("node_name") or "unknown")
            resource = context.resource_for_node(node_name)
            attributes = {"vertica.node.host": str(node.get("host_name") or "")}
            add(
                "vertica.node.process.memory.resident",
                _num(node.get("process_resident_set_size_bytes")),
                resource=resource,
                unit="By",
                description="Resident memory of the Vertica process",
                attributes=attributes,
            )
            add(
                "vertica.node.process.memory.size",
                _num(node.get("process_size_bytes")),
                resource=resource,
                unit="By",
                description="Virtual memory size of the Vertica process",
                attributes=attributes,
            )
            add(
                "vertica.node.process.memory.data",
                _num(node.get("process_data_memory_size_bytes")),
                resource=resource,
                unit="By",
                description="Data segment memory of the Vertica process",
                attributes=attributes,
            )
            add(
                "vertica.node.process.memory.shared",
                _num(node.get("process_shared_memory_size_bytes")),
                resource=resource,
                unit="By",
                description="Shared memory of the Vertica process",
                attributes=attributes,
            )
            add(
                "vertica.node.port",
                _int(node.get("node_port")),
                resource=resource,
                unit="{port}",
                description="Vertica node port",
                attributes=attributes,
            )
            add(
                "vertica.node.data_port",
                _int(node.get("data_port")),
                resource=resource,
                unit="{port}",
                description="Vertica node data port",
                attributes=attributes,
            )
        if node_resources:
            stats["node_resources"] = len(node_resources)

        # ---- Query/session counters ---------------------------------------
        query_metrics = self._safe_query(
            context,
            "SELECT node_name, running_query_count, executed_query_count, "
            "active_user_session_count, active_system_session_count, total_user_session_count, "
            "total_system_session_count, total_active_session_count, total_session_count "
            "FROM v_monitor.query_metrics ORDER BY node_name",
            "v_monitor.query_metrics",
        )
        for row in query_metrics:
            node_name = str(row.get("node_name") or "unknown")
            resource = context.resource_for_node(node_name)
            add(
                "vertica.query.running",
                _int(row.get("running_query_count")),
                resource=resource,
                unit="{query}",
                description="Queries currently running",
            )
            add(
                "vertica.query.executed",
                _int(row.get("executed_query_count")),
                resource=resource,
                unit="{query}",
                description="Queries executed since the node started",
            )
            for session_type, active_key, total_key in (
                ("user", "active_user_session_count", "total_user_session_count"),
                ("system", "active_system_session_count", "total_system_session_count"),
            ):
                add(
                    "vertica.session.active",
                    _int(row.get(active_key)),
                    resource=resource,
                    unit="{session}",
                    description="Active sessions",
                    attributes={"vertica.session.type": session_type},
                )
                add(
                    "vertica.session.total",
                    _int(row.get(total_key)),
                    resource=resource,
                    unit="{session}",
                    description="Total sessions",
                    attributes={"vertica.session.type": session_type},
                )
            add(
                "vertica.session.active.total",
                _int(row.get("total_active_session_count")),
                resource=resource,
                unit="{session}",
                description="Total active sessions",
            )
            add(
                "vertica.session.total.all",
                _int(row.get("total_session_count")),
                resource=resource,
                unit="{session}",
                description="Total sessions of all types",
            )
        if query_metrics:
            stats["query_metrics"] = len(query_metrics)

        # ---- Resource usage / ROS -----------------------------------------
        resource_usage = self._safe_query(
            context,
            "SELECT node_name, request_count, local_request_count, request_queue_depth, "
            "active_thread_count, open_file_handle_count, memory_requested_kb, "
            "address_space_requested_kb, ros_used_bytes, ros_row_count, "
            "resource_request_reject_count, resource_request_timeout_count, "
            "resource_request_cancel_count, disk_space_request_reject_count, "
            "failed_volume_reject_count, tokens_used, tokens_available "
            "FROM v_monitor.resource_usage ORDER BY node_name",
            "v_monitor.resource_usage",
        )
        for row in resource_usage:
            node_name = str(row.get("node_name") or "unknown")
            resource = context.resource_for_node(node_name)
            add(
                "vertica.resource.request.count",
                _int(row.get("request_count")),
                resource=resource,
                unit="{request}",
                description="Resource requests on the node",
            )
            add(
                "vertica.resource.request.local.count",
                _int(row.get("local_request_count")),
                resource=resource,
                unit="{request}",
                description="Local resource requests on the node",
            )
            add(
                "vertica.resource.queue.depth",
                _int(row.get("request_queue_depth")),
                resource=resource,
                unit="{request}",
                description="Resource request queue depth",
            )
            add(
                "vertica.resource.thread.active",
                _int(row.get("active_thread_count")),
                resource=resource,
                unit="{thread}",
                description="Active Vertica threads",
            )
            add(
                "vertica.resource.file.open",
                _int(row.get("open_file_handle_count")),
                resource=resource,
                unit="{file}",
                description="Open file handles",
            )
            add(
                "vertica.resource.memory.requested",
                _num(row.get("memory_requested_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Memory requested by Vertica",
            )
            add(
                "vertica.resource.address_space.requested",
                _num(row.get("address_space_requested_kb")) * 1024,
                resource=resource,
                unit="By",
                description="Address space requested by Vertica",
            )
            add(
                "vertica.ros.used",
                _num(row.get("ros_used_bytes")),
                resource=resource,
                unit="By",
                description="ROS storage used",
            )
            add(
                "vertica.ros.rows",
                _int(row.get("ros_row_count")),
                resource=resource,
                unit="{row}",
                description="Rows stored in ROS",
            )
            for key, metric in (
                ("resource_request_reject_count", "vertica.resource.request.rejected"),
                ("resource_request_timeout_count", "vertica.resource.request.timeout"),
                ("resource_request_cancel_count", "vertica.resource.request.cancelled"),
                ("disk_space_request_reject_count", "vertica.resource.disk.rejected"),
                ("failed_volume_reject_count", "vertica.resource.volume.rejected"),
            ):
                add(
                    metric,
                    _int(row.get(key)),
                    resource=resource,
                    unit="{request}",
                    description="Vertica resource rejection/timeout counter",
                )
        if resource_usage:
            stats["resource_usage"] = len(resource_usage)

        # ---- Latest system sample ------------------------------------------
        if self.config.include_system_resource_usage:
            system_rows = self._safe_query(
                context,
                "SELECT * FROM (SELECT node_name, end_time, average_memory_usage_percent, "
                "average_cpu_usage_percent, net_rx_kbytes_per_second, "
                "net_tx_kbytes_per_second, io_read_kbytes_per_second, "
                "io_written_kbytes_per_second, "
                "ROW_NUMBER() OVER (PARTITION BY node_name ORDER BY end_time DESC) AS rn "
                "FROM v_monitor.system_resource_usage "
                "WHERE end_time >= now() - interval '1 hour') x WHERE rn = 1",
                "v_monitor.system_resource_usage",
            )
            for row in system_rows:
                node_name = str(row.get("node_name") or "unknown")
                resource = context.resource_for_node(node_name)
                add(
                    "system.cpu.utilization",
                    _num(row.get("average_cpu_usage_percent")) / 100.0,
                    resource=resource,
                    unit="1",
                    description="Average CPU utilization ratio",
                )
                add(
                    "system.memory.utilization",
                    _num(row.get("average_memory_usage_percent")) / 100.0,
                    resource=resource,
                    unit="1",
                    description="Average memory utilization ratio",
                )
                for key, direction in (
                    ("net_rx_kbytes_per_second", "receive"),
                    ("net_tx_kbytes_per_second", "transmit"),
                ):
                    add(
                        "system.network.io",
                        _num(row.get(key)) * 1024,
                        resource=resource,
                        unit="By/s",
                        description="Network throughput",
                        attributes={"network.io.direction": direction},
                    )
                for key, direction in (
                    ("io_read_kbytes_per_second", "read"),
                    ("io_written_kbytes_per_second", "write"),
                ):
                    add(
                        "system.disk.io",
                        _num(row.get(key)) * 1024,
                        resource=resource,
                        unit="By/s",
                        description="Disk throughput",
                        attributes={"disk.io.direction": direction},
                    )
            if system_rows:
                stats["system_resource_usage"] = len(system_rows)

        result.stats = stats
        return result
