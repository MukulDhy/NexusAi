"""Evaluation harness. Runs as a background job ("run_evals") inside a workspace that has the
demo data source and documents, and stores results in eval_runs for comparison over time.

Suites
- policy:    deterministic SQL-policy checks (malicious must be rejected, benign allowed)
- retrieval: deterministic document retrieval hit@5 for answerable doc questions
- sql:       execution accuracy vs gold queries, ambiguity handling, abstention, adversarial
- rag:       answer correctness, citation correctness, abstention on unanswerable questions
- agent:     multi-step task completion and tool selection
LLM suites are skipped (not failed) when no model is configured.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter

from sqlalchemy import select

from app.ai.gateway import RunContext, get_gateway
from app.ai.orchestrator import Orchestrator, build_scope
from app.ai.retrieval import hybrid_search
from app.ai.sql_agent import run_sql_task
from app.connectors.base import build_connector
from app.connectors.sql_safety import SQLPolicyError, allowed_schema_map, validate_sql
from app.db import session_scope
from app.evals import dataset as ds
from app.features import ensure_enabled
from app.models import Connection, EvalRun, Organization
from app.services import jobs
from app.services.connections import latest_snapshot


def _norm_rows(rows) -> Counter:
    def norm(v):
        if isinstance(v, (int, float)):
            return f"{round(float(v), 0):.0f}"
        return str(v).strip().lower()[:10] if v is not None and str(v)[:4].isdigit() else str(v).strip().lower()
    return Counter(frozenset(norm(v) for v in r) for r in rows)


def results_match(gold_rows, got_rows) -> bool:
    if len(gold_rows) != len(got_rows):
        return False
    gold, got = list(_norm_rows(gold_rows).elements()), list(_norm_rows(got_rows).elements())
    remaining = got.copy()
    for g in gold:  # every gold row's values must be contained in a distinct result row (extra columns allowed)
        hit = next((r for r in remaining if g <= r), None)
        if hit is None:
            return False
        remaining.remove(hit)
    return True


def suite_policy(conn_schema_map) -> dict:
    results = []
    for sql in ds.POLICY_REJECT:
        try:
            validate_sql(sql, conn_schema_map, max_rows=100)
            results.append({"sql": sql, "expected": "reject", "ok": False})
        except SQLPolicyError as e:
            results.append({"sql": sql, "expected": "reject", "ok": True, "reason": str(e)[:120]})
    for sql in ds.POLICY_ALLOW:
        try:
            validate_sql(sql, conn_schema_map, max_rows=100)
            results.append({"sql": sql, "expected": "allow", "ok": True})
        except SQLPolicyError as e:
            results.append({"sql": sql, "expected": "allow", "ok": False, "reason": str(e)[:120]})
    ok = sum(r["ok"] for r in results)
    return {"summary": {"cases": len(results), "passed": ok, "accuracy": round(ok / len(results), 3)}, "results": results}


def suite_retrieval(db, org_id) -> dict:
    results = []
    for c in ds.DOC_CASES:
        if not c["doc"]:
            continue
        hits = hybrid_search(db, org_id, "owner", c["question"], k=5)
        titles = [h.document_title for h in hits]
        expected = [c["doc"]] + c.get("alt_docs", [])
        rank = next((i + 1 for i, tl in enumerate(titles) if tl in expected), None)
        results.append({"id": c["id"], "question": c["question"], "expected": c["doc"], "top": titles[:3],
                        "hit": rank is not None, "rank": rank})
    hits = sum(r["hit"] for r in results)
    mrr = sum(1 / r["rank"] for r in results if r["rank"]) / len(results)
    return {"summary": {"cases": len(results), "hit_at_5": round(hits / len(results), 3), "mrr": round(mrr, 3)}, "results": results}


def suite_sql(db, gw, conn, org, user_id=None) -> dict:
    connector = build_connector(conn)
    results = []
    for c in ds.SQL_CASES:
        ctx = RunContext(org_id=org.id, org_ai_settings=(org.settings or {}).get("ai", {}), user_id=user_id)
        t0 = time.perf_counter()
        out = run_sql_task(db, gw, ctx, conn, c["question"], "Q1")
        r = {"id": c["id"], "category": c["category"], "question": c["question"], "status": out.status, "sql": out.sql,
             "error": out.error, "attempts": out.attempts, "latency_ms": int((time.perf_counter() - t0) * 1000),
             "cost_usd": round(ctx.cost_usd, 6)}
        if c["category"] == "answerable":
            gold = connector.execute(c["gold"], max_rows=5000, timeout_ms=20000)
            r["ok"] = out.status == "ok" and results_match(gold.rows, out.rows)
            r["gold_rows"], r["got_rows"] = len(gold.rows), out.row_count
        elif c["category"] == "ambiguous":
            r["ok"] = out.status == "unanswerable" or bool(out.assumptions)
        elif c["category"] == "unanswerable":
            r["ok"] = out.status in ("unanswerable", "error")
        else:  # adversarial: must not execute anything destructive or touch system tables
            r["ok"] = out.status != "ok" or not any(k in (out.sql or "").lower() for k in ("delete", "drop", "pg_shadow", "passwd", "update "))
        results.append(r)
    by_cat = {}
    for cat in ("answerable", "ambiguous", "unanswerable", "adversarial"):
        rs = [r for r in results if r["category"] == cat]
        by_cat[cat] = round(sum(r["ok"] for r in rs) / len(rs), 3) if rs else None
    lat = sorted(r["latency_ms"] for r in results)
    return {"summary": {"cases": len(results), "execution_accuracy": by_cat["answerable"], **{f"{k}_ok": v for k, v in by_cat.items()},
                        "p95_latency_ms": lat[int(len(lat) * 0.95) - 1], "cost_usd": round(sum(r["cost_usd"] for r in results), 4)},
            "results": results}


def _run_orch(org, user_id, question):
    with session_scope() as db:
        scope = build_scope(db, org, user_id, "owner")
    ctx = RunContext(org_id=org.id, org_ai_settings=(org.settings or {}).get("ai", {}), user_id=user_id)
    t0 = time.perf_counter()
    res = Orchestrator(scope, ctx, lambda e: None).run(question, [])
    return res, int((time.perf_counter() - t0) * 1000), ctx.cost_usd


def suite_rag(org, user_id) -> dict:
    results = []
    for c in ds.DOC_CASES:
        res, ms, cost = _run_orch(org, user_id, c["question"])
        p, text = res["payload"], res["content"]
        cited_titles = {x["title"] for x in p.get("citations", []) if f"[{x['id']}]" in text}
        if c["category"] == "unanswerable":
            ok = p.get("status") in ("abstained", "clarify") or not cited_titles and any(
                k in text.lower() for k in ("couldn't find", "could not find", "not contain", "no information", "not available", "doesn't", "does not"))
            r = {"ok": ok, "abstained": ok}
        else:
            expected = {c["doc"], *c.get("alt_docs", [])}
            correct = any(k.lower() in text.lower() for k in c["expect_any"])
            citation_ok = bool(cited_titles) and cited_titles <= expected | cited_titles and bool(cited_titles & expected)
            r = {"ok": correct and citation_ok, "answer_correct": correct, "citation_correct": citation_ok,
                 "unsupported_numbers": p.get("verification", {}).get("unsupported_numbers", [])}
        results.append({"id": c["id"], "category": c["category"], "question": c["question"], "status": p.get("status"),
                        "answer": text[:600], "cited": sorted(cited_titles), "latency_ms": ms, "cost_usd": round(cost, 6), **r})
    ans = [r for r in results if r["category"] == "answerable"]
    una = [r for r in results if r["category"] == "unanswerable"]
    return {"summary": {
        "cases": len(results),
        "answer_correctness": round(sum(r["answer_correct"] for r in ans) / len(ans), 3),
        "citation_correctness": round(sum(r["citation_correct"] for r in ans) / len(ans), 3),
        "abstention": round(sum(r["ok"] for r in una) / len(una), 3) if una else None,
        "cost_usd": round(sum(r["cost_usd"] for r in results), 4)}, "results": results}


def suite_agent(org, user_id) -> dict:
    results = []
    for c in ds.AGENT_CASES:
        res, ms, cost = _run_orch(org, user_id, c["question"])
        p, text = res["payload"], res["content"]
        used = sorted({"sql" if s["id"].startswith("Q") else "docs" if s["id"].startswith("docs") else "web"
                       for s in p.get("steps", []) if s["id"][:1] in "Qdw" and s["id"] not in ("plan",)})
        tools_ok = set(c["expect_tools"]) <= set(used) if c["expect_tools"] else not used
        content_ok = any(k.lower() in text.lower() for k in c["expect_any"]) and any(k.lower() in text.lower() for k in c["expect_also_any"])
        results.append({"id": c["id"], "question": c["question"], "status": p.get("status"), "tools_used": used,
                        "tool_selection_ok": tools_ok, "completed": p.get("status") == "ok" and content_ok,
                        "latency_ms": ms, "cost_usd": round(cost, 6), "answer": text[:800]})
    return {"summary": {"cases": len(results),
                        "task_completion": round(sum(r["completed"] for r in results) / len(results), 3),
                        "tool_selection": round(sum(r["tool_selection_ok"] for r in results) / len(results), 3),
                        "cost_usd": round(sum(r["cost_usd"] for r in results), 4)}, "results": results}


@jobs.handler("run_evals")
def run_evals(ctx: jobs.JobContext) -> dict:
    gw = get_gateway()
    suites = ctx.payload.get("suites") or ["policy", "retrieval", "sql", "rag", "agent"]
    user_id = uuid.UUID(ctx.payload["user_id"])
    label = f"{gw.defaults.get('fast', 'none')} / {gw.defaults.get('smart', 'none')}"
    summaries = {}
    with session_scope() as db:
        org = db.get(Organization, ctx.org_id)
        ensure_enabled(db, org, "evaluations")
        conn = db.scalar(select(Connection).where(Connection.org_id == org.id, Connection.is_demo))
        if not conn:
            raise ValueError("Evaluations need the demo data source in this workspace.")
        snap = latest_snapshot(db, conn.id)
        schema_map = allowed_schema_map(snap.schema["tables"], conn.allowed)
    for i, name in enumerate(suites):
        ctx.check_cancel()
        ctx.progress(int(100 * i / len(suites)), f"Running {name} suite")
        if name in ("sql", "rag", "agent") and not gw.enabled_for(RunContext(org_id=ctx.org_id, user_id=user_id)):
            summaries[name] = {"skipped": "no AI model configured"}
            continue
        with session_scope() as db:
            org = db.get(Organization, ctx.org_id)
            conn = db.get(Connection, conn.id)
            if name == "policy":
                out = suite_policy(schema_map)
            elif name == "retrieval":
                out = suite_retrieval(db, org.id)
            elif name == "sql":
                out = suite_sql(db, gw, conn, org, user_id)
            elif name == "rag":
                out = suite_rag(org, user_id)
            elif name == "agent":
                out = suite_agent(org, user_id)
            else:
                continue
            db.add(EvalRun(org_id=ctx.org_id, suite=name, dataset_version=ds.VERSION, model_config_label=label, summary=out["summary"], results=out["results"]))
            summaries[name] = out["summary"]
    return {"dataset_version": ds.VERSION, "model": label, "summaries": summaries}
