from __future__ import annotations

from datetime import datetime, timezone

from vertica_otel.collectors.base import CollectorContext
from vertica_otel.collectors.inventory import InventoryCollector
from vertica_otel.config import AppConfig, InventoryCollectorConfig
from vertica_otel.models import Resource
from vertica_otel.selfmetrics import SelfMetrics


class FakeClient:
    def query(self, sql: str, params=None):  # noqa: ANN001
        if "v_catalog.nodes" in sql:
            return [
                {
                    "node_name": "v_eedb_node0001",
                    "node_id": 1,
                    "node_state": "UP",
                    "is_primary": True,
                    "is_readonly": False,
                    "subcluster_name": None,
                    "node_address": "127.0.0.1",
                    "export_address": "127.0.0.1",
                    "node_type": "PERMANENT",
                    "build_info": "v26",
                    "last_msg_from_node_at": datetime.now(timezone.utc),
                    "node_down_since": None,
                }
            ]
        if "v_catalog.databases" in sql:
            return [
                {
                    "database_name": "eedb",
                    "owner_name": "dbadmin",
                    "start_time": datetime.now(timezone.utc),
                    "export_subnet": 0,
                }
            ]
        if "v_catalog.subclusters" in sql:
            return []
        if "v_monitor.resource_pool_status" in sql:
            return [
                {
                    "node_name": "v_eedb_node0001",
                    "pool_name": "general",
                    "is_internal": True,
                    "memory_size_kb": 1000,
                    "memory_size_actual_kb": 900,
                    "memory_inuse_kb": 100,
                    "general_memory_borrowed_kb": 10,
                    "max_memory_size_kb": 2000,
                    "max_query_memory_size_kb": 500,
                    "running_query_count": 2,
                    "planned_concurrency": 4,
                    "max_concurrency": 8,
                }
            ]
        if "v_monitor.host_resources" in sql:
            return [
                {
                    "host_name": "dbhost",
                    "total_memory_bytes": 1000,
                    "total_memory_free_bytes": 400,
                    "total_swap_memory_bytes": 200,
                    "total_swap_memory_free_bytes": 100,
                    "processor_core_count": 8,
                    "processor_count": 2,
                    "opened_file_count": 10,
                    "open_files_limit": 100,
                    "disk_space_total_mb": 100,
                    "disk_space_used_mb": 40,
                    "disk_space_free_mb": 60,
                    "epoch": 7,
                }
            ]
        if "v_monitor.node_resources" in sql:
            return [
                {
                    "node_name": "v_eedb_node0001",
                    "host_name": "dbhost",
                    "process_resident_set_size_bytes": 500,
                    "process_size_bytes": 1000,
                    "process_data_memory_size_bytes": 300,
                    "process_shared_memory_size_bytes": 100,
                    "node_port": 5433,
                    "data_port": 5434,
                }
            ]
        if "v_monitor.query_metrics" in sql:
            return [
                {
                    "node_name": "v_eedb_node0001",
                    "running_query_count": 1,
                    "executed_query_count": 99,
                    "active_user_session_count": 1,
                    "active_system_session_count": 2,
                    "total_user_session_count": 10,
                    "total_system_session_count": 20,
                    "total_active_session_count": 3,
                    "total_session_count": 30,
                }
            ]
        if "v_monitor.resource_usage" in sql:
            return [
                {
                    "node_name": "v_eedb_node0001",
                    "request_count": 5,
                    "local_request_count": 4,
                    "request_queue_depth": 1,
                    "active_thread_count": 6,
                    "open_file_handle_count": 7,
                    "memory_requested_kb": 100,
                    "address_space_requested_kb": 200,
                    "ros_used_bytes": 300,
                    "ros_row_count": 400,
                    "resource_request_reject_count": 0,
                    "resource_request_timeout_count": 0,
                    "resource_request_cancel_count": 0,
                    "disk_space_request_reject_count": 0,
                    "failed_volume_reject_count": 0,
                }
            ]
        if "v_monitor.system_resource_usage" in sql:
            return [
                {
                    "node_name": "v_eedb_node0001",
                    "end_time": datetime.now(timezone.utc),
                    "average_memory_usage_percent": 50,
                    "average_cpu_usage_percent": 25,
                    "net_rx_kbytes_per_second": 1,
                    "net_tx_kbytes_per_second": 2,
                    "io_read_kbytes_per_second": 3,
                    "io_written_kbytes_per_second": 4,
                }
            ]
        return []


def test_inventory_metrics() -> None:
    context = CollectorContext(
        config=AppConfig(),
        client=FakeClient(),  # type: ignore[arg-type]
        base_resource=Resource({"service.name": "vertica", "db.system": "vertica"}),
        self_metrics=SelfMetrics(),
    )
    collector = InventoryCollector(InventoryCollectorConfig(interval=1))
    result = collector.collect(context)
    by_name = {point.name: point for point in result.metrics}
    assert by_name["vertica.node.count"].value == 1
    assert by_name["vertica.node.up"].value == 1
    assert by_name["vertica.resource_pool.memory.usage"].value == 900 * 1024
    assert by_name["vertica.resource_pool.query.running"].value == 2
    assert by_name["system.memory.usage"].value == 600
    assert by_name["system.cpu.utilization"].value == 0.25
    assert by_name["vertica.query.running"].value == 1
    assert by_name["vertica.ros.used"].value == 300
    assert by_name["vertica.node.process.memory.resident"].value == 500
    assert result.stats["nodes"] == 1
