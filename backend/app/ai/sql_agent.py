"""Natural language -> SQL with schema retrieval, policy validation, bounded execution and
bounded repair. Never fabricates results: on failure it returns a structured error."""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.ai import prompts, query_check
from app.ai.charts import build_chart
from app.ai.gateway import Gateway, GatewayError, RunContext
from app.ai.trace import MAX_ROWS
from app.config import get_settings
from app.connectors.base import ConnectorError, build_connector
from app.connectors.policy import validate_for
from app.connectors.sql_safety import SQLPolicyError, ValidatedQuery, allowed_schema_map
from app.models import Connection, SemanticNote
from app.services.connections import latest_snapshot


class ChartHint(BaseModel):
    type: str | None = None


class SQLDraft(BaseModel):
    answerable: bool = True
    reason: str = ""
    sql: str = ""
    assumptions: list[str] = Field(default_factory=list)
    chart: ChartHint = Field(default_factory=ChartHint)


class MongoDraft(BaseModel):
    answerable: bool = True
    reason: str = ""
    query: dict = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    chart: ChartHint = Field(default_factory=ChartHint)


@dataclass
class SQLOutcome:
    id: str
    question: str
    connection_id: str
    connection_name: str
    status: str = "pending"  # ok | error | unanswerable
    sql: str = ""
    assumptions: list[str] = field(default_factory=list)
    conditions: list[str] | None = None  # every filter in the query, read from the query itself; None: not known
    disproves: Callable[[list[str]], list[str]] | None = field(default=None, repr=False)  # which statements about filters are untrue
    error: str = ""
    attempts: int = 0
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    duration_ms: int = 0
    chart: dict | None = None
    tables: list[str] = field(default_factory=list)
    error_code: str = ""  # no_schema | unanswerable | policy_violation | query_error | connector_error | dependency_failed
    uses: list[str] = field(default_factory=list)  # ids of the earlier results this query was written from
    policy_rejections: list[str] = field(default_factory=list)  # policy messages only, never query results

    def to_payload(self, max_rows: int = 200) -> dict:
        return {
            "id": self.id, "question": self.question, "connection_id": self.connection_id,
            "connection_name": self.connection_name, "status": self.status, "sql": self.sql,
            "assumptions": self.assumptions, "error": self.error, "attempts": self.attempts,
            "columns": self.columns, "rows": self.rows[:max_rows], "row_count": self.row_count,
            "truncated": self.truncated or self.row_count > max_rows, "duration_ms": self.duration_ms,
            "chart": self.chart, "tables": self.tables, "uses": self.uses,
        }


_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(s: str) -> set[str]:
    out = set()
    for w in _TOKEN.findall(s.lower()):
        out.add(w)
        if w.endswith("s") and len(w) > 3:
            out.add(w[:-1])
    return out


def select_tables(question: str, tables: list[dict], notes: list[SemanticNote], limit: int = 20) -> list[dict]:
    """Schema retrieval: keep prompts small and focused for large schemas."""
    if len(tables) <= limit:
        return tables
    q = _tokens(question) | {t for n in notes if n.kind == "metric" and n.target.lower() in question.lower()
                             for t in _tokens(n.sql_hint + " " + n.description)}
    scored = []
    for t in tables:
        words = _tokens(t["schema"] + " " + t["name"] + " " + t.get("description", "") + " " +
                        " ".join(c["name"] + " " + c.get("description", "") for c in t["columns"]))
        scored.append((len(q & words) + (3 if _tokens(t["name"]) & q else 0), t))
    scored.sort(key=lambda x: -x[0])
    # Tables the question names always go in; the best other matches follow.
    named = [t for _, t in scored if all(_tokens(w) & q for w in _TOKEN.findall(t["name"].lower()))]
    chosen = (named + [t for s, t in scored if s > 0 and t not in named])[:max(limit * 2 // 3, min(len(named), limit))]
    chosen = chosen or [t for _, t in scored[:limit // 2]]
    core = {(t["schema"], t["name"]) for t in chosen}
    names = set(core)
    for t in chosen:  # add FK neighbours so joins are possible
        for fk in t.get("foreign_keys", []):
            names.add((fk["ref_schema"], fk["ref_table"]))
    for t in tables:
        for fk in t.get("foreign_keys", []):
            if (fk["ref_schema"], fk["ref_table"]) in core:
                names.add((t["schema"], t["name"]))
    # If there are too many, neighbours are dropped, never the matches themselves.
    picked = sorted((t for t in tables if (t["schema"], t["name"]) in names), key=lambda t: (t["schema"], t["name"]) not in core)
    return picked[:limit * 2]


def render_schema(tables: list[dict], schema_map: dict, notes: list[SemanticNote], statuses: dict | None = None) -> str:
    desc = {n.target: n.description for n in notes if n.kind in ("table", "column")}
    lines = []
    for t in tables:
        fq = f"{t['schema']}.{t['name']}"
        allowed_cols = schema_map.get(t["schema"], {}).get(t["name"])
        if not allowed_cols:
            continue
        tdesc = desc.get(fq) or t.get("description") or ""
        lines.append(f"TABLE {fq}" + (f"  -- {tdesc}" if tdesc else "") +
                     (f"  (~{t['row_estimate']} rows)" if t.get("row_estimate") else ""))
        for c in t["columns"]:
            if c["name"] not in allowed_cols:
                continue
            cdesc = desc.get(f"{fq}.{c['name']}") or c.get("description") or ""
            col = (t["schema"], t["name"], c["name"])
            if statuses and col in statuses and (values := query_check.values_note(c["name"], statuses[col])):
                cdesc = f"{cdesc} ({values})" if cdesc else values
            pk = " PK" if c.get("pk") else ""
            lines.append(f"  {c['name']} {c['type']}{pk}" + (f"  -- {cdesc}" if cdesc else ""))
        for fk in t.get("foreign_keys", []):
            lines.append(f"  FK ({', '.join(fk['columns'])}) -> {fk['ref_schema']}.{fk['ref_table']}({', '.join(fk['ref_columns'])})")
    return "\n".join(lines)


def render_glossary(notes: list[SemanticNote]) -> str:
    metrics = [n for n in notes if n.kind == "metric"]
    if not metrics:
        return "(none defined)"
    return "\n".join(f"- {n.target}: {n.description}" + (f" SQL hint: {n.sql_hint}" if n.sql_hint else "") for n in metrics)


def _checker(conn: Connection, connector, snap, tables: list[dict], schema_map: dict) -> query_check.QueryChecker:
    """Reads the status values of the tables in the prompt. Every query it runs passes the same policy check as any other."""
    every_table = snap.schema["tables"]
    rows = {(t["schema"], t["name"]): t.get("row_estimate") for t in every_table}
    mongo = connector.query_language == "mongo"

    def run(query: str, max_rows: int) -> list[list]:
        vq = validate_for(conn, query, every_table, max_rows=max_rows)
        return connector.execute(vq.sql, max_rows=max_rows, timeout_ms=query_check.PROBE_TIMEOUT_MS).rows

    def values(col: query_check.Column) -> list:
        query = query_check.values_query(col, connector.query_language, connector.dialect, rows.get(col[:2]))
        return [r[0] for r in run(query, query_check.MAX_VALUES + 1) if r]

    source = f"{conn.id}:{snap.id}:{json.dumps(conn.config, sort_keys=True, default=str)}"
    statuses = query_check.load_status_values(source, query_check.status_columns(tables, schema_map), values)
    return query_check.QueryChecker(every_table, schema_map, statuses, mongo=mongo, dialect=connector.dialect,
                                    count=lambda q: int(run(q, 1)[0][0]))


def run_sql_task(
    db: Session, gw: Gateway, ctx: RunContext, conn: Connection, question: str, task_id: str,
    history: list[dict] | None = None, context: str = "",
) -> SQLOutcome:
    s = get_settings()
    out = SQLOutcome(id=task_id, question=question, connection_id=str(conn.id), connection_name=conn.name)
    snap = latest_snapshot(db, conn.id)
    if not snap:
        out.status, out.error, out.error_code = "error", "This data source has no schema yet. Refresh its metadata first.", "no_schema"
        return out
    schema_map = allowed_schema_map(snap.schema["tables"], conn.allowed)
    notes = db.scalars(select(SemanticNote).where(
        SemanticNote.org_id == conn.org_id,
        or_(SemanticNote.connection_id == conn.id, SemanticNote.connection_id.is_(None)))).all()
    tables = select_tables(f"{question} {context}", snap.schema["tables"], notes)
    connector = build_connector(conn)
    mongo = connector.query_language == "mongo"
    checker = _checker(conn, connector, snap, tables, schema_map)
    schema_text = render_schema(tables, schema_map, notes, checker.statuses)
    if mongo:
        system = prompts.MONGO.format(today=dt.date.today().isoformat(), schema=schema_text, glossary=render_glossary(notes),
                                      record_rules=prompts.RECORD_RULES)
        draft_model, prompt_version = MongoDraft, prompts.MONGO_V
    else:
        dialect_name, dialect_rules = prompts.SQL_DIALECTS[connector.dialect]
        system = prompts.SQL.format(
            today=dt.date.today().isoformat(), schema=schema_text, glossary=render_glossary(notes),
            dialect_name=dialect_name, dialect_rules=dialect_rules, record_rules=prompts.RECORD_RULES,
        )
        draft_model, prompt_version = SQLDraft, prompts.SQL_V
    msgs = []
    for h in (history or [])[-4:]:
        msgs.append(h)
    msgs.append({"role": "user", "content": f"{context}Question: {question}"})
    max_attempts = 1 + s.sql_repair_attempts
    draft = None
    reviewed = False
    nothing_found: SQLOutcome | None = None  # kept while a second query looks for the value in the right column

    def written(d) -> str:
        return json.dumps(d.query) if mongo else d.sql.strip().rstrip(";")

    def first_value(query: str):
        vq = validate_for(conn, query, snap.schema["tables"], max_rows=1)
        rows = connector.execute(vq.sql, max_rows=1, timeout_ms=query_check.PROBE_TIMEOUT_MS).rows
        return rows[0][0] if rows and rows[0] else None

    def permitted(text: str) -> ValidatedQuery:
        vq = validate_for(conn, text, snap.schema["tables"], max_rows=s.sql_max_rows)
        if wrong := checker.wrong_joins(vq.original):  # it would run and return a plausible, wrong number
            raise ConnectorError(" ".join(wrong), sql_error=True)
        if attempt < max_attempts and (too_high := checker.inflated_totals(vq.original)):  # the last try runs, and the answer says so
            raise ConnectorError(" ".join(too_high), sql_error=True)
        whole_day = checker.include_last_day(vq.original)
        return validate_for(conn, whole_day, snap.schema["tables"], max_rows=s.sql_max_rows) if whole_day else vq

    def review(d, vq: ValidatedQuery):
        """Let the model correct a query that would run but looks wrong. The first version stays if that gives nothing usable."""
        problems = checker.problems(vq.original, question, d.assumptions)
        if not problems:
            return d, vq
        request = prompts.SQL_REVIEW.format(problems="\n".join(f"- {p}" for p in problems), question=question)
        try:
            better = gw.structured(ctx, "sql", system, msgs + [{"role": "assistant", "content": d.model_dump_json()},
                                                               {"role": "user", "content": request}], draft_model, prompt_version=prompt_version)
            result = (better, permitted(written(better))) if better.answerable else (d, vq)
        except (GatewayError, SQLPolicyError, ConnectorError) as e:
            ctx.trace.add("step", f"{task_id}: the corrected query was not usable, keeping the first one", response={"reason": str(e)}, status="error")
            return d, vq
        ctx.trace.add("step", f"{task_id}: query checked before running", {"problems": problems, "before": vq.original}, {"after": result[1].original})
        return result

    for attempt in range(1, max_attempts + 1):
        ctx.check_cancel()
        out.attempts = attempt
        draft = gw.structured(ctx, "sql", system, msgs, draft_model, prompt_version=prompt_version)
        if not draft.answerable and attempt == 1 and max_attempts > 1:
            # Smaller models give up over a column in the question that does not exist, or a join they missed.
            ctx.trace.add("step", f"{task_id}: the model said it cannot answer, asking it to look again", response={"reason": draft.reason}, status="error")
            msgs = msgs + [{"role": "assistant", "content": draft.model_dump_json()},
                           {"role": "user", "content": prompts.SQL_SECOND_LOOK.format(question=question)}]
            continue
        if not draft.answerable and nothing_found:
            return nothing_found
        if not draft.answerable:
            out.status, out.error, out.assumptions = "unanswerable", draft.reason or "The data source cannot answer this.", draft.assumptions
            out.error_code = "unanswerable"
            return out
        out.sql = written(draft)
        out.assumptions = draft.assumptions
        sent = None  # the statement after the policy check, once it passed
        tid = ctx.trace.start("sql", f"{task_id} → {conn.name}" + (f" (attempt {attempt})" if attempt > 1 else ""), {
            "question": question, "database": conn.name, "engine": conn.kind, "generated": out.sql, "timeout_ms": s.sql_statement_timeout_ms})
        try:
            vq = permitted(out.sql)
            if not reviewed:
                reviewed = True
                draft, vq = review(draft, vq)
            sent = vq.sql
            out.sql, out.tables = vq.original, vq.tables
            res = connector.execute(vq.sql, max_rows=s.sql_max_rows, timeout_ms=s.sql_statement_timeout_ms)
        except SQLPolicyError as e:
            err = f"Policy violation: {e}"
            ctx.trace.end(tid, {"error": err, "sent_to_database": False}, "blocked")
            out.error_code = "policy_violation"
            out.policy_rejections.append(str(e)[:200])
        except ConnectorError as e:
            ctx.trace.end(tid, {"executed": sent, "error": str(e)}, "error")
            if not e.sql_error:
                out.status, out.error, out.error_code = "error", str(e), "connector_error"
                return out
            err = str(e)
            out.error_code = "query_error"
        else:
            out.status, out.columns, out.rows, out.error_code = "ok", res.columns, res.rows, ""
            out.assumptions, out.conditions = checker.describe(vq.original, draft.assumptions)
            out.disproves = lambda claims, ran=vq.original: checker.disproved(ran, claims)
            out.row_count, out.truncated, out.duration_ms = res.row_count, res.truncated, res.duration_ms
            ctx.trace.end(tid, {"executed": sent, "tables": out.tables, "row_count": res.row_count, "database_ms": res.duration_ms,
                                "columns": res.columns, "rows": res.rows[:MAX_ROWS]})
            out.chart = build_chart(res.columns, res.rows, draft.chart.type if draft.chart else None, question)
            if any(v not in (None, 0) for r in res.rows for v in r) or nothing_found or attempt == max_attempts:
                return out
            if not (places := checker.stored_elsewhere(vq.original, first_value)):
                return out
            nothing_found = replace(out)
            err = "No record matched. " + "; ".join(places) + ". Filter on that column and value instead, joining its table if needed."
            ctx.trace.add("step", f"{task_id}: nothing matched, but the value exists in another column", response={"found": places})
        out.error = err
        msgs = msgs + [
            {"role": "assistant", "content": draft.model_dump_json()},
            {"role": "user", "content": prompts.SQL_REPAIR.format(sql=out.sql, error=err)},
        ]
    if nothing_found:
        return nothing_found
    out.status = "error"
    out.error = f"The query could not be completed after {max_attempts} attempts. Last error: {out.error}"
    return out


def execute_saved_sql(conn: Connection, db: Session, sql: str) -> dict:
    """Re-run a saved query (dashboards, reports) through the same policy gate."""
    s = get_settings()
    snap = latest_snapshot(db, conn.id)
    if not snap:
        raise ConnectorError("The data source has no schema yet.")
    vq = validate_for(conn, sql, snap.schema["tables"], max_rows=s.sql_max_rows)
    t0 = time.perf_counter()
    res = build_connector(conn).execute(vq.sql, max_rows=s.sql_max_rows, timeout_ms=s.sql_statement_timeout_ms)
    d = res.to_dict()
    d["sql"] = vq.sql  # the policy-rewritten statement that actually ran
    d["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    return d


def new_task_id(prefix: str, n: int) -> str:
    return f"{prefix}{n}"


_ = uuid  # keep import for type hints in callers
