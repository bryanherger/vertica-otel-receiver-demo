# Vertica OpenTelemetry Receiver — Demo

[![CI](https://github.com/bryanherger/vertica-otel-receiver-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/bryanherger/vertica-otel-receiver-demo/actions/workflows/ci.yml)

A demo/MVP that turns **Vertica metrics and logs into OpenTelemetry** and proves
the path through a real OpenTelemetry Collector to Prometheus, Loki, and Grafana.

> **This is a demo, not a shipping product.** The receiver is a 0.1.0 MVP. It is
> intentionally small, single-process, and easy to inspect. Metrics and logs are
> implemented; distributed tracing and synthetic query spans are out of scope.

The receiver is a standalone Python service. It reads Vertica system tables,
optionally the `/v1/metrics` endpoint, and the Vertica log files, then exports
OTLP metrics and logs over HTTP/protobuf or gRPC. Any Collector or OTLP backend
can consume the result without knowing what Vertica is.

The Python distribution is named `vertica-otel-receiver`; this repository is the
demo/MVP packaging of that receiver, with the AWS and local demo environments and
the supporting documentation.

## What the demo shows

- A real Vertica database emitting metrics and logs.
- The receiver converting them to OTLP with stable resource attributes.
- An OpenTelemetry Collector accepting the OTLP traffic and forwarding it to
  Prometheus and Loki.
- Grafana dashboards for Vertica health, query activity, logs, and the
  receiver→Collector path itself.
- A complete AWS Terraform demo and a local Docker Compose demo.

## Screenshots

| Vertica overview | OTel pipeline proof |
| --- | --- |
| [![Vertica OpenTelemetry Overview](docs/images/grafana-overview.png)](docs/demo-walkthrough.md) | [![OTel Pipeline — Receiver to Collector](docs/images/otel-pipeline.png)](docs/demo-walkthrough.md) |
| **Vertica logs in Loki** | **Provisioned dashboards** |
| [![Vertica OpenTelemetry Logs](docs/images/grafana-logs.png)](docs/demo-walkthrough.md) | [![Grafana dashboard folder](docs/images/grafana-dashboards.png)](docs/demo-walkthrough.md) |

These screenshots are from a validated **2026-12-04** run with Vertica
**26.3.0-3** on AWS. See [docs/demo-walkthrough.md](docs/demo-walkthrough.md) for
what each dashboard shows and how to reproduce the evidence.

## Architecture

```text
Vertica node
  ├─ HTTPS /v1/metrics (optional)
  ├─ v_catalog / v_monitor system tables
  └─ vertica.log, spread.log, agent.log
            │
            ▼
   vertica-otel receiver  ── OTLP/HTTP or OTLP/gRPC ──▶  OpenTelemetry Collector
            │                                              │
            └─ health + self-metrics                       ├─ Prometheus
                                                           ├─ Loki
                                                           └─ Grafana
```

The full AWS demo uses two EC2 instances: one for Vertica and the receiver, one
for the Collector, Prometheus, Loki, and Grafana. The local demo runs the
observability stack in Docker Compose against an existing Vertica instance.

## Choose a demo path

| Path | What it runs | Start here |
| --- | --- | --- |
| **1. Full AWS demo** | Two EC2 instances: Vertica + receiver, and Collector + Prometheus + Loki + Grafana | [docs/aws-demo.md](docs/aws-demo.md) |
| **2. Existing observability stack** | Receiver on your Vertica host, feeding your existing Collector + Prometheus + Loki + Grafana | [docs/demo-existing-stack.md](docs/demo-existing-stack.md) |
| Local Docker demo (optional) | Receiver + Collector + Prometheus + Grafana in Compose, against an existing Vertica | [docs/deployment.md#docker-compose](docs/deployment.md#docker-compose) |
| Receiver install reference | Detailed systemd install on an existing Vertica host | [docs/existing-cluster.md](docs/existing-cluster.md) |

### 1. Full AWS demo

The AWS path is the full end-to-end demo. It creates a private VPC, two EC2
instances, EBS volumes, an S3 artifact bucket, IAM/SSM wiring, and the complete
observability stack. It requires you to supply your own Vertica `.deb` package
and license; neither is included in this repository.

```bash
cd deploy/aws/terraform
cp terraform.tfvars.example terraform.tfvars
# edit aws_region, admin_cidr, and key_name
terraform init
terraform validate
terraform plan -out demo.tfplan
terraform apply demo.tfplan
```

Then upload the Vertica package and license to the S3 bucket and run the two
bootstrap scripts. The [AWS guide](docs/aws-demo.md) covers the upload commands,
bootstrap order, smoke test, dashboards, cost, and teardown.

### 2. Existing observability stack

If you already run an OpenTelemetry Collector, Prometheus, Loki, and Grafana,
this is the smallest demo: install the receiver beside Vertica and point it at
your existing Collector. The guide covers the minimal Collector pipelines, the
Prometheus scrape jobs, Grafana dashboard data-source UIDs, verification
queries, and a short demo script.

See [docs/demo-existing-stack.md](docs/demo-existing-stack.md).

### Local Docker demo (optional)

This path is for a workstation that can reach a Vertica instance. It starts the
receiver, Collector, Prometheus, and Grafana; it does **not** start Vertica.

```bash
cd deploy/docker
cp .env.example .env
cp config.example.yaml config.yaml
# edit .env and config.yaml for your database, credentials, and log paths
docker compose up --build
```

Open Grafana at <http://localhost:3000> (`admin` / `admin` on first login).
Set `VERTICA_HOST`, `VERTICA_PORT`, `VERTICA_DATABASE`, `VERTICA_USER`,
`VERTICA_PASSWORD`, `VERTICA_CATALOG_DIR`, and `VERTICA_LOG_DIR` in `.env`.
The catalog directory holds `vertica.log`, `editor.log`, and `dbLog`; the system
log directory holds `spread.log` and `agent.log`. See
[the deployment guide](docs/deployment.md#docker-compose) for mount and log-path
details.

### Receiver-only install reference

For a receiver-only install, use the systemd path:

```bash
git clone https://github.com/bryanherger/vertica-otel-receiver-demo.git
cd vertica-otel-receiver-demo

python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'
```

Create a `SYSMONITOR` user, copy `config/vertica-otel.yaml.example` to
`/etc/vertica-otel/config.yaml`, edit the database and log paths, then install
`deploy/systemd/vertica-otel.service`. The
[existing-cluster guide](docs/existing-cluster.md) gives the full sequence,
including log permissions, validation, systemd setup, verification, and the
development loop.

## What is included

- Receiver source in `src/vertica_otel/`, with unit tests and opt-in integration
  tests.
- Example receiver configurations in `config/`.
- Grafana dashboards in `dashboards/grafana/`.
- AWS Terraform and bootstrap scripts in `deploy/aws/`.
- Local Docker Compose stack in `deploy/docker/`.
- systemd unit and Kubernetes manifests in `deploy/systemd/` and
  `deploy/kubernetes/`.
- Collector pipeline examples in `examples/`.
- Documentation and demo screenshots in `docs/`.

## What is not included

- No Vertica server, `.deb`/`.rpm` package, or Vertica license. Obtain these
  from Rocket Software / your Vertica account.
- No secrets, private keys, generated passwords, Terraform state, `.tfvars`, or
  local `.env` files.
- No production support or compatibility guarantee. This is a demo/MVP.

## What gets emitted

### Metrics

The receiver emits Vertica-specific metrics and OpenTelemetry semantic-convention
metrics. Examples:

| Metric | Type | Unit | Source |
| --- | --- | --- | --- |
| `vertica.node.up` | gauge | `1` | `v_catalog.nodes` |
| `vertica.node.count` | gauge | `{node}` | `v_catalog.nodes` |
| `vertica.resource_pool.memory.usage` | gauge | `By` | `v_monitor.resource_pool_status` or `/v1/metrics` |
| `vertica.resource_pool.query.running` | gauge | `{query}` | `v_monitor.resource_pool_status` |
| `vertica.query.count` | sum (delta) | `{query}` | `v_monitor.query_requests` |
| `vertica.query.error.count` | sum (delta) | `{query}` | `v_monitor.query_requests` |
| `vertica.query.duration` | histogram (delta) | `s` | `v_monitor.query_requests` |
| `vertica.query.memory.acquired` | histogram (delta) | `By` | `v_monitor.query_requests` |
| `vertica.ros.used` | gauge | `By` | `v_monitor.resource_usage` |
| `system.cpu.utilization` | gauge | `1` | host resources / system samples |
| `system.memory.usage` | gauge | `By` | host resources |
| `system.filesystem.usage` | gauge | `By` | host resources |

See [docs/metrics.md](docs/metrics.md) for the full list and mapping rules.

### Logs

Log lines become OTLP log records with:

- `severity_text` and `severity_number` mapped from Vertica severities.
- Attributes such as `vertica.log.file`, `vertica.log.component`,
  `vertica.node.name`, `vertica.error.code`, and `vertica.log.thread`.
- Event names such as `vertica.node.left_cluster`,
  `vertica.cluster.shutdown`, `vertica.log.rotation`, and
  `vertica.memory.pressure`.
- Checkpoint-based tailing so restarts do not re-send the entire file.

### Query events

Completed queries generate metrics. Queries that exceed
`collectors.queries.long_running_threshold` also produce an OTLP log event named
`vertica.query.long_running`, with query ID, user, type, duration, resource pool,
and optional query text (disabled by default).

This gives Grafana, Datadog, and New Relic a useful query-observability story
without requiring engine-level tracing.

## Configuration

The full annotated example is
[config/vertica-otel.yaml.example](config/vertica-otel.yaml.example).
Configuration is ordinary YAML; `${ENV_VAR}` and `${ENV_VAR:-default}` expansion
is supported. Secrets should normally be supplied through `password_env`,
`headers_env`, or environment references rather than checked into Git.

Important sections:

- `service` — name, environment, state directory, log level, health server
- `vertica` — connection, TLS, optional `/v1/metrics` endpoint
- `collectors.prometheus` — endpoint scrape interval and metric mapping
- `collectors.inventory` — system-table inventory interval
- `collectors.queries` — query polling window, thresholds, buckets
- `collectors.logs` — files, timezone, checkpointing, multiline
- `otlp` — endpoint, protocol, headers, compression, TLS, batching

See [docs/configuration.md](docs/configuration.md) for every field.

## Repository layout

```text
src/vertica_otel/       receiver implementation and OTLP builder/exporter
config/                 annotated receiver configuration examples
deploy/aws/             Terraform + bootstrap for the full AWS demo
deploy/docker/          local Docker Compose demo
deploy/systemd/         systemd unit for an existing Vertica host
deploy/kubernetes/      Kubernetes manifests
dashboards/grafana/     provisioned Grafana dashboards
docs/                   guides, reference docs, and demo screenshots
examples/               Collector pipeline examples for common backends
metadata/               Prometheus metric mapping
scripts/                demo load and verification helpers
tests/                  unit tests and opt-in integration tests
```

## Development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'
ruff check src tests
mypy src
pytest
```

The live integration test is opt-in:

```bash
VERTICA_INTEGRATION=1 pytest tests/integration/test_vertica_live.py
```

To prove the full receiver → real OpenTelemetry Collector → upstream handoff:

```bash
python scripts/e2e_collector.py \
  --config config/vertica-otel-local.yaml \
  --otelcol /path/to/otelcol
```

See [docs/testing.md](docs/testing.md#end-to-end-verification-with-a-real-collector)
and [docs/development.md](docs/development.md).

## Security

- Use a dedicated Vertica user with `SYSMONITOR` rather than `dbadmin` where
  possible.
- The `/v1/metrics` endpoint in current Vertica releases often requires the
  dbadmin password or a client certificate; keep it disabled if you do not need
  it and rely on the SQL collectors.
- Prefer TLS for both the Vertica connection and OTLP export.
- Query text is **not** included in telemetry by default because it can contain
  sensitive literals.
- Run the receiver as an unprivileged service account with read-only access to
  the log files it needs.
- The AWS demo creates generated passwords in SSM SecureString and never places
  them in Terraform outputs, user data, or Git. See
  [docs/security.md](docs/security.md).

## Status and limitations

- **0.1.0 MVP / alpha**, packaged as a demo.
- Metrics and logs are implemented; distributed tracing and synthetic query
  spans are deliberately out of scope.
- The receiver is a standalone Python OTLP producer, not a Go OpenTelemetry
  Collector Contrib receiver. It can feed any Collector.
- `/v1/metrics` authentication behavior varies by Vertica version and auth
  configuration. The SQL collectors provide a working path when the endpoint is
  unavailable.
- Query metrics are aggregated from completed rows in
  `v_monitor.query_requests`; they are not distributed traces.
- `query_requests` does not expose a resource pool by default on all versions.
  The receiver optionally joins `v_monitor.resource_acquisitions`; if that join
  is disabled or unavailable, the attribute is omitted.
- Vertica's log format is not a formal API. The parser is flexible and preserves
  unknown lines.
- The AWS demo is single-node. A multi-node cluster needs one receiver per node
  for local log access.

## License

BSD 3-Clause. See [LICENSE](LICENSE).
