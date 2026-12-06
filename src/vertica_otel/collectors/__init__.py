"""Collector implementations."""

from __future__ import annotations

from .inventory import InventoryCollector
from .logs import LogCollector
from .prometheus import PrometheusCollector
from .queries import QueryCollector

__all__ = [
    "InventoryCollector",
    "LogCollector",
    "PrometheusCollector",
    "QueryCollector",
]
