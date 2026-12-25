"""What the user meant, before anything is queried.

The planner sees a compact catalogue of what the caller may read (tables, columns, metrics, document
titles) and returns a brief: goal, metric, period, filters. Code, not the model, turns "no period given"
into this year to date, so the default is always the same and always shown to the user.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.connectors.sql_safety import allowed_schema_map
from app.models import Connection, Document, SemanticNote
from app.security.rbac import role_can_access_source
from app.services.connections import latest_snapshot

CATALOG_CHARS = 20_000  # shared by all databases in one planner prompt


class Period(BaseModel):
    mode: Literal["stated", "default", "none"] = Field(
        default="none", description="stated: the user gave a period. default: time matters but none was given. none: time does not apply.")
    label: str = Field(default="", description="Short name, e.g. 'Q3 2026'")
    start: str | None = Field(default=None, description="YYYY-MM-DD, first day, for stated periods")
    end: str | None = Field(default=None, description="YYYY-MM-DD, last day included, for stated periods")


class Brief(BaseModel):
    goal: str = Field(default="", description="One plain sentence: what the user wants to know")
    metric: str = Field(default="", description="The measure and how it is calculated")
    breakdown: str = Field(default="", description="What the result is split or ranked by, if anything")
    filters: list[str] = Field(default_factory=list)
    period: Period = Field(default_factory=Period)
    assumptions: list[str] = Field(default_factory=list, description="Choices you made that the user did not state")
    alternatives: list[str] = Field(default_factory=list, description="Up to 3 full questions for other likely meanings")
    breakdowns: list[str] = Field(default_factory=list, description="Up to 6 other splits this data supports, e.g. 'region'")


def _date(s: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def resolve_period(p: Period, today: dt.date) -> dict | None:
    """Concrete dates for a period; "default" is always 1 January to today."""
    if p.mode == "none":
        return None
    if p.mode == "default":
        return {"mode": "default", "label": "This year to date", "start": today.replace(month=1, day=1).isoformat(),
                "end": today.isoformat()}
    start, end = _date(p.start), _date(p.end)
    if start and end and start > end:
        start, end = end, start
    if not (start or end or p.label):
        return None
    return {"mode": "stated", "label": p.label[:80], "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None}


def to_payload(b: Brief, today: dt.date, sources: list[str]) -> dict:
    def short(items: list[str], n: int, size: int = 200) -> list[str]:
        return list(dict.fromkeys(i.strip()[:size] for i in items if i and i.strip()))[:n]

    period = resolve_period(b.period, today)
    assumptions = short(b.assumptions, 5)
    if period and period["mode"] == "default":
        assumptions.insert(0, f"No period was given, so this covers the current year to date ({period['start']} to {period['end']})")
    return {"goal": b.goal.strip()[:300], "metric": b.metric.strip()[:200], "breakdown": b.breakdown.strip()[:120],
            "filters": short(b.filters, 6), "period": period, "assumptions": assumptions,
            "alternatives": short(b.alternatives, 3), "breakdowns": short(b.breakdowns, 6, 60), "sources": short(sources, 10)}


def describe(b: dict) -> str:
    """One line for prompts and for the history of later turns."""
    p = b.get("period")
    if p and p.get("applied") is False:
        p = None
    span = f"{p['label']} ({p['start'] or '?'} to {p['end'] or '?'})" if p else ""
    parts = [("Goal", b.get("goal")), ("Metric", b.get("metric")), ("Split by", b.get("breakdown")), ("Period", span),
             ("Filters", ", ".join(b.get("filters") or []))]
    return "; ".join(f"{k}: {v}" for k, v in parts if v)


def mentions_period(query: str, period: dict) -> bool:
    """Whether a query refers to the period's dates at all. A cheap check that catches a filter left out, not a wrong one."""
    years = {p[:4] for p in (period["start"], period["end"]) if p}
    return any(y in query for y in years) or bool(
        re.search(r"current_date|current_timestamp|localtimestamp|\b(now|curdate|getdate|sysdatetime|sysdate)\s*\(|\$\$NOW", query, re.I))


def default_period_note(b: dict | None) -> str:
    """Added to each database task when the period was defaulted, so the query uses exactly these dates."""
    p = (b or {}).get("period")
    if not p or p["mode"] != "default":
        return ""
    return (f"\nReporting period: {p['start']} to {p['end']}, both days included. Apply it to the date of the activity being "
            "measured. If this question has no such date, ignore it and say so in assumptions.")


# ---------------- catalogue ----------------


def permitted_tables(db: Session, conn: Connection) -> list[dict]:
    """[{name, columns, rows}] limited to the tables and columns the workspace included."""
    snap = latest_snapshot(db, conn.id)
    if not snap:
        return []
    allowed = allowed_schema_map(snap.schema["tables"], conn.allowed)
    out = []
    for t in snap.schema["tables"]:
        cols = allowed.get(t["schema"], {}).get(t["name"])
        if cols:
            out.append({"name": f"{t['schema']}.{t['name']}", "columns": list(cols), "rows": t.get("row_estimate")})
    return out


def catalog(db: Session, conn: Connection, budget: int) -> str:
    tables = permitted_tables(db, conn)
    if not tables:
        return "  (schema not read yet)"
    full = "\n".join(f"  {t['name']}({', '.join(t['columns'][:25])})" for t in tables)
    names = "  Tables: " + ", ".join(t["name"] for t in tables)
    text = full if len(full) <= budget else names[:budget]
    metrics = db.scalars(select(SemanticNote.target).where(
        SemanticNote.org_id == conn.org_id, SemanticNote.kind == "metric",
        or_(SemanticNote.connection_id == conn.id, SemanticNote.connection_id.is_(None))).limit(30)).all()
    return text + (f"\n  Defined metrics: {', '.join(metrics)}" if metrics else "")


def document_titles(db: Session, org_id, role: str, limit: int = 40) -> list[str]:
    docs = db.scalars(select(Document).where(Document.org_id == org_id, Document.is_current, Document.status == "indexed")
                      .order_by(Document.created_at.desc()).limit(200)).all()
    return [d.title[:100] for d in docs if role_can_access_source(role, d.access_roles)][:limit]
