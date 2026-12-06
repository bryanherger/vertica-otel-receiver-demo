# Compatibility

## Vertica

| Vertica | Status | Notes |
|---|---|---|
| 26.3.x | **Tested** | Single-node Enterprise database `demo` on Ubuntu 24.04; receiver, SQL collectors, `/v1/metrics`, and logs verified against AWS demo |
| 26.2.x | **Tested** | Single-node Enterprise database `eedb`; `/v1/metrics` works with dbadmin basic auth (90 metric families) and is mapped explicitly |
| 25.x | Expected | Same `v_catalog` / `v_monitor` interfaces; `/v1/metrics` documented |
| 24.1+ | Expected | `/v1/metrics` documented from 24.1; SQL views used here are long-standing |
| Older | Best effort | Missing views are logged and skipped; `v_monitor.sessions` / `query_requests` columns may differ |

The receiver requires:

- `v_catalog.nodes`, `v_catalog.databases`, `v_catalog.subclusters` (may be empty)
- `v_catalog.resource_pools`
- `v_monitor.resource_pool_status`
- `v_monitor.host_resources`, `v_monitor.node_resources`
- `v_monitor.query_metrics`, `v_monitor.query_requests`, `v_monitor.resource_usage`, `v_monitor.system_resource_usage`
- `v_monitor.sessions`
- `v_monitor.resource_acquisitions` (optional, for query resource-pool attribution)

A missing optional view produces a warning and does not stop the receiver.

## `/v1/metrics` authentication

The HTTPS Prometheus endpoint is optional. In the tested Vertica 26.2 release:

- `GET https://localhost:8443/v1/metrics` returned `401`.
- `dbadmin` with an empty password was rejected (`Wrong password`).
- A newly created user with a password was rejected with `User '...' cannot use password for authentication`.
- Public documentation indicates dbadmin password or client-certificate authentication for most HTTPS endpoints. The receiver supports both: `metrics_endpoint.password_env` for basic auth and `metrics_endpoint.client_cert_file` / `client_key_file` for mTLS.

Therefore the SQL collectors are the reliable default. Enable `vertica.metrics_endpoint` only after confirming your deployment's auth model.

## Python

- Python **3.10, 3.11, 3.12** are supported by the code and CI.
- Tested locally on Python 3.12.

## OpenTelemetry

- OTLP/HTTP protobuf and OTLP/gRPC.
- Any OpenTelemetry Collector version with `otlp` receiver support.
- Vendor examples assume a Collector Contrib distribution with the relevant exporter.

## Platforms

- Linux (tested)
- Docker / Kubernetes manifests provided
- macOS/Windows should work for the Python service but are not part of the tested matrix

## Semantic conventions

The receiver uses OTel resource and metric conventions where they fit. Some Vertica concepts (`vertica.resource_pool.*`, `vertica.ros.*`) are custom because no official semantic convention exists yet. See [semantic-conventions.md](semantic-conventions.md).
