# Contributing

Thanks for considering a contribution.

## Development setup

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,grpc]'
make check
```

## Pull requests

- Keep changes focused.
- Add or update tests for behavior changes.
- Update documentation and example configuration when adding a metric, log event, or config field.
- Run `ruff check src tests`, `mypy src`, and `pytest` before opening a PR.
- Do not include credentials, customer data, or real log excerpts with sensitive values.

## Commit style

Use a short imperative subject line, for example:

```text
Add query memory histogram
Fix log rotation checkpoint handling
Document Grafana Cloud pipeline
```

## Adding a metric

1. Add the metric in the relevant collector.
2. Use a stable name and unit.
3. Document it in `docs/metrics.md`.
4. Add a unit test with a representative value.
5. For Prometheus metrics, update `metadata/metrics.yaml` and, if needed, the built-in defaults in `src/vertica_otel/mapping.py`.

## Adding a log event

Add the heuristic to `_derive_event()` in `src/vertica_otel/collectors/logs.py` and a fixture/test.

## Code of conduct

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md). Be respectful and constructive.
