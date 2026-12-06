"""Configuration loading and validation for the Vertica OpenTelemetry receiver.

The configuration is intentionally plain YAML plus dataclasses.  Keeping the
runtime dependency surface small makes the receiver easy to deploy next to a
database, where installing a large application framework is often undesirable.

Environment variable expansion is supported anywhere in the YAML document with
``${NAME}`` or ``${NAME:-default}``.  In addition, secrets can be referenced by
name through ``password_env`` / ``headers_env`` so they never need to appear in
a checked-in configuration file.
"""

from __future__ import annotations

import dataclasses
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Raised when a configuration file is missing, malformed, or invalid."""


_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)?\s*$", re.IGNORECASE)
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(b|kb|kib|mb|mib|gb|gib)?\s*$", re.IGNORECASE)
_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def parse_duration(value: Any, *, name: str = "duration") -> float:
    """Parse ``30s``, ``5m``, ``1h``, or a numeric number of seconds."""

    if isinstance(value, bool):
        raise ConfigError(f"{name} must be a duration, not a boolean")
    if isinstance(value, (int, float)):
        result = float(value)
        if result < 0:
            raise ConfigError(f"{name} must be non-negative")
        return result
    match = _DURATION_RE.match(str(value))
    if not match:
        raise ConfigError(f"{name} must look like 30s, 5m, or 1h (got {value!r})")
    number = float(match.group(1))
    unit = (match.group(2) or "s").lower()
    multiplier = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}[unit]
    return number * multiplier


def parse_size(value: Any, *, name: str = "size") -> int:
    """Parse ``1MB`` / ``512KiB`` / a plain number of bytes."""

    if isinstance(value, bool):
        raise ConfigError(f"{name} must be a byte size, not a boolean")
    if isinstance(value, (int, float)):
        result = int(value)
        if result < 0:
            raise ConfigError(f"{name} must be non-negative")
        return result
    match = _SIZE_RE.match(str(value))
    if not match:
        raise ConfigError(f"{name} must look like 1MB or 512KiB (got {value!r})")
    number = float(match.group(1))
    unit = (match.group(2) or "b").lower()
    multiplier = {
        "b": 1,
        "kb": 1000,
        "kib": 1024,
        "mb": 1000**2,
        "mib": 1024**2,
        "gb": 1000**3,
        "gib": 1024**3,
    }[unit]
    return int(number * multiplier)


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            default = match.group(2)
            found = os.environ.get(name)
            if found is not None:
                return found
            if default is not None:
                return default
            raise ConfigError(
                f"environment variable {name!r} is referenced by the configuration but is not set"
            )

        return _ENV_RE.sub(replace, value)
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    return value


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a mapping")
    return dict(value)


def _check_unknown(data: Mapping[str, Any], allowed: set[str], section: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"unknown key(s) in {section}: {', '.join(unknown)}")


def _str(value: Any, name: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be a string")
    return value


def _bool(value: Any, name: str, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "on", "1"}:
            return True
        if lowered in {"false", "no", "off", "0"}:
            return False
    raise ConfigError(f"{name} must be a boolean")


def _int(value: Any, name: str, default: int, *, minimum: int | None = None) -> int:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError as exc:
            raise ConfigError(f"{name} must be an integer") from exc
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return value


def _float(value: Any, name: str, default: float, *, minimum: float | None = None) -> float:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError as exc:
            raise ConfigError(f"{name} must be a number") from exc
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} must be a number")
    result = float(value)
    if minimum is not None and result < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return result


def _string_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{name} must be a list of strings")
    return list(value)


def _headers(value: Any, name: str) -> dict[str, str]:
    data = _mapping(value, name)
    result: dict[str, str] = {}
    for key, item in data.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise ConfigError(f"{name} must map string header names to string values")
        result[key] = item
    return result


@dataclass
class TlsConfig:
    ca_file: str | None = None
    cert_file: str | None = None
    key_file: str | None = None
    insecure_skip_verify: bool = False


@dataclass
class HealthConfig:
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8080


@dataclass
class ServiceConfig:
    name: str = "vertica"
    environment: str = "production"
    instance_id: str = ""
    state_dir: str = "state"
    log_level: str = "INFO"
    log_format: str = "text"
    health: HealthConfig = field(default_factory=HealthConfig)


@dataclass
class MetricsEndpointConfig:
    enabled: bool = False
    url: str = "https://localhost:8443/v1/metrics"
    auth_type: str = "basic"
    username: str = "dbadmin"
    password: str = ""
    password_env: str = "VERTICA_METRICS_PASSWORD"
    password_file: str | None = None
    bearer_token: str = ""
    bearer_token_env: str = "VERTICA_METRICS_TOKEN"
    verify_tls: bool = True
    ca_file: str | None = None
    client_cert_file: str | None = None
    client_key_file: str | None = None
    timeout: float = 10.0
    headers: dict[str, str] = field(default_factory=dict)
    headers_env: dict[str, str] = field(default_factory=dict)

    def resolved_password(self, fallback: str = "") -> str:
        if self.password_file:
            try:
                return Path(self.password_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ConfigError(f"cannot read metrics endpoint password_file: {exc}") from exc
        value = os.environ.get(self.password_env) if self.password_env else None
        if value is not None:
            return value
        return self.password or fallback

    def resolved_bearer_token(self) -> str:
        value = os.environ.get(self.bearer_token_env) if self.bearer_token_env else None
        if value is not None:
            return value
        return self.bearer_token

    def resolved_headers(self) -> dict[str, str]:
        result = dict(self.headers)
        for header, env_name in self.headers_env.items():
            value = os.environ.get(env_name)
            if value is None:
                raise ConfigError(
                    f"metrics_endpoint.headers_env references {env_name!r}, which is not set"
                )
            result[header] = value
        return result


@dataclass
class VerticaConfig:
    host: str = "localhost"
    port: int = 5433
    database: str = ""
    user: str = "dbadmin"
    password: str = ""
    password_env: str = "VERTICA_PASSWORD"
    password_file: str | None = None
    tlsmode: str = "prefer"
    tls_ca_file: str | None = None
    tls_cert_file: str | None = None
    tls_key_file: str | None = None
    connection_timeout: float = 10.0
    session_label: str = "vertica-otel-receiver"
    metrics_endpoint: MetricsEndpointConfig = field(default_factory=MetricsEndpointConfig)

    def resolved_password(self) -> str:
        if self.password_file:
            try:
                return Path(self.password_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ConfigError(f"cannot read Vertica password_file: {exc}") from exc
        value = os.environ.get(self.password_env) if self.password_env else None
        if value is not None:
            return value
        return self.password


# Raw /v1/metrics names that overlap metrics produced by the SQL collectors.
# Keeping both sources would create duplicate metric streams with different
# temporality, so the default Prometheus collector excludes these.  Set
# collectors.prometheus.exclude_metrics to [] to keep the raw endpoint values
# and disable the overlapping SQL collector(s) instead.
DEFAULT_EXCLUDED_METRICS = [
    "vertica_cpu_aggregate_usage_percentage",
    "vertica_db_info",
    "vertica_disk_storage_free_mb",
    "vertica_disk_storage_free_percent",
    "vertica_disk_storage_total_mb",
    "vertica_disk_storage_used_mb",
    "vertica_query_requests_attempted_total",
    "vertica_query_requests_failed_total",
    "vertica_query_requests_time_ms",
    "vertica_resource_pool_general_memory_borrowed_kb",
    "vertica_resource_pool_max_concurrency",
    "vertica_resource_pool_max_memory_size_kb",
    "vertica_resource_pool_memory_inuse_kb",
    "vertica_resource_pool_memory_size_actual_kb",
    "vertica_resource_pool_planned_concurrency",
    "vertica_resource_pool_running_query_count",
    "vertica_system_memory_usage_percent",
    "vertica_total_nodes_count",
    "vertica_up_nodes_count",
]


@dataclass
class PrometheusCollectorConfig:
    enabled: bool = True
    interval: float = 30.0
    metric_mapping: str = "metadata/metrics.yaml"
    max_series: int = 20000
    include_labels: bool = True
    exclude_metrics: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_METRICS))


@dataclass
class InventoryCollectorConfig:
    enabled: bool = True
    interval: float = 60.0
    include_host_resources: bool = True
    include_system_resource_usage: bool = True


@dataclass
class QueryCollectorConfig:
    enabled: bool = True
    interval: float = 30.0
    lookback: float = 300.0
    overlap: float = 5.0
    long_running_threshold: float = 30.0
    long_running_repeat: float = 300.0
    include_resource_pool: bool = True
    max_rows: int = 5000
    include_query_text: bool = False
    query_text_max_length: int = 512
    duration_buckets: list[float] = field(
        default_factory=lambda: [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300]
    )
    memory_buckets_mb: list[float] = field(
        default_factory=lambda: [1, 5, 10, 50, 100, 250, 500, 1000, 2500, 5000, 10000]
    )


@dataclass
class LogFileConfig:
    path: str
    component: str = "vertica"
    node: str = ""
    start_at: str = ""  # empty means inherit collectors.logs.start_at


@dataclass
class LogsCollectorConfig:
    enabled: bool = True
    interval: float = 10.0
    start_at: str = "end"
    max_bytes_per_poll: int = 1_000_000
    multiline: bool = True
    timezone: str = "UTC"
    derive_events: bool = True
    checkpoint_file: str = "logs.json"
    files: list[LogFileConfig] = field(default_factory=list)


@dataclass
class CollectorsConfig:
    prometheus: PrometheusCollectorConfig = field(default_factory=PrometheusCollectorConfig)
    inventory: InventoryCollectorConfig = field(default_factory=InventoryCollectorConfig)
    queries: QueryCollectorConfig = field(default_factory=QueryCollectorConfig)
    logs: LogsCollectorConfig = field(default_factory=LogsCollectorConfig)


@dataclass
class OtlpConfig:
    endpoint: str = "http://localhost:4318"
    protocol: str = "http/protobuf"
    headers: dict[str, str] = field(default_factory=dict)
    headers_env: dict[str, str] = field(default_factory=dict)
    compression: str = "none"
    timeout: float = 10.0
    insecure: bool = False
    tls: TlsConfig = field(default_factory=TlsConfig)
    batch_max_metrics: int = 2000
    batch_max_logs: int = 2000
    export_interval: float = 5.0

    def resolved_headers(self) -> dict[str, str]:
        result = dict(self.headers)
        for header, env_name in self.headers_env.items():
            value = os.environ.get(env_name)
            if value is None:
                raise ConfigError(f"otlp.headers_env references {env_name!r}, which is not set")
            result[header] = value
        return result


@dataclass
class AppConfig:
    service: ServiceConfig = field(default_factory=ServiceConfig)
    vertica: VerticaConfig = field(default_factory=VerticaConfig)
    collectors: CollectorsConfig = field(default_factory=CollectorsConfig)
    otlp: OtlpConfig = field(default_factory=OtlpConfig)
    source_path: Path | None = None

    @property
    def base_dir(self) -> Path:
        return self.source_path.parent if self.source_path else Path.cwd()

    def resolve_path(self, value: str) -> Path:
        candidate = Path(value).expanduser()
        if candidate.is_absolute():
            return candidate
        return self.base_dir / candidate


def _load_service(data: Mapping[str, Any]) -> ServiceConfig:
    _check_unknown(
        data,
        {"name", "environment", "instance_id", "state_dir", "log_level", "log_format", "health"},
        "service",
    )
    health_data = _mapping(data.get("health"), "service.health")
    _check_unknown(health_data, {"enabled", "host", "port"}, "service.health")
    return ServiceConfig(
        name=_str(data.get("name"), "service.name", "vertica"),
        environment=_str(data.get("environment"), "service.environment", "production"),
        instance_id=_str(data.get("instance_id"), "service.instance_id", ""),
        state_dir=_str(data.get("state_dir"), "service.state_dir", "state"),
        log_level=_str(data.get("log_level"), "service.log_level", "INFO").upper(),
        log_format=_str(data.get("log_format"), "service.log_format", "text").lower(),
        health=HealthConfig(
            enabled=_bool(health_data.get("enabled"), "service.health.enabled", True),
            host=_str(health_data.get("host"), "service.health.host", "127.0.0.1"),
            port=_int(health_data.get("port"), "service.health.port", 8080, minimum=1),
        ),
    )


def _load_vertica(data: Mapping[str, Any]) -> VerticaConfig:
    _check_unknown(
        data,
        {
            "host",
            "port",
            "database",
            "user",
            "password",
            "password_env",
            "password_file",
            "tlsmode",
            "tls_ca_file",
            "tls_cert_file",
            "tls_key_file",
            "connection_timeout",
            "session_label",
            "metrics_endpoint",
        },
        "vertica",
    )
    metrics_data = _mapping(data.get("metrics_endpoint"), "vertica.metrics_endpoint")
    _check_unknown(
        metrics_data,
        {
            "enabled",
            "url",
            "auth_type",
            "username",
            "password",
            "password_env",
            "password_file",
            "bearer_token",
            "bearer_token_env",
            "verify_tls",
            "ca_file",
            "client_cert_file",
            "client_key_file",
            "timeout",
            "headers",
            "headers_env",
        },
        "vertica.metrics_endpoint",
    )
    endpoint = MetricsEndpointConfig(
        enabled=_bool(metrics_data.get("enabled"), "vertica.metrics_endpoint.enabled", False),
        url=_str(
            metrics_data.get("url"),
            "vertica.metrics_endpoint.url",
            "https://localhost:8443/v1/metrics",
        ),
        auth_type=_str(
            metrics_data.get("auth_type"), "vertica.metrics_endpoint.auth_type", "basic"
        ).lower(),
        username=_str(
            metrics_data.get("username"), "vertica.metrics_endpoint.username", "dbadmin"
        ),
        password=_str(metrics_data.get("password"), "vertica.metrics_endpoint.password", ""),
        password_env=_str(
            metrics_data.get("password_env"),
            "vertica.metrics_endpoint.password_env",
            "VERTICA_METRICS_PASSWORD",
        ),
        password_file=_str(
            metrics_data.get("password_file"),
            "vertica.metrics_endpoint.password_file",
            "",
        )
        or None,
        bearer_token=_str(
            metrics_data.get("bearer_token"), "vertica.metrics_endpoint.bearer_token", ""
        ),
        bearer_token_env=_str(
            metrics_data.get("bearer_token_env"),
            "vertica.metrics_endpoint.bearer_token_env",
            "VERTICA_METRICS_TOKEN",
        ),
        verify_tls=_bool(
            metrics_data.get("verify_tls"), "vertica.metrics_endpoint.verify_tls", True
        ),
        ca_file=_str(metrics_data.get("ca_file"), "vertica.metrics_endpoint.ca_file", "") or None,
        client_cert_file=_str(
            metrics_data.get("client_cert_file"),
            "vertica.metrics_endpoint.client_cert_file",
            "",
        )
        or None,
        client_key_file=_str(
            metrics_data.get("client_key_file"),
            "vertica.metrics_endpoint.client_key_file",
            "",
        )
        or None,
        timeout=parse_duration(
            metrics_data.get("timeout", 10), name="vertica.metrics_endpoint.timeout"
        ),
        headers=_headers(metrics_data.get("headers"), "vertica.metrics_endpoint.headers"),
        headers_env=_headers(
            metrics_data.get("headers_env"), "vertica.metrics_endpoint.headers_env"
        ),
    )
    if endpoint.auth_type not in {"basic", "bearer", "none"}:
        raise ConfigError("vertica.metrics_endpoint.auth_type must be basic, bearer, or none")
    if not endpoint.url.startswith(("http://", "https://")):
        raise ConfigError("vertica.metrics_endpoint.url must start with http:// or https://")

    tlsmode = _str(data.get("tlsmode"), "vertica.tlsmode", "prefer").lower()
    if tlsmode not in {"disable", "prefer", "require", "verify-ca", "verify-full"}:
        raise ConfigError(
            "vertica.tlsmode must be disable, prefer, require, verify-ca, or verify-full"
        )
    return VerticaConfig(
        host=_str(data.get("host"), "vertica.host", "localhost"),
        port=_int(data.get("port"), "vertica.port", 5433, minimum=1),
        database=_str(data.get("database"), "vertica.database", ""),
        user=_str(data.get("user"), "vertica.user", "dbadmin"),
        password=_str(data.get("password"), "vertica.password", ""),
        password_env=_str(data.get("password_env"), "vertica.password_env", "VERTICA_PASSWORD"),
        password_file=_str(data.get("password_file"), "vertica.password_file", "") or None,
        tlsmode=tlsmode,
        tls_ca_file=_str(data.get("tls_ca_file"), "vertica.tls_ca_file", "") or None,
        tls_cert_file=_str(data.get("tls_cert_file"), "vertica.tls_cert_file", "") or None,
        tls_key_file=_str(data.get("tls_key_file"), "vertica.tls_key_file", "") or None,
        connection_timeout=parse_duration(
            data.get("connection_timeout", 10), name="vertica.connection_timeout"
        ),
        session_label=_str(
            data.get("session_label"), "vertica.session_label", "vertica-otel-receiver"
        ),
        metrics_endpoint=endpoint,
    )


def _load_collectors(data: Mapping[str, Any]) -> CollectorsConfig:
    _check_unknown(data, {"prometheus", "inventory", "queries", "logs"}, "collectors")
    prom = _mapping(data.get("prometheus"), "collectors.prometheus")
    _check_unknown(
        prom,
        {"enabled", "interval", "metric_mapping", "max_series", "include_labels", "exclude_metrics"},
        "collectors.prometheus",
    )
    inv = _mapping(data.get("inventory"), "collectors.inventory")
    _check_unknown(
        inv,
        {"enabled", "interval", "include_host_resources", "include_system_resource_usage"},
        "collectors.inventory",
    )
    qry = _mapping(data.get("queries"), "collectors.queries")
    _check_unknown(
        qry,
        {
            "enabled",
            "interval",
            "lookback",
            "overlap",
            "long_running_threshold",
            "long_running_repeat",
            "include_resource_pool",
            "max_rows",
            "include_query_text",
            "query_text_max_length",
            "duration_buckets",
            "memory_buckets_mb",
        },
        "collectors.queries",
    )
    logs = _mapping(data.get("logs"), "collectors.logs")
    _check_unknown(
        logs,
        {
            "enabled",
            "interval",
            "start_at",
            "max_bytes_per_poll",
            "multiline",
            "timezone",
            "derive_events",
            "checkpoint_file",
            "files",
        },
        "collectors.logs",
    )
    files_data = logs.get("files") or []
    if not isinstance(files_data, list):
        raise ConfigError("collectors.logs.files must be a list")
    files: list[LogFileConfig] = []
    for index, item in enumerate(files_data):
        file_data = _mapping(item, f"collectors.logs.files[{index}]")
        _check_unknown(
            file_data, {"path", "component", "node", "start_at"}, f"collectors.logs.files[{index}]"
        )
        path = _str(file_data.get("path"), f"collectors.logs.files[{index}].path", "")
        if not path:
            raise ConfigError(f"collectors.logs.files[{index}].path is required")
        start_at = _str(
            file_data.get("start_at"), f"collectors.logs.files[{index}].start_at", ""
        ).lower()
        if start_at and start_at not in {"beginning", "end"}:
            raise ConfigError(f"collectors.logs.files[{index}].start_at must be beginning or end")
        files.append(
            LogFileConfig(
                path=path,
                component=_str(
                    file_data.get("component"), f"collectors.logs.files[{index}].component", "vertica"
                ),
                node=_str(file_data.get("node"), f"collectors.logs.files[{index}].node", ""),
                start_at=start_at,
            )
        )

    start_at = _str(logs.get("start_at"), "collectors.logs.start_at", "end").lower()
    if start_at not in {"beginning", "end"}:
        raise ConfigError("collectors.logs.start_at must be beginning or end")

    duration_buckets = qry.get("duration_buckets")
    if duration_buckets is None:
        duration_buckets = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300]
    if not isinstance(duration_buckets, list) or not all(
        isinstance(item, (int, float)) and not isinstance(item, bool) and item > 0
        for item in duration_buckets
    ):
        raise ConfigError("collectors.queries.duration_buckets must be a list of positive numbers")
    memory_buckets = qry.get("memory_buckets_mb")
    if memory_buckets is None:
        memory_buckets = [1, 5, 10, 50, 100, 250, 500, 1000, 2500, 5000, 10000]
    if not isinstance(memory_buckets, list) or not all(
        isinstance(item, (int, float)) and not isinstance(item, bool) and item > 0
        for item in memory_buckets
    ):
        raise ConfigError("collectors.queries.memory_buckets_mb must be a list of positive numbers")

    return CollectorsConfig(
        prometheus=PrometheusCollectorConfig(
            enabled=_bool(prom.get("enabled"), "collectors.prometheus.enabled", True),
            interval=parse_duration(
                prom.get("interval", 30), name="collectors.prometheus.interval"
            ),
            metric_mapping=_str(
                prom.get("metric_mapping"),
                "collectors.prometheus.metric_mapping",
                "metadata/metrics.yaml",
            ),
            max_series=_int(
                prom.get("max_series"), "collectors.prometheus.max_series", 20000, minimum=1
            ),
            include_labels=_bool(
                prom.get("include_labels"), "collectors.prometheus.include_labels", True
            ),
            exclude_metrics=(
                _string_list(
                    prom.get("exclude_metrics"),
                    "collectors.prometheus.exclude_metrics",
                )
                if prom.get("exclude_metrics") is not None
                else list(DEFAULT_EXCLUDED_METRICS)
            ),
        ),
        inventory=InventoryCollectorConfig(
            enabled=_bool(inv.get("enabled"), "collectors.inventory.enabled", True),
            interval=parse_duration(inv.get("interval", 60), name="collectors.inventory.interval"),
            include_host_resources=_bool(
                inv.get("include_host_resources"),
                "collectors.inventory.include_host_resources",
                True,
            ),
            include_system_resource_usage=_bool(
                inv.get("include_system_resource_usage"),
                "collectors.inventory.include_system_resource_usage",
                True,
            ),
        ),
        queries=QueryCollectorConfig(
            enabled=_bool(qry.get("enabled"), "collectors.queries.enabled", True),
            interval=parse_duration(qry.get("interval", 30), name="collectors.queries.interval"),
            lookback=parse_duration(qry.get("lookback", 300), name="collectors.queries.lookback"),
            overlap=parse_duration(qry.get("overlap", 5), name="collectors.queries.overlap"),
            long_running_threshold=parse_duration(
                qry.get("long_running_threshold", 30),
                name="collectors.queries.long_running_threshold",
            ),
            long_running_repeat=parse_duration(
                qry.get("long_running_repeat", 300),
                name="collectors.queries.long_running_repeat",
            ),
            include_resource_pool=_bool(
                qry.get("include_resource_pool"), "collectors.queries.include_resource_pool", True
            ),
            max_rows=_int(qry.get("max_rows"), "collectors.queries.max_rows", 5000, minimum=1),
            include_query_text=_bool(
                qry.get("include_query_text"), "collectors.queries.include_query_text", False
            ),
            query_text_max_length=_int(
                qry.get("query_text_max_length"),
                "collectors.queries.query_text_max_length",
                512,
                minimum=0,
            ),
            duration_buckets=[float(item) for item in duration_buckets],
            memory_buckets_mb=[float(item) for item in memory_buckets],
        ),
        logs=LogsCollectorConfig(
            enabled=_bool(logs.get("enabled"), "collectors.logs.enabled", True),
            interval=parse_duration(logs.get("interval", 10), name="collectors.logs.interval"),
            start_at=start_at,
            max_bytes_per_poll=parse_size(
                logs.get("max_bytes_per_poll", "1MB"),
                name="collectors.logs.max_bytes_per_poll",
            ),
            multiline=_bool(logs.get("multiline"), "collectors.logs.multiline", True),
            timezone=_str(logs.get("timezone"), "collectors.logs.timezone", "UTC"),
            derive_events=_bool(logs.get("derive_events"), "collectors.logs.derive_events", True),
            checkpoint_file=_str(
                logs.get("checkpoint_file"), "collectors.logs.checkpoint_file", "logs.json"
            ),
            files=files,
        ),
    )


def _load_otlp(data: Mapping[str, Any]) -> OtlpConfig:
    _check_unknown(
        data,
        {
            "endpoint",
            "protocol",
            "headers",
            "headers_env",
            "compression",
            "timeout",
            "insecure",
            "tls",
            "batch_max_metrics",
            "batch_max_logs",
            "export_interval",
        },
        "otlp",
    )
    tls_data = _mapping(data.get("tls"), "otlp.tls")
    _check_unknown(
        tls_data, {"ca_file", "cert_file", "key_file", "insecure_skip_verify"}, "otlp.tls"
    )
    protocol = _str(data.get("protocol"), "otlp.protocol", "http/protobuf").lower()
    if protocol not in {"http/protobuf", "grpc"}:
        raise ConfigError("otlp.protocol must be http/protobuf or grpc")
    compression = _str(data.get("compression"), "otlp.compression", "none").lower()
    if compression not in {"none", "gzip"}:
        raise ConfigError("otlp.compression must be none or gzip")
    return OtlpConfig(
        endpoint=_str(data.get("endpoint"), "otlp.endpoint", "http://localhost:4318"),
        protocol=protocol,
        headers=_headers(data.get("headers"), "otlp.headers"),
        headers_env=_headers(data.get("headers_env"), "otlp.headers_env"),
        compression=compression,
        timeout=parse_duration(data.get("timeout", 10), name="otlp.timeout"),
        insecure=_bool(data.get("insecure"), "otlp.insecure", False),
        tls=TlsConfig(
            ca_file=_str(tls_data.get("ca_file"), "otlp.tls.ca_file", "") or None,
            cert_file=_str(tls_data.get("cert_file"), "otlp.tls.cert_file", "") or None,
            key_file=_str(tls_data.get("key_file"), "otlp.tls.key_file", "") or None,
            insecure_skip_verify=_bool(
                tls_data.get("insecure_skip_verify"), "otlp.tls.insecure_skip_verify", False
            ),
        ),
        batch_max_metrics=_int(
            data.get("batch_max_metrics"), "otlp.batch_max_metrics", 2000, minimum=1
        ),
        batch_max_logs=_int(data.get("batch_max_logs"), "otlp.batch_max_logs", 2000, minimum=1),
        export_interval=parse_duration(
            data.get("export_interval", 5), name="otlp.export_interval"
        ),
    )


def load_config(path: str | Path) -> AppConfig:
    """Load a YAML configuration file and validate it."""

    config_path = Path(path).expanduser()
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read configuration {config_path}: {exc}") from exc
    try:
        raw = yaml.safe_load(raw_text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("configuration root must be a mapping")
    _check_unknown(raw, {"service", "vertica", "collectors", "otlp"}, "configuration")
    expanded = _expand_env(raw)
    config = AppConfig(
        service=_load_service(_mapping(expanded.get("service"), "service")),
        vertica=_load_vertica(_mapping(expanded.get("vertica"), "vertica")),
        collectors=_load_collectors(_mapping(expanded.get("collectors"), "collectors")),
        otlp=_load_otlp(_mapping(expanded.get("otlp"), "otlp")),
        source_path=config_path.resolve(),
    )
    validate_config(config)
    return config


def validate_config(config: AppConfig) -> None:
    """Validate cross-field invariants."""

    if not config.vertica.database:
        raise ConfigError("vertica.database is required")
    if config.vertica.port > 65535:
        raise ConfigError("vertica.port must be <= 65535")
    if not config.otlp.endpoint:
        raise ConfigError("otlp.endpoint is required")
    if config.otlp.protocol == "http/protobuf" and not config.otlp.endpoint.startswith(
        ("http://", "https://")
    ):
        raise ConfigError("otlp.endpoint must be an http(s) URL for http/protobuf")
    if (
        config.otlp.protocol == "grpc"
        and "://" in config.otlp.endpoint
        and not config.otlp.endpoint.startswith(("http://", "https://"))
    ):
        # Accept a URL as a convenience and normalize it in the exporter.
        raise ConfigError("otlp.endpoint must be host:port or an http(s) URL for grpc")
    if config.service.log_format not in {"text", "json"}:
        raise ConfigError("service.log_format must be text or json")
    if config.service.health.port > 65535:
        raise ConfigError("service.health.port must be <= 65535")
    for name, interval in (
        ("collectors.prometheus.interval", config.collectors.prometheus.interval),
        ("collectors.inventory.interval", config.collectors.inventory.interval),
        ("collectors.queries.interval", config.collectors.queries.interval),
        ("collectors.logs.interval", config.collectors.logs.interval),
        ("otlp.export_interval", config.otlp.export_interval),
    ):
        if interval <= 0:
            raise ConfigError(f"{name} must be > 0")
    if config.collectors.queries.max_rows < 1:
        raise ConfigError("collectors.queries.max_rows must be >= 1")
    if config.collectors.logs.files:
        for item in config.collectors.logs.files:
            if not Path(item.path).is_absolute() and config.source_path is None:
                raise ConfigError(
                    f"relative log path {item.path!r} requires a configuration file location"
                )


def describe_config(config: AppConfig) -> dict[str, Any]:
    """Return a JSON-safe configuration summary with secrets removed."""

    data = dataclasses.asdict(config)
    data.pop("source_path", None)
    data["vertica"]["password"] = "***" if data["vertica"]["password"] else ""
    endpoint = data["vertica"].get("metrics_endpoint", {})
    endpoint["password"] = "***" if endpoint.get("password") else ""
    endpoint["bearer_token"] = "***" if endpoint.get("bearer_token") else ""
    otlp_headers = data.get("otlp", {}).get("headers", {})
    data["otlp"]["headers"] = {key: "***" for key in otlp_headers}
    return data
