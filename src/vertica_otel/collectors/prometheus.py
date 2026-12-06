"""Prometheus /v1/metrics collector.

Vertica's HTTPS service exposes a Prometheus text endpoint.  It is the lowest
impact way to collect time-series data because the database already maintains
the exposition.  The endpoint normally requires the dbadmin password or a client
certificate; the SQL collectors remain available when the endpoint is disabled.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import requests

from ..config import MetricsEndpointConfig, PrometheusCollectorConfig
from ..mapping import MetricMapper
from ..models import CollectorResult
from ..prometheus import PrometheusParseError, parse_prometheus
from .base import CollectorContext

LOGGER = logging.getLogger(__name__)


class PrometheusScrapeError(RuntimeError):
    pass


class PrometheusCollector:
    name = "prometheus"

    def __init__(self, config: PrometheusCollectorConfig, endpoint: MetricsEndpointConfig):
        self.config = config
        self.endpoint = endpoint
        self.interval = config.interval
        self._mapper: MetricMapper | None = None
        self._session = requests.Session()

    def _get_mapper(self, context: CollectorContext) -> MetricMapper:
        if self._mapper is None:
            mapping_path = context.config.resolve_path(self.config.metric_mapping)
            if not mapping_path.exists():
                # Common deployment layout: /etc/vertica-otel/config.yaml with
                # the mapping installed at /etc/vertica-otel/metadata/metrics.yaml.
                fallback = context.config.base_dir / "metadata" / Path(self.config.metric_mapping).name
                if fallback.exists():
                    mapping_path = fallback
            self._mapper = MetricMapper.from_path(
                mapping_path, include_labels=self.config.include_labels
            )
        return self._mapper

    def _auth(self, context: CollectorContext) -> Any:
        if self.endpoint.auth_type == "basic":
            fallback = context.config.vertica.resolved_password()
            return (self.endpoint.username, self.endpoint.resolved_password(fallback))
        return None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "text/plain"}
        headers.update(self.endpoint.resolved_headers())
        if self.endpoint.auth_type == "bearer":
            headers["Authorization"] = f"Bearer {self.endpoint.resolved_bearer_token()}"
        return headers

    def collect(self, context: CollectorContext) -> CollectorResult:
        if not self.endpoint.enabled:
            return CollectorResult(stats={"enabled": 0})
        verify: bool | str = True
        if self.endpoint.ca_file:
            verify = self.endpoint.ca_file
        elif not self.endpoint.verify_tls:
            verify = False
            requests.packages.urllib3.disable_warnings(  # type: ignore[attr-defined]
                requests.packages.urllib3.exceptions.InsecureRequestWarning  # type: ignore[attr-defined]
            )
        cert: tuple[str, str] | str | None = None
        if self.endpoint.client_cert_file and self.endpoint.client_key_file:
            cert = (self.endpoint.client_cert_file, self.endpoint.client_key_file)
        elif self.endpoint.client_cert_file:
            cert = self.endpoint.client_cert_file
        try:
            response = self._session.get(
                self.endpoint.url,
                auth=self._auth(context),
                headers=self._headers(),
                timeout=self.endpoint.timeout,
                verify=verify,
                cert=cert,
            )
        except requests.RequestException as exc:
            raise PrometheusScrapeError(
                f"cannot scrape {self.endpoint.url}: {type(exc).__name__}: {exc}"
            ) from exc
        if response.status_code != 200:
            detail = response.text[:300].replace("\n", " ")
            raise PrometheusScrapeError(
                f"cannot scrape {self.endpoint.url}: HTTP {response.status_code}: {detail}"
            )
        try:
            parsed = parse_prometheus(response.text)
        except PrometheusParseError as exc:
            raise PrometheusScrapeError(f"cannot parse {self.endpoint.url}: {exc}") from exc
        if parsed.warnings:
            LOGGER.debug("Prometheus parser warnings: %s", "; ".join(parsed.warnings[:5]))
        if self.config.exclude_metrics:
            excluded = set(self.config.exclude_metrics)
            parsed.samples = [sample for sample in parsed.samples if sample.name not in excluded]
        mapper = self._get_mapper(context)
        points = mapper.map_parsed(
            parsed, context.base_resource, context.resource_for_node
        )
        if len(points) > self.config.max_series:
            LOGGER.warning(
                "Prometheus scrape produced %s points, limiting to max_series=%s",
                len(points),
                self.config.max_series,
            )
            points = points[: self.config.max_series]
        result = CollectorResult(
            metrics=points,
            stats={"samples": len(parsed.samples), "points": len(points)},
        )
        return result

    def close(self) -> None:
        self._session.close()
