# Semantic mapping

This document describes the OTel resource, metric, and log conventions used by the receiver. It complements [metrics.md](metrics.md).

## Resource attributes

Every metric and log batch carries a resource. Node-specific data uses a node-scoped variant.

| Attribute | Scope | Description |
|---|---|---|
| `service.name` | service | `vertica` by default |
| `service.version` | service | Receiver version |
| `service.instance.id` | node | Vertica node name, or configured instance ID |
| `deployment.environment.name` | service | Configured environment |
| `telemetry.sdk.name` | service | `vertica-otel-receiver` |
| `telemetry.sdk.language` | service | `python` |
| `telemetry.sdk.version` | service | Receiver version |
| `db.system` | service | `vertica` |
| `db.name` | service | Database name |
| `db.namespace` | service | Database name (OTel current convention) |
| `vertica.version` | service | Full `version()` string |
| `vertica.mode` | service | `eon`, `enterprise`, or `unknown` |
| `vertica.cluster` | service | Database name |
| `vertica.subcluster` | service/node | First node's subcluster, when available |
| `host.name` | node/host | Node name for node resources; host name for host resources |
| `vertica.node.name` | node | Node name |
| `vertica.log.file` | log resource | Log source path |
| `vertica.log.component` | log resource | Log component |

Node resources are produced by merging the base resource with:

```text
service.instance.id = <node_name>
host.name           = <node_name>
vertica.node.name   = <node_name>
```

This keeps series from different nodes distinct even when metric names and labels are identical.

## Metric naming

- Vertica-specific: `vertica.<area>.<measure>`.
- OTel semantic convention: `system.cpu.utilization`, `system.memory.usage`, `system.filesystem.usage`, `system.network.io`, `system.disk.io`, `system.swap.*`.
- Units are separate from names. Examples: `By`, `By/s`, `s`, `1`, `{query}`, `{node}`, `{session}`.
- Counters are `Sum` with `is_monotonic=true`; gauges are `Gauge`; distributions are `Histogram`.

## Query semantic model

The MVP does not emit spans. It maps query activity to:

- `vertica.query.count` / `vertica.query.error.count` — operation counts
- `vertica.query.duration` — operation duration
- `vertica.query.memory.acquired` — operation memory
- `vertica.query.long_running` — OTLP log event with query identity and duration

Attributes intentionally avoid `db.statement` by default. If `include_query_text` is enabled, the text is placed in `vertica.query.text` on the event, not on every metric.

## Log semantic model

| OTel field | Source |
|---|---|
| `time_unix_nano` | Parsed Vertica timestamp |
| `observed_time_unix_nano` | Receiver clock at parse time |
| `severity_text` | Vertica severity |
| `severity_number` | Mapped OTel enum |
| `body` | Log message |
| `event_name` | Derived event (`vertica.node.left_cluster`, ...) |
| `attributes` | File, component, thread, node, error code |

`event.name` is also written into attributes for backends that do not expose the top-level `event_name` field.

## Alignment with the MVP gap matrix

| Capability | Mapping |
|---|---|
| Metrics export | OTLP metrics from `/v1/metrics` and SQL |
| Metric labels | Resource attributes + `vertica.*` attributes |
| Collector integration | Standalone OTLP producer; collector examples provided |
| Logs collection | File tailer → OTLP logs |
| Structured logs | Severity, component, node, error code, event name |
| Query observability | Query metrics + long-running events (no spans) |
| Distributed tracing | Out of scope for 0.1.0 |
| Resource discovery | `v_catalog` + `version()` detection |
| Cloud export | Any OTLP-compatible backend |
| Service correlation | Resource attributes; trace correlation is future work |
| Auto instrumentation | Out of scope |
| DB semantic conventions | Partial OTel DB/resource mapping |
