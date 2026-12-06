"""Minimal Prometheus self-metrics for the receiver itself.

These metrics describe the health of the bridge, not the database.  They are
served by the small HTTP health server so a Kubernetes or Prometheus deployment
can monitor the receiver without adding another exporter.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from . import __version__


def _label_text(labels: dict[str, Any]) -> str:
    if not labels:
        return ""
    parts = []
    for key in sorted(labels):
        value = str(labels[key]).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
        parts.append(f'{key}="{value}"')
    return "{" + ",".join(parts) + "}"


class SelfMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._created = time.time()

    @staticmethod
    def _key(name: str, labels: dict[str, Any]) -> tuple[str, tuple[tuple[str, str], ...]]:
        return name, tuple(sorted((str(key), str(value)) for key, value in labels.items()))

    def increment(self, name: str, labels: dict[str, Any] | None = None, value: float = 1.0) -> None:
        key = self._key(name, labels or {})
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + value

    def set_gauge(self, name: str, value: float, labels: dict[str, Any] | None = None) -> None:
        key = self._key(name, labels or {})
        with self._lock:
            self._gauges[key] = value

    def render(self) -> str:
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
        lines = [
            "# HELP vertica_otel_build_info Build information for the Vertica OpenTelemetry receiver.",
            "# TYPE vertica_otel_build_info gauge",
            f'vertica_otel_build_info{{version="{__version__}"}} 1',
            "# HELP vertica_otel_start_time_seconds Unix time when the receiver started.",
            "# TYPE vertica_otel_start_time_seconds gauge",
            f"vertica_otel_start_time_seconds {self._created:.3f}",
        ]
        for (name, labels), value in sorted(counters.items()):
            lines.append(f"# TYPE {name} counter")
            lines.append(f"{name}{_label_text(dict(labels))} {value:g}")
        for (name, labels), value in sorted(gauges.items()):
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name}{_label_text(dict(labels))} {value:g}")
        return "\n".join(lines) + "\n"
