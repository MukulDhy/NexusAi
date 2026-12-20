"""Validate a query for a specific connection, dispatching on its query language."""

from __future__ import annotations

from app.connectors.base import build_connector
from app.connectors.mongo_safety import validate_mongo
from app.connectors.sql_safety import ValidatedQuery, allowed_schema_map, validate_sql
from app.models import Connection


def validate_for(conn: Connection, text: str, schema_tables: list[dict], *, max_rows: int) -> ValidatedQuery:
    schema_map = allowed_schema_map(schema_tables, conn.allowed)
    connector = build_connector(conn)
    if connector.query_language == "mongo":
        return validate_mongo(text, schema_map, max_rows=max_rows, default_schema=connector.default_schema,
                              all_fields=allowed_schema_map(schema_tables, None))
    return validate_sql(text, schema_map, max_rows=max_rows, default_schema=connector.default_schema,
                        dialect=connector.dialect)
