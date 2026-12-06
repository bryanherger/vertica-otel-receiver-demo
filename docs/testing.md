# Testing

## Unit tests

```bash
pytest
```

Coverage includes:

- duration/size parsing, environment expansion, config validation
- Prometheus text parsing, labels, exemplars, NaN, malformed lines
- metric/label mapping, units, histograms, unknown metrics
- Vertica log parsing, severity, multiline, rotation/truncation, checkpoints
- query collector aggregation, delta semantics, long-running events, deduplication
- inventory metrics
- OTLP protobuf construction for gauges, sums, histograms, and logs
- HTTP exporter retry behavior and request shape
- health server and self-metrics

`tests/integration/test_vertica_live.py` is skipped unless explicitly enabled.

## Live integration test

```bash
VERTICA_INTEGRATION=1 pytest tests/integration/test_vertica_live.py -vv
```

It uses `config/vertica-otel-local.yaml` and performs one dry-run collection. It asserts that the inventory and query collectors produce metrics without errors.

## End-to-end verification with a real Collector

This is the strongest local test: it proves the receiver -> Collector -> upstream
handoff with a real OpenTelemetry Collector binary.

You need:

1. A live Vertica node (or a receiver config that can reach one).
2. An `otelcol` or `otelcol-contrib` binary. Any recent Collector release works;
   the test uses only the core `otlp` receiver, `debug` exporter, and
   `otlphttp` exporter.
3. The receiver's Python environment.

Run:

```bash
export OTELCOL_BIN=/path/to/otelcol
python scripts/e2e_collector.py \
  --config config/vertica-otel-local.yaml \
  --otelcol "$OTELCOL_BIN"
```

The script:

1. Starts a local OTLP/HTTP sink (the upstream consumer).
2. Starts a real Collector with an `otlp` receiver and both a `debug` exporter
   and an `otlphttp` exporter pointed at the sink.
3. Runs one receiver collection with its OTLP endpoint pointed at the Collector.
4. Decodes the payloads the Collector forwarded to the sink.
5. Asserts that the resource contains `db.system=vertica` and that expected
   metric names (`vertica.node.up`, `vertica.node.count`, and others) arrived.
6. Checks that the Collector's `debug` exporter decoded the data without error.

A successful run prints `"ok": true` plus the resources and metric names that
were observed upstream. Exit code 0 is the pass condition.

This path was verified against core `otelcol` **0.166.0** with both metrics and
logs (fixtures): the Collector forwarded gzip OTLP to the sink, and the sink
decoded 3 resources / 60 metric families plus 6 log records with severity and
event names intact.

The same test is available as an opt-in pytest:

```bash
VERTICA_INTEGRATION=1 OTELCOL_BIN=/path/to/otelcol \
  pytest tests/integration/test_collector_e2e.py -vv
```

### Why both a debug exporter and an upstream sink?

- The **debug exporter** proves the Collector decoded the OTLP payload and can
  print it.
- The **otlphttp exporter to a sink** proves the Collector can hand the decoded
  data off to another consumer, which is the production pattern (Collector ->
  Grafana/Datadog/Splunk/etc.).
- The sink is intentionally a local HTTP server rather than a vendor, so the
  test works without accounts, API keys, or outbound vendor connectivity.

### Using a vendor instead of the sink

Replace `otlphttp/upstream` in the generated Collector config with the vendor
exporter from `examples/`. The receiver-side test is unchanged; the vendor
exporter is then the upstream consumer.

## Without a Collector

`scripts/verify_live.py` starts a tiny OTLP/HTTP receiver in-process and decodes
the receiver's own payloads. This validates the receiver's wire output without
requiring a Collector binary. It is useful in CI or on an isolated workstation.

## Test matrix

| Area | Unit | Live |
|---|---|---|
| Config | yes | — |
| Prometheus parser/mapping | yes | fixture server |
| SQL inventory | yes (fake rows) | yes |
| Query telemetry | yes (fake rows) | yes |
| Logs | yes (fixtures) | requires file access |
| OTLP builder/exporter | yes | Collector or mock server |
| Health server | yes | — |

## Known test constraints

- The live test assumes `dbadmin` can connect to `localhost:5433` without a password.
- The `/v1/metrics` endpoint is not exercised against the local node because it requires a password or certificate in the tested Vertica release. The parser and collector are tested with a local HTTP fixture server.
- Log files under `/home/dbadmin` are usually not readable by a non-`dbadmin` user; log tests use fixtures instead.
