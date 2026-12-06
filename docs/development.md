# Development

## Setup

```bash
git clone https://github.com/bryanherger/vertica-otel-receiver-demo.git
cd vertica-otel-receiver-demo
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'
```

## Commands

```bash
make test          # unit tests
make test-live     # integration test against local Vertica
make lint          # ruff
make typecheck     # mypy
make check         # lint + typecheck + unit tests
make build         # wheel + sdist
```

Equivalent raw commands:

```bash
ruff check src tests
mypy src
pytest
VERTICA_INTEGRATION=1 pytest tests/integration/test_vertica_live.py
python -m build
```

## Project layout

```text
src/vertica_otel/
  cli.py                 command-line interface
  config.py              YAML loading, validation, env expansion
  service.py             collection loop, export, commit semantics
  vertica_client.py      vertica-python wrapper
  prometheus.py          Prometheus text parser
  mapping.py             metric/label mapping
  models.py              internal telemetry model
  health.py              health/self-metrics HTTP server
  selfmetrics.py         Prometheus self-metrics
  state.py               atomic JSON state store
  otlp/
    builder.py           internal model -> OTLP protobuf
    exporter.py          OTLP/HTTP and OTLP/gRPC
    severity.py          severity mapping
  collectors/
    inventory.py         v_catalog / v_monitor inventory
    queries.py           query_requests telemetry
    logs.py              file tailing and parsing
    prometheus.py        /v1/metrics scrape
metadata/
  metrics.yaml           Prometheus -> OTel mapping
  semantic.yaml          human-readable semantic mapping
tests/
  unit/
  integration/
  fixtures/
```

## Design rules

1. **Keep the OTLP boundary explicit.** Collectors return `MetricPoint` / `LogEvent`; only `otlp/builder.py` knows about protobuf.
2. **Do not block the collection loop on a missing optional view.** Guard each system-table section and log a warning.
3. **Commit read cursors only after export.** A failed export must not advance query or log state.
4. **Never log secrets.** Use `password_env` / `headers_env`; redact configuration summaries.
5. **Prefer stable system views.** Avoid `v_monitor.query_profiles` in the hot path; it is much heavier than `query_requests`.
6. **Add a unit test for every mapping or parser change.** Prometheus and log formats are the most likely sources of regressions.

## Adding a metric

1. Add a `MetricPoint` in the relevant collector.
2. Use `vertica.*` for Vertica-specific names, or an existing OTel semantic-convention name if it is a genuine match.
3. Set `unit` (`By`, `s`, `1`, `{query}`, ...).
4. For histograms, use `histogram_from_values` and an explicit bucket list.
5. Update `docs/metrics.md`.
6. Add a unit test.

For a Prometheus `/v1/metrics` metric, add an entry to `metadata/metrics.yaml` and the built-in defaults in `src/vertica_otel/mapping.py` if it should work without the metadata file.

## Adding a log event

Add a heuristic to `_derive_event()` in `collectors/logs.py` and a test with a representative line. Keep event names stable and low-cardinality.

## Testing against Vertica

The local integration test expects:

- Vertica on `localhost:5433`
- database `eedb`
- `dbadmin` with local trust authentication (no password)
- `config/vertica-otel-local.yaml`

Run:

```bash
VERTICA_INTEGRATION=1 pytest tests/integration/test_vertica_live.py -vv
```

To inspect the actual OTLP payloads without a Collector, use the mock server pattern in `scripts/verify_live.py` or run a Collector debug pipeline.

## Release checklist

- Update `__version__` and `pyproject.toml`.
- Update `CHANGELOG.md`.
- Run `make check` and `VERTICA_INTEGRATION=1 pytest`.
- Build the Docker image and run `docker compose up`.
- Verify `vertica-otel collect --dry-run` against a live database.
- Tag the release in Git.
