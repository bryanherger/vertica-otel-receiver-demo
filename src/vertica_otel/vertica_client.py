"""Thin, reconnect-aware wrapper around the official ``vertica-python`` client."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Sequence
from typing import Any

import vertica_python

from .config import VerticaConfig

LOGGER = logging.getLogger(__name__)


class VerticaError(RuntimeError):
    """Raised when Vertica cannot be reached or a query fails."""


class VerticaClient:
    def __init__(self, config: VerticaConfig):
        self.config = config
        self._connection: Any = None

    def _connection_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "host": self.config.host,
            "port": self.config.port,
            "user": self.config.user,
            "password": self.config.resolved_password(),
            "database": self.config.database,
            "connection_timeout": self.config.connection_timeout,
            "tlsmode": self.config.tlsmode,
            "session_label": self.config.session_label,
        }
        if self.config.tls_ca_file:
            kwargs["tls_cafile"] = self.config.tls_ca_file
        if self.config.tls_cert_file:
            kwargs["tls_certfile"] = self.config.tls_cert_file
        if self.config.tls_key_file:
            kwargs["tls_keyfile"] = self.config.tls_key_file
        return kwargs

    def connect(self) -> None:
        self.close()
        try:
            self._connection = vertica_python.connect(**self._connection_kwargs())
            self._connection.autocommit = True
        except Exception as exc:  # vertica_python raises several low-level exception types
            raise VerticaError(
                f"cannot connect to Vertica at {self.config.host}:{self.config.port} "
                f"database {self.config.database!r}: {exc}"
            ) from exc

    def ensure_connection(self) -> None:
        if self._connection is None or getattr(self._connection, "closed", False):
            self.connect()

    def query(self, sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        self.ensure_connection()
        cursor = None
        try:
            cursor = self._connection.cursor("dict")
            if params:
                cursor.execute(sql, tuple(params))
            else:
                cursor.execute(sql)
            if cursor.description is None:
                return []
            return list(cursor.fetchall())
        except Exception as exc:
            self.close()
            raise VerticaError(f"Vertica query failed: {exc}") from exc
        finally:
            if cursor is not None:
                with contextlib.suppress(Exception):
                    cursor.close()

    def ping(self) -> bool:
        try:
            self.query("SELECT 1 AS ok")
            return True
        except VerticaError:
            return False

    def discover(self) -> dict[str, Any]:
        """Read stable database/cluster identity used to build OTel resources."""

        rows = self.query(
            "SELECT version() AS version, current_database() AS database_name"
        )
        info: dict[str, Any] = dict(rows[0]) if rows else {}
        try:
            nodes = self.query(
                "SELECT node_name, node_state, is_primary, is_readonly, subcluster_name, "
                "node_address, export_address, node_type, build_info "
                "FROM v_catalog.nodes ORDER BY node_name"
            )
        except VerticaError:
            nodes = []
        info["nodes"] = nodes
        try:
            has_depot = self.query(
                "SELECT COUNT(*) AS count FROM v_catalog.system_tables "
                "WHERE table_schema = 'v_monitor' AND table_name = 'depot_usage'"
            )
            info["mode"] = "eon" if int(has_depot[0]["count"]) > 0 else "enterprise"
        except (VerticaError, KeyError, ValueError, IndexError):
            info["mode"] = "unknown"
        try:
            databases = self.query(
                "SELECT database_name, owner_name, start_time, export_subnet "
                "FROM v_catalog.databases"
            )
            info["databases"] = databases
        except VerticaError:
            info["databases"] = []
        try:
            pools = self.query(
                "SELECT DISTINCT pool_name FROM v_monitor.resource_pool_status "
                "ORDER BY pool_name"
            )
            info["resource_pools"] = [row["pool_name"] for row in pools]
        except VerticaError:
            info["resource_pools"] = []
        return info

    def close(self) -> None:
        if self._connection is not None:
            with contextlib.suppress(Exception):
                self._connection.close()
            self._connection = None
