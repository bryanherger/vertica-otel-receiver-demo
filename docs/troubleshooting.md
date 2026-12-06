# Troubleshooting

## `validate-config` fails

- Check the YAML indentation and unknown keys. The loader rejects unknown keys to catch typos.
- `${VAR}` references must exist; use `${VAR:-default}` for optional values.
- `vertica.database` is required.
- Relative `metric_mapping`, `state_dir`, and log paths are resolved against the configuration file, not the process working directory.

## Cannot connect to Vertica

```
cannot connect to Vertica at localhost:5433 database 'eedb': ...
```

- Verify `vsql -h <host> -U <user> -d <database>` works.
- Check `tlsmode`. A server without TLS should use `disable`; `prefer` may print a warning.
- If using TLS, check `tls_ca_file`, `tls_cert_file`, and `tls_key_file`.
- Check firewall rules for the client port (default `5433`).
- The receiver needs a real database name; it does not default to the user name.

## `SYSMONITOR` / permission errors

The SQL collectors read `v_catalog` and `v_monitor`. Grant:

```sql
GRANT SYSMONITOR TO otel_monitor;
```

If a single view is missing on an older Vertica release, the collector logs a warning and continues. Check `vertica_otel_collector_errors_total{collector="inventory"}` and the process log for the section name.

## `/v1/metrics` returns 401

This is expected on many installations. The HTTPS endpoint normally requires the dbadmin password or a client certificate. Options:

1. Set `vertica.metrics_endpoint.enabled: false` and rely on SQL collectors.
2. Configure `metrics_endpoint.password_env` with the dbadmin password.
3. Configure a client certificate if your Vertica deployment supports it.

Error details such as `User 'x' cannot use password for authentication` mean the endpoint does not accept that user's password auth; use dbadmin or disable the endpoint.

## No query metrics

- `collectors.queries.enabled` must be true.
- Check that `v_monitor.query_requests` has recent completed rows:
  ```sql
  SELECT count(*) FROM v_monitor.query_requests
  WHERE end_timestamp > now() - interval '5 minutes';
  ```
- The first poll uses `lookback`; a restart may replay up to that window.
- If `max_rows` is reached, increase it or reduce the interval.
- Query metrics are delta metrics. A backend that expects cumulative sums may show them differently; configure the backend's OTLP metric temporality handling accordingly.

## Query resource-pool join fails

If `v_monitor.resource_acquisitions` is unavailable or permission is denied, the
query collector logs a warning once and retries without the join. Query metrics
are still emitted; only `vertica.query.resource_pool` is omitted. Set
`collectors.queries.include_resource_pool: false` to skip the join entirely.

## No log events

- Check the file path and permissions as the service account.
- `start_at: end` skips existing content on first run. Use `beginning` to backfill, or append a test line.
- Check the checkpoint file under `state_dir`.
- Set `log_level: DEBUG` for parser warnings.
- If a line has an unknown format, it is forwarded with the current timestamp and `INFO` severity.

## OTLP export failures

```
OTLP HTTP export to http://... failed: HTTP 401
```

- Check `otlp.endpoint`, protocol (`http/protobuf` vs `grpc`), and port (`4318` vs `4317`).
- Check headers. For HTTP, use `headers`/`headers_env`; for gRPC, the same map becomes metadata.
- If the endpoint is HTTPS with a private CA, set `otlp.tls.ca_file`.
- The receiver retries 408/425/429/5xx and connection errors. Check `vertica_otel_export_errors_total`.
- Collector cursors are not committed on export failure, so data is retried on the next collection.

## Readiness stays false

`/readyz` becomes true after at least one successful collection and export. Check:

- `/readyz` JSON for per-collector errors.
- `vertica_otel_collector_errors_total`.
- Whether the OTLP endpoint is reachable from the receiver host.

## Duplicate query series from `/v1/metrics` and SQL

If both `metrics_endpoint.enabled` and `collectors.queries.enabled` are true, the
Prometheus endpoint may expose query counters while the SQL collector emits
delta query metrics. Use `collectors.prometheus.exclude_metrics` to drop raw
names such as `vertica_query_total` and `vertica_query_active`, or disable one
of the sources.

## High cardinality

- Disable `collectors.prometheus.include_labels` to drop unknown labels.
- Keep `collectors.queries.include_query_text: false`.
- Avoid including `request_label` if applications set unique labels; remove it in a custom mapping/filter.
- Set `collectors.prometheus.max_series` to a sane limit.

## High database load

- Increase `collectors.inventory.interval` and `collectors.queries.interval`.
- Set `collectors.queries.include_resource_pool: false` to avoid the `resource_acquisitions` join.
- Reduce `collectors.queries.lookback` and `max_rows`.
- Disable `collectors.inventory.include_system_resource_usage` if the view is expensive on your cluster.

## Logs are duplicated after restart

The checkpoint is committed after export. A crash between export and commit can duplicate a small number of records. This is at-least-once behavior. Backends can deduplicate on timestamp + file + line hash if required.
