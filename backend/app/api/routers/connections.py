"""Data source management, schema explorer, business glossary and manual (validated) queries."""

import time
import uuid
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import ensure_enabled, feature_gate
from app.api.errors import AppError, Conflict, NotFound
from app.connectors.base import KINDS, SUPPORTED_KINDS, ConnectorError, build_connector, default_schemas, kind_info
from app.connectors.sql_safety import SQLPolicyError
from app.ai.sql_agent import execute_saved_sql
from app.models import Connection, SchemaSnapshot, SemanticNote, utcnow
from app.security.crypto import decrypt_secret, encrypt_secret
from app.security.rbac import Perm
from app.services import jobs
from app.services.audit import audit
from app.services.connections import latest_snapshot, record_health, sync_schema
from app.services.plans import check_quota

router = APIRouter(prefix="/v1/connections", tags=["data sources"])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConnConfig(Strict):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(default="", max_length=128)
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=512)
    sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"  # PostgreSQL
    # Schemas (PostgreSQL, SQL Server) or databases (MySQL, MongoDB) the client chooses to include.
    schemas: list[str] = Field(default_factory=list, max_length=50)
    tls: bool = False  # MySQL, MongoDB
    trust_server_certificate: bool = False  # SQL Server
    auth_source: str = Field(default="admin", max_length=128)  # MongoDB
    srv: bool = False  # MongoDB Atlas style DNS seed list (mongodb+srv)


class ConnCreate(Strict):
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["postgres", "mysql", "mssql", "mongodb"] = "postgres"
    description: str = Field(default="", max_length=2000)
    config: ConnConfig
    access_roles: list[Literal["analyst", "viewer"]] = Field(default_factory=lambda: ["analyst", "viewer"])


class ConnTest(Strict):
    kind: Literal["postgres", "mysql", "mssql", "mongodb"] = "postgres"
    config: ConnConfig


class ConnUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: Literal["active", "disabled"] | None = None
    access_roles: list[Literal["analyst", "viewer"]] | None = None
    allowed: dict | None = None  # {"tables": {"public.orders": ["*"]}}
    config: ConnConfig | None = None
    schemas: list[str] | None = Field(default=None, max_length=50)


class NoteIn(Strict):
    kind: Literal["table", "column", "metric"]
    target: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=4000)
    sql_hint: str = Field(default="", max_length=2000)


class QueryIn(Strict):
    sql: str = Field(min_length=1, max_length=20000)


def _has_password(c: Connection) -> bool:
    if not c.secret_encrypted:
        return False
    try:
        return bool(decrypt_secret(c.secret_encrypted).get("password"))
    except Exception:  # noqa: BLE001 - undecryptable secret: treat as missing
        return False


def conn_out(c: Connection, snap: SchemaSnapshot | None = None) -> dict:
    cfg = {k: v for k, v in (c.config or {}).items() if k != "password"}
    return {
        "id": str(c.id), "name": c.name, "kind": c.kind, "kind_label": SUPPORTED_KINDS.get(c.kind, c.kind),
        "description": c.description, "config": cfg, "has_password": _has_password(c),
        "status": c.status, "health": c.health, "health_message": c.health_message,
        "last_checked_at": c.last_checked_at.isoformat() if c.last_checked_at else None,
        "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
        "access_roles": c.access_roles, "allowed": c.allowed or {}, "is_demo": c.is_demo,
        "query_language": kind_info(c.kind).get("query_language", "sql"), "dialect": kind_info(c.kind).get("dialect"),
        "schema_label": kind_info(c.kind).get("schema_label", "Schemas"),
        "schemas": (c.config or {}).get("schemas") or default_schemas(c.kind, c.config or {}),
        "schema_version": snap.version if snap else None,
        "table_count": len(snap.schema.get("tables", [])) if snap else 0,
        "created_at": c.created_at.isoformat(),
    }


def _visible(db, t: Tenant):
    rows = db.scalars(select(Connection).where(Connection.org_id == t.org_id).order_by(Connection.created_at)).all()
    return [c for c in rows if t.can_access_source(c.access_roles)]


def _get_visible(db, t: Tenant, conn_id: uuid.UUID) -> Connection:
    c = get_owned(db, Connection, conn_id, t)
    if not t.can_access_source(c.access_roles):
        raise NotFound("Not found.")
    return c


@router.get("")
def list_connections(db: DB, t: Tenant):
    return [conn_out(c, latest_snapshot(db, c.id)) for c in _visible(db, t)]


@router.get("/kinds")
def kinds(t: Tenant):
    return [{"kind": k, **v, "default_schemas": default_schemas(k, {})} for k, v in KINDS.items()]


def _config_dict(kind: str, cfg: ConnConfig) -> dict:
    """Stored config: no password; required fields checked per kind; schemas defaulted."""
    d = cfg.model_dump(exclude={"password"})
    if kind != "mongodb" and not d["username"]:
        raise AppError("Username is required.", code="invalid_input", status=422)
    if kind in ("postgres", "mysql", "mongodb") and not d["database"]:
        raise AppError("Database name is required.", code="invalid_input", status=422)
    d["schemas"] = [x.strip() for x in d["schemas"] if x and x.strip()] or default_schemas(kind, d)
    return d


def _temp_connection(kind: str, cfg: ConnConfig) -> Connection:
    return Connection(kind=kind, config=_config_dict(kind, cfg), secret_encrypted=encrypt_secret({"password": cfg.password}))


@router.post("/schemas", dependencies=[feature_gate("data_connections")])
def discover_schemas(body: ConnTest, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    ensure_enabled(db, t.org, f"connector.{body.kind}")
    """List the schemas (or databases) available on an unsaved connection, so the client can choose."""
    try:
        return {"schemas": build_connector(_temp_connection(body.kind, body.config)).list_schemas()}
    except ConnectorError as e:
        raise AppError(str(e), code="connection_failed", status=400)
    except Exception:  # noqa: BLE001 - driver errors may echo connection details; return a generic message
        raise AppError("Could not read schemas from this data source.", code="connection_failed", status=400)


@router.post("/test", dependencies=[feature_gate("data_connections")])
def test_connection(body: ConnTest, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    ensure_enabled(db, t.org, f"connector.{body.kind}")
    temp = _temp_connection(body.kind, body.config)
    try:
        return build_connector(temp).test()
    except ConnectorError as e:
        return {"ok": False, "error": str(e)}
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "Could not connect to the database."}


@router.post("", status_code=201, dependencies=[feature_gate("data_connections")])
def create_connection(body: ConnCreate, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    ensure_enabled(db, t.org, f"connector.{body.kind}")
    check_quota(db, t.org, "connections")
    if db.scalar(select(Connection.id).where(Connection.org_id == t.org_id, Connection.name == body.name)):
        raise Conflict("A data source with this name already exists.")
    c = Connection(org_id=t.org_id, name=body.name, kind=body.kind, description=body.description,
                   config=_config_dict(body.kind, body.config),
                   secret_encrypted=encrypt_secret({"password": body.config.password}),
                   access_roles=body.access_roles, created_by=t.user_id)
    try:
        build_connector(c).test()
    except ConnectorError as e:
        raise AppError(f"Connection test failed: {e}", code="connection_failed", status=400)
    db.add(c)
    db.flush()
    try:
        snap = sync_schema(db, c)
    except ConnectorError:
        snap = None
    audit(db, "connection.created", **t.audit_kwargs(), resource_type="connection", resource_id=c.id,
          details={"name": c.name, "kind": c.kind, "host": body.config.host, "database": body.config.database})
    return conn_out(c, snap)


@router.get("/{conn_id}")
def get_connection(conn_id: uuid.UUID, db: DB, t: Tenant):
    c = _get_visible(db, t, conn_id)
    return conn_out(c, latest_snapshot(db, c.id))


@router.patch("/{conn_id}")
def update_connection(conn_id: uuid.UUID, body: ConnUpdate, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    c = get_owned(db, Connection, conn_id, t)
    if c.is_demo and body.config is not None:
        raise AppError("The demo connection's settings cannot be changed.", code="demo_readonly", status=400)
    data = body.model_dump(exclude_none=True)
    if body.name is not None:
        c.name = body.name
    if body.description is not None:
        c.description = body.description
    if body.status is not None:
        c.status = body.status
    if body.access_roles is not None:
        c.access_roles = body.access_roles
    if body.allowed is not None:
        tables = body.allowed.get("tables", {})
        if not isinstance(tables, dict) or not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in tables.values()):
            raise AppError("allowed.tables must map 'schema.table' to a list of columns or ['*'].", code="invalid_input", status=422)
        c.allowed = {"tables": tables}
    if body.config is not None:
        c.config = _config_dict(c.kind, body.config)
        if body.config.password:
            c.secret_encrypted = encrypt_secret({"password": body.config.password})
        try:
            build_connector(c).test()
        except ConnectorError as e:
            raise AppError(f"Connection test failed: {e}", code="connection_failed", status=400)
    if body.schemas is not None or body.config is not None:
        if body.schemas is not None:
            chosen = [x.strip() for x in body.schemas if x and x.strip()]
            if not chosen:
                raise AppError("Choose at least one schema to include.", code="invalid_input", status=422)
            try:
                available = {s["name"] for s in build_connector(c).list_schemas()}
            except ConnectorError as e:
                raise AppError(str(e), code="connection_failed", status=400)
            missing = [x for x in chosen if x not in available]
            if missing:
                raise AppError(f"Not found or not accessible on this server: {', '.join(missing)}.",
                               code="invalid_input", status=422)
            c.config = {**(c.config or {}), "schemas": chosen}
        try:
            sync_schema(db, c)
        except ConnectorError as e:
            raise AppError(f"Schema discovery failed: {e}", code="connection_failed", status=400)
    audit(db, "connection.updated", **t.audit_kwargs(), resource_type="connection", resource_id=c.id,
          details={"fields": sorted(k for k in data if k != "config") + (["config"] if body.config else [])})
    return conn_out(c, latest_snapshot(db, c.id))


@router.delete("/{conn_id}")
def delete_connection(conn_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    c = get_owned(db, Connection, conn_id, t)
    audit(db, "connection.deleted", **t.audit_kwargs(), resource_type="connection", resource_id=c.id, details={"name": c.name})
    db.delete(c)
    return {"ok": True}


@router.get("/{conn_id}/available-schemas")
def available_schemas(conn_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    c = get_owned(db, Connection, conn_id, t)
    try:
        found = build_connector(c).list_schemas()
    except ConnectorError as e:
        raise AppError(str(e), code="connection_failed", status=400)
    return {"schemas": found, "selected": (c.config or {}).get("schemas") or default_schemas(c.kind, c.config or {})}


@router.post("/{conn_id}/check")
def check_health(conn_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    c = get_owned(db, Connection, conn_id, t)
    t0 = time.perf_counter()
    try:
        res = build_connector(c).test()
        c.health, c.health_message = "ok", ""
        record_health(db, c, True, int((time.perf_counter() - t0) * 1000))
    except Exception as e:  # noqa: BLE001
        msg = str(e) if isinstance(e, ConnectorError) else "Could not connect to the database."
        res = {"ok": False, "error": msg}
        c.health, c.health_message = "error", msg
        record_health(db, c, False, int((time.perf_counter() - t0) * 1000), msg)
    c.last_checked_at = utcnow()
    return res


@router.post("/{conn_id}/refresh")
def refresh_schema(conn_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    c = get_owned(db, Connection, conn_id, t)
    job = jobs.enqueue(db, t.org_id, "sync_schema", {"connection_id": str(c.id)}, title=f"Refresh schema: {c.name}",
                       created_by=t.user_id)
    audit(db, "connection.schema_refresh", **t.audit_kwargs(), resource_type="connection", resource_id=c.id)
    return {"job_id": str(job.id)}


@router.get("/{conn_id}/schema")
def get_schema(conn_id: uuid.UUID, db: DB, t: Tenant, version: int | None = None):
    c = _get_visible(db, t, conn_id)
    q = select(SchemaSnapshot).where(SchemaSnapshot.connection_id == c.id)
    snap = db.scalar(q.where(SchemaSnapshot.version == version)) if version else latest_snapshot(db, c.id)
    versions = db.execute(select(SchemaSnapshot.version, SchemaSnapshot.created_at, SchemaSnapshot.diff)
                          .where(SchemaSnapshot.connection_id == c.id).order_by(SchemaSnapshot.version.desc())).all()
    notes = db.scalars(select(SemanticNote).where(SemanticNote.org_id == t.org_id, SemanticNote.connection_id == c.id)
                       .order_by(SemanticNote.kind, SemanticNote.target)).all()
    allowed = (c.allowed or {}).get("tables") or {}
    tables = []
    for tb in (snap.schema.get("tables", []) if snap else []):
        fq = f"{tb['schema']}.{tb['name']}"
        cols_allowed = allowed.get(fq, ["*"]) if allowed else ["*"]
        tables.append({**tb, "permitted": (not allowed) or fq in allowed,
                       "columns": [{**col, "permitted": ((not allowed) or fq in allowed) and ("*" in cols_allowed or col["name"] in cols_allowed)}
                                   for col in tb["columns"]]})
    return {
        "connection": conn_out(c, snap),
        "version": snap.version if snap else None,
        "created_at": snap.created_at.isoformat() if snap else None,
        "tables": tables,
        "versions": [{"version": v, "created_at": ca.isoformat(), "diff": d} for v, ca, d in versions],
        "notes": [{"id": str(n.id), "kind": n.kind, "target": n.target, "description": n.description, "sql_hint": n.sql_hint}
                  for n in notes],
    }


@router.post("/{conn_id}/notes", status_code=201)
def add_note(conn_id: uuid.UUID, body: NoteIn, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    c = get_owned(db, Connection, conn_id, t)
    n = SemanticNote(org_id=t.org_id, connection_id=c.id, kind=body.kind, target=body.target, description=body.description,
                     sql_hint=body.sql_hint, created_by=t.user_id)
    db.add(n)
    db.flush()
    audit(db, "glossary.created", **t.audit_kwargs(), resource_type="semantic_note", resource_id=n.id, details={"target": body.target})
    return {"id": str(n.id)}


@router.put("/{conn_id}/notes/{note_id}")
def update_note(conn_id: uuid.UUID, note_id: uuid.UUID, body: NoteIn, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    n = get_owned(db, SemanticNote, note_id, t)
    if n.connection_id != conn_id:
        raise NotFound("Not found.")
    n.kind, n.target, n.description, n.sql_hint = body.kind, body.target, body.description, body.sql_hint
    audit(db, "glossary.updated", **t.audit_kwargs(), resource_type="semantic_note", resource_id=n.id)
    return {"ok": True}


@router.delete("/{conn_id}/notes/{note_id}")
def delete_note(conn_id: uuid.UUID, note_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CONNECTIONS_MANAGE)):
    n = get_owned(db, SemanticNote, note_id, t)
    if n.connection_id != conn_id:
        raise NotFound("Not found.")
    db.delete(n)
    audit(db, "glossary.deleted", **t.audit_kwargs(), resource_type="semantic_note", resource_id=note_id)
    return {"ok": True}


@router.post("/{conn_id}/query", dependencies=[feature_gate("chat")])
def run_query(conn_id: uuid.UUID, body: QueryIn, db: DB, t: TenantContext = require(Perm.CHAT)):
    """Run an inspected/edited query. Same policy gate as AI-generated SQL."""
    c = _get_visible(db, t, conn_id)
    if c.status != "active":
        raise AppError("This data source is disabled.", code="source_disabled", status=400)
    try:
        res = execute_saved_sql(c, db, body.sql)
        outcome = "success"
    except SQLPolicyError as e:
        audit(db, "query.rejected", **t.audit_kwargs(), resource_type="connection", resource_id=c.id, outcome="denied",
              details={"sql": body.sql[:2000], "reason": str(e)})
        db.commit()
        raise AppError(str(e), code="query_rejected", status=400)
    except ConnectorError as e:
        audit(db, "query.executed", **t.audit_kwargs(), resource_type="connection", resource_id=c.id, outcome="failure",
              details={"sql": body.sql[:2000], "error": str(e)})
        db.commit()
        raise AppError(str(e), code="query_failed", status=400)
    audit(db, "query.executed", **t.audit_kwargs(), resource_type="connection", resource_id=c.id, outcome=outcome,
          details={"sql": body.sql[:2000], "rows": res["row_count"]})
    from app.ai.charts import build_chart

    res["rows"] = res["rows"][:1000]
    res["chart"] = build_chart(res["columns"], res["rows"])
    return res
