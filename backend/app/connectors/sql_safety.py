"""SQL policy: the gate every generated or user-supplied query passes before execution.

Defense in depth — this validator is one of four layers:
  1. This parser-based policy (single read-only SELECT, allow-listed tables/columns,
     no dangerous functions, enforced row limit).
  2. Execution inside a READ ONLY transaction with statement_timeout (connectors/postgres.py).
  3. A database role that only has SELECT grants (set up by the customer / demo seed).
  4. Application authorization deciding which connection a user may query at all.
The language model is never trusted to respect any of these.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Command, exp.Copy, exp.Grant, exp.Into, exp.Lock, exp.Set,
    exp.Transaction, exp.Commit, exp.Rollback, exp.Use, exp.Pragma,
)

# Functions that can read files, sleep, leak server state, open connections, or mutate.
FORBIDDEN_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "file_", "xp_", "sys_", "sp_", "open")
FORBIDDEN_FUNCTIONS = {
    "set_config", "current_setting", "query_to_xml", "query_to_json", "table_to_xml",
    "cursor_to_xml", "database_to_xml", "schema_to_xml", "txid_current", "nextval", "setval",
    "currval", "lastval", "version", "inet_server_addr", "inet_client_addr", "current_user",
    "session_user", "user", "load_file", "sleep", "benchmark", "copy",
    # MySQL
    "get_lock", "release_lock", "is_free_lock", "is_used_lock", "master_pos_wait", "source_pos_wait",
    "system_user", "database", "schema", "connection_id", "uuid_short",
    # SQL Server
    "openrowset", "opendatasource", "openquery", "openxml", "suser_name", "suser_sname", "user_name",
    "host_name", "db_name", "serverproperty", "databasepropertyex", "has_perms_by_name",
}

# sqlglot dialect names per connector query dialect
DIALECTS = {"postgres": "postgres", "mysql": "mysql", "tsql": "tsql"}


class SQLPolicyError(Exception):
    """Query rejected by policy. Message is safe to show to users and to the model."""


@dataclass
class ValidatedQuery:
    sql: str  # normalized, limited SQL that will be executed
    original: str
    tables: list[str] = field(default_factory=list)
    limit: int = 0


def allowed_schema_map(schema_tables: list[dict], allowed: dict | None) -> dict:
    """Build {schema: {table: {column: type}}} containing ONLY permitted tables/columns.

    `allowed` is the connection allow-list: {"tables": {"public.orders": ["*"] | [cols]}}.
    An empty/missing allow-list means every discovered table is permitted.
    """
    allow_tables = (allowed or {}).get("tables") or {}
    out: dict[str, dict[str, dict[str, str]]] = {}
    for t in schema_tables:
        fq = f"{t['schema']}.{t['name']}"
        if allow_tables and fq not in allow_tables:
            continue
        cols = allow_tables.get(fq, ["*"]) if allow_tables else ["*"]
        colmap = {
            c["name"]: c.get("type", "text")
            for c in t["columns"]
            if "*" in cols or c["name"] in cols
        }
        if colmap:
            out.setdefault(t["schema"], {})[t["name"]] = colmap
    return out


def _func_name(node: exp.Expression) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    return (node.sql_name() or "").lower()


def validate_sql(sql: str, schema_map: dict, *, max_rows: int, default_schema: str = "public",
                 dialect: str = "postgres") -> ValidatedQuery:
    if dialect not in DIALECTS:
        raise SQLPolicyError(f"Unsupported SQL dialect: {dialect}")
    if not sql or not sql.strip():
        raise SQLPolicyError("The query is empty.")
    if len(sql) > 20000:
        raise SQLPolicyError("The query is too long.")
    try:
        statements = [s for s in sqlglot.parse(sql, dialect=dialect) if s is not None]
    except ParseError as e:
        digit = re.search(r"(?:\bWITH|\)\s*,|\bAS)\s+(\d+[A-Za-z_]\w*)", sql, re.I)
        hint = f" A name cannot start with a digit: rename {digit[1]}." if digit else ""
        raise SQLPolicyError(f"The query could not be parsed: {str(e).splitlines()[0][:200]}{hint}") from None
    if len(statements) != 1:
        raise SQLPolicyError("Only a single SQL statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise SQLPolicyError("Only read-only SELECT queries are allowed.")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SQLPolicyError(f"Statement type {type(node).__name__.upper()} is not allowed; queries are read-only.")
        if isinstance(node, exp.Func):
            name = _func_name(node)
            if name in FORBIDDEN_FUNCTIONS or name.startswith(FORBIDDEN_FUNCTION_PREFIXES):
                raise SQLPolicyError(f"Function {name}() is not allowed.")
        if isinstance(node, exp.Select) and node.args.get("locks"):
            raise SQLPolicyError("Row locking clauses are not allowed.")

    # Table allow-list. A name only counts as a CTE when sqlglot's scope analysis resolves the reference to
    # one: `WITH secret AS (SELECT * FROM secret) ...` reads the real table inside the CTE body, so it must
    # still pass the allow-list.
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    real_tables = {id(src) for scope in traverse_scope(tree) for src in scope.sources.values() if isinstance(src, exp.Table)}
    allowed_tables = {(s.lower(), t.lower()) for s, ts in schema_map.items() for t in ts}
    referenced: list[str] = []
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        if not name:
            raise SQLPolicyError("Table functions are not allowed.")
        db = (table.db or "").lower()
        if not db and name in cte_names and id(table) not in real_tables:
            continue
        if table.catalog:
            raise SQLPolicyError("Cross-database references are not allowed.")
        if isinstance(table.this, exp.Func):
            raise SQLPolicyError("Table functions are not allowed.")
        key = (db or default_schema, name)
        if key not in allowed_tables:
            raise SQLPolicyError(f"Table '{table.sql()}' does not exist or is not permitted for this data source.")
        referenced.append(f"{key[0]}.{key[1]}")

    # Column allow-list: qualify against a schema that contains only permitted columns,
    # so a restricted column is indistinguishable from a missing one.
    try:
        qualified = qualify(
            tree.copy(), schema=schema_map, dialect=dialect, db=default_schema,
            validate_qualify_columns=True, quote_identifiers=True,
        )
    except OptimizeError as e:
        raise SQLPolicyError(f"Query references a column that does not exist or is not permitted: {str(e)[:200]}") from None

    # A bare table alias used as a value (`SELECT to_jsonb(u) FROM users u`, `SELECT (u).ssn`, `u::text`) is a
    # whole-row reference (sqlglot's TableColumn) that would return columns outside the allow-list.
    if qualified.find(exp.TableColumn):
        raise SQLPolicyError("Whole-row references to a table are not allowed; select the columns you need.")

    # Execute the *qualified* tree: SELECT * is expanded to permitted columns only, so a
    # restricted column can never be returned through a star.
    inner = qualified.sql(dialect=dialect)
    cap = int(max_rows) + 1
    if dialect in ("tsql", "mysql") and isinstance(qualified, exp.Select):
        # T-SQL forbids ORDER BY inside derived tables, and MySQL rejects derived tables whose columns share a
        # name (`SELECT a.id, b.id ...`), so cap the top-level SELECT directly instead of wrapping it.
        current = qualified.args.get("limit")
        n = current.expression if current is not None else None
        if not (isinstance(n, exp.Literal) and not n.is_string and int(n.this) <= cap):
            qualified = qualified.limit(cap)
        limited = qualified.sql(dialect=dialect)
    elif dialect == "tsql":
        # Set operations are capped by the connector's bounded fetch.
        limited = inner
    else:
        limited = f"SELECT * FROM ({inner}) AS nexus_q LIMIT {cap}"
    return ValidatedQuery(sql=limited, original=inner, tables=sorted(set(referenced)), limit=max_rows)
