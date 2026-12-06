# Install the demo receiver on an existing Vertica cluster

This path is for developers who already have a Vertica database and want to run
the demo receiver beside it, either to evaluate the telemetry or to work on the
receiver itself. It does not install Vertica and it does not include a Vertica
package or license.

The receiver is a standalone Python process. It reads Vertica system tables,
optionally the `/v1/metrics` endpoint, and the Vertica log files, then exports
OTLP metrics and logs to any OpenTelemetry Collector or OTLP-compatible backend.

If you already run a Collector, Prometheus, Loki, and Grafana and want the
demo-specific walkthrough, see
[demo-existing-stack.md](demo-existing-stack.md). This page focuses on the
receiver installation itself.

## 1. Prerequisites

- Python **3.10+** on the Vertica host or a host that can reach Vertica.
- Vertica **24.1+** recommended; the demo was validated against Vertica
  **26.3.0-3**.
- A Vertica user with `SYSMONITOR` (or superuser) for the SQL collectors.
- Network access to the Vertica client port (default `5433`).
- Read access to the log files if log collection is enabled. On a normal
  single-node install, `vertica.log` and `editor.log` live under
  `/home/dbadmin/<database>/<node>_catalog/`, while `spread.log` and `agent.log`
  live under `/opt/vertica/log/`.
- An OTLP endpoint. For a local test, `examples/collector-debug.yaml` starts an
  OpenTelemetry Collector with a debug exporter.

Create a dedicated monitoring user where possible:

```sql
CREATE USER otel_monitor IDENTIFIED BY '<strong-password>';
GRANT SYSMONITOR TO otel_monitor;
```

The optional HTTPS `/v1/metrics` endpoint may require `dbadmin` or a client
certificate depending on the Vertica release. The SQL collectors are the
reliable default and are enabled in the local example configuration.

## 2. Install from source

For development, install the repository in editable mode:

```bash
git clone https://github.com/bryanherger/vertica-otel-receiver-demo.git
cd vertica-otel-receiver-demo

python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'
```

For a service install without development tools:

```bash
sudo python3 -m venv /opt/vertica-otel
sudo /opt/vertica-otel/bin/pip install .
sudo /opt/vertica-otel/bin/pip install grpcio
```

The package is not published on PyPI as part of this demo; install it from the
checkout.

## 3. Configure the receiver

```bash
sudo install -d -m 0755 /etc/vertica-otel
sudo cp config/vertica-otel.yaml.example /etc/vertica-otel/config.yaml
sudo editor /etc/vertica-otel/config.yaml
```

At minimum, set:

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
```

Put the database password in a root-readable environment file instead of the
YAML:

```bash
sudo install -m 0600 /dev/null /etc/vertica-otel/vertica-otel.env
sudo sh -c 'printf "VERTICA_PASSWORD=%s\n" "<password>" > /etc/vertica-otel/vertica-otel.env'
```

If you enable the `/v1/metrics` collector, set
`collectors.prometheus.enabled: true` and provide `VERTICA_METRICS_PASSWORD`
through the same environment file or `metrics_endpoint.password_env`. Confirm
your Vertica release's authentication model first; see
[compatibility.md](compatibility.md).

## 4. Validate before starting the service

```bash
. .venv/bin/activate
export VERTICA_PASSWORD='<password>'

vertica-otel validate-config -c /etc/vertica-otel/config.yaml --check-connection
vertica-otel discover -c /etc/vertica-otel/config.yaml
vertica-otel collect -c /etc/vertica-otel/config.yaml --dry-run
```

`discover` prints the detected database, version, mode, nodes, and resource
pools. `collect --dry-run` performs one collection and prints a summary without
exporting.

## 5. Install as a systemd service

Create the service account and state directory:

```bash
sudo useradd --system --home /var/lib/vertica-otel \
  --shell /usr/sbin/nologin vertica-otel
sudo install -d -o vertica-otel -g vertica-otel /var/lib/vertica-otel
sudo install -d -o root -g vertica-otel -m 0750 /etc/vertica-otel
```

Install the unit and adjust `ExecStart` if the virtual environment is not at
`/opt/vertica-otel`:

```bash
sudo install -m 0640 deploy/systemd/vertica-otel.service \
  /etc/systemd/system/vertica-otel.service
sudo systemctl daemon-reload
sudo systemctl enable --now vertica-otel
```

The supplied unit:

- runs as the unprivileged `vertica-otel` user;
- adds `SupplementaryGroups=verticadba` so the receiver can read Vertica logs;
- loads `/etc/vertica-otel/vertica-otel.env`;
- writes only to `/var/lib/vertica-otel`;
- treats `/opt/vertica/log` as read-only.

If your log access model is different, replace `SupplementaryGroups=verticadba`
with a group that can read the specific files, or grant ACLs:

```bash
sudo setfacl -m u:vertica-otel:r \
  /home/dbadmin/<database>/<node>_catalog/vertica.log
```

Do not run the receiver as `dbadmin` just to read logs.

## 6. Verify the receiver

```bash
curl -s http://127.0.0.1:8088/readyz | jq
curl -s http://127.0.0.1:8088/metrics | grep vertica_otel
sudo systemctl status vertica-otel --no-pager
sudo journalctl -u vertica-otel -n 100 --no-pager
```

`readyz` reports whether the receiver has completed at least one successful
collection and export. The self-metrics endpoint exposes counters such as
`vertica_otel_collected_metrics_total` and
`vertica_otel_export_errors_total`.

## 7. Send telemetry to a Collector

The receiver only needs an `otlp` receiver in the Collector. A minimal local
debug pipeline is:

```bash
otelcol-contrib --config examples/collector-debug.yaml
```

Set `otlp.endpoint` in the receiver config to the Collector's OTLP/HTTP
endpoint. For a Collector on another host, use `http://<host>:4318`; for gRPC,
use `protocol: grpc` and port `4317`.

For a complete local stack with Prometheus and Grafana, see
[deployment.md](deployment.md#docker-compose). For the full AWS demo, see
[aws-demo.md](aws-demo.md).

## 8. Development loop

```bash
. .venv/bin/activate
make check                 # ruff + mypy + unit tests
make test-live             # requires a live local Vertica
make test-collector OTELCOL_BIN=/path/to/otelcol
```

The live integration test assumes Vertica on `localhost:5433`, database `eedb`,
and a local `dbadmin` trust connection. Edit `tests/integration/test_vertica_live.py`
or the environment if your local database differs.

The repository layout and design rules are documented in
[development.md](development.md).

## 9. Multi-node notes

- Run **one receiver per Vertica node** when log collection is enabled, because
  each node has its own `vertica.log`.
- Metrics collectors read cluster-wide system views; one receiver can collect
  them, but avoid running multiple receivers with the same log checkpoint
  directory against the same file.
- The demo is intentionally sequential and small. It is not a hardened
  production agent.
