"""Policy tests for the MySQL, SQL Server and MongoDB query paths, plus optional live connector tests.

Live tests run only when NEXUS_LIVE_MYSQL / NEXUS_LIVE_MSSQL / NEXUS_LIVE_MONGO are set to a JSON object like
{"host": "127.0.0.1", "port": 3306, "database": "shop", "username": "ro", "password": "...", "schemas": ["shop"],
 "sql": "<a SELECT or Mongo JSON query that returns rows>"}.
"""
import json
import os

import pytest

from app.api.routers.dashboards import _apply_date_range
from app.connectors.mongo_safety import validate_mongo
from app.connectors.sql_safety import SQLPolicyError, validate_sql


MYSQL = {"shop": {"orders": {"id", "customer_id", "amount", "order_date"}, "customers": {"id", "name"}}}
TSQL = {"sales": {"orders": {"id", "customer_id", "amount", "order_date"}, "customers": {"id", "name"}}}


def _map(d):
    # validators take {schema: {table: {column: type}}}, as allowed_schema_map builds it
    return {s: {t: {c: "text" for c in cols} for t, cols in ts.items()} for s, ts in d.items()}


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders", "SELECT SLEEP(5)", "SELECT * FROM mysql.user", "SELECT GET_LOCK('a', 1)",
    "SELECT * FROM orders INTO OUTFILE '/tmp/x'", "SELECT LOAD_FILE('/etc/passwd')", "SELECT * FROM other.orders",
])
def test_mysql_rejects(sql):
    with pytest.raises(SQLPolicyError):
        validate_sql(sql, _map(MYSQL), max_rows=100, default_schema="shop", dialect="mysql")


def test_mysql_wraps_limit():
    v = validate_sql("SELECT customer_id, SUM(amount) AS t FROM orders GROUP BY customer_id ORDER BY t DESC",
                     _map(MYSQL), max_rows=100, default_schema="shop", dialect="mysql")
    assert v.sql.rstrip().endswith("LIMIT 101") and "`shop`.`orders`" in v.sql


@pytest.mark.parametrize("sql", [
    "DELETE FROM sales.orders", "SELECT * FROM OPENROWSET('a','b','c')", "SELECT SUSER_NAME()",
    "SELECT * FROM master.sys.databases", "SELECT * FROM otherdb.sales.orders", "EXEC xp_cmdshell 'dir'",
    "SELECT * FROM sales.orders; DROP TABLE sales.orders",
])
def test_tsql_rejects(sql):
    with pytest.raises(SQLPolicyError):
        validate_sql(sql, _map(TSQL), max_rows=100, default_schema="sales", dialect="tsql")


def test_tsql_adds_top_without_wrapping():
    v = validate_sql("SELECT customer_id, SUM(amount) AS t FROM sales.orders GROUP BY customer_id ORDER BY t DESC",
                     _map(TSQL), max_rows=100, default_schema="sales", dialect="tsql")
    assert "TOP 101" in v.sql and "ORDER BY" in v.sql
    v2 = validate_sql("SELECT TOP 5 id FROM sales.orders", _map(TSQL), max_rows=100, default_schema="sales", dialect="tsql")
    assert "TOP 5" in v2.sql


MONGO = _map({"shop": {"orders": ["_id", "customer_id", "amount", "order_date"], "customers": ["_id", "name", "email"]}})


def _mq(pipeline, collection="orders", **kw):
    return json.dumps({"collection": collection, "pipeline": pipeline, **kw})


@pytest.mark.parametrize("q", [
    _mq([{"$out": "x"}]), _mq([{"$merge": {"into": "x"}}]), _mq([{"$match": {"$where": "sleep(1000)"}}]),
    _mq([{"$match": {"$expr": {"$function": {"body": "x", "args": [], "lang": "js"}}}}]),
    _mq([{"$unionWith": "customers"}]), _mq([{"$lookup": {"from": "secrets", "localField": "a", "foreignField": "b", "as": "s"}}]),
    _mq([], collection="secrets"), _mq([], collection="employees", database="hr"), "not json", _mq([{"$currentOp": {}}]),
])
def test_mongo_rejects(q):
    with pytest.raises(SQLPolicyError):
        validate_mongo(q, MONGO, max_rows=100, default_schema="shop")


def test_mongo_appends_limit_and_projects_restricted_fields():
    restricted = _map({"shop": {"orders": ["_id", "customer_id", "amount", "order_date"], "customers": ["_id", "name"]}})
    q = _mq([{"$lookup": {"from": "customers", "localField": "customer_id", "foreignField": "_id", "as": "c"}}])
    v = validate_mongo(q, restricted, max_rows=100, default_schema="shop", all_fields=MONGO)
    out = json.loads(v.sql)
    assert out["pipeline"][-1] == {"$limit": 101}
    lookup = next(s["$lookup"] for s in out["pipeline"] if "$lookup" in s)
    assert lookup["pipeline"][0] == {"$project": {"_id": 1, "name": 1}}  # email is hidden inside the join


def test_date_range_is_dialect_aware():
    r = {"start": "2025-01-01", "end": "2025-06-30"}
    tsql = _apply_date_range("SELECT order_date, SUM(amount) AS t FROM sales.orders GROUP BY order_date ORDER BY order_date",
                             "order_date", r, "mssql")
    assert "TOP" in tsql and tsql.rstrip().endswith("ORDER BY order_date")
    mongo = json.loads(_apply_date_range(_mq([{"$project": {"order_date": 1}}]), "order_date", r, "mongodb"))
    assert "$match" in mongo["pipeline"][-1]
    with pytest.raises(ValueError):
        _apply_date_range("SELECT 1", "d", {"start": "2025-01-01' OR 1=1 --"}, "mysql")


@pytest.mark.parametrize("kind,env", [("mysql", "NEXUS_LIVE_MYSQL"), ("mssql", "NEXUS_LIVE_MSSQL"), ("mongodb", "NEXUS_LIVE_MONGO")])
def test_live_connector(kind, env):
    raw = os.environ.get(env)
    if not raw:
        pytest.skip(f"{env} not set")
    from app.connectors.base import build_connector, default_schemas
    from app.connectors.policy import validate_for
    from app.models import Connection
    from app.security.crypto import encrypt_secret

    cfg = json.loads(raw)
    password, query = cfg.pop("password"), cfg.pop("sql")
    cfg.setdefault("schemas", default_schemas(kind, cfg))
    cfg.setdefault("trust_server_certificate", True)
    c = Connection(kind=kind, config=cfg, secret_encrypted=encrypt_secret({"password": password}), allowed={})
    k = build_connector(c)
    assert k.test()["ok"]
    assert {s["name"] for s in k.list_schemas()} >= set(cfg["schemas"])
    tables = k.introspect()["tables"]
    assert tables and all(t["schema"] in cfg["schemas"] for t in tables)
    res = k.execute(validate_for(c, query, tables, max_rows=100).sql, max_rows=100, timeout_ms=10000)
    assert res.rows
