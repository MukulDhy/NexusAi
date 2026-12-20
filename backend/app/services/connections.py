"""Data source operations: create, test, schema sync (versioned) and the demo source."""

from __future__ import annotations

import time
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.connectors.base import ConnectorError, build_connector
from app.connectors.postgres import schema_diff, schema_fingerprint
from app.db import session_scope
from app.models import Connection, ConnectionHealthCheck, SchemaSnapshot, SemanticNote, utcnow
from app.security.crypto import encrypt_secret
from app.services import jobs


def latest_snapshot(db: Session, connection_id: uuid.UUID) -> SchemaSnapshot | None:
    return db.scalar(select(SchemaSnapshot).where(SchemaSnapshot.connection_id == connection_id)
                     .order_by(SchemaSnapshot.version.desc()).limit(1))


HEALTH_KEEP = 200  # checks kept per connection


def record_health(db: Session, conn: Connection, ok: bool, latency_ms: int | None, message: str = "", source: str = "manual") -> None:
    """Append a health-check row (message is the connector's safe error text, never a driver trace) and trim old ones."""
    db.add(ConnectionHealthCheck(org_id=conn.org_id, connection_id=conn.id, ok=ok, latency_ms=latency_ms,
                                 message=(message or "")[:300], source=source))
    db.flush()
    cutoff = db.scalar(select(ConnectionHealthCheck.id).where(ConnectionHealthCheck.connection_id == conn.id)
                       .order_by(ConnectionHealthCheck.id.desc()).offset(HEALTH_KEEP).limit(1))
    if cutoff:
        db.execute(delete(ConnectionHealthCheck).where(ConnectionHealthCheck.connection_id == conn.id,
                                                       ConnectionHealthCheck.id <= cutoff))


def sync_schema(db: Session, conn: Connection) -> SchemaSnapshot:
    connector = build_connector(conn)
    t0 = time.perf_counter()
    try:
        schema = connector.introspect()
        conn.health, conn.health_message = "ok", ""
        record_health(db, conn, True, int((time.perf_counter() - t0) * 1000), source="sync")
    except ConnectorError as e:
        conn.health, conn.health_message, conn.last_checked_at = "error", str(e), utcnow()
        record_health(db, conn, False, int((time.perf_counter() - t0) * 1000), str(e), "sync")
        raise
    except Exception:  # noqa: BLE001 - unexpected driver error: never surface raw driver text
        conn.health, conn.health_message, conn.last_checked_at = "error", "Schema discovery failed.", utcnow()
        record_health(db, conn, False, int((time.perf_counter() - t0) * 1000), "Schema discovery failed.", "sync")
        raise ConnectorError("Schema discovery failed.") from None
    conn.last_checked_at = conn.last_synced_at = utcnow()
    fp = schema_fingerprint(schema)
    prev = latest_snapshot(db, conn.id)
    if prev and prev.fingerprint == fp:
        return prev
    snap = SchemaSnapshot(
        org_id=conn.org_id, connection_id=conn.id, version=(prev.version + 1) if prev else 1,
        fingerprint=fp, schema=schema, diff=schema_diff(prev.schema if prev else None, schema),
    )
    db.add(snap)
    db.flush()
    return snap


@jobs.handler("sync_schema")
def sync_schema_job(ctx: jobs.JobContext) -> dict:
    with session_scope() as db:
        conn = db.get(Connection, uuid.UUID(ctx.payload["connection_id"]))
        if not conn or conn.org_id != ctx.org_id:
            return {"skipped": "connection deleted"}
        ctx.progress(20, "Reading database metadata")
        snap = sync_schema(db, conn)
        return {"version": snap.version, "tables": len(snap.schema.get("tables", [])), "diff": snap.diff}


DEMO_GLOSSARY = [
    ("metric", "revenue", "Revenue = sum of order line value (quantity * unit_price - discount) for orders with status 'completed'. Cancelled, refunded and pending orders are excluded.",
     "SUM(oi.quantity * oi.unit_price - oi.discount) FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.status = 'completed'"),
    ("metric", "net revenue", "Net revenue = revenue minus approved refund amounts (returns.status = 'approved') for those completed orders.",
     "revenue - SUM(r.refund_amount) FILTER (WHERE r.status = 'approved')"),
    ("metric", "gross profit", "Gross profit = revenue minus product cost (quantity * products.unit_cost) for completed orders.",
     "SUM(oi.quantity * oi.unit_price - oi.discount - oi.quantity * p.unit_cost)"),
    ("metric", "average order value", "AOV = revenue / number of distinct completed orders.", ""),
    ("metric", "return rate", "Return rate = returned line items / line items in completed orders.", ""),
    ("metric", "active customer", "A customer with at least one completed order in the last 180 days of the data (data ends 2026-11-30).", ""),
    ("table", "public.inventory", "Stock snapshot. A product is at risk of stock-out when on_hand <= reorder_point; days of cover = on_hand / avg_daily_sales.", ""),
]


def ensure_demo_connection(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None) -> Connection:
    existing = db.scalar(select(Connection).where(Connection.org_id == org_id, Connection.is_demo))
    if existing:
        return existing
    s = get_settings()
    conn = Connection(
        org_id=org_id, name="Demo e-commerce (synthetic)", kind="postgres", is_demo=True,
        description="Synthetic Kestrel Commerce data: customers, products, orders, payments, returns, inventory, campaigns (Jan 2025 - Nov 2026).",
        config={"host": s.demo_database_host, "port": s.demo_database_port, "database": s.demo_database_name,
                "username": s.demo_readonly_user, "sslmode": "disable", "schemas": ["public"]},
        secret_encrypted=encrypt_secret({"password": s.demo_readonly_password}),
        created_by=user_id,
    )
    db.add(conn)
    db.flush()
    for kind, target, desc, hint in DEMO_GLOSSARY:
        db.add(SemanticNote(org_id=org_id, connection_id=conn.id, kind=kind, target=target, description=desc, sql_hint=hint))
    try:
        sync_schema(db, conn)
    except ConnectorError:
        pass  # surfaced as connection health; user can refresh later
    return conn


def count_connections(db: Session, org_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).where(Connection.org_id == org_id, Connection.is_demo.is_(False)))
