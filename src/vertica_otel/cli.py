"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
from typing import Any

from . import __version__
from .config import AppConfig, ConfigError, describe_config, load_config
from .logging_setup import configure_logging
from .service import VerticaOtelService
from .vertica_client import VerticaClient, VerticaError

LOGGER = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vertica-otel",
        description="OpenTelemetry receiver for the Vertica Analytics Database",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="run the long-running receiver")
    run_parser.add_argument("-c", "--config", required=True, help="YAML configuration file")
    run_parser.add_argument("--log-level", help="override service.log_level")

    collect_parser = subparsers.add_parser(
        "collect", help="collect one round of telemetry and optionally export it"
    )
    collect_parser.add_argument("-c", "--config", required=True, help="YAML configuration file")
    collect_parser.add_argument(
        "--dry-run", action="store_true", help="collect and print counts without exporting"
    )
    collect_parser.add_argument(
        "--output", choices=["text", "json"], default="text", help="summary output format"
    )
    collect_parser.add_argument("--log-level", help="override service.log_level")

    validate_parser = subparsers.add_parser("validate-config", help="validate a configuration file")
    validate_parser.add_argument("-c", "--config", required=True, help="YAML configuration file")
    validate_parser.add_argument(
        "--check-connection",
        action="store_true",
        help="also connect to Vertica and print the discovered identity",
    )
    validate_parser.add_argument(
        "--output", choices=["text", "json"], default="json", help="output format"
    )

    discover_parser = subparsers.add_parser(
        "discover", help="connect to Vertica and print resource discovery information"
    )
    discover_parser.add_argument("-c", "--config", required=True, help="YAML configuration file")

    return parser


def _load(args: argparse.Namespace) -> AppConfig:
    config = load_config(args.config)
    if getattr(args, "log_level", None):
        config.service.log_level = args.log_level.upper()
    return config


def _run(config: AppConfig) -> int:
    service = VerticaOtelService(config)

    def _stop(signum: int, frame: Any) -> None:
        LOGGER.info("received signal %s; shutting down", signum)
        service.stop()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    try:
        service.run()
    except (VerticaError, ConfigError) as exc:
        LOGGER.error("%s", exc)
        return 2
    return 0


def _collect(config: AppConfig, *, dry_run: bool, output: str) -> int:
    service = VerticaOtelService(config)
    try:
        summary = service.collect_once(export=not dry_run, dry_run=dry_run)
    except (VerticaError, ConfigError) as exc:
        LOGGER.error("%s", exc)
        return 2
    finally:
        service.close()
    if output == "json":
        print(json.dumps(summary.as_dict(), indent=2, default=str))
    else:
        print(
            f"collectors: {summary.collectors or '{}'} | "
            f"metric points: {summary.metrics} | logs: {summary.logs} | "
            f"exported: {summary.exported}"
        )
        if summary.errors:
            print("errors:")
            for error in summary.errors:
                print(f"  - {error}")
    return 0 if not summary.errors else 1


def _validate(config: AppConfig, *, check_connection: bool, output: str) -> int:
    payload: dict[str, Any] = {"valid": True, "config": describe_config(config)}
    if check_connection:
        client = VerticaClient(config.vertica)
        try:
            client.connect()
            payload["connection"] = {"ok": True, "discovery": client.discover()}
        except VerticaError as exc:
            payload["connection"] = {"ok": False, "error": str(exc)}
        finally:
            client.close()
        if not payload["connection"]["ok"]:
            payload["valid"] = False
    if output == "json":
        print(json.dumps(payload, indent=2, default=str))
    else:
        print("configuration is valid")
        if "connection" in payload:
            print(json.dumps(payload["connection"], indent=2, default=str))
    return 0 if payload["valid"] else 1


def _discover(config: AppConfig) -> int:
    service = VerticaOtelService(config)
    try:
        service.initialize()
        info = service.client.discover()
        info["resource"] = dict(service.base_resource.attributes)
        print(json.dumps(info, indent=2, default=str))
    except (VerticaError, ConfigError) as exc:
        LOGGER.error("%s", exc)
        return 2
    finally:
        service.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        try:
            config = _load(args)
        except ConfigError as exc:
            print(f"configuration error: {exc}", file=sys.stderr)
            return 2
        configure_logging(config.service.log_level, config.service.log_format)
        return _run(config)
    if args.command == "collect":
        try:
            config = _load(args)
        except ConfigError as exc:
            print(f"configuration error: {exc}", file=sys.stderr)
            return 2
        configure_logging(config.service.log_level, config.service.log_format)
        return _collect(config, dry_run=args.dry_run, output=args.output)
    if args.command == "validate-config":
        try:
            config = load_config(args.config)
        except ConfigError as exc:
            print(f"configuration error: {exc}", file=sys.stderr)
            return 2
        configure_logging(config.service.log_level, config.service.log_format)
        return _validate(config, check_connection=args.check_connection, output=args.output)
    if args.command == "discover":
        try:
            config = load_config(args.config)
        except ConfigError as exc:
            print(f"configuration error: {exc}", file=sys.stderr)
            return 2
        configure_logging(config.service.log_level, config.service.log_format)
        return _discover(config)
    parser.print_help()
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
