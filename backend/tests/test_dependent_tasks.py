"""Tasks that need another task's answer wait for it; the others still run side by side."""

import threading
import uuid

import pytest

from app.ai.gateway import RunContext
from app.ai.orchestrator import Orchestrator, Plan, PlanTask, Scope, link_tasks
from tests.test_brief import _conv, _spy
from tests.test_chat import _ask


def _tasks(*specs):
    return [PlanTask(tool=tool, question=q, needs=needs) for tool, q, needs in specs]


def test_dependent_query_uses_the_real_result(owner_with_org):
    api = owner_with_org(demo=True)
    done, _ = _ask(api, _conv(api), "Find the rarest status, then count its orders")
    q1, q2, q3 = done["payload"]["sql"]
    assert [q["id"] for q in (q1, q2, q3)] == ["Q1", "Q2", "Q3"]
    status, n = q1["rows"][0]
    assert f"'{status}'" in q3["sql"] and q3["rows"] == [[n]]
    assert q3["uses"] == ["Q1"] and q2["uses"] == []


@pytest.mark.parametrize("first", ["headcount", "no matches"])
def test_dependent_query_is_skipped_not_guessed(owner_with_org, fake_llm, monkeypatch, first):
    api = owner_with_org(demo=True)
    seen = _spy(fake_llm, monkeypatch)
    done, _ = _ask(api, _conv(api), f"Find the {first}, then count its orders")
    q3 = done["payload"]["sql"][2]
    assert q3["status"] == "error" and q3["sql"] == "" and "depends on the result of Q1" in q3["error"]
    assert not [u for s, u in seen if "single PostgreSQL SELECT" in s and "status found by" in u]
    assert done["payload"]["sql"][1]["status"] == "ok"  # the independent task is unaffected


def test_schedule_waits_only_where_needed(monkeypatch):
    scope = Scope(org_id=uuid.uuid4(), user_id=uuid.uuid4(), role="owner", connections=[])
    o = Orchestrator(scope, RunContext(org_id=scope.org_id), lambda e: None)
    together, finished, seen = threading.Barrier(3, timeout=10), [], {}

    def run(kind, tid, t, history, uses):
        seen[tid] = (uses, set(finished))
        if not t.needs:
            together.wait()  # breaks unless all three independent tasks are running at once
        finished.append(tid)

    monkeypatch.setattr(o, "_run_task", run)
    tasks = _tasks(("sql", "a", []), ("sql", "b", []), ("sql", "c", []), ("sql", "d", [1, 2]), ("sql", "e", [3, 4]))
    link_tasks(tasks)
    o._execute(tasks, [])
    assert seen["Q4"][0] == ["Q1", "Q2"] and {"Q1", "Q2"} <= seen["Q4"][1]
    assert seen["Q5"][0] == ["Q3", "Q4"] and {"Q3", "Q4"} <= seen["Q5"][1]


def test_unauthorized_dependency_counts_as_missing(monkeypatch):
    scope = Scope(org_id=uuid.uuid4(), user_id=uuid.uuid4(), role="owner", connections=[])
    o = Orchestrator(scope, RunContext(org_id=scope.org_id), lambda e: None)
    seen = {}
    monkeypatch.setattr(o, "_run_task", lambda kind, tid, t, history, uses: seen.update({tid: uses}))
    tasks = _tasks(("sql", "a", []), ("sql", "b", [1]))
    link_tasks(tasks)
    o._execute(tasks[1:], [])
    assert seen == {"Q1": [""]} and not o._has_result("")


def test_links_are_made_safe():
    t = _tasks(("sql", "a", [1, 9, 0]), ("web", "b", [1]), ("sql", "compare the grade identified in the first answer", []),
               ("sql", "sales by month", []))
    link_tasks(t)
    assert [x.needs for x in t] == [[], [], [1], []]
    loop = _tasks(("sql", "a", [2]), ("sql", "b", [1]), ("sql", "c", [2]))
    link_tasks(loop)
    assert [x.needs for x in loop] == [[], [1], [2]]
    ok = _tasks(("sql", "sales against the previous year", []), ("sql", "first orders per customer", []))
    ok.insert(0, PlanTask(tool="sql", question="x"))
    link_tasks(ok)
    assert not any(x.needs for x in ok)


@pytest.mark.parametrize("question,needs", [
    ("For the grade found in task 2, compare its sections in the subject found in task 1", [1, 2]),  # exactly those two
    ("For the grade identified in the previous answer, compare its sections", [1, 2, 3]),
    ("For the grade from B, compare its sections in the subject from A", [1, 2, 3]),
    ("Of the students in that grade who failed, how many still owe money?", [1, 2, 3]),
    ("Late marks for each grade in 2025-26", []),
    ("Average percentage by section for Grade 9 A", []),
    ("Total fees paid from a list of invoices in the previous year", []),
])
def test_a_forgotten_link_is_read_from_the_wording(question, needs):
    t = _tasks(("sql", "a", []), ("sql", "b", []), ("sql", "c", []), ("sql", question, []))
    link_tasks(t)
    assert [x.needs for x in t] == [[], [], [], needs]


def test_null_fields_do_not_reject_a_plan():
    p = Plan.model_validate({"intent": "data", "form": None, "missing": None, "tasks": [{"tool": "sql", "question": "x", "needs": None}]})
    assert p.form == [] and p.missing == [] and p.tasks[0].needs == []
    assert "needs" in PlanTask.model_json_schema()["required"]
