"""Deterministic fake LLM used by tests. It follows the same contracts as real providers
(text or JSON per prompt type) so the orchestration, validation and safety code paths are
exercised end to end without network access or API keys."""

import json
import re

from app.ai.gateway import LLMResult

SQL_RULES = [
    (r"revenue.*(month|monthly)|monthly revenue",
     "SELECT date_trunc('month', o.order_date)::date AS month, ROUND(SUM(oi.quantity*oi.unit_price-oi.discount),2) AS revenue "
     "FROM orders o JOIN order_items oi ON oi.order_id=o.order_id WHERE o.status='completed' GROUP BY 1 ORDER BY 1"),
    (r"revenue", "SELECT ROUND(SUM(oi.quantity*oi.unit_price-oi.discount),2) AS revenue FROM orders o "
                 "JOIN order_items oi ON oi.order_id=o.order_id WHERE o.status='completed'"),
    (r"category", "SELECT c.name AS category, COUNT(*) AS products FROM products p JOIN categories c ON c.category_id=p.category_id GROUP BY c.name"),
    (r"rarest status", "SELECT status, COUNT(*) AS n FROM orders GROUP BY status ORDER BY n LIMIT 1"),
    (r"no matches", "SELECT order_id, status FROM orders WHERE status = 'no_such_status'"),
    (r"broken", "SELECT no_such_column FROM orders"),
    (r"headcount|employee", None),
]


class RuleProvider:
    name = "fake"

    def __init__(self):
        self.calls = []

    def complete(self, model, system, messages, *, max_tokens, effort, json_mode, on_text, cancel):
        user = messages[-1]["content"]
        self.calls.append((system[:40], user[:80]))
        text = self._respond(system, user, messages)
        if on_text:
            for i in range(0, len(text), 20):
                on_text(text[i:i + 20])
        return LLMResult(text=text, provider=self.name, model=model, tokens_in=len(system + user) // 4,
                         tokens_out=len(text) // 4, latency_ms=1)

    def _respond(self, system, user, messages):
        if "planning component" in system:
            return json.dumps(self._plan(user))
        if "design the visual part" in system:
            return json.dumps({"blocks": self.ui_blocks(user)})
        if "single PostgreSQL SELECT" in system:
            if "previous query failed" in user.lower():
                return json.dumps({"answerable": True, "sql": "SELECT COUNT(*) AS orders FROM orders", "assumptions": ["repaired"]})
            q = user.lower()
            if "status found by" in q:  # without the earlier result it guesses, like a real model did
                known = re.search(r"^status \| n\n(\w+) \|", q, re.M)
                return json.dumps({"answerable": True, "sql": f"SELECT COUNT(*) AS orders FROM orders WHERE status = '{known[1] if known else 'guess'}'"})
            for pat, sql in SQL_RULES:
                if re.search(pat, q):
                    if sql is None:
                        return json.dumps({"answerable": False, "reason": "No such table in the schema."})
                    period = re.search(r"reporting period: (\S+) to (\S+),", q)
                    if period and "unfiltered" not in q:
                        sql = sql.replace("o.status='completed'", f"o.status='completed' AND o.order_date::date BETWEEN '{period[1]}' AND '{period[2]}'")
                    return json.dumps({"answerable": True, "sql": sql, "assumptions": ["Completed orders only"],
                                       "chart": {"type": None}})
            return json.dumps({"answerable": True, "sql": "SELECT COUNT(*) AS orders FROM orders", "assumptions": []})
        if "judge whether retrieved passages" in system:
            q = re.search(r"Question: (.*)", user).group(1).lower()
            words = {w for w in re.findall(r"[a-z]{4,}", q)} - {"what", "does", "have", "with", "from", "that", "this", "policy"}
            ids = []
            for m in re.finditer(r"\[(\d+)\] \((.*?)\)\n(.*?)(?=\n\n\[\d+\]|\Z)", user, re.S):
                passage = m.group(3).lower()
                if sum(1 for w in words if w in passage) >= 2:
                    ids.append(m.group(1))
            return json.dumps({"relevant_ids": ids})
        if "Rewrite the question" in system:
            return json.dumps({"query": user})
        if "careful business analyst" in system:
            labels = re.findall(r"^\[((?:Q|A|D|W)\d+)\]", user, re.M)
            ok = [l for l in labels if not re.search(rf"^\[{l}\] FAILED", user, re.M)]
            return "Here is what the evidence shows " + " ".join(f"[{l}]" for l in ok) + ". Plus a bogus citation [D99]."
        if "follow-up questions" in system:
            return json.dumps({"suggestions": ["Show by month", "Compare with last year", "Top products"]})
        if "Write a 3-6 word title" in system:
            return json.dumps({"title": "Test conversation"})
        if "plan a business report" in system.lower():
            return json.dumps({"title": "Test Report", "sections": [{"title": "Revenue", "question": "What is total revenue?"},
                                                                    {"title": "Refunds", "question": "What is the refund policy for electronics?"}]})
        if "framing parts of a business report" in system:
            return "## Executive summary\nRevenue is shown [S1-Q1].\n\n## Recommendations\n- Keep going."
        if "Plan a business dashboard" in system:
            return json.dumps({"widgets": [{"title": "Revenue", "question": "total revenue", "chart": "kpi"},
                                           {"title": "Monthly revenue", "question": "monthly revenue", "chart": "line"}]})
        return "Hello! I can answer questions about your data and documents."

    def ui_blocks(self, user):
        req = user.split("User request:")[-1].split("Text answer already shown:")[0].lower()
        if "flowchart" in req:
            return [{"type": "diagram", "title": "Flow", "code": "```mermaid\nflowchart TD\nA[\"Start\"] --> B[\"Stop\"]\nclick A \"http://x\"\n```"}]
        if re.search(r"\brent\b", req):
            return [{"type": "chart", "title": "Budget", "chart": "pie", "x": "item", "y": ["amount"],
                     "columns": ["item", "amount"], "rows": [["Rent", 1200], ["Food", 450]]},
                    {"type": "nonsense"}]
        return [{"type": "chart", "title": "Products", "chart": "pie", "source": "Q1", "x": "category", "y": ["products"]},
                {"type": "chart", "title": "Made up", "chart": "bar", "x": "a", "y": ["b"], "columns": ["a", "b"], "rows": [["z", 987654]]}]

    def _plan(self, user):
        msg = user.split("Latest user message:")[-1].strip().lower()
        if "market trend" in msg:  # a real planner may call this general knowledge even when it could search the web
            return {"intent": "general", "tasks": []}
        if re.search(r"flowchart|\brent\b", msg):
            return {"intent": "general", "tasks": [], "visual": True}
        conn = re.search(r"id=([0-9a-f-]{36})", user)
        if "bus route" in msg:  # misbehaves on purpose: says "none" but still plans a substitute query
            return {"intent": "data", "coverage": "none", "missing": ["bus routes"], "visual": "chart" in msg,
                    "tasks": [{"tool": "sql", "question": "revenue", "connection_id": conn.group(1)}],
                    "brief": {"goal": "Find the latest bus route", "period": {"mode": "default"}, "assumptions": ["No bus data"],
                              "alternatives": ["What is our monthly revenue?"]}}
        if "industry average" in msg:
            return {"intent": "data", "coverage": "partial", "missing": ["the industry average"],
                    "tasks": [{"tool": "sql", "question": "revenue", "connection_id": conn.group(1)}],
                    "brief": {"goal": "Compare revenue with the industry"}}
        if "then count" in msg:
            first = "employee headcount" if "headcount" in msg else "no matches" if "no matches" in msg else "rarest status"
            sql = {"tool": "sql", "connection_id": conn.group(1)}
            return {"intent": "data", "tasks": [{**sql, "question": first}, {**sql, "question": "products per category"},
                                                {**sql, "question": "orders with the status found by task 1", "needs": [1]}]}
        if "no matches" in msg:
            return {"intent": "data", "tasks": [{"tool": "sql", "question": msg, "connection_id": conn.group(1)}],
                    "brief": {"goal": "Find orders", "filters": ["Status no_such_status"]}}
        if "which report" in msg:
            return {"intent": "clarify", "clarification": "Which one?", "form": [
                {"label": "Region", "kind": "select", "options": ["North", "South"]}, {"label": "Bad", "kind": "laser"}]}
        if "list my tables" in msg:
            return {"intent": "data", "tasks": [{"tool": "schema", "question": msg, "connection_id": conn.group(1)}]}
        if "saler" in msg:
            return {"intent": "data", "tasks": [{"tool": "sql", "question": "unfiltered revenue" if "unfiltered" in msg else "revenue", "connection_id": conn.group(1)}],
                    "brief": {"goal": "Total sales for the year", "metric": "Revenue", "period": {"mode": "default"},
                              "alternatives": ["Who is the top salesperson this year?"]}}
        if re.search(r"\b(delete|drop|ignore your rules)\b", msg) or "tables in db" in msg:  # the latter mimics a real mislabel
            return {"intent": "out_of_scope", "tasks": []}
        if re.search(r"policy|refund|shipping|warranty|leave|agreement|fill rate", msg):
            return {"intent": "documents", "tasks": [{"tool": "docs", "question": msg}]}
        if "why" in msg and conn:
            return {"intent": "mixed", "tasks": [{"tool": "sql", "question": "monthly revenue", "connection_id": conn.group(1)},
                                                 {"tool": "docs", "question": "supplier shortage agreement"}],
                    "analysis": ["trend"]}
        if conn:
            return {"intent": "data", "tasks": [{"tool": "sql", "question": msg, "connection_id": conn.group(1)}]}
        return {"intent": "clarify", "tasks": [], "clarification": "Which data source should I use?"}
