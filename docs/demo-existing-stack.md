# Demo path 2: receiver with an existing observability stack

This is the smallest demo path. You keep your existing Vertica database,
OpenTelemetry Collector, Prometheus, Loki, and Grafana. The only new component
is the `vertica-otel` receiver on the Vertica host.

Use this path when you want to show that the receiver drops into an
observability stack you already run. It does not create AWS infrastructure, it
does not install Vertica, and it does not replace your Collector or dashboards.

For the full two-instance AWS demo, see [aws-demo.md](aws-demo.md). For a
self-contained local Compose stack, see
[deployment.md#docker-compose](deployment.md#docker-compose).

## Architecture

```text
Existing Vertica node
  ├─ vertica-otel receiver
  │    ├─ SQL collectors (v_catalog / v_monitor)
  │    ├─ optional /v1/metrics scrape
  │    └─ log tailer (vertica.log, editor.log, dbLog, spread.log, agent.log)
  │
  └─ OTLP/HTTP :4318 or OTLP/gRPC :4317
            │
            ▼
Existing OpenTelemetry Collector
  ├─ prometheus exporter :8889  ── scrape ──▶ existing Prometheus
  └─ OTLP/HTTP → Loki :3100/otlp ───────────▶ existing Loki
                                                     │
                                              existing Grafana
```

The receiver sends only OTLP. It does not need to know which vendor or backend
is downstream.

## 1. What you need

- An existing Vertica database, version **24.1+** recommended. The demo was
  validated against Vertica **26.3.0-3**.
- A Vertica user with `SYSMONITOR` (or superuser) for the SQL collectors.
- Read access to the Vertica log files if log collection is enabled.
- Python **3.10+** on the Vertica host, or on a host that can reach Vertica and
  the Collector.
- An existing OpenTelemetry Collector reachable from the receiver over
  `4317`/`4318`.
- Existing Prometheus that can scrape the Collector's Prometheus exporter
  (usually port `8889`), or an equivalent remote-write pipeline.
- Existing Loki 3.x if you want logs, with the native OTLP endpoint enabled.
- Existing Grafana with Prometheus and Loki data sources.

If you do not have a Collector/Prometheus/Loki/Grafana stack yet, use the
[local Docker Compose demo](deployment.md#docker-compose) or the
[AWS demo](aws-demo.md) instead.

## 2. Install the receiver on the Vertica host

The detailed receiver install, including systemd and log permissions, is in
[existing-cluster.md](existing-cluster.md). The short version:

```bash
git clone https://github.com/bryanherger/vertica-otel-receiver-demo.git
cd vertica-otel-receiver-demo

python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'
```

Create a monitoring user:

```sql
CREATE USER otel_monitor IDENTIFIED BY '<strong-password>';
GRANT SYSMONITOR TO otel_monitor;
```

Copy the example config and edit the connection, log paths, and OTLP endpoint:

```bash
sudo install -d -m 0755 /etc/vertica-otel
sudo cp config/vertica-otel.yaml.example /etc/vertica-otel/config.yaml
sudo editor /etc/vertica-otel/config.yaml
```

The important fields for this demo:

```yaml
service:
  state_dir: /var/lib/vertica-otel
  health:
    host: 127.0.0.1
    port: 8088          # 8080 is often used by Vertica's own management UI

vertica:
  host: localhost
  port: 5433
  database: <database>
  user: otel_monitor
  password_env: VERTICA_PASSWORD
  tlsmode: prefer

collectors:
  inventory:
    enabled: true
  queries:
    enabled: true
  logs:
    enabled: true
    files:
      - path: /home/dbadmin/<database>/<node>_catalog/vertica.log
        component: vertica
      - path: /home/dbadmin/<database>/<node>_catalog/editor.log
        component: editor
      - path: /opt/vertica/log/spread.log
        component: spread
      - path: /opt/vertica/log/agent.log
        component: agent

otlp:
  endpoint: http://<collector-host>:4318
  protocol: http/protobuf
  compression: gzip
```

The optional `/v1/metrics` collector is disabled by default in the local example
because the endpoint usually requires `dbadmin` or a client certificate. The SQL
collectors still produce the demo metrics.

Put the password in a root-readable environment file:

```bash
sudo install -m 0600 /dev/null /etc/vertica-otel/vertica-otel.env
sudo sh -c 'printf "VERTICA_PASSWORD=%s\n" "<password>" > /etc/vertica-otel/vertica-otel.env'
```

Validate before installing the service:

```bash
export VERTICA_PASSWORD='<password>'
vertica-otel validate-config -c /etc/vertica-otel/config.yaml --check-connection
vertica-otel discover -c /etc/vertica-otel/config.yaml
vertica-otel collect -c /etc/vertica-otel/config.yaml --dry-run
```

Then install the systemd unit from [existing-cluster.md](existing-cluster.md#5-install-as-a-systemd-service).

## 3. Point the receiver at the existing Collector

If your Collector already has an `otlp` receiver and exports metrics/logs to
your Prometheus and Loki, you only need to set `otlp.endpoint` in the receiver
config to that Collector.

If you need to add the pipelines, this is the minimal shape. It is also in
[`examples/collector-existing-stack.yaml`](../examples/collector-existing-stack.yaml):

```yaml
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318

processors:
  batch: {}

exporters:
  prometheus:
    endpoint: 0.0.0.0:8889
  otlp_http/loki:
    endpoint: http://<loki-host>:3100/otlp
    encoding: proto
    compression: gzip

service:
  telemetry:
    metrics:
      level: normal
      readers:
        - pull:
            exporter:
              prometheus:
                host: 0.0.0.0
                port: 8888
  pipelines:
    metrics:
      receivers: [otlp]
      processors: [batch]
      exporters: [prometheus]
    logs:
      receivers: [otlp]
      processors: [batch]
      exporters: [otlp_http/loki]
```

Notes:

- The `otlp` receiver is the only receiver the Vertica receiver needs.
- The `prometheus` exporter exposes the metrics for an existing Prometheus to
  scrape on port `8889`.
- The `otlp_http/loki` exporter uses Loki 3.x's native OTLP endpoint. If your
  Loki version or pipeline already accepts OTLP, keep your existing exporter and
  point it at the same endpoint.
- The `service.telemetry` block exposes the Collector's own
  `otelcol_receiver_accepted_*` counters on port `8888`. It is optional, but it
  is what makes the "did this traverse the Collector?" proof visible.

If your existing Prometheus does not already scrape the Collector, add a target:

```yaml
scrape_configs:
  - job_name: otel-collector
    static_configs:
      - targets: ["<collector-host>:8889"]
        labels:
          service: otel-collector
  - job_name: otel-collector-internal
    static_configs:
      - targets: ["<collector-host>:8888"]
        labels:
          service: otel-collector
```

A standalone scrape file is in
[`examples/prometheus-collector-scrape.yaml`](../examples/prometheus-collector-scrape.yaml).

## 4. Import the dashboards

The provisioned dashboards are in `dashboards/grafana/`:

- `vertica-otel-overview.json`
- `vertica-otel-logs.json`
- `vertica-otel-pipeline.json`

They expect Grafana data sources with the fixed UIDs **`prometheus`** and
**`loki`**, matching the demo provisioning. If your Grafana already uses those
UIDs, import the JSON files directly.

If your UIDs are different, either:

- create data sources with UIDs `prometheus` and `loki` for the demo, or
- rewrite the UIDs in a copy of the dashboard JSON before importing:

```bash
mkdir -p /tmp/vertica-dashboards
PROM_UID='<your-prometheus-uid>'
LOKI_UID='<your-loki-uid>'

sed "s/\"uid\": \"prometheus\"/\"uid\": \"$PROM_UID\"/g" \
  dashboards/grafana/vertica-otel-overview.json \
  > /tmp/vertica-dashboards/vertica-otel-overview.json
sed "s/\"uid\": \"prometheus\"/\"uid\": \"$PROM_UID\"/g" \
  dashboards/grafana/vertica-otel-pipeline.json \
  > /tmp/vertica-dashboards/vertica-otel-pipeline.json
sed "s/\"uid\": \"loki\"/\"uid\": \"$LOKI_UID\"/g" \
  dashboards/grafana/vertica-otel-logs.json \
  > /tmp/vertica-dashboards/vertica-otel-logs.json
```

Then import the three files through **Grafana → Dashboards → New → Import**.
The overview and pipeline dashboards use Prometheus; the logs dashboard also
uses Loki.

## 5. Generate a little activity

The dashboards are easier to show with a moving query rate. On the Vertica node:

```bash
for i in $(seq 1 20); do
  sudo -u dbadmin /opt/vertica/bin/vsql -d <database> \
    -c "SELECT count(*) FROM demo.sales;" >/dev/null
  sleep 2
done
```

If you do not have a `demo.sales` table, use any small table or run a few
`SELECT 1` statements. The query collector will still emit completed-query
metrics.

## 6. Verify the path

### Receiver

```bash
curl -s http://127.0.0.1:8088/readyz | jq
curl -s http://127.0.0.1:8088/metrics | grep vertica_otel
sudo systemctl status vertica-otel --no-pager
```

### Collector

```bash
curl -s http://<collector-host>:8888/metrics | grep otelcol_receiver_accepted
```

The `otelcol_receiver_accepted_metric_points` and
`otelcol_receiver_accepted_log_records` counters should increase while the
receiver is exporting.

### Prometheus

```bash
curl -sG "http://<prometheus-host>:9090/api/v1/query" \
  --data-urlencode 'query=count by (job, instance, otel_scope_name, otel_scope_version) ({__name__=~"vertica_.*"})' \
  | jq .
```

You should see Vertica series with `otel_scope_name="vertica-otel-receiver"` and
the Collector's scrape instance, for example `otel-collector:8889`. That is the
provenance proof that the data came through the Collector.

### Loki

```bash
START="$(date -u -d '15 minutes ago' +%s)000000000"
END="$(date -u +%s)000000000"

curl -sG "http://<loki-host>:3100/loki/api/v1/query_range" \
  --data-urlencode 'query={service_name="vertica"}' \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode 'limit=5' \
  | jq '.data.result | length'
```

The OTLP resource attribute `service.name=vertica` becomes the Loki label
`service_name`. Log records also carry structured metadata such as
`severity_text`, `event_name`, and `vertica.log.component`.

### Grafana

Open the three imported dashboards:

1. **Vertica OpenTelemetry Overview** — node health, query rate, query duration,
   resource-pool memory, host memory, errors, and ROS.
2. **Vertica OpenTelemetry Logs** — log volume and searchable Vertica records.
3. **OTel Pipeline — Receiver to Collector** — Collector accepted/sent counters
   and the provenance table.

This is the same visual story as the AWS demo screenshots in
[demo-walkthrough.md](demo-walkthrough.md).

## 7. A short demo script

If you are showing this to someone, this sequence is quick and convincing:

1. Show `curl http://127.0.0.1:8088/readyz` on the Vertica host, then
   `curl http://127.0.0.1:8088/metrics | grep vertica_otel`.
2. Show `otelcol_receiver_accepted_metric_points` and
   `otelcol_receiver_accepted_log_records` increasing on the Collector.
3. Run the Prometheus provenance query and point out
   `otel_scope_name="vertica-otel-receiver"`.
4. Open the Grafana overview dashboard and run the small query loop.
5. Open the logs dashboard and filter `{service_name="vertica"}`.
6. Open the pipeline dashboard to show accepted vs. sent counts.

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| Receiver not ready | `systemctl status vertica-otel`, `journalctl -u vertica-otel -n 100`, database credentials, `SYSMONITOR` grant |
| No Vertica metrics in Prometheus | Collector `prometheus` exporter on `8889`; Prometheus scrape target/network; query `up{job="otel-collector"}` |
| Grafana panels say "No data" | Data source UID mismatch (`prometheus` / `loki`); data source URL; time range |
| No logs in Loki | Loki 3.x OTLP endpoint `/otlp`; `otlp_http/loki` exporter; `allow_structured_metadata: true`; query `{service_name="vertica"}` |
| Log permission errors | Receiver service account needs read access to the specific files; `SupplementaryGroups=verticadba` or ACLs |
| `/v1/metrics` returns 401 | The endpoint often requires `dbadmin` or a client certificate; disable it and rely on SQL collectors, or configure the documented auth |
| Collector counters stay at zero | Receiver `otlp.endpoint` points at the wrong host/port/protocol; check Collector logs and firewall |
| Dashboard queries use the wrong metric names | Read `GET /api/v1/label/__name__/values` from Prometheus and compare with `vertica_*` names; the Collector sanitizes OTel names |

## 9. What this path does not include

- No Terraform or AWS resources.
- No Vertica installation or Vertica license.
- No Prometheus, Loki, Grafana, or Collector installation; those are assumed to
  already exist.
- No production hardening. The receiver is an MVP; use a dedicated
  `SYSMONITOR` user, TLS where possible, and read-only log access.

For the complete self-contained AWS demo, see [aws-demo.md](aws-demo.md). For the
receiver install details, see [existing-cluster.md](existing-cluster.md).
