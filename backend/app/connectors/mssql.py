"""Microsoft SQL Server connector.

SQL Server has no read-only transaction mode, so every query runs inside a transaction that
is always rolled back, after the SQL policy has already limited it to a single SELECT.
A login with only db_datareader is strongly recommended (the connection test warns otherwise).
"""

from __future__ import annotations

import time

import pymssql

from app.connectors.base import ConnectorError, QueryResult
from app.connectors.common import column_kinds, jsonable

_SYSTEM = {"sys", "information_schema", "guest", "db_owner", "db_accessadmin", "db_securityadmin", "db_ddladmin",
           "db_backupoperator", "db_datareader", "db_datawriter", "db_denydatareader", "db_denydatawriter"}


class MSSQLConnector:
    kind = "mssql"
    dialect = "tsql"
    query_language = "sql"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.schemas = [s for s in cfg.get("schemas") or [] if s] or ["dbo"]

    @property
    def default_schema(self) -> str:
        return "dbo" if "dbo" in self.schemas else self.schemas[0]

    def _connect(self, timeout_s: int = 8, query_timeout_s: int = 0):
        try:
            return pymssql.connect(
                server=self.cfg.get("host", ""), port=str(int(self.cfg.get("port") or 1433)), user=self.cfg.get("username", ""),
                password=self.cfg.get("password", ""), database=self.cfg.get("database") or "master",
                login_timeout=timeout_s, timeout=query_timeout_s, appname="nexusai", autocommit=False,
                tds_version="7.4",
            )
        except pymssql.OperationalError as e:
            msg = str(e).lower()
            if "login failed" in msg:
                raise ConnectorError("Authentication failed: check the username and password (or database access).") from None
            if "cannot open database" in msg:
                raise ConnectorError("The database does not exist or the login cannot open it.") from None
            if "unable to connect" in msg or "timeout" in msg or "adaptive server is unavailable" in msg:
                raise ConnectorError("Could not reach the database server (host/port/firewall).") from None
            raise ConnectorError("Could not connect to the database.") from None
        except Exception:
            raise ConnectorError("Could not connect to the database.") from None

    def test(self) -> dict:
        start = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(64)), SUSER_SNAME()")
            version, user = cur.fetchone()
            cur.execute("""SELECT COUNT(*) FROM fn_my_permissions(NULL, 'DATABASE')
                           WHERE permission_name IN ('INSERT','UPDATE','DELETE','ALTER','CONTROL')""")
            writable = cur.fetchone()[0] > 0
            conn.rollback()
        finally:
            conn.close()
        return {"ok": True, "server_version": f"SQL Server {version}", "user": user,
                "latency_ms": int((time.perf_counter() - start) * 1000),
                "warnings": (["This login can modify data. NexusAI only runs read-only queries and rolls back every "
                              "transaction, but a login with only db_datareader is strongly recommended."] if writable else [])}

    def list_schemas(self) -> list[dict]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT s.name, COUNT(o.object_id) FROM sys.schemas s
                           LEFT JOIN sys.objects o ON o.schema_id = s.schema_id AND o.type IN ('U','V')
                           GROUP BY s.name ORDER BY s.name""")
            rows = cur.fetchall()
            conn.rollback()
        finally:
            conn.close()
        return [{"name": n, "table_count": int(c)} for n, c in rows if n.lower() not in _SYSTEM]

    def introspect(self) -> dict:
        conn = self._connect()
        ph = ",".join(["%s"] * len(self.schemas))
        try:
            cur = conn.cursor()
            cur.execute(f"""SELECT s.name, o.name, CAST(ep.value AS nvarchar(2000)),
                                   (SELECT SUM(p.rows) FROM sys.partitions p WHERE p.object_id = o.object_id AND p.index_id IN (0,1))
                            FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
                            LEFT JOIN sys.extended_properties ep ON ep.major_id = o.object_id AND ep.minor_id = 0 AND ep.name = 'MS_Description'
                            WHERE o.type IN ('U','V') AND s.name IN ({ph})""", tuple(self.schemas))
            tables = {(s, t): {"schema": s, "name": t, "description": d or "", "columns": [], "primary_key": [],
                               "foreign_keys": [], "row_estimate": int(n) if n is not None else None}
                      for s, t, d, n in cur.fetchall()}
            cur.execute(f"""SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, CASE WHEN c.IS_NULLABLE = 'YES' THEN 1 ELSE 0 END
                            FROM INFORMATION_SCHEMA.COLUMNS c WHERE c.TABLE_SCHEMA IN ({ph})
                            ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION""", tuple(self.schemas))
            for s, t, col, dtype, nullable in cur.fetchall():
                if (s, t) in tables:
                    tables[(s, t)]["columns"].append({"name": col, "type": dtype, "nullable": bool(nullable), "description": ""})
            cur.execute(f"""SELECT ku.TABLE_SCHEMA, ku.TABLE_NAME, ku.COLUMN_NAME FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
                            JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE ku ON ku.CONSTRAINT_NAME = tc.CONSTRAINT_NAME AND ku.TABLE_SCHEMA = tc.TABLE_SCHEMA
                            WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY' AND ku.TABLE_SCHEMA IN ({ph}) ORDER BY ku.ORDINAL_POSITION""",
                        tuple(self.schemas))
            for s, t, col in cur.fetchall():
                if (s, t) in tables:
                    tables[(s, t)]["primary_key"].append(col)
            cur.execute(f"""SELECT fk.name, ps.name, pt.name, pc.name, rs.name, rt.name, rc.name
                            FROM sys.foreign_key_columns fkc
                            JOIN sys.foreign_keys fk ON fk.object_id = fkc.constraint_object_id
                            JOIN sys.tables pt ON pt.object_id = fkc.parent_object_id JOIN sys.schemas ps ON ps.schema_id = pt.schema_id
                            JOIN sys.columns pc ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
                            JOIN sys.tables rt ON rt.object_id = fkc.referenced_object_id JOIN sys.schemas rs ON rs.schema_id = rt.schema_id
                            JOIN sys.columns rc ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id
                            WHERE ps.name IN ({ph}) ORDER BY fk.name, fkc.constraint_column_id""", tuple(self.schemas))
            fks: dict[tuple, dict] = {}
            for name, s, t, col, rs, rt, rc in cur.fetchall():
                fk = fks.setdefault((s, t, name), {"columns": [], "ref_schema": rs, "ref_table": rt, "ref_columns": []})
                fk["columns"].append(col)
                fk["ref_columns"].append(rc)
            for (s, t, _), fk in fks.items():
                if (s, t) in tables:
                    tables[(s, t)]["foreign_keys"].append(fk)
            conn.rollback()
        finally:
            conn.close()
        for t in tables.values():
            for c in t["columns"]:
                c["pk"] = c["name"] in t["primary_key"]
        return {"tables": sorted(tables.values(), key=lambda t: (t["schema"], t["name"]))}

    def execute(self, sql: str, *, max_rows: int, timeout_ms: int) -> QueryResult:
        start = time.perf_counter()
        conn = self._connect(query_timeout_s=max(1, timeout_ms // 1000))
        try:
            cur = conn.cursor()
            try:
                cur.execute("SET LOCK_TIMEOUT 10000; SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                cur.execute(sql)
                columns = [d[0] for d in cur.description or []]
                rows = [list(r) for r in cur.fetchmany(max_rows + 1)]
            except pymssql.OperationalError as e:
                msg = str(e)
                if "timeout" in msg.lower() or "timed out" in msg.lower():
                    raise ConnectorError(f"The query exceeded the {timeout_ms // 1000}s time limit.") from None
                if "permission" in msg.lower():
                    raise ConnectorError("The database login does not have permission for that operation.") from None
                raise ConnectorError(f"Database error: {_mssql_message(e)}", sql_error=True) from None
            except pymssql.Error as e:
                raise ConnectorError(f"Database error: {_mssql_message(e)}", sql_error=True) from None
        finally:
            try:
                conn.rollback()  # always: nothing a query does is ever committed
            finally:
                conn.close()
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        return QueryResult(columns=columns, column_types=column_kinds(rows, len(columns)),
                           rows=[[jsonable(v) for v in r] for r in rows], truncated=truncated,
                           duration_ms=int((time.perf_counter() - start) * 1000))


def _mssql_message(e: Exception) -> str:
    a = e.args
    if a and isinstance(a[0], tuple) and len(a[0]) > 1:
        raw = a[0][1]
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    else:
        text = str(e)
    return text.split("DB-Lib error")[0].strip()[:300]
