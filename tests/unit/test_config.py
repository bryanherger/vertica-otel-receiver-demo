from __future__ import annotations

from pathlib import Path

import pytest

from vertica_otel.config import (
    AppConfig,
    ConfigError,
    describe_config,
    load_config,
    parse_duration,
    parse_size,
    validate_config,
)

ROOT = Path(__file__).resolve().parents[2]


def test_parse_duration() -> None:
    assert parse_duration("30s") == 30
    assert parse_duration("5m") == 300
    assert parse_duration("1h") == 3600
    assert parse_duration("250ms") == 0.25
    assert parse_duration(10) == 10
    with pytest.raises(ConfigError):
        parse_duration("soon")


def test_parse_size() -> None:
    assert parse_size("1MB") == 1_000_000
    assert parse_size("1MiB") == 1_048_576
    assert parse_size("512KiB") == 524_288
    assert parse_size(42) == 42
    with pytest.raises(ConfigError):
        parse_size("many")


def test_load_local_config() -> None:
    config = load_config(ROOT / "config" / "vertica-otel-local.yaml")
    assert config.vertica.database == "eedb"
    assert config.vertica.port == 5433
    assert config.collectors.queries.interval == 15
    assert config.collectors.logs.enabled is True
    assert config.collectors.logs.files
    assert config.otlp.protocol == "http/protobuf"
    assert config.source_path is not None


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(
        "vertica:\n  database: eedb\n  typo_key: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="typo_key"):
        load_config(path)


def test_environment_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_DB", "unitdb")
    monkeypatch.setenv("MY_PASSWORD", "secret")
    path = tmp_path / "env.yaml"
    path.write_text(
        "vertica:\n  database: ${MY_DB}\n  password_env: MY_PASSWORD\n",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.vertica.database == "unitdb"
    assert config.vertica.resolved_password() == "secret"


def test_environment_numeric_values_are_coerced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_PORT", "5434")
    path = tmp_path / "numeric.yaml"
    path.write_text(
        "vertica:\n  database: eedb\n  port: ${MY_PORT}\n",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.vertica.port == 5434


def test_metrics_password_file(tmp_path: Path) -> None:
    password_file = tmp_path / "metrics-password"
    password_file.write_text("from-file\n", encoding="utf-8")
    path = tmp_path / "password-file.yaml"
    path.write_text(
        "vertica:\n  database: eedb\n  metrics_endpoint:\n"
        f"    password_file: {password_file}\n",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.vertica.metrics_endpoint.resolved_password() == "from-file"


def test_missing_environment_variable_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "missing.yaml"
    path.write_text("vertica:\n  database: ${NOT_SET_ANYWHERE}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="NOT_SET_ANYWHERE"):
        load_config(path)


def test_describe_config_redacts_secrets() -> None:
    config = AppConfig()
    config.vertica.database = "eedb"
    config.vertica.password = "super-secret"
    config.otlp.headers = {"authorization": "Bearer secret"}
    described = describe_config(config)
    assert described["vertica"]["password"] == "***"
    assert described["otlp"]["headers"]["authorization"] == "***"


def test_validate_config_requires_database() -> None:
    config = AppConfig()
    with pytest.raises(ConfigError, match="database"):
        validate_config(config)
