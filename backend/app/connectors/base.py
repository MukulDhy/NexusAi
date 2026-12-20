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


# Connector registry. "fields" lists the optional config fields that apply to each kind;
# "schema_label" is what a "schema" is called there (MySQL/MongoDB: databases).
KINDS: dict[str, dict] = {
    "postgres": {"label": "PostgreSQL", "default_port": 5432, "query_language": "sql", "dialect": "postgres",
                 "schema_label": "Schemas", "fields": ["sslmode"]},
    "mysql": {"label": "MySQL / MariaDB", "default_port": 3306, "query_language": "sql", "dialect": "mysql",
              "schema_label": "Databases", "fields": ["tls"]},
    "mssql": {"label": "Microsoft SQL Server", "default_port": 1433, "query_language": "sql", "dialect": "tsql",
              "schema_label": "Schemas", "fields": ["trust_server_certificate"]},
    "mongodb": {"label": "MongoDB", "default_port": 27017, "query_language": "mongo", "dialect": None,
                "schema_label": "Databases", "fields": ["tls", "auth_source", "srv"]},
}
SUPPORTED_KINDS = {k: v["label"] for k, v in KINDS.items()}


def default_schemas(kind: str, cfg: dict) -> list[str]:
    if kind == "postgres":
        return ["public"]
    if kind == "mssql":
        return ["dbo"]
    return [cfg.get("database")] if cfg.get("database") else []


def kind_info(kind: str) -> dict:
    return KINDS.get(kind) or {}


def build_connector(conn: Connection):
    """Instantiate a connector with decrypted credentials. Never log the result."""
    cfg = dict(conn.config or {})
    secret = decrypt_secret(conn.secret_encrypted) if conn.secret_encrypted else {}
    cfg["password"] = secret.get("password", "")
    cfg["schemas"] = list(cfg.get("schemas") or default_schemas(conn.kind, cfg))
    if conn.kind == "postgres":
        from app.connectors.postgres import PostgresConfig, PostgresConnector

        return PostgresConnector(PostgresConfig(
            host=cfg.get("host", ""), port=int(cfg.get("port", 5432)), database=cfg.get("database", ""),
            username=cfg.get("username", ""), password=cfg["password"],
            sslmode=cfg.get("sslmode", "prefer"), schemas=tuple(cfg["schemas"]),
        ))
    if conn.kind == "mysql":
        from app.connectors.mysql import MySQLConnector

        return MySQLConnector(cfg)
    if conn.kind == "mssql":
        from app.connectors.mssql import MSSQLConnector

        return MSSQLConnector(cfg)
    if conn.kind == "mongodb":
        from app.connectors.mongodb import MongoConnector

        return MongoConnector(cfg)
    raise ConnectorError(f"Unsupported data source type: {conn.kind}")
