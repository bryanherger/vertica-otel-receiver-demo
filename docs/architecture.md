# Architecture

## Goals

The receiver exists to make Vertica telemetry consumable by any OpenTelemetry-compatible backend **without modifying the database engine**. The MVP prioritizes:

1. A small operational footprint.
2. A stable OTLP contract.
3. Low database impact.
4. Clear failure semantics (at-least-once, with checkpoints).
5. A path to a future native Collector Contrib receiver.

## Components

```text
┌──────────────────────────────────────────────────────────────┐
│                       vertica-otel process                   │
│                                                              │
│  ┌────────────────┐   ┌────────────────┐   ┌──────────────┐  │
│  │ Prometheus     │   │ Inventory      │   │ Query        │  │
│  │ collector      │   │ collector      │   │ collector    │  │
│  │ /v1/metrics    │   │ v_catalog /    │   │ query_requests│ │
│  │ (optional)     │   │ v_monitor      │   │ + events     │  │
│  └───────┬────────┘   └───────┬────────┘   └──────┬───────┘  │
│          │                    │                    │          │
│  ┌───────┴────────┐   ┌───────┴────────┐   ┌───────┴───────┐  │
│  │ Log collector  │   │ Resource       │   │ Self-metrics  │  │
│  │ file tailer    │   │ detection      │   │ + health      │  │
│  └───────┬────────┘   └───────┬────────┘   └───────────────┘  │
│          └──────────┬─────────┘                               │
│                     ▼                                         │
│           TelemetryBatch (metrics + logs)                     │
│                     │                                         │
│           OTLP protobuf builder                               │
│                     │                                         │
│      HTTP/protobuf or gRPC exporter with retries              │
└─────────────────────┼─────────────────────────────────────────┘
                      ▼
          OpenTelemetry Collector / backend
```

### Resource detection

On startup the service connects to Vertica and reads:

- `version()`
- `current_database()`
- `v_catalog.nodes`
- `v_catalog.databases`
- `v_catalog.system_tables` (to detect Eon vs. Enterprise)
- `v_monitor.resource_pool_status` (for a pool inventory)

It builds a base `Resource`:

| Attribute | Example |
|---|---|
| `service.name` | `vertica` |
| `service.version` | `0.1.0` |
| `service.instance.id` | `v_eedb_node0001` |
| `deployment.environment.name` | `production` |
| `db.system` | `vertica` |
| `db.name` / `db.namespace` | `eedb` |
| `vertica.version` | `Vertica Analytic Database v26.3.0-3` |
| `vertica.mode` | `enterprise` or `eon` |
| `vertica.cluster` | database name |
| `host.name` | receiver host |

Node-scoped metrics and logs override `service.instance.id`, `host.name`, and add `vertica.node.name`. Host-scoped metrics use the host name from `v_monitor.host_resources`.

### Collectors

#### Prometheus collector

Scrapes `https://host:8443/v1/metrics` when enabled. It parses the Prometheus text format locally, maps metric names and labels through `metadata/metrics.yaml`, reconstructs histograms, and converts units. It is disabled by default because the endpoint normally requires the dbadmin password or a client certificate.

#### Inventory collector

Polls a bounded set of system tables. Each section is independently guarded, so a missing view on an older Vertica version degrades to a warning rather than stopping the collector.

#### Query collector

Polls completed queries from `v_monitor.query_requests` using `end_timestamp` and an overlap window. It aggregates counts, errors, duration histograms, and memory histograms. Active statements are read from the much smaller `v_monitor.sessions` view only to produce long-running events. This avoids double-counting a query that is observed both active and completed and avoids scanning `query_requests` for active rows.

The optional resource-pool label is derived by joining `v_monitor.resource_acquisitions` on `transaction_id` and `statement_id`. If disabled, the join is not executed and the label is omitted.

#### Log collector

Tails configured files. A checkpoint stores inode, offset, size, and mtime. On rotation or truncation it restarts at the beginning of the new file. Incomplete final lines are held until a newline arrives. Log parsing extracts timestamp, severity, component, thread, node, and Vertica error codes. Common messages get an `event.name`.

### Delivery semantics

Collectors produce a `CollectorResult` containing data plus an optional `commit` callback. The service:

1. Collects one or more due collectors.
2. Builds OTLP requests and exports them.
3. Calls each collector's `commit` only after all exports succeed.
4. On export failure, leaves the cursor uncommitted and retries the same data on the next collection.

This gives **at-least-once** delivery. A crash after a successful export but before the commit can duplicate a small amount of data; backends should deduplicate by timestamp/attributes where this matters.

### Threading model

The main loop is single-threaded and collectors run sequentially. The only background thread is the health HTTP server. This keeps database access and checkpoint writes simple and predictable. A slow collector delays other collectors, which is preferable to unbounded concurrent database sessions in the MVP.

### Health and readiness

- `GET /healthz` — process liveness.
- `GET /readyz` — true after at least one successful collection and export, with details about each collector.
- `GET /metrics` — Prometheus self-metrics for the receiver.

Readiness does not prove that every collector is healthy; inspect `vertica_otel_collector_errors_total` and the readiness payload.

### Why not a Collector Contrib receiver?

A Go receiver inside `opentelemetry-collector-contrib` is the long-term natural home. The MVP is Python to validate the data model and mapping quickly, and because the user preference for this project is Python. The OTLP boundary is the important contract: a future Go receiver can produce the same resources and metric names while reusing the documentation, dashboards, and tests.
