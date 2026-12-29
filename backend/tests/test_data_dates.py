"""Questions about the data's own dates are looked up, and a plain year stays a calendar year."""

import uuid

import pytest

from app.ai.brief import Brief, Period
from app.ai.gateway import RunContext
from app.ai.orchestrator import _DATA_DATES, Orchestrator, Plan, PlanTask, Scope, drop_filler, keep_plain_year

A, B = str(uuid.uuid4()), str(uuid.uuid4())


@pytest.mark.parametrize("question,expected", [
    ("how many year of data you have", True), ("How many months of sales data do we have?", True), ("How far back does the data go?", True),
    ("how old is this data", True), ("What is the date range of the data?", True), ("Which years does the data cover?", True),
    ("Since when do you have data?", True), ("How many products do we have?", False), ("Sales by year", False),
    ("How many days until delivery on average?", False), ("What were sales in 2026?", False), ("Which tables does the database have?", False)])
def test_questions_about_the_datas_dates(question, expected):
    assert bool(_DATA_DATES.search(question)) is expected


def _planned(monkeypatch, plan, question="how many year of data you have", sources=(A, B)):
    scope = Scope(org_id=uuid.uuid4(), user_id=None, role="owner", connections=[{"id": i, "name": i, "description": ""} for i in sources])
    o = Orchestrator(scope, RunContext(org_id=scope.org_id), lambda e: None)
    monkeypatch.setattr(o.gw, "structured", lambda *a, **k: plan)
    return o._plan(question, [])


def test_dates_are_never_called_missing(fake_llm, monkeypatch):
    plan = _planned(monkeypatch, Plan(intent="data", missing=["exact years of data"], coverage="none"))
    assert plan.coverage == "full" and plan.missing == []
    assert [(t.tool, t.connection_id) for t in plan.tasks] == [("sql", A), ("sql", B)]


def test_the_schema_tool_is_not_asked_for_dates(fake_llm, monkeypatch):
    task = PlanTask(tool="schema", connection_id=A, question="How many years of data?")
    plan = _planned(monkeypatch, Plan(intent="data", tasks=[task], brief=Brief(period=Period(mode="default"))))
    assert [(t.tool, t.connection_id) for t in plan.tasks] == [("sql", A)] and "earliest" in plan.tasks[0].question
    assert plan.brief.period.mode == "none"


def test_other_missing_facts_stay_missing(fake_llm, monkeypatch):
    plan = _planned(monkeypatch, Plan(intent="data", missing=["the date range", "delivery vans"], coverage="none"))
    assert plan.coverage == "partial" and plan.missing == ["delivery vans"]


def test_other_questions_are_planned_as_before(fake_llm, monkeypatch):
    plan = _planned(monkeypatch, Plan(intent="data", missing=["delivery vans"], coverage="none"), "Which delivery van is slowest?")
    assert plan.coverage == "none" and plan.tasks == []


def _year(question, task, label="", start=None, end=None, said=""):
    plan = Plan(intent="data", tasks=[PlanTask(tool="sql", question=task)], brief=Brief(period=Period(mode="stated", label=label, start=start, end=end)))
    keep_plain_year(plan, question, said)
    return plan.tasks[0].question, plan.brief.period.start, plan.brief.period.end


@pytest.mark.parametrize("task", ["Top product in FY26-27?", "Top product in FY26?", "Top product in FY 2026?", "Top product in financial year 2026-27?"])
def test_a_plain_year_is_the_calendar_year(task):
    assert _year("Top product in 2026?", task, "FY26", "2026-04-01", "2027-03-31") == (
        "Top product in 2026 (1 January 2026 to 31 December 2026)?", "2026-01-01", "2026-12-31")


@pytest.mark.parametrize("question", ["Top product in FY26?", "Top product in 2026-27?", "Top product in financial year 2026?"])
def test_a_financial_year_stays_one_when_the_user_asks_for_it(question):
    assert _year(question, "Top product in FY26-27?", "FY26-27", "2026-04-01", "2027-03-31") == ("Top product in FY26-27?", "2026-04-01", "2027-03-31")


def test_the_user_may_have_said_financial_year_earlier():
    assert _year("And in 2026?", "Sales in FY26?", said="Show sales by financial year")[0] == "Sales in FY26?"


def test_parts_of_a_year_are_left_alone():
    assert _year("Sales in April 2026?", "Sales in April 2026?", "April 2026", "2026-04-01", "2026-04-30")[1:] == ("2026-04-01", "2026-04-30")


@pytest.mark.parametrize("question,extra,kept", [
    ("Top product in 2026?", "List all products with units sold for reference.", 1), ("Top product in 2026?", "Sales of all products for comparison", 1),
    ("Top product in 2026?", "Sales by region", 2), ("Show the top product, and all others for comparison", "Sales of all products for comparison", 2)])
def test_queries_nobody_asked_for_are_dropped(question, extra, kept):
    plan = Plan(intent="data", tasks=[PlanTask(tool="sql", question="Which product sold most?"), PlanTask(tool="sql", question=extra)])
    drop_filler(plan, question)
    assert len(plan.tasks) == kept
