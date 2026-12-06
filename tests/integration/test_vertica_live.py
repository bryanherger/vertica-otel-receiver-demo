from __future__ import annotations

import os
from pathlib import Path

import pytest

from vertica_otel.config import load_config
from vertica_otel.service import VerticaOtelService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(
    os.environ.get("VERTICA_INTEGRATION") != "1",
    reason="set VERTICA_INTEGRATION=1 to run against the local Vertica node",
)
def test_live_vertica_collection() -> None:
    config = load_config(ROOT / "config" / "vertica-otel-local.yaml")
    service = VerticaOtelService(config)
    try:
        summary = service.collect_once(dry_run=True)
    finally:
        service.close()
    assert not summary.errors
    assert summary.metrics > 0
    assert "inventory" in summary.collectors
    assert "queries" in summary.collectors
