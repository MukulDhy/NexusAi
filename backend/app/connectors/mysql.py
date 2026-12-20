"""MySQL / MariaDB connector. In MySQL a "schema" is a database."""

from __future__ import annotations

import time

import pymysql
import pymysql.cursors

from app.connectors.base import ConnectorError, QueryResult
from app.connectors.common import column_kinds, jsonable

_SYSTEM = ("information_schema", "mysql", "performance_schema", "sys")


class MySQLConnector:
    kind = "mysql"
    dialect = "mysql"
    query_language = "sql"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.schemas = [s for s in cfg.get("schemas") or [] if s] or ([cfg["database"]] if cfg.get("database") else [])

    @property
    def default_schema(self) -> str:
        return self.cfg.get("database") or (self.schemas[0] if self.schemas else "")

    def _connect(self, timeout_s: int = 8):
        try:
            return pymysql.connect(
                host=self.cfg.get("host", ""), port=int(self.cfg.get("port") or 3306), user=self.cfg.get("username", ""),
                password=self.cfg.get("password", ""), database=self.cfg.get("database") or None,
                connect_timeout=timeout_s, read_timeout=120, charset="utf8mb4", autocommit=False,
                ssl={"ssl": {}} if self.cfg.get("tls") else None,
            )
        except pymysql.err.OperationalError as e:
            code = e.args[0] if e.args else 0
            if code == 1045:
                raise ConnectorError("Authentication failed: check the username and password.") from None
            if code == 1049:
                raise ConnectorError("The database does not exist on that server.") from None
            if code in (2003, 2005, 2013):
                raise ConnectorError("Could not reach the database server (host/port/firewall).") from None
            raise ConnectorError("Could not connect to the database.") from None
        except Exception:
            raise ConnectorError("Could not connect to the database.") from None

    def test(self) -> dict:
        start = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION(), CURRENT_USER()")
                version, user = cur.fetchone()
                cur.execute("SHOW GRANTS")
                grants = " ".join(r[0] for r in cur.fetchall()).upper()
            writable = any(p in grants for p in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP"))
        finally:
            conn.close()
        return {"ok": True, "server_version": f"MySQL {version}", "user": user,
                "latency_ms": int((time.perf_counter() - start) * 1000),
                "warnings": (["This database user has write privileges. NexusAI only runs read-only queries, "
                              "but a SELECT-only user is strongly recommended."] if writable else [])}

    def list_schemas(self) -> list[dict]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT s.SCHEMA_NAME, COUNT(t.TABLE_NAME) FROM information_schema.SCHEMATA s
                               LEFT JOIN information_schema.TABLES t ON t.TABLE_SCHEMA = s.SCHEMA_NAME
                               GROUP BY s.SCHEMA_NAME ORDER BY s.SCHEMA_NAME""")
                rows = cur.fetchall()
        finally:
            conn.close()
        return [{"name": n, "table_count": int(c)} for n, c in rows if n.lower() not in _SYSTEM]

    def introspect(self) -> dict:
        if not self.schemas:
            return {"tables": []}
        conn = self._connect()
        ph = ",".join(["%s"] * len(self.schemas))
        try:
            with conn.cursor() as cur:
                cur.execute(f"""SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_COMMENT, TABLE_ROWS FROM information_schema.TABLES
                                WHERE TABLE_SCHEMA IN ({ph}) AND TABLE_TYPE IN ('BASE TABLE','VIEW')""", self.schemas)
                tables = {(s, t): {"schema": s, "name": t, "description": c or "", "columns": [], "primary_key": [],
                                   "foreign_keys": [], "row_estimate": int(n) if n is not None else None}
                          for s, t, c, n in cur.fetchall()}
                cur.execute(f"""SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE, IS_NULLABLE = 'YES', COLUMN_COMMENT, COLUMN_KEY
                                FROM information_schema.COLUMNS WHERE TABLE_SCHEMA IN ({ph})
                                ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION""", self.schemas)
                for s, t, col, dtype, nullable, desc, key in cur.fetchall():
                    tb = tables.get((s, t))
                    if not tb:
                        continue
                    tb["columns"].append({"name": col, "type": dtype, "nullable": bool(nullable), "description": desc or "",
                                          "pk": key == "PRI"})
                    if key == "PRI":
                        tb["primary_key"].append(col)
                cur.execute(f"""SELECT TABLE_SCHEMA, TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_SCHEMA,
                                       REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
                                FROM information_schema.KEY_COLUMN_USAGE
                                WHERE TABLE_SCHEMA IN ({ph}) AND REFERENCED_TABLE_NAME IS NOT NULL
                                ORDER BY CONSTRAINT_NAME, ORDINAL_POSITION""", self.schemas)
                fks: dict[tuple, dict] = {}
                for s, t, name, col, rs, rt, rc in cur.fetchall():
                    fk = fks.setdefault((s, t, name), {"columns": [], "ref_schema": rs, "ref_table": rt, "ref_columns": []})
                    fk["columns"].append(col)
                    fk["ref_columns"].append(rc)
                for (s, t, _), fk in fks.items():
                    if (s, t) in tables:
                        tables[(s, t)]["foreign_keys"].append(fk)
        finally:
            conn.close()
        return {"tables": sorted(tables.values(), key=lambda t: (t["schema"], t["name"]))}

    def execute(self, sql: str, *, max_rows: int, timeout_ms: int) -> QueryResult:
        start = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                try:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")
                    try:
                        cur.execute("SET SESSION MAX_EXECUTION_TIME = %s", (int(timeout_ms),))  # MySQL 5.7+
                    except pymysql.err.MySQLError:
                        cur.execute("SET SESSION max_statement_time = %s", (timeout_ms / 1000,))  # MariaDB
                    cur.execute("START TRANSACTION READ ONLY")
                    cur.execute(sql)
                except pymysql.err.OperationalError as e:
                    code = e.args[0] if e.args else 0
                    if code in (3024, 1969, 1317):
                        raise ConnectorError(f"The query exceeded the {timeout_ms // 1000}s time limit.") from None
                    if code == 1792:
                        raise ConnectorError("Write operations are not permitted.") from None
                    raise ConnectorError(f"Database error: {str(e.args[-1])[:300]}", sql_error=True) from None
                except pymysql.err.MySQLError as e:
                    code = e.args[0] if e.args else 0
                    if code in (1142, 1143, 1044):
                        raise ConnectorError("The database user is not permitted to read that object.") from None
                    raise ConnectorError(f"Database error: {str(e.args[-1])[:300]}", sql_error=True) from None
                columns = [d[0] for d in cur.description or []]
                rows = [list(r) for r in cur.fetchmany(max_rows + 1)]
        finally:
            try:
                conn.rollback()
            finally:
                conn.close()
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        return QueryResult(columns=columns, column_types=column_kinds(rows, len(columns)),
                           rows=[[jsonable(v) for v in r] for r in rows], truncated=truncated,
                           duration_ms=int((time.perf_counter() - start) * 1000))
