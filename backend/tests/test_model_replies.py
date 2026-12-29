"""Small slips in a model's JSON must not cost the user the answer; real mistakes must still be caught."""

import json
import uuid

import pytest

from app.ai.gateway import GatewayError, RunContext, _tidy
from app.ai.genui import UISpec
from app.ai.orchestrator import Plan
from app.ai.sql_agent import SQLDraft
from tests.fakes import RuleProvider


def _ask(fake_llm, monkeypatch, reply, schema):
    calls = []

    def respond(self, system, user, messages):
        calls.append(user)
        return json.dumps(reply)

    monkeypatch.setattr(RuleProvider, "_respond", respond)
    return fake_llm.structured(RunContext(org_id=uuid.uuid4()), "plan", "s", [{"role": "user", "content": "q"}], schema), calls


def test_the_reply_that_failed_for_years_of_data(fake_llm, monkeypatch):
    reply = {"intent": "data", "missing": "", "coverage": "full", "brief": None,
             "tasks": [{"tool": "schema", "question": "How many years of data?", "connection_id": "9f13a758-5c0c-4b9d-8eca-5b42ebc785dc", "needs": []}]}
    plan, calls = _ask(fake_llm, monkeypatch, reply, Plan)
    assert plan.missing == [] and plan.tasks[0].tool == "schema" and len(calls) == 1  # no second call needed


def test_empty_and_single_values_are_understood():
    plan = Plan.model_validate(_tidy({
        "intent": "data", "missing": "bus routes", "coverage": "", "analysis": "trend", "visual": None, "form": {},
        "tasks": {"tool": "sql", "question": "q", "needs": "", "connection_id": ""},
        "brief": {"goal": "g", "period": "", "filters": None, "assumptions": "one", "alternatives": [None, "", "two"]}}, Plan))
    assert plan.missing == ["bus routes"] and plan.coverage == "full" and plan.analysis == ["trend"] and plan.form == []
    assert len(plan.tasks) == 1 and plan.tasks[0].needs == []
    assert plan.brief.period.mode == "none" and plan.brief.filters == []
    assert plan.brief.assumptions == ["one"] and plan.brief.alternatives == ["two"]
    draft = SQLDraft.model_validate(_tidy({"sql": "SELECT 1", "assumptions": "", "chart": "", "reason": None}, SQLDraft))
    assert draft.assumptions == [] and draft.chart.type is None and draft.reason == ""


def test_good_replies_are_not_changed():
    good = {"intent": "data", "missing": ["a"], "tasks": [{"tool": "sql", "question": "q", "needs": [1]}], "brief": {"goal": "", "filters": ["x"]}}
    assert _tidy(good, Plan) == good
    ui = {"blocks": [{"type": "chart", "title": "", "x": "a", "rows": [["", None, 1]]}]}
    assert _tidy(ui, UISpec)["blocks"][0]["rows"] == [["", None, 1]]


@pytest.mark.parametrize("reply", [{"missing": ""}, {"intent": ""}, {"intent": None}, {"intent": "nonsense"},
                                   {"intent": "data", "tasks": "count the orders"}, {"intent": "data", "tasks": [{"tool": "sql"}]}])
def test_real_mistakes_still_fail(fake_llm, monkeypatch, reply):
    with pytest.raises(GatewayError):
        _ask(fake_llm, monkeypatch, reply, Plan)


def test_a_stray_fragment_among_the_tasks_is_ignored(fake_llm, monkeypatch):
    task = {"tool": "sql", "question": "Orders by status", "needs": []}
    plan, calls = _ask(fake_llm, monkeypatch, {"intent": "data", "tasks": [task, {"visual": True}]}, Plan)
    assert [t.question for t in plan.tasks] == ["Orders by status"] and len(calls) == 1


def test_an_invalid_detail_does_not_cost_the_answer(fake_llm, monkeypatch):
    task = {"tool": "sql", "question": "Total sales", "needs": []}
    reply = {"intent": "data", "tasks": [task] * 7, "analysis": ["trend", "magic"], "visual": "maybe",
             "brief": {"goal": "g", "period": {"mode": "sometimes", "label": "2026"}}}
    plan, calls = _ask(fake_llm, monkeypatch, reply, Plan)
    assert len(calls) == 2  # asked again first
    assert len(plan.tasks) == 5 and plan.analysis == ["trend"] and plan.visual is False
    assert plan.brief.goal == "g" and plan.brief.period.mode == "none"
