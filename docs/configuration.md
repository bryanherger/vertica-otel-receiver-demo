# Configuration

The receiver reads a YAML file. Start from [config/vertica-otel.yaml.example](../config/vertica-otel.yaml.example) or [config/vertica-otel-local.yaml](../config/vertica-otel-local.yaml).

Environment expansion works everywhere in the document:

```yaml
vertica:
  database: ${VERTICA_DATABASE}
  password: ${VERTICA_PASSWORD}
```

A missing variable without a default (`${NAME}`) is a configuration error. Use `${NAME:-default}` for an optional value. Secrets can also be referenced indirectly with `password_env` and `headers_env`.

Validate without connecting:

```bash
vertica-otel validate-config -c config/vertica-otel.yaml
```

Validate and connect:

```bash
vertica-otel validate-config -c config/vertica-otel.yaml --check-connection
```

## `service`

| Key | Type | Default | Description |
|---|---|---|---|
| `name` | string | `vertica` | `service.name` resource attribute |
| `environment` | string | `production` | `deployment.environment.name` resource attribute |
| `instance_id` | string | first node | `service.instance.id`; empty means auto-detect |
| `state_dir` | path | `state` | Directory for log checkpoints; relative paths resolve against the config file |
| `log_level` | string | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `log_format` | string | `text` | `text` or `json` |
| `health.enabled` | bool | `true` | Start the HTTP health server |
| `health.host` | string | `127.0.0.1` | Bind address |
| `health.port` | int | `8080` | Bind port |

## `vertica`

| Key | Type | Default | Description |
|---|---|---|---|
| `host` | string | `localhost` | Vertica host |
| `port` | int | `5433` | Vertica client port |
| `database` | string | required | Database name |
| `user` | string | `dbadmin` | Database user |
| `password` | string | empty | Password; prefer `password_env` |
| `password_env` | string | `VERTICA_PASSWORD` | Environment variable containing the password |
| `password_file` | path | empty | File containing the password (mode 0600 recommended); takes precedence over `password_env` |
| `tlsmode` | string | `prefer` | `disable`, `prefer`, `require`, `verify-ca`, `verify-full` |
| `tls_ca_file` | path | empty | CA file for Vertica TLS |
| `tls_cert_file` | path | empty | Client certificate |
| `tls_key_file` | path | empty | Client key |
| `connection_timeout` | duration | `10s` | TCP connection timeout |
| `session_label` | string | `vertica-otel-receiver` | Session label visible in `v_monitor.sessions` |

`password_env` takes precedence over `password`. If the environment variable is not set, the literal `password` is used.

### `vertica.metrics_endpoint`

The HTTPS `/v1/metrics` endpoint is optional. In current Vertica releases it usually requires the dbadmin password or a client certificate, so the SQL collectors are the default fallback.

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `false` | Scrape `/v1/metrics` |
| `url` | URL | `https://localhost:8443/v1/metrics` | Endpoint URL |
| `auth_type` | string | `basic` | `basic`, `bearer`, or `none` |
| `username` | string | `dbadmin` | Basic-auth username |
| `password` | string | empty | Basic-auth password |
| `password_env` | string | `VERTICA_METRICS_PASSWORD` | Environment variable for the password |
| `password_file` | path | empty | File containing the dbadmin password (mode 0600 recommended); takes precedence over `password_env` |
| `bearer_token` | string | empty | Bearer token |
| `bearer_token_env` | string | `VERTICA_METRICS_TOKEN` | Environment variable for the token |
| `verify_tls` | bool | `true` | Verify the HTTPS certificate |
| `ca_file` | path | empty | Custom CA bundle |
| `client_cert_file` | path | empty | Client certificate for mTLS authentication |
| `client_key_file` | path | empty | Client private key for mTLS authentication |
| `timeout` | duration | `10s` | HTTP timeout |
| `headers` | map | `{}` | Extra headers |
| `headers_env` | map | `{}` | Header name → environment variable name |

If `auth_type=basic`, the password is `password_env` or `password`. The SQL collectors continue to work if the endpoint returns 401.

## `collectors`

### `collectors.prometheus`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `true` | Enable the Prometheus collector (still requires `metrics_endpoint.enabled`) |
| `interval` | duration | `30s` | Scrape interval |
| `metric_mapping` | path | `metadata/metrics.yaml` | Metric/label mapping file; relative to the config file. If missing, the receiver also tries `<config_dir>/metadata/<name>` |
| `max_series` | int | `20000` | Safety limit on points per scrape |
| `include_labels` | bool | `true` | Keep unknown labels as `vertica.label.*` |
| `exclude_metrics` | list | overlap list | Raw Prometheus names to drop before mapping. The default excludes metrics duplicated by the SQL collectors; set to `[]` only if you disable those SQL collectors |

### `collectors.inventory`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `true` | Enable SQL inventory |
| `interval` | duration | `60s` | Poll interval |
| `include_host_resources` | bool | `true` | Read `v_monitor.host_resources` |
| `include_system_resource_usage` | bool | `true` | Read the latest `v_monitor.system_resource_usage` rows |

### `collectors.queries`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `true` | Enable query telemetry |
| `interval` | duration | `30s` | Poll interval |
| `lookback` | duration | `300s` | First-poll / restart backfill window |
| `overlap` | duration | `5s` | Overlap used for at-least-once delivery |
| `long_running_threshold` | duration | `30s` | Emit an event above this duration |
| `long_running_repeat` | duration | `300s` | Re-emit an active long query at most this often |
| `include_resource_pool` | bool | `true` | Join `v_monitor.resource_acquisitions` for the pool label |
| `max_rows` | int | `5000` | Safety limit for completed queries per poll |
| `include_query_text` | bool | `false` | Include truncated query text in long-running events |
| `query_text_max_length` | int | `512` | Truncation length when query text is enabled |
| `duration_buckets` | list | seconds | Histogram bucket boundaries |
| `memory_buckets_mb` | list | MB | Memory histogram boundaries (converted to bytes) |

### `collectors.logs`

| Key | Type | Default | Description |
|---|---|---|---|
| `enabled` | bool | `true` | Enable log tailing |
| `interval` | duration | `10s` | Tail interval |
| `start_at` | string | `end` | `beginning` or `end` for a new file with no checkpoint |
| `max_bytes_per_poll` | size | `1MB` | Maximum bytes read per file per poll |
| `multiline` | bool | `true` | Append continuation lines to the previous record |
| `timezone` | string | `UTC` | Timezone for naive Vertica timestamps |
| `derive_events` | bool | `true` | Add `event.name` for common messages |
| `checkpoint_file` | path | `logs.json` | Checkpoint file under `service.state_dir` |
| `files` | list | `[]` | Log files to tail |

Each file entry:

| Key | Type | Default | Description |
|---|---|---|---|
| `path` | path | required | Log file path; relative to the config file |
| `component` | string | `vertica` | `vertica.log`, `spread`, `agent`, etc. |
| `node` | string | empty | Optional fixed node name |
| `start_at` | string | inherit | Per-file override of `beginning` / `end` |

## `otlp`

| Key | Type | Default | Description |
|---|---|---|---|
| `endpoint` | string | `http://localhost:4318` | Base OTLP endpoint |
| `protocol` | string | `http/protobuf` | `http/protobuf` or `grpc` |
| `headers` | map | `{}` | Extra headers (HTTP) or metadata (gRPC) |
| `headers_env` | map | `{}` | Header name → environment variable name |
| `compression` | string | `none` | `none` or `gzip` |
| `timeout` | duration | `10s` | Export timeout |
| `insecure` | bool | `false` | Use plaintext gRPC |
| `tls.ca_file` | path | empty | CA bundle |
| `tls.cert_file` | path | empty | Client certificate |
| `tls.key_file` | path | empty | Client key |
| `tls.insecure_skip_verify` | bool | `false` | Disable certificate verification (development only) |
| `batch_max_metrics` | int | `2000` | Metric points per OTLP request |
| `batch_max_logs` | int | `2000` | Log records per OTLP request |
| `export_interval` | duration | `5s` | Reserved for batching; the MVP exports after each collection round |

For HTTP, the receiver appends `/v1/metrics` and `/v1/logs` to `endpoint`. If the endpoint already ends in `/v1/metrics` or `/v1/logs`, that suffix is removed first.

## Duration and size syntax

- Durations: `250ms`, `30s`, `5m`, `1h`, or a plain number of seconds.
- Sizes: `512KiB`, `1MB`, `1GiB`, or a plain number of bytes.

## Secret handling

```yaml
vertica:
  password_env: VERTICA_PASSWORD

otlp:
  headers_env:
    authorization: OTEL_AUTHORIZATION
```

Run with:

```bash
export VERTICA_PASSWORD='...'
export OTEL_AUTHORIZATION='Bearer ...'
vertica-otel run -c config/vertica-otel.yaml
```

`validate-config` prints a redacted view of the configuration. Logs never print resolved passwords or header values.
