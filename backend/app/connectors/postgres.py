"""PostgreSQL connector: connectivity test, schema discovery and bounded read-only execution."""

from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import time
import uuid
from dataclasses import dataclass

import psycopg
from psycopg import sql as psql

from app.connectors.base import ConnectorError, QueryResult


def _jsonable(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, memoryview)):
        return "<binary>"
    if isinstance(v, dt.timedelta):
        return v.total_seconds()
    return v


@dataclass
class PostgresConfig:
    host: str
    port: int
    database: str
    username: str
    password: str
    sslmode: str = "prefer"
    schemas: tuple[str, ...] = ("public",)


class PostgresConnector:
    kind = "postgres"
    dialect = "postgres"
    query_language = "sql"

    def __init__(self, cfg: PostgresConfig):
        self.cfg = cfg

    @property
    def default_schema(self) -> str:
        return "public" if "public" in self.cfg.schemas or not self.cfg.schemas else self.cfg.schemas[0]

    def list_schemas(self) -> list[dict]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT n.nspname, count(c.oid) FILTER (WHERE c.relkind IN ('r','v','m','p'))
                   FROM pg_namespace n LEFT JOIN pg_class c ON c.relnamespace = n.oid
                   WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
                     AND n.nspname NOT LIKE 'pg_temp_%%' AND n.nspname NOT LIKE 'pg_toast_temp_%%'
                     AND has_schema_privilege(n.oid, 'USAGE')
                   GROUP BY n.nspname ORDER BY n.nspname"""
            )
            rows = cur.fetchall()
            conn.rollback()
        return [{"name": n, "table_count": int(c)} for n, c in rows]

    def _connect(self, timeout_s: int = 8) -> psycopg.Connection:
        try:
            return psycopg.connect(
                host=self.cfg.host, port=self.cfg.port, dbname=self.cfg.database, user=self.cfg.username,
                password=self.cfg.password, sslmode=self.cfg.sslmode, connect_timeout=timeout_s,
                application_name="nexusai", autocommit=False,
            )
        except psycopg.OperationalError as e:
            msg = str(e).lower()
            if "password authentication failed" in msg:
                raise ConnectorError("Authentication failed: check the username and password.") from None
            if "does not exist" in msg:
                raise ConnectorError("The database does not exist on that server.") from None
            if "timeout" in msg or "could not connect" in msg or "connection refused" in msg:
                raise ConnectorError("Could not reach the database server (host/port/firewall).") from None
            raise ConnectorError("Could not connect to the database.") from None
        except (psycopg.Error, ValueError, UnicodeError):
            raise ConnectorError("Could not connect to the database.") from None

    def test(self) -> dict:
        start = time.perf_counter()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_setting('server_version'), current_user")
                version, user = cur.fetchone()
                # Warn (not fail) if the role can write: read-only access is required by policy
                cur.execute(
                    """SELECT count(*) FROM information_schema.table_privileges
                       WHERE grantee = current_user AND privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE')"""
                )
                writable = cur.fetchone()[0] > 0
            conn.rollback()
        return {
            "ok": True,
            "server_version": version,
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "warnings": (["This database user has write privileges. NexusAI only runs read-only queries, "
                          "but a SELECT-only role is strongly recommended."] if writable else []),
            "user": user,
        }

    def introspect(self) -> dict:
        schemas = list(self.cfg.schemas) or ["public"]
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.table_schema, c.table_name, c.column_name, c.data_type, c.is_nullable = 'YES',
                       col_description(format('%%I.%%I', c.table_schema, c.table_name)::regclass, c.ordinal_position),
                       c.ordinal_position
                FROM information_schema.columns c
                JOIN information_schema.tables t
                  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                WHERE c.table_schema = ANY(%s) AND t.table_type IN ('BASE TABLE', 'VIEW')
                ORDER BY c.table_schema, c.table_name, c.ordinal_position
                """,
                (schemas,),
            )
            tables: dict[tuple[str, str], dict] = {}
            for schema, table, col, dtype, nullable, desc, _ in cur.fetchall():
                t = tables.setdefault((schema, table), {
                    "schema": schema, "name": table, "description": "", "columns": [],
                    "primary_key": [], "foreign_keys": [], "row_estimate": None,
                })
                t["columns"].append({"name": col, "type": dtype, "nullable": nullable, "description": desc or ""})

            cur.execute(
                """
                SELECT n.nspname, c.relname, obj_description(c.oid, 'pg_class'), c.reltuples::bigint
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = ANY(%s) AND c.relkind IN ('r','v','m','p')
                """,
                (schemas,),
            )
            for schema, table, desc, est in cur.fetchall():
                if (schema, table) in tables:
                    tables[(schema, table)]["description"] = desc or ""
                    tables[(schema, table)]["row_estimate"] = max(int(est), 0) if est is not None else None

            cur.execute(
                """
                SELECT n.nspname, cl.relname, con.contype,
                       array_agg(a.attname ORDER BY k.ord),
                       rn.nspname, rcl.relname,
                       (SELECT array_agg(ra.attname ORDER BY rk.ord)
                          FROM unnest(con.confkey) WITH ORDINALITY rk(attnum, ord)
                          JOIN pg_attribute ra ON ra.attrelid = con.confrelid AND ra.attnum = rk.attnum)
                FROM pg_constraint con
                JOIN pg_class cl ON cl.oid = con.conrelid
                JOIN pg_namespace n ON n.oid = cl.relnamespace
                JOIN unnest(con.conkey) WITH ORDINALITY k(attnum, ord) ON true
                JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
                LEFT JOIN pg_class rcl ON rcl.oid = con.confrelid
                LEFT JOIN pg_namespace rn ON rn.oid = rcl.relnamespace
                WHERE n.nspname = ANY(%s) AND con.contype IN ('p','f')
                GROUP BY n.nspname, cl.relname, con.contype, con.oid, rn.nspname, rcl.relname, con.confkey, con.confrelid
                """,
                (schemas,),
            )
            for schema, table, ctype, cols, rschema, rtable, rcols in cur.fetchall():
                t = tables.get((schema, table))
                if not t:
                    continue
                if ctype == "p":
                    t["primary_key"] = list(cols)
                else:
                    t["foreign_keys"].append({
                        "columns": list(cols), "ref_schema": rschema, "ref_table": rtable, "ref_columns": list(rcols or []),
                    })
            conn.rollback()
        for t in tables.values():
            for c in t["columns"]:
                c["pk"] = c["name"] in t["primary_key"]
        return {"tables": sorted(tables.values(), key=lambda t: (t["schema"], t["name"]))}

    def execute(self, sql: str, *, max_rows: int, timeout_ms: int) -> QueryResult:
        start = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(psql.SQL("SET LOCAL statement_timeout = {}").format(psql.Literal(int(timeout_ms))))
                cur.execute("SET LOCAL idle_in_transaction_session_timeout = 30000")
                try:
                    cur.execute(sql)
                except psycopg.errors.QueryCanceled:
                    raise ConnectorError(f"The query exceeded the {timeout_ms // 1000}s time limit.", retryable=False) from None
                except psycopg.errors.ReadOnlySqlTransaction:
                    raise ConnectorError("Write operations are not permitted.") from None
                except psycopg.errors.InsufficientPrivilege:
                    raise ConnectorError("The database role is not permitted to read that object.") from None
                except psycopg.Error as e:
                    # Driver message helps the bounded repair loop; it contains no credentials.
                    diag = (e.diag.message_primary or str(e)).splitlines()[0][:300] if hasattr(e, "diag") else str(e)[:300]
                    raise ConnectorError(f"Database error: {diag}", sql_error=True) from None
                columns = [d.name for d in cur.description or []]
                types = [d.type_code for d in cur.description or []]
                rows = cur.fetchmany(max_rows + 1)
            truncated = len(rows) > max_rows
            rows = rows[:max_rows]
            return QueryResult(
                columns=columns,
                column_types=[_pg_type_name(conn, t) for t in types],
                rows=[[_jsonable(v) for v in r] for r in rows],
                truncated=truncated,
                duration_ms=int((time.perf_counter() - start) * 1000),
            )
        finally:
            conn.rollback()
            conn.close()


_NUMERIC_OIDS = {20, 21, 23, 700, 701, 1700, 26}
_DATE_OIDS = {1082, 1114, 1184}


def _pg_type_name(_conn, oid: int) -> str:
    if oid in _NUMERIC_OIDS:
        return "number"
    if oid in _DATE_OIDS:
        return "date"
    if oid == 16:
        return "boolean"
    return "text"


def schema_fingerprint(schema: dict) -> str:
    material = [
        (t["schema"], t["name"], [(c["name"], c["type"]) for c in t["columns"]], t.get("foreign_keys"))
        for t in schema.get("tables", [])
    ]
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def schema_diff(old: dict | None, new: dict) -> dict:
    if not old:
        return {"initial": True}

    def index(s):
        return {f"{t['schema']}.{t['name']}": {c["name"]: c["type"] for c in t["columns"]} for t in s.get("tables", [])}

    o, n = index(old), index(new)
    diff = {
        "added_tables": sorted(set(n) - set(o)),
        "removed_tables": sorted(set(o) - set(n)),
        "added_columns": [],
        "removed_columns": [],
        "type_changes": [],
    }
    for t in set(o) & set(n):
        for c in set(n[t]) - set(o[t]):
            diff["added_columns"].append(f"{t}.{c}")
        for c in set(o[t]) - set(n[t]):
            diff["removed_columns"].append(f"{t}.{c}")
        for c in set(o[t]) & set(n[t]):
            if o[t][c] != n[t][c]:
                diff["type_changes"].append({"column": f"{t}.{c}", "from": o[t][c], "to": n[t][c]})
    return diff
