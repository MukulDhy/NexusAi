"""Dashboards and widgets. Widget values always come from re-executing validated SQL
with the viewer's current permissions."""

import csv
import datetime as dt
import io
import json
import uuid
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import object_session
from sqlglot.errors import SqlglotError

from app.connectors.base import kind_info
from app.ai.charts import CHART_TYPES, build_chart, retype_chart
from app.ai.gateway import GatewayError, RunContext, get_gateway
from app.ai.sql_agent import execute_saved_sql, run_sql_task
from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import ensure_enabled, feature_gate
from app.api.errors import AppError, Forbidden, NotFound
from app.connectors.base import ConnectorError
from app.connectors.sql_safety import SQLPolicyError
from app.models import Connection, Conversation, Dashboard, Message, Widget, utcnow
from app.security.rbac import Perm
from app.services import jobs
from app.services.audit import audit
from app.services.plans import check_quota, record_usage

router = APIRouter(prefix="/v1/dashboards", tags=["dashboards"], dependencies=[feature_gate("dashboards")])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DashIn(Strict):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    visibility: Literal["private", "org"] = "private"


class DashUpdate(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Literal["private", "org"] | None = None
    date_range: dict | None = None
    layout: list[dict] | None = None  # [{id, x, y, w, h}]


class WidgetIn(Strict):
    title: str = Field(min_length=1, max_length=200)
    connection_id: uuid.UUID | None = None
    sql: str | None = Field(default=None, max_length=20000)
    chart_type: str | None = None
    question: str | None = Field(default=None, max_length=1000)  # natural-language widget
    message_id: uuid.UUID | None = None  # save a chat artifact
    sql_id: str | None = None
    date_column: str = ""


class WidgetUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    chart_type: str | None = None
    date_column: str | None = None


class GenerateIn(Strict):
    prompt: str = Field(min_length=5, max_length=2000)


def _can_view(d: Dashboard, t: Tenant) -> bool:
    return d.created_by == t.user_id or d.visibility == "org" or t.role in ("owner", "admin")


def _can_edit(d: Dashboard, t: Tenant) -> bool:
    return t.can(Perm.DASHBOARDS_CREATE) and (d.created_by == t.user_id or t.role in ("owner", "admin"))


def _get(db, t: Tenant, dash_id: uuid.UUID, edit: bool = False) -> Dashboard:
    d = get_owned(db, Dashboard, dash_id, t)
    if not _can_view(d, t):
        raise NotFound("Not found.")
    if edit and not _can_edit(d, t):
        raise Forbidden("You cannot edit this dashboard.")
    return d


NO_ACCESS = {"error": "You don't have access to this widget's data source."}


def _accessible_connections(db, t: Tenant) -> set[uuid.UUID]:
    """Data sources the viewer may read. Cached widget results are stored once and shown to everyone the
    dashboard is shared with, so they must be filtered per viewer."""
    rows = db.scalars(select(Connection).where(Connection.org_id == t.org_id)).all()
    return {c.id for c in rows if t.can_access_source(c.access_roles)}


def widget_out(w: Widget, allowed: set[uuid.UUID] | None = None) -> dict:
    visible = allowed is None or (w.connection_id is not None and w.connection_id in allowed)
    return {"id": str(w.id), "title": w.title, "connection_id": str(w.connection_id) if w.connection_id else None,
            "sql": w.sql if visible else "", "chart": w.chart, "layout": w.layout, "date_column": w.date_column,
            "result": w.last_result if visible else NO_ACCESS,
            "refreshed_at": w.refreshed_at.isoformat() if w.refreshed_at else None}


def dash_out(d: Dashboard, t: Tenant, full: bool = False) -> dict:
    out = {"id": str(d.id), "name": d.name, "description": d.description, "visibility": d.visibility,
           "date_range": d.date_range, "created_by": str(d.created_by), "can_edit": _can_edit(d, t),
           "widget_count": len(d.widgets), "created_at": d.created_at.isoformat(), "updated_at": d.updated_at.isoformat()}
    if full:
        allowed = _accessible_connections(object_session(d), t)
        out["widgets"] = [widget_out(w, allowed) for w in d.widgets]
    return out


def _apply_date_range(sql: str, date_col: str, rng: dict, kind: str = "postgres") -> str:
    """Narrow a saved widget query to the dashboard's date range, in the source's own query language.

    Dates are parsed with date.fromisoformat before use, so only well-formed literals reach the query;
    the result still goes through the full read-only policy validation afterwards.
    """
    if not date_col or not rng or not (rng.get("start") or rng.get("end")):
        return sql
    import datetime as dt
    import json

    import sqlglot
    from sqlglot import exp

    bounds = [(op, dt.date.fromisoformat(rng[key]).isoformat()) for key, op in (("start", "gte"), ("end", "lte")) if rng.get(key)]
    info = kind_info(kind)
    if info.get("query_language") == "mongo":
        q = json.loads(sql)
        field = "$" + date_col.lstrip("$")
        conds = [{f"${op}": [{"$toDate": field}, {"$toDate": d}]} for op, d in bounds]
        q["pipeline"] = list(q.get("pipeline") or []) + [{"$match": {"$expr": {"$and": conds}}}]
        return json.dumps(q)
    dialect = info.get("dialect") or "postgres"
    inner = sqlglot.parse_one(sql, read=dialect)
    order = inner.args.get("order") if isinstance(inner, exp.Select) else None
    if dialect == "tsql" and order is not None and not inner.args.get("limit"):
        # SQL Server only accepts ORDER BY in a derived table together with TOP.
        inner = inner.copy().limit(100000)
    col = exp.column(date_col.replace('"', "").replace("`", "").replace("]", ""), table="w")
    cmp = {"gte": exp.GTE, "lte": exp.LTE}
    where = exp.and_(*[cmp[op](this=col.copy(), expression=exp.cast(exp.Literal.string(d), "DATE")) for op, d in bounds])
    outer = exp.select("*").from_(exp.Subquery(this=inner, alias=exp.TableAlias(this=exp.to_identifier("w")))).where(where)
    if dialect == "tsql" and order is not None:
        keep = [o.copy() for o in order.expressions if isinstance(o.this, exp.Column) and not o.this.table]
        if keep:
            outer = outer.order_by(*keep)
    return outer.sql(dialect=dialect)


def _refresh_widget(db, t: Tenant, d: Dashboard, w: Widget) -> None:
    conn = db.get(Connection, w.connection_id) if w.connection_id else None
    if not conn or conn.org_id != t.org_id:
        w.last_result = {"error": "The data source was removed."}
        return
    if not t.can_access_source(conn.access_roles):
        return  # keep the stored result: it belongs to everyone who can read this source, not to this viewer
    if conn.status != "active":
        w.last_result = {"error": "This widget's data source is disabled."}
        return
    try:
        res = execute_saved_sql(conn, db, _apply_date_range(w.sql, w.date_column, d.date_range, conn.kind))
        res["rows"] = res["rows"][:1000]
        chart = build_chart(res["columns"], res["rows"], (w.chart or {}).get("type"), w.title)
        w.chart = {k: v for k, v in chart.items() if k != "data"}
        w.last_result = {**res, "chart": chart}
        w.refreshed_at = utcnow()
    except (SQLPolicyError, ConnectorError) as e:
        w.last_result = {"error": str(e)}
    except (ValueError, SqlglotError) as e:  # malformed date range or saved query that no longer parses
        w.last_result = {"error": f"This widget could not be refreshed: {str(e)[:200]}"}


@router.get("")
def list_dashboards(db: DB, t: TenantContext = require(Perm.VIEW)):
    q = select(Dashboard).where(Dashboard.org_id == t.org_id)
    if t.role not in ("owner", "admin"):
        q = q.where(or_(Dashboard.created_by == t.user_id, Dashboard.visibility == "org"))
    return [dash_out(d, t) for d in db.scalars(q.order_by(Dashboard.updated_at.desc())).all()]


@router.post("", status_code=201)
def create_dashboard(body: DashIn, db: DB, t: TenantContext = require(Perm.DASHBOARDS_CREATE)):
    d = Dashboard(org_id=t.org_id, name=body.name, description=body.description, visibility=body.visibility, created_by=t.user_id)
    db.add(d)
    db.flush()
    audit(db, "dashboard.created", **t.audit_kwargs(), resource_type="dashboard", resource_id=d.id)
    return dash_out(d, t, True)


@router.get("/{dash_id}")
def get_dashboard(dash_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    return dash_out(_get(db, t, dash_id), t, True)


@router.patch("/{dash_id}")
def update_dashboard(dash_id: uuid.UUID, body: DashUpdate, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get(db, t, dash_id, edit=True)
    if body.name is not None:
        d.name = body.name
    if body.description is not None:
        d.description = body.description
    if body.visibility is not None and body.visibility != d.visibility:
        d.visibility = body.visibility
        audit(db, "dashboard.shared" if body.visibility == "org" else "dashboard.unshared", **t.audit_kwargs(),
              resource_type="dashboard", resource_id=d.id)
    if body.date_range is not None:
        rng = {k: v for k, v in body.date_range.items() if k in ("start", "end") and v}
        try:
            for v in rng.values():
                dt.date.fromisoformat(v)
        except (TypeError, ValueError):
            raise AppError("Dates must be in YYYY-MM-DD format.", code="invalid_input", status=422)
        d.date_range = rng
    if body.layout is not None:
        by_id = {str(w.id): w for w in d.widgets}
        for item in body.layout:
            w = by_id.get(str(item.get("id")))
            if w:
                w.layout = {k: int(item[k]) for k in ("x", "y", "w", "h") if k in item}
    d.updated_at = utcnow()
    return dash_out(d, t, True)


@router.delete("/{dash_id}")
def delete_dashboard(dash_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get(db, t, dash_id, edit=True)
    audit(db, "dashboard.deleted", **t.audit_kwargs(), resource_type="dashboard", resource_id=d.id)
    db.delete(d)
    return {"ok": True}


@router.post("/{dash_id}/widgets", status_code=201)
def add_widget(dash_id: uuid.UUID, body: WidgetIn, db: DB, t: TenantContext = require(Perm.DASHBOARDS_CREATE)):
    d = _get(db, t, dash_id, edit=True)
    sql, conn_id, chart_type = body.sql, body.connection_id, body.chart_type
    if body.message_id:
        m = get_owned(db, Message, body.message_id, t)
        conv = db.get(Conversation, m.conversation_id)
        if not conv or conv.user_id != t.user_id:  # conversations are private to their author
            raise NotFound("That result is not available.")
        art = next((q for q in (m.payload or {}).get("sql", []) if q["id"] == body.sql_id and q["status"] == "ok"), None)
        if not art:
            raise NotFound("That result is not available.")
        sql, conn_id = art["sql"], uuid.UUID(art["connection_id"])
        chart_type = chart_type or (art.get("chart") or {}).get("type")
    elif body.question and not sql:
        if not conn_id:
            raise AppError("Choose a data source for this widget.", code="invalid_input", status=422)
        check_quota(db, t.org, "ai_requests")
        conn = get_owned(db, Connection, conn_id, t)
        if not t.can_access_source(conn.access_roles):
            raise NotFound("Not found.")
        ctx = RunContext(org_id=t.org_id, org_ai_settings=(t.org.settings or {}).get("ai", {}), user_id=t.user_id)
        try:
            out = run_sql_task(db, get_gateway(), ctx, conn, body.question, "Q1")
        except GatewayError as e:
            raise AppError(str(e), code="ai_unavailable", status=503)
        record_usage(db, t.org_id, "ai_request", 1, ctx.cost_usd)
        if out.status != "ok":
            raise AppError(out.error or "Could not build this widget.", code="widget_failed", status=400)
        sql, chart_type = out.sql, chart_type or (out.chart or {}).get("type")
    if not sql or not conn_id:
        raise AppError("Provide SQL, a question, or a saved chat result.", code="invalid_input", status=422)
    if chart_type and chart_type not in CHART_TYPES:
        raise AppError("Unsupported chart type.", code="invalid_input", status=422)
    conn = get_owned(db, Connection, conn_id, t)
    if not t.can_access_source(conn.access_roles):
        raise NotFound("Not found.")
    y = max([(w.layout or {}).get("y", 0) + (w.layout or {}).get("h", 4) for w in d.widgets] or [0])
    w = Widget(org_id=t.org_id, dashboard_id=d.id, title=body.title, connection_id=conn.id, sql=sql,
               chart={"type": chart_type} if chart_type else {}, layout={"x": 0, "y": y, "w": 6, "h": 4},
               date_column=body.date_column)
    db.add(w)
    db.flush()
    _refresh_widget(db, t, d, w)
    if w.last_result.get("error") and not body.message_id:
        raise AppError(w.last_result["error"], code="widget_failed", status=400)
    d.updated_at = utcnow()
    return widget_out(w, _accessible_connections(db, t))


@router.patch("/{dash_id}/widgets/{widget_id}")
def update_widget(dash_id: uuid.UUID, widget_id: uuid.UUID, body: WidgetUpdate, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get(db, t, dash_id, edit=True)
    w = get_owned(db, Widget, widget_id, t)
    if w.dashboard_id != d.id:
        raise NotFound("Not found.")
    if body.title:
        w.title = body.title
    if body.date_column is not None:
        w.date_column = body.date_column
    if body.chart_type:
        chart = (w.last_result or {}).get("chart")
        if chart:
            new = retype_chart(chart, body.chart_type)
            w.last_result = {**w.last_result, "chart": new}
            w.chart = {k: v for k, v in new.items() if k != "data"}
        else:
            w.chart = {"type": body.chart_type}
    return widget_out(w, _accessible_connections(db, t))


@router.delete("/{dash_id}/widgets/{widget_id}")
def delete_widget(dash_id: uuid.UUID, widget_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get(db, t, dash_id, edit=True)
    w = get_owned(db, Widget, widget_id, t)
    if w.dashboard_id != d.id:
        raise NotFound("Not found.")
    db.delete(w)
    return {"ok": True}


@router.post("/{dash_id}/refresh")
def refresh(dash_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    d = _get(db, t, dash_id)
    for w in d.widgets:
        _refresh_widget(db, t, d, w)
    return dash_out(d, t, True)


@router.post("/{dash_id}/generate")
def generate(dash_id: uuid.UUID, body: GenerateIn, db: DB, t: TenantContext = require(Perm.DASHBOARDS_CREATE)):
    d = _get(db, t, dash_id, edit=True)
    check_quota(db, t.org, "ai_requests")
    job = jobs.enqueue(db, t.org_id, "generate_dashboard", {"dashboard_id": str(d.id), "prompt": body.prompt,
                                                             "user_id": str(t.user_id), "role": t.role},
                       title=f"Build dashboard: {d.name}", created_by=t.user_id)
    return {"job_id": str(job.id)}


@router.get("/{dash_id}/export", dependencies=[feature_gate("exports")])
def export(dash_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW), format: Literal["json", "csv"] = "json"):
    d = _get(db, t, dash_id)
    audit(db, "dashboard.exported", **t.audit_kwargs(), resource_type="dashboard", resource_id=d.id, details={"format": format})
    allowed = _accessible_connections(db, t)
    widgets = [w for w in d.widgets if w.connection_id in allowed]  # never export data the viewer cannot read
    if format == "csv":
        buf = io.StringIO()
        wr = csv.writer(buf)
        for w in widgets:
            res = w.last_result or {}
            wr.writerow([f"# {w.title}"])
            if res.get("columns"):
                wr.writerow(res["columns"])
                wr.writerows(res["rows"])
            wr.writerow([])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="dashboard-{d.id}.csv"'})
    spec = {"name": d.name, "description": d.description, "date_range": d.date_range,
            "widgets": [{"title": w.title, "sql": w.sql, "chart": w.chart, "layout": w.layout,
                         "result": {k: (w.last_result or {}).get(k) for k in ("columns", "rows")}} for w in widgets]}
    return Response(json.dumps(spec, indent=2, default=str), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="dashboard-{d.id}.json"'})


# ---------------- background generation ----------------

class WidgetPlan(BaseModel):
    title: str
    question: str
    chart: str | None = None


class DashPlan(BaseModel):
    widgets: list[WidgetPlan] = Field(min_length=1, max_length=10)


DASH_PROMPT = """Plan a business dashboard. Return 4-10 widgets, each with a short title, ONE precise analytical question
answerable from the database (a single metric, a trend over time, or a ranking), and a chart suggestion
(kpi, line, bar, pie, table). Start with KPI widgets (single numbers), then trends, then breakdowns."""


@jobs.handler("generate_dashboard")
def generate_dashboard_job(ctx: jobs.JobContext) -> dict:
    from app.ai.orchestrator import build_scope
    from app.db import session_scope
    from app.models import Organization

    dash_id = uuid.UUID(ctx.payload["dashboard_id"])
    with session_scope() as db:
        d = db.get(Dashboard, dash_id)
        org = db.get(Organization, ctx.org_id)
        ensure_enabled(db, org, "dashboards")
        scope = build_scope(db, org, uuid.UUID(ctx.payload["user_id"]), ctx.payload["role"])
        ai = (org.settings or {}).get("ai", {})
        if not d or not scope.connections:
            raise ValueError("No authorized data source is available for this dashboard.")
        conn_id = uuid.UUID(scope.connections[0]["id"])
    gw = get_gateway()
    rctx = RunContext(org_id=ctx.org_id, org_ai_settings=ai, max_model_calls=40, user_id=uuid.UUID(ctx.payload["user_id"]))
    plan = gw.structured(rctx, "smart", DASH_PROMPT, [{"role": "user", "content": ctx.payload["prompt"]}], DashPlan)
    added, failed = 0, []
    for i, wp in enumerate(plan.widgets):
        ctx.check_cancel()
        ctx.progress(10 + int(85 * i / len(plan.widgets)), f"Building: {wp.title}")
        with session_scope() as db:
            conn = db.get(Connection, conn_id)
            out = run_sql_task(db, gw, rctx, conn, wp.question, "Q1")
            if out.status != "ok":
                failed.append(wp.title)
                continue
            chart = build_chart(out.columns, out.rows[:1000], wp.chart or (out.chart or {}).get("type"), wp.title)
            is_kpi = chart["type"] == "kpi"
            w = Widget(org_id=ctx.org_id, dashboard_id=dash_id, title=wp.title, connection_id=conn_id, sql=out.sql,
                       chart={k: v for k, v in chart.items() if k != "data"},
                       layout={"x": (added % 4) * 3 if is_kpi else (added % 2) * 6, "y": 100 + i * 4, "w": 3 if is_kpi else 6, "h": 2 if is_kpi else 4},
                       last_result={"columns": out.columns, "rows": out.rows[:1000], "row_count": out.row_count, "chart": chart},
                       refreshed_at=utcnow())
            db.add(w)
            added += 1
    with session_scope() as db:
        record_usage(db, ctx.org_id, "ai_request", 1, rctx.cost_usd, key=f"dashgen:{ctx.job_id}")
    return {"widgets_added": added, "failed": failed}
