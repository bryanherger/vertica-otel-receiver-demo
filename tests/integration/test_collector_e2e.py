from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
OTELCOL = os.environ.get("OTELCOL_BIN", "")


@pytest.mark.skipif(
    os.environ.get("VERTICA_INTEGRATION") != "1" or not OTELCOL,
    reason="set VERTICA_INTEGRATION=1 and OTELCOL_BIN=/path/to/otelcol",
)
def test_receiver_to_collector_to_upstream() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "e2e_collector.py"),
            "--config",
            str(ROOT / "config" / "vertica-otel-local.yaml"),
            "--otelcol",
            OTELCOL,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["receiver_summary"]["errors"] == []
    metrics = [item for item in payload["validated"] if item["path"] == "/v1/metrics"]
    assert metrics
    names = set(metrics[0]["metric_names"])
    assert "vertica.node.up" in names
    assert "vertica.query.count" in names
