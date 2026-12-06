# Demo walkthrough

The screenshots below are from a validated demo run on **2026-12-04** using
Vertica **26.3.0-3** on AWS. They show the receiver feeding a real OpenTelemetry
Collector, with Prometheus and Loki as the metric/log stores and Grafana as the
UI. They are illustrative only; the repository does not include a running demo
environment or any Vertica binaries.

## Grafana dashboards

The demo provisions three dashboards:

- **Vertica OpenTelemetry Overview** — node health, query rate, query duration,
  resource-pool memory, host memory, query errors, and ROS storage.
- **Vertica OpenTelemetry Logs** — log volume and searchable Vertica log records
  in Loki.
- **OTel Pipeline — Receiver to Collector** — Collector accepted/sent counters,
  throughput, uptime, and a provenance table for Vertica metrics.

![Grafana dashboard folder](images/grafana-dashboards.png)

## Vertica overview

The overview dashboard is built from metrics that arrive over OTLP. The
query-rate and resource-pool panels are useful for showing that the receiver is
not just scraping a static endpoint; they move as the demo workload runs.

![Vertica OpenTelemetry Overview](images/grafana-overview.png)

## Vertica logs in Loki

The log dashboard queries Loki with `{service_name="vertica"}`. The log records
carry severity, component, node, thread, and event attributes, and retain the
OTel resource attributes that identify the receiver.

![Vertica OpenTelemetry Logs](images/grafana-logs.png)

## OTel pipeline proof

The pipeline dashboard is the visual proof that traffic actually traversed the
Collector:

- `otelcol_receiver_accepted_*` increases only when the Collector accepts OTLP
  traffic on `4318` (HTTP) or `4317` (gRPC).
- `otelcol_exporter_sent_*` shows the Collector forwarding to the Prometheus and
  Loki exporters.
- The provenance table shows Vertica metrics arriving with
  `otel_scope_name="vertica-otel-receiver"` and
  `instance="otel-collector:8889"`.

![OTel Pipeline — Receiver to Collector](images/otel-pipeline.png)

## Reproducing the evidence

The same evidence is available from the command line. On the Vertica node:

```bash
curl -s http://127.0.0.1:8088/readyz | jq
curl -s http://127.0.0.1:8088/metrics | grep vertica_otel
```

On the observability node:

```bash
cd /opt/vertica-otel-demo/deploy/aws/observability
sudo docker compose logs --tail=50 otel-collector
curl -s http://127.0.0.1:8888/metrics | grep otelcol_receiver_accepted
```

In Prometheus, the provenance query is:

```promql
count by (job, instance, otel_scope_name, otel_scope_version)
  ({__name__=~"vertica_.*"})
```

In Loki, the log stream is:

```logql
{service_name="vertica"}
```

See [aws-demo.md](aws-demo.md) for the full deployment and smoke-test steps.
To reproduce the dashboards against an existing Collector/Prometheus/Loki/Grafana
stack instead of the AWS demo, see
[demo-existing-stack.md](demo-existing-stack.md).
