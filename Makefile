PYTHON ?= python3

.PHONY: help install test test-live test-collector lint typecheck check build docker clean

help:
	@echo "install    install the package with dev and grpc extras"
	@echo "test       run unit tests"
	@echo "test-live  run the live Vertica integration test"
	@echo "test-collector  receiver -> real Collector -> upstream sink (OTELCOL_BIN=...)"
	@echo "lint       run ruff"
	@echo "typecheck  run mypy"
	@echo "check      lint + typecheck + unit tests"
	@echo "build      build wheel and sdist"
	@echo "docker     build the Docker image"
	@echo "clean      remove caches and build output"

install:
	$(PYTHON) -m pip install -e '.[dev,grpc]'

test:
	$(PYTHON) -m pytest

test-live:
	VERTICA_INTEGRATION=1 $(PYTHON) -m pytest tests/integration/test_vertica_live.py -vv

test-collector:
	$(PYTHON) scripts/e2e_collector.py --config config/vertica-otel-local.yaml --otelcol "$(OTELCOL_BIN)"

lint:
	$(PYTHON) -m ruff check src tests

typecheck:
	$(PYTHON) -m mypy src

check: lint typecheck test

build:
	$(PYTHON) -m build

docker:
	docker build -f deploy/docker/Dockerfile -t vertica-otel-receiver:local .

clean:
	rm -rf build dist .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
