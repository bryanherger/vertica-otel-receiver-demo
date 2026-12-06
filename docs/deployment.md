# Deployment

This page covers local development, Docker Compose, systemd, and Kubernetes
deployment options. For the two demo paths, see:

- [AWS demo environment](aws-demo.md) — full two-instance Terraform stack.
- [Receiver with an existing observability stack](demo-existing-stack.md) —
  receiver-only demo feeding your existing Collector/Prometheus/Loki/Grafana.
- [Install on an existing Vertica cluster](existing-cluster.md) — receiver-only
  install for evaluation or development.

## Local development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'

vertica-otel validate-config -c config/vertica-otel-local.yaml --check-connection
vertica-otel collect -c config/vertica-otel-local.yaml --dry-run
```

The local config disables `/v1/metrics` because the endpoint normally requires the dbadmin password. The SQL collectors still produce metrics.

## Docker

Build from the repository root:

```bash
docker build -f deploy/docker/Dockerfile -t vertica-otel-receiver:0.1.0 .
```

Run with a config and optional log mounts:

```bash
docker run --rm \
  --name vertica-otel \
  -p 8080:8080 \
  -v "$PWD/config/vertica-otel.yaml:/etc/vertica-otel/config.yaml:ro" \
  -v /home/dbadmin/eedb/v_eedb_node0001_catalog:/var/log/vertica/catalog:ro \
  -v /opt/vertica/log:/var/log/vertica/system:ro \
  -e VERTICA_PASSWORD \
  -e OTEL_EXPORTER_OTLP_HEADERS_AUTHORIZATION \
  vertica-otel-receiver:0.1.0
```

The image runs as a non-root user. The config inside the container should point
at `/var/log/vertica/catalog/...` and `/var/log/vertica/system/...` paths and an
absolute `state_dir` such as `/var/lib/vertica-otel`.

### Docker Compose

The Compose stack starts the receiver, an OpenTelemetry Collector, Prometheus,
and Grafana. It does **not** start Vertica; it expects a reachable Vertica
instance and read access to its logs.

```bash
cd deploy/docker
cp .env.example .env
cp config.example.yaml config.yaml
# edit .env and config.yaml for your database, credentials, and log paths
docker compose up --build
```

Set `VERTICA_HOST`, `VERTICA_PORT`, `VERTICA_DATABASE`, `VERTICA_USER`, and
`VERTICA_PASSWORD` in `.env`. The Compose file mounts two read-only log
directories:

- `VERTICA_CATALOG_DIR` (default
  `/home/dbadmin/eedb/v_eedb_node0001_catalog`) at `/var/log/vertica/catalog`
  for `vertica.log`, `editor.log`, and `dbLog`;
- `VERTICA_LOG_DIR` (default `/opt/vertica/log`) at `/var/log/vertica/system`
  for `spread.log` and `agent.log`.

The receiver uses `host.docker.internal` by default. On Linux, the Compose file
adds it through `extra_hosts: host-gateway`; if Vertica is on another host, set
`VERTICA_HOST` to that hostname or IP instead. The log directories must be
readable by the container's `VERTICADBA_GID` group (default `1001`).

The included stack starts:

- `vertica-otel` receiver
- OpenTelemetry Collector with a debug exporter and a Prometheus exporter
- Prometheus scraping the Collector's Prometheus endpoint
- Grafana with a provisioned dashboard

Ports:

- `8080` — receiver health/self-metrics
- `4317`/`4318` — Collector OTLP gRPC/HTTP
- `8889` — Collector Prometheus export
- `9090` — Prometheus
- `3000` — Grafana (`admin` / `admin` on first login)

This stack is for local evaluation, not a hardened production deployment.
For a receiver-only systemd install, see
[existing-cluster.md](existing-cluster.md).

## systemd

Install the package from a checkout in a virtual environment, for example
`/opt/vertica-otel`:

```bash
git clone https://github.com/bryanherger/vertica-otel-receiver-demo.git
cd vertica-otel-receiver-demo
sudo python3 -m venv /opt/vertica-otel
sudo /opt/vertica-otel/bin/pip install .
sudo /opt/vertica-otel/bin/pip install grpcio
sudo useradd --system --home /var/lib/vertica-otel --shell /usr/sbin/nologin vertica-otel
sudo install -d -o vertica-otel -g vertica-otel /var/lib/vertica-otel /etc/vertica-otel
sudo install -m 0640 deploy/systemd/vertica-otel.service /etc/systemd/system/
```

Place the configuration at `/etc/vertica-otel/config.yaml`. If the Prometheus endpoint collector is enabled, also install the mapping:

```bash
sudo install -d /etc/vertica-otel/metadata
sudo install -m 0644 metadata/metrics.yaml /etc/vertica-otel/metadata/metrics.yaml
```

If log collection is enabled, grant the service account read access to the specific files (preferred) or add it to the `verticadba` group. The example unit already sets `SupplementaryGroups=verticadba`; adjust or remove it if your log-access model is different.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now vertica-otel
sudo systemctl status vertica-otel
curl -s http://127.0.0.1:8080/readyz | jq
```

Environment secrets can be placed in `/etc/vertica-otel/vertica-otel.env` with `0600` permissions and referenced by the unit's `EnvironmentFile`.

## Kubernetes

The manifests under `deploy/kubernetes/base` include:

- namespace
- ConfigMap
- Secret example
- Deployment
- Service
- kustomization

```bash
kubectl apply -k deploy/kubernetes/base
```

Before applying:

1. Edit `configmap.yaml` for the database host, port, and log paths.
2. Create the secret from a real password:

   ```bash
   kubectl -n vertica-otel create secret generic vertica-otel-secrets \
     --from-literal=VERTICA_PASSWORD='...'
   ```

3. If logs are collected, mount the host log directories read-only. The example Deployment uses a `hostPath` volume for `/opt/vertica/log` and `supplementalGroups: [1001]` for the `verticadba` group; adjust both for your distribution and node names. The database `vertica.log` normally lives under `/home/dbadmin/<db>/<node>_catalog`, not `/opt/vertica/log`.
4. Set the OTLP endpoint to your Collector service, for example `http://otel-collector.observability.svc:4318`.

The Deployment exposes:

- port `8080` for `/healthz`, `/readyz`, `/metrics`
- liveness probe on `/healthz`
- readiness probe on `/readyz`

### Running as a sidecar

A sidecar is appropriate for containerized Vertica (VerticaDB Operator) when the log directory is a shared volume. Point `collectors.logs.files` at the shared path and disable host resource metrics if the container view is not meaningful.

## OpenTelemetry Collector pipelines

The receiver only needs an `otlp` receiver in the Collector:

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
  debug:
    verbosity: detailed

service:
  pipelines:
    metrics:
      receivers: [otlp]
      processors: [batch]
      exporters: [debug]
    logs:
      receivers: [otlp]
      processors: [batch]
      exporters: [debug]
```

For vendor-specific examples see:

- [Grafana Cloud](../examples/otel-collector-grafana-cloud.yaml)
- [Datadog](../examples/otel-collector-datadog.yaml)
- [Splunk](../examples/otel-collector-splunk.yaml)
- [AWS CloudWatch](../examples/otel-collector-aws-cloudwatch.yaml)
- [Azure Monitor](../examples/otel-collector-azure-monitor.yaml)
- [New Relic](../examples/otel-collector-newrelic.yaml)
- [Grafana Loki](../examples/otel-collector-loki.yaml)
- [Local debug pipeline](../examples/collector-debug.yaml)

## Vertica permissions

Create a dedicated monitoring user:

```sql
CREATE USER otel_monitor IDENTIFIED BY '<strong-password>';
GRANT SYSMONITOR TO otel_monitor;
```

The SQL collectors read `v_catalog` and `v_monitor` views. `SYSMONITOR` is sufficient for the views used here. The optional `/v1/metrics` endpoint has different authentication requirements and may require `dbadmin` or a client certificate; see [configuration.md](configuration.md#verticametrics_endpoint).

## Scaling

- Run one receiver per Vertica node when log collection is required, because each node has its own `vertica.log`.
- Metrics collectors can run from a single host that can reach the database; SQL views are cluster-wide.
- Do not run multiple receivers with the same log checkpoint directory against the same file unless you intend duplicate delivery.
- For large clusters, increase collector intervals before increasing concurrency. The MVP is intentionally sequential.

## Upgrades

The state directory contains only log checkpoints and is safe to keep across upgrades. If a new version changes checkpoint format, the receiver treats an unreadable checkpoint as absent and re-reads from `start_at` behavior. Back up the state directory if exact log replay matters.
