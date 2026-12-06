# Metrics reference

Metric names follow OpenTelemetry naming rules: lowercase, dot-separated, no unit suffix. Units use UCUM-style strings (`By`, `s`, `1`, `{query}`, `{node}`).

The receiver emits metrics from three paths:

1. **SQL inventory** — stable metrics from `v_catalog` / `v_monitor`.
2. **Query telemetry** — deltas and histograms from `v_monitor.query_requests`.
3. **Prometheus endpoint** — whatever `/v1/metrics` exposes, normalized by the mapping file.

Metrics with a `vertica.*` namespace are Vertica-specific extensions. Metrics such as `system.cpu.utilization` follow OpenTelemetry semantic conventions where a good match exists.

## Node and database inventory

| Metric | Type | Unit | Source | Attributes |
|---|---|---|---|---|
| `vertica.node.info` | gauge | `1` | `v_catalog.nodes` | `vertica.node.state`, `vertica.node.primary`, `vertica.node.readonly`, `vertica.node.subcluster`, `vertica.node.address`, `vertica.node.export_address`, `vertica.node.type`, `vertica.node.build_info`, `vertica.node.down_since` |
| `vertica.node.up` | gauge | `1` | `v_catalog.nodes` | node resource |
| `vertica.node.count` | gauge | `{node}` | `v_catalog.nodes` | service resource |
| `vertica.node.up.count` | gauge | `{node}` | `v_catalog.nodes` | service resource |
| `vertica.node.down.count` | gauge | `{node}` | `v_catalog.nodes` | service resource |
| `vertica.database.info` | gauge | `1` | `v_catalog.databases` | `vertica.database.owner`, `vertica.database.start_time`, `vertica.database.export_subnet` |
| `vertica.subcluster.info` | gauge | `1` | `v_catalog.subclusters` | `vertica.subcluster`, `vertica.subcluster.default`, `vertica.subcluster.primary`, `vertica.subcluster.control_set_size` |

`vertica.subcluster.info` is emitted only when the view is populated (typically Eon clusters).

## Resource pools

| Metric | Type | Unit | Source | Attributes |
|---|---|---|---|---|
| `vertica.resource_pool.memory.size` | gauge | `By` | `v_monitor.resource_pool_status.memory_size_kb` | `vertica.pool.name`, `vertica.pool.internal` |
| `vertica.resource_pool.memory.usage` | gauge | `By` | `memory_size_actual_kb` | same |
| `vertica.resource_pool.memory.in_use` | gauge | `By` | `memory_inuse_kb` | same |
| `vertica.resource_pool.memory.borrowed` | gauge | `By` | `general_memory_borrowed_kb` | same |
| `vertica.resource_pool.memory.limit` | gauge | `By` | `max_memory_size_kb` | same |
| `vertica.resource_pool.query.running` | gauge | `{query}` | `running_query_count` | same |
| `vertica.resource_pool.concurrency.planned` | gauge | `{thread}` | `planned_concurrency` | same |
| `vertica.resource_pool.concurrency.max` | gauge | `{thread}` | `max_concurrency` | same |

## Query telemetry

Completed queries are aggregated per node and per query attribute set. Counts and histograms are **delta** metrics with an explicit start time.

| Metric | Type | Unit | Description |
|---|---|---|---|
| `vertica.query.count` | sum (delta, monotonic) | `{query}` | Completed queries |
| `vertica.query.error.count` | sum (delta, monotonic) | `{query}` | Completed queries with an error |
| `vertica.query.duration` | histogram (delta) | `s` | Query duration |
| `vertica.query.memory.acquired` | histogram (delta) | `By` | Memory acquired by completed queries |

Common attributes:

- `vertica.query.user`
- `vertica.query.type` (`QUERY`, `SET`, `LOAD`, ...)
- `vertica.query.success` (boolean)
- `vertica.query.resource_pool` (when the optional join succeeds)
- `vertica.query.label` (when non-empty)

`vertica.query.count` and `vertica.query.error.count` are emitted as OTLP `Sum` with `aggregation_temporality=DELTA` and `is_monotonic=true`. Histograms use delta temporality and the configured bucket boundaries.

## Sessions and resource usage

| Metric | Type | Unit | Source |
|---|---|---|---|
| `vertica.query.running` | gauge | `{query}` | `v_monitor.query_metrics` |
| `vertica.query.executed` | gauge | `{query}` | `executed_query_count` |
| `vertica.session.active` | gauge | `{session}` | `active_*_session_count`, attribute `vertica.session.type=user\|system` |
| `vertica.session.total` | gauge | `{session}` | `total_*_session_count`, same attribute |
| `vertica.session.active.total` | gauge | `{session}` | `total_active_session_count` |
| `vertica.session.total.all` | gauge | `{session}` | `total_session_count` |
| `vertica.resource.request.count` | gauge | `{request}` | `v_monitor.resource_usage` |
| `vertica.resource.request.local.count` | gauge | `{request}` | `local_request_count` |
| `vertica.resource.queue.depth` | gauge | `{request}` | `request_queue_depth` |
| `vertica.resource.thread.active` | gauge | `{thread}` | `active_thread_count` |
| `vertica.resource.file.open` | gauge | `{file}` | `open_file_handle_count` |
| `vertica.resource.memory.requested` | gauge | `By` | `memory_requested_kb * 1024` |
| `vertica.resource.address_space.requested` | gauge | `By` | `address_space_requested_kb * 1024` |
| `vertica.ros.used` | gauge | `By` | `ros_used_bytes` |
| `vertica.ros.rows` | gauge | `{row}` | `ros_row_count` |
| `vertica.resource.request.rejected` | gauge | `{request}` | `resource_request_reject_count` |
| `vertica.resource.request.timeout` | gauge | `{request}` | `resource_request_timeout_count` |
| `vertica.resource.request.cancelled` | gauge | `{request}` | `resource_request_cancel_count` |
| `vertica.resource.disk.rejected` | gauge | `{request}` | `disk_space_request_reject_count` |
| `vertica.resource.volume.rejected` | gauge | `{request}` | `failed_volume_reject_count` |

## Host and process metrics

| Metric | Type | Unit | Source |
|---|---|---|---|
| `system.memory.limit` | gauge | `By` | `host_resources.total_memory_bytes` |
| `system.memory.usage` | gauge | `By` | total minus free |
| `system.memory.utilization` | gauge | `1` | usage / limit |
| `system.swap.limit` | gauge | `By` | total swap |
| `system.swap.usage` | gauge | `By` | swap minus free |
| `system.filesystem.limit` | gauge | `By` | `disk_space_total_mb` converted |
| `system.filesystem.usage` | gauge | `By` | `disk_space_used_mb` converted |
| `system.filesystem.utilization` | gauge | `1` | usage / limit |
| `system.cpu.logical.count` | gauge | `{cpu}` | `processor_count` |
| `system.cpu.physical.count` | gauge | `{core}` | `processor_core_count` |
| `vertica.host.open_files` | gauge | `{file}` | `opened_file_count` |
| `vertica.host.open_files.limit` | gauge | `{file}` | `open_files_limit` |
| `vertica.host.epoch` | gauge | `{epoch}` | `epoch` |
| `vertica.node.process.memory.resident` | gauge | `By` | `process_resident_set_size_bytes` |
| `vertica.node.process.memory.size` | gauge | `By` | `process_size_bytes` |
| `vertica.node.process.memory.data` | gauge | `By` | `process_data_memory_size_bytes` |
| `vertica.node.process.memory.shared` | gauge | `By` | `process_shared_memory_size_bytes` |
| `vertica.node.port` | gauge | `{port}` | `node_port` |
| `vertica.node.data_port` | gauge | `{port}` | `data_port` |

Latest `v_monitor.system_resource_usage` sample per node:

| Metric | Type | Unit | Notes |
|---|---|---|---|
| `system.cpu.utilization` | gauge | `1` | `average_cpu_usage_percent / 100` |
| `system.memory.utilization` | gauge | `1` | `average_memory_usage_percent / 100` |
| `system.network.io` | gauge | `By/s` | attribute `network.io.direction=receive\|transmit` |
| `system.disk.io` | gauge | `By/s` | attribute `disk.io.direction=read\|write` |

## Prometheus `/v1/metrics` mapping

The mapping file controls exact names, units, descriptions, and transforms. The mapping was verified against the actual `/v1/metrics` output from Vertica **26.2.0** (90 metric families, 470 samples in the test node). Representative mappings:

| Prometheus name | OTel name | Transform |
|---|---|---|
| `vertica_up_nodes_count` | `vertica.node.up.count` | identity |
| `vertica_total_nodes_count` | `vertica.node.count` | identity |
| `vertica_is_readonly` | `vertica.node.readonly` | identity |
| `vertica_query_requests_attempted_total` | `vertica.query.count` | sum |
| `vertica_query_requests_failed_total` | `vertica.query.error.count` | sum |
| `vertica_query_requests_succeeded_total` | `vertica.query.success.count` | sum |
| `vertica_query_requests_processed_rows_total` | `vertica.query.rows.processed` | sum |
| `vertica_query_requests_time_ms` | `vertica.query.duration` | ms → seconds |
| `vertica_resource_pool_memory_size_actual_kb` | `vertica.resource_pool.memory.usage` | KB → bytes |
| `vertica_resource_pool_memory_inuse_kb` | `vertica.resource_pool.memory.in_use` | KB → bytes |
| `vertica_resource_pool_general_memory_borrowed_kb` | `vertica.resource_pool.memory.borrowed` | KB → bytes |
| `vertica_resource_pool_max_memory_size_kb` | `vertica.resource_pool.memory.limit` | KB → bytes |
| `vertica_resource_pool_running_query_count` | `vertica.resource_pool.query.running` | identity |
| `vertica_sessions_running_counter` | `vertica.session.running` | identity |
| `vertica_sessions_blocked_counter` | `vertica.session.blocked` | identity |
| `vertica_cpu_aggregate_usage_percentage` | `system.cpu.utilization` | percent → ratio |
| `vertica_system_memory_usage_percent` | `system.memory.utilization` | percent → ratio |
| `vertica_disk_storage_used_mb` | `system.filesystem.usage` | MB → bytes |
| `vertica_disk_storage_total_mb` | `system.filesystem.limit` | MB → bytes |
| `vertica_system_disk_io_read_kb_per_second` | `system.disk.io.read` | KB/s → bytes/s |
| `vertica_system_disk_io_write_kb_per_second` | `system.disk.io.write` | KB/s → bytes/s |

Unknown metrics are normalized as follows:

1. Remove a leading `vertica_`.
2. Remove a recognized unit suffix (`_bytes`, `_kb`, `_mb`, `_seconds`, `_ms`, `_percent`, ...).
3. Replace underscores with dots.
4. Prefix with `vertica.`.

All 90 metric families exposed by the tested Vertica 26.2 endpoint have explicit mappings in `metadata/metrics.yaml`; the fallback above is only for future/unknown metrics.

### Avoiding duplicate streams

The SQL collectors and `/v1/metrics` overlap for node counts, query counts/duration, resource-pool memory, and host CPU/memory/disk percentages. The default `collectors.prometheus.exclude_metrics` list drops those raw endpoint metrics so only one source produces each stream. Set it to `[]` only if you disable the overlapping SQL collectors.

### Label mapping

| Prometheus label | OTel attribute |
|---|---|
| `node_name`, `node` | resource `vertica.node.name`, `service.instance.id`, `host.name` |
| `host_name`, `host` | resource `host.name` |
| `pool_name`, `resource_pool` | `vertica.pool.name` |
| `allocator_pool_name` | `vertica.allocator.pool.name` |
| `subcluster_name` | `vertica.subcluster` |
| `database_name`, `db_name` | `vertica.database` |
| `storage_location`, `storage_path` | `vertica.storage.location` / `vertica.storage.path` |
| `projection_name` | `vertica.projection.name` |
| `table_name` | `vertica.table.name` |
| `schema_name` | `vertica.schema.name` |
| `user_name`, `username` | `vertica.user.name` |
| `request_type`, `query_type` | `vertica.query.type` |
| `success` | `vertica.query.success` |
| `is_internal` | `vertica.pool.internal` |
| `error_code`, `error_level` | `vertica.error.code`, `vertica.error.level` |
| `revive_instance_id` | `vertica.revive_instance_id` |
| `node_start_time` | `vertica.node.start_time` |
| `device_name` | `system.device` |
| `file_system` | `vertica.filesystem.name` |

Unknown labels become `vertica.label.<normalized_name>` when `include_labels=true`.

## Metric cardinality

The main cardinality risks are query labels and query text. The receiver therefore:

- Does not include query text by default.
- Does not include `request_label` unless non-empty (it can still be high cardinality; disable via a mapping/filter if needed).
- Caps Prometheus points at `collectors.prometheus.max_series`.
- Aggregates completed queries by user, type, success, and pool rather than by query ID.
