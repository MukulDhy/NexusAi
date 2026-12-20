"""Connector interface and factory.

A connector exposes test(), introspect() and execute(). New database types are added by
implementing these three methods and registering the kind in `build_connector`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.models import Connection
from app.security.crypto import decrypt_secret


class ConnectorError(Exception):
    """Safe, credential-free connector failure."""

    def __init__(self, message: str, retryable: bool = False, sql_error: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.sql_error = sql_error


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    column_types: list[str] = field(default_factory=list)
    truncated: bool = False
    duration_ms: int = 0

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_dict(self) -> dict:
        return {
            "columns": self.columns,
            "column_types": self.column_types,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
            "duration_ms": self.duration_ms,
        }


SUPPORTED_KINDS = {"postgres": "PostgreSQL"}


def build_connector(conn: Connection):
    """Instantiate a connector with decrypted credentials. Never log the result."""
    if conn.kind == "postgres":
        from app.connectors.postgres import PostgresConfig, PostgresConnector

        cfg = conn.config or {}
        secret = decrypt_secret(conn.secret_encrypted)
        return PostgresConnector(PostgresConfig(
            host=cfg.get("host", ""), port=int(cfg.get("port", 5432)), database=cfg.get("database", ""),
            username=cfg.get("username", ""), password=secret.get("password", ""),
            sslmode=cfg.get("sslmode", "prefer"), schemas=tuple(cfg.get("schemas") or ["public"]),
        ))
    raise ConnectorError(f"Unsupported data source type: {conn.kind}")
