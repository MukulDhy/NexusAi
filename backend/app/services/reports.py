"""AI report generation (background job) and exports.

A report is a set of sections; each section is answered by the same grounded orchestrator
used in chat (so every figure comes from executed queries or cited documents). The executive
summary, risks and recommendations are written only from those grounded section answers.
"""

from __future__ import annotations

import html
import io
import re
import uuid

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.gateway import GatewayError, RunContext, get_gateway
from app.ai.orchestrator import Orchestrator, build_scope
from app.db import session_scope
from app.features import ensure_enabled
from app.observability import current_request_id
from app.models import Membership, Organization, Report, Run, utcnow
from app.services import jobs
from app.services.audit import audit
from app.services.plans import record_usage

REPORT_PLAN = """You plan a business report. Given the request, produce a title and 3-6 sections. Each section has a
title and ONE focused analytical question that can be answered from the company's database and documents
(and public web research only if the request is about markets/competitors). Questions must be specific
(metric, period, breakdown). Return JSON."""

REPORT_SUMMARY = """You write the framing parts of a business report using ONLY the section findings provided (they are already
grounded and cited). Write markdown with these headings exactly: "## Executive summary" (3-5 sentences),
"## Key findings" (bullets), "## Risks", "## Opportunities", "## Recommendations" (actionable bullets),
"## Limitations". Keep the citation labels (like [S1-Q1], [S2-D1]) from the findings next to any figure you repeat.
Do not introduce new numbers. Clearly mark recommendations as suggestions."""


class Section(BaseModel):
    title: str
    question: str


class ReportPlan(BaseModel):
    title: str
    sections: list[Section] = Field(min_length=1, max_length=6)


def _relabel(text: str, prefix: str) -> str:
    return re.sub(r"\[((?:Q|A|D|W)\d+)\]", lambda m: f"[{prefix}-{m.group(1)}]", text)


@jobs.handler("generate_report")
def generate_report(ctx: jobs.JobContext) -> dict:
    report_id = uuid.UUID(ctx.payload["report_id"])
    with session_scope() as db:
        rep = db.get(Report, report_id)
        if not rep:
            return {"skipped": "report deleted"}
        org = db.get(Organization, rep.org_id)
        ensure_enabled(db, org, "reports")
        role = db.scalar(select(Membership.role).where(Membership.org_id == rep.org_id,
                                                       Membership.user_id == rep.created_by)) or "viewer"
        scope = build_scope(db, org, rep.created_by, role, ctx.payload.get("source_ids"))
        run = Run(org_id=rep.org_id, user_id=rep.created_by, kind="report", request_id=current_request_id())
        db.add(run)
        db.flush()
        run_id, prompt, ai, owner_id = run.id, rep.prompt, (org.settings or {}).get("ai", {}), rep.created_by
        rep.status = "generating"
    gw = get_gateway()
    rctx = RunContext(org_id=ctx.org_id, run_id=run_id, org_ai_settings=ai, max_model_calls=80, user_id=owner_id)
    try:
        ctx.progress(5, "Planning report")
        plan = gw.structured(rctx, "report", REPORT_PLAN, [{"role": "user", "content": prompt}], ReportPlan)
        sections, artifacts = [], {"sections": []}
        for i, sec in enumerate(plan.sections, 1):
            ctx.check_cancel()
            ctx.progress(10 + int(70 * (i - 1) / len(plan.sections)), f"Analyzing: {sec.title}")
            res = Orchestrator(scope, rctx, lambda e: None).run(sec.question, [])
            prefix = f"S{i}"
            body = _relabel(res["content"], prefix)
            payload = res["payload"]
            for q in payload.get("sql", []):
                q["id"] = f"{prefix}-{q['id']}"
            for c in payload.get("citations", []):
                c["id"] = f"{prefix}-{c['id']}"
            for w in payload.get("web", []):
                w["id"] = f"{prefix}-{w['id']}"
            charts = "".join(f"\n\n<!-- chart:{q['id']} -->" for q in payload.get("sql", [])
                             if q.get("status") == "ok" and q.get("chart") and q["chart"].get("type") != "table")
            sections.append(f"## {sec.title}\n\n{body}{charts}")
            artifacts["sections"].append({"title": sec.title, "question": sec.question, "status": payload.get("status"),
                                          "sql": payload.get("sql", []), "citations": payload.get("citations", []),
                                          "web": payload.get("web", []), "assumptions": payload.get("assumptions", [])})
        ctx.progress(85, "Writing executive summary")
        findings = "\n\n".join(sections)
        summary = gw.complete(rctx, "report", REPORT_SUMMARY, [{"role": "user", "content": f"Request: {prompt}\n\nFindings:\n{findings}"}],
                              max_tokens=2500).text
        sources = []
        for sec in artifacts["sections"]:
            for c in sec["citations"]:
                sources.append(f"- [{c['id']}] {c['title']}" + (f", p. {c['page']}" if c.get("page") else "") + f" — {c['section']}")
            for q in sec["sql"]:
                if q.get("status") == "ok":
                    sources.append(f"- [{q['id']}] Query on {q['connection_name']}: {q['question']}")
            for w in sec["web"]:
                sources.append(f"- [{w['id']}] {w['title']} — {w['url']} (accessed {w['accessed_at']})")
        content = f"# {plan.title}\n\n_Generated {utcnow().date().isoformat()} by NexusAI from workspace data. Figures are cited to their source._\n\n" \
                  f"{summary}\n\n# Detailed analysis\n\n{findings}\n\n## Sources\n\n" + "\n".join(dict.fromkeys(sources))
        with session_scope() as db:
            rep = db.get(Report, report_id)
            if not rep:
                return {"skipped": "report deleted"}
            rep.title = rep.title or plan.title
            rep.content_md, rep.artifacts, rep.status, rep.updated_at = content, artifacts, "draft", utcnow()
            run = db.get(Run, run_id)
            run.status, run.finished_at = "succeeded", utcnow()
            run.tokens_in, run.tokens_out, run.cost_usd = rctx.tokens_in, rctx.tokens_out, rctx.cost_usd
            record_usage(db, rep.org_id, "report", 1, rctx.cost_usd, key=f"report-run:{run_id}")
            audit(db, "report.generated", org_id=rep.org_id, actor_id=rep.created_by, resource_type="report",
                  resource_id=rep.id, details={"sections": len(plan.sections), "cost_usd": round(rctx.cost_usd, 5)})
        return {"report_id": str(report_id), "sections": len(plan.sections)}
    except (jobs.JobCancelled, GatewayError, Exception) as e:
        with session_scope() as db:
            rep = db.get(Report, report_id)
            if rep:
                rep.status = "failed" if not isinstance(e, jobs.JobCancelled) else "draft"
            run = db.get(Run, run_id)
            if run:
                run.status, run.finished_at, run.error = "failed", utcnow(), str(e)[:300]
        if isinstance(e, GatewayError):
            raise ValueError(str(e)) from None
        raise


# ---------------- exports ----------------


def _md_inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*(?!\*)(.+?)\*", r"<em>\1</em>", s)
    s = re.sub(r"_(.+?)_", r"<em>\1</em>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    return s


def _table_html(q: dict) -> str:
    head = "".join(f"<th>{html.escape(c)}</th>" for c in q["columns"])
    rows = "".join("<tr>" + "".join(f"<td>{html.escape('' if v is None else str(v))}</td>" for v in r) + "</tr>" for r in q["rows"][:50])
    return f'<table><caption>[{html.escape(q["id"])}] {html.escape(q["question"])}</caption><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>'


def to_html(rep: Report) -> str:
    sql_by_id = {q["id"]: q for s in (rep.artifacts or {}).get("sections", []) for q in s.get("sql", [])}
    out, in_list, table_buf = [], False, []
    lines = rep.content_md.splitlines() + [""]
    for line in lines:
        if line.startswith("|"):
            table_buf.append(line)
            continue
        if table_buf:
            rows = [r.strip("|").split("|") for r in table_buf if not re.match(r"^\|?\s*-", r.strip("|").strip())]
            out.append("<table>" + "".join("<tr>" + "".join(f"<td>{_md_inline(c.strip())}</td>" for c in r) + "</tr>" for r in rows) + "</table>")
            table_buf = []
        m = re.match(r"<!-- chart:(.+?) -->", line.strip())
        if m and m.group(1) in sql_by_id:
            out.append(_table_html(sql_by_id[m.group(1)]))
            continue
        if line.startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_md_inline(line[2:])}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        h = re.match(r"^(#{1,4})\s+(.*)", line)
        if h:
            n = len(h.group(1))
            out.append(f"<h{n}>{_md_inline(h.group(2))}</h{n}>")
        elif line.strip():
            out.append(f"<p>{_md_inline(line)}</p>")
    style = ("body{font-family:Inter,Segoe UI,Arial,sans-serif;max-width:860px;margin:40px auto;color:#1f2937;line-height:1.55}"
             "table{border-collapse:collapse;margin:12px 0;font-size:13px;width:100%}td,th{border:1px solid #d1d5db;padding:4px 8px;text-align:left}"
             "caption{text-align:left;font-weight:600;padding:4px 0}h1{font-size:26px}h2{font-size:20px;margin-top:28px}")
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(rep.title)}</title><style>{style}</style></head><body>{''.join(out)}</body></html>"


def to_docx(rep: Report) -> bytes:
    import docx

    d = docx.Document()
    sql_by_id = {q["id"]: q for s in (rep.artifacts or {}).get("sections", []) for q in s.get("sql", [])}
    for line in rep.content_md.splitlines():
        m = re.match(r"<!-- chart:(.+?) -->", line.strip())
        if m and m.group(1) in sql_by_id:
            q = sql_by_id[m.group(1)]
            d.add_paragraph(f"[{q['id']}] {q['question']}").italic = True
            t = d.add_table(rows=1, cols=len(q["columns"]))
            t.style = "Light Grid Accent 1"
            for i, c in enumerate(q["columns"]):
                t.rows[0].cells[i].text = str(c)
            for r in q["rows"][:40]:
                cells = t.add_row().cells
                for i, v in enumerate(r):
                    cells[i].text = "" if v is None else str(v)
            continue
        h = re.match(r"^(#{1,4})\s+(.*)", line)
        clean = re.sub(r"\*\*|__|`", "", line)
        if h:
            d.add_heading(re.sub(r"\*\*|`", "", h.group(2)), level=min(len(h.group(1)), 3))
        elif line.startswith(("- ", "* ")):
            d.add_paragraph(clean[2:], style="List Bullet")
        elif line.strip() and not line.startswith("|"):
            d.add_paragraph(clean)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
