"""Shared collector interfaces."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

from ..config import AppConfig
from ..models import CollectorResult, Resource
from ..selfmetrics import SelfMetrics
from ..vertica_client import VerticaClient


@dataclass
class CollectorContext:
    config: AppConfig
    client: VerticaClient
    base_resource: Resource
    self_metrics: SelfMetrics

    def resource_for_node(self, node_name: str) -> Resource:
        return self.base_resource.merged(
            {
                "service.instance.id": node_name,
                "host.name": node_name,
                "vertica.node.name": node_name,
            }
        )

    @staticmethod
    def now_ns() -> int:
        return time.time_ns()


class Collector(Protocol):
    name: str
    interval: float

    def collect(self, context: CollectorContext) -> CollectorResult: ...
