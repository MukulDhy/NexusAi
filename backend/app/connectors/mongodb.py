"""MongoDB connector. A "schema" is a database; "tables" are collections whose fields are
inferred from a deterministic sample of recent documents. Queries are aggregation pipelines
already checked by mongo_safety.validate_mongo."""

from __future__ import annotations

import datetime as dt
import json
import time

from bson import Decimal128, ObjectId
from bson.json_util import loads as bson_loads
from pymongo import MongoClient
from pymongo.errors import ConfigurationError, ExecutionTimeout, OperationFailure, PyMongoError, ServerSelectionTimeoutError

from app.connectors.base import ConnectorError, QueryResult
from app.connectors.common import column_kinds, jsonable

_SYSTEM_DBS = {"admin", "local", "config"}
_WRITE_ACTIONS = {"insert", "update", "remove", "dropCollection", "dropDatabase", "createCollection", "createIndex"}
SAMPLE_SIZE = 200


def _type_name(v) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float, Decimal128)):
        return "number"
    if isinstance(v, (dt.datetime, dt.date)):
        return "date"
    if isinstance(v, ObjectId):
        return "objectId"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "string"


def _value(v):
    if isinstance(v, ObjectId):
        return str(v)
    if isinstance(v, Decimal128):
        return float(v.to_decimal())
    if isinstance(v, (list, dict)):
        s = json.dumps(v, default=str)
        return s if len(s) <= 500 else s[:497] + "..."
    return jsonable(v)


def _flatten(doc: dict, prefix: str = "", depth: int = 0) -> dict:
    out = {}
    for k, v in doc.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and depth < 1 and v:
            out.update(_flatten(v, key + ".", depth + 1))
        else:
            out[key] = _value(v)
    return out


class MongoConnector:
    kind = "mongodb"
    dialect = None
    query_language = "mongo"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.schemas = [s for s in cfg.get("schemas") or [] if s] or ([cfg["database"]] if cfg.get("database") else [])

    @property
    def default_schema(self) -> str:
        return self.cfg.get("database") or (self.schemas[0] if self.schemas else "")

    def _client(self, timeout_ms: int = 8000) -> MongoClient:
        host = self.cfg.get("host", "")
        kw = dict(serverSelectionTimeoutMS=timeout_ms, connectTimeoutMS=timeout_ms, appname="nexusai",
                  tls=bool(self.cfg.get("tls") or self.cfg.get("srv")))
        if self.cfg.get("username"):
            kw.update(username=self.cfg["username"], password=self.cfg.get("password", ""),
                      authSource=self.cfg.get("auth_source") or "admin")
        try:
            if self.cfg.get("srv"):
                return MongoClient(f"mongodb+srv://{host}/", **kw)
            return MongoClient(host=host, port=int(self.cfg.get("port") or 27017), **kw)
        except ConfigurationError:
            raise ConnectorError("The MongoDB connection settings are invalid.") from None

    def _guard(self, fn):
        try:
            return fn()
        except ServerSelectionTimeoutError:
            raise ConnectorError("Could not reach the database server (host/port/firewall/TLS).") from None
        except OperationFailure as e:
            if e.code in (18, 8000):
                raise ConnectorError("Authentication failed: check the username, password and auth database.") from None
            if e.code == 13:
                raise ConnectorError("The database user is not permitted to read that object.") from None
            raise ConnectorError(f"Database error: {str(e.details.get('errmsg') if e.details else e)[:300]}", sql_error=True) from None
        except ConnectorError:
            raise
        except PyMongoError:
            raise ConnectorError("Could not connect to the database.") from None

    def test(self) -> dict:
        start = time.perf_counter()

        def run():
            with self._client() as c:
                info = c.server_info()
                status = c[self.cfg.get("auth_source") or "admin"].command({"connectionStatus": 1, "showPrivileges": True})
                return info, status
        info, status = self._guard(run)
        auth = status.get("authInfo", {})
        users = auth.get("authenticatedUsers") or []
        actions = {a for p in auth.get("authenticatedUserPrivileges", []) for a in p.get("actions", [])}
        warnings = []
        if actions & _WRITE_ACTIONS:
            warnings.append("This database user can write. NexusAI only runs read-only aggregation queries, "
                            "but a user with only the 'read' role is strongly recommended.")
        return {"ok": True, "server_version": f"MongoDB {info.get('version')}",
                "user": users[0]["user"] if users else "(no auth)",
                "latency_ms": int((time.perf_counter() - start) * 1000), "warnings": warnings}

    def list_schemas(self) -> list[dict]:
        def run():
            with self._client() as c:
                try:
                    names = c.list_database_names()
                except OperationFailure:
                    names = [self.cfg.get("database")] if self.cfg.get("database") else []
                out = []
                for n in names[:100]:
                    if n in _SYSTEM_DBS:
                        continue
                    try:
                        count = len(c[n].list_collection_names(filter={"type": {"$in": ["collection", "view"]}}))
                    except OperationFailure:
                        count = None
                    out.append({"name": n, "table_count": count})
                return out
        return self._guard(run)

    def introspect(self) -> dict:
        def run():
            tables = []
            with self._client() as c:
                for dbname in self.schemas:
                    db = c[dbname]
                    for coll in sorted(db.list_collection_names(filter={"type": {"$in": ["collection", "view"]}})):
                        if coll.startswith("system."):
                            continue
                        fields: dict[str, str] = {}
                        for doc in db[coll].find({}, sort=[("_id", -1)], limit=SAMPLE_SIZE):
                            for k, v in doc.items():
                                fields.setdefault(k, _type_name(v))
                                if isinstance(v, dict):
                                    for k2, v2 in v.items():
                                        fields.setdefault(f"{k}.{k2}", _type_name(v2))
                        try:
                            est = db[coll].estimated_document_count()
                        except OperationFailure:
                            est = None
                        tables.append({
                            "schema": dbname, "name": coll, "description": "", "row_estimate": est,
                            "primary_key": ["_id"] if "_id" in fields else [], "foreign_keys": [],
                            "columns": [{"name": f, "type": t, "nullable": True, "description": "", "pk": f == "_id"}
                                        for f, t in fields.items()],
                        })
            return {"tables": tables}
        return self._guard(run)

    def execute(self, query: str, *, max_rows: int, timeout_ms: int) -> QueryResult:
        start = time.perf_counter()
        q = bson_loads(query)

        def run():
            with self._client() as c:
                cursor = c[q["database"]][q["collection"]].aggregate(q["pipeline"], maxTimeMS=int(timeout_ms), allowDiskUse=False)
                docs = []
                for d in cursor:
                    docs.append(_flatten(d))
                    if len(docs) > max_rows:
                        break
                return docs
        try:
            docs = self._guard(run)
        except ExecutionTimeout:
            raise ConnectorError(f"The query exceeded the {timeout_ms // 1000}s time limit.") from None
        columns: list[str] = []
        for d in docs:
            for k in d:
                if k not in columns:
                    columns.append(k)
        truncated = len(docs) > max_rows
        rows = [[d.get(c) for c in columns] for d in docs[:max_rows]]
        return QueryResult(columns=columns, column_types=column_kinds(rows, len(columns)), rows=rows,
                           truncated=truncated, duration_ms=int((time.perf_counter() - start) * 1000))
