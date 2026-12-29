"""Questions the connected sources cannot (fully) answer: say what is missing, never answer something else."""

import pytest

from app.ai.orchestrator import Orchestrator, _norm_num
from app.ai.sql_agent import SQLOutcome
from tests.test_brief import _conv, _spy
from tests.test_chat import _ask


@pytest.mark.parametrize("earlier", [[], ["What is our monthly revenue?"]])
@pytest.mark.parametrize("question", ["Which bus route is latest?", "Draw a chart of the latest bus route"])
def test_missing_main_fact_stops_before_any_query(owner_with_org, fake_llm, monkeypatch, earlier, question):
    api = owner_with_org(demo=True)
    api.patch("/v1/org", json={"suggestions_enabled": True})
    cid = _conv(api)
    for q in earlier:
        _ask(api, cid, q)
    seen = _spy(fake_llm, monkeypatch)
    done, _ = _ask(api, cid, question)
    p = done["payload"]
    assert p["status"] == "abstained" and p["sql"] == [] and p["ui"] == []
    assert not [s for s, _ in seen if "SELECT" in s or "business analyst" in s]  # the planned substitute never ran
    assert "- bus routes" in done["content"]
    assert p["suggestions"] == ["What is our monthly revenue?"] and p["brief"]["alternatives"] == []
    assert p["brief"]["period"] is None and p["assumptions"] == []


def test_partly_answerable_question_states_the_gap(owner_with_org, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    seen = _spy(fake_llm, monkeypatch)
    done, _ = _ask(api, _conv(api), "Compare our revenue with the industry average")
    p = done["payload"]
    assert p["status"] == "ok" and p["sql"][0]["status"] == "ok"
    assert "Not in your data sources: the industry average" in p["limitations"]
    [prompt] = [u for s, u in seen if "business analyst" in s]
    assert "Missing information (no source holds it): the industry average" in prompt


def test_empty_result_is_explained_with_its_filters(owner_with_org, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    seen = _spy(fake_llm, monkeypatch)
    done, _ = _ask(api, _conv(api), "orders with no matches")
    p = done["payload"]
    assert p["sql"][0]["status"] == "ok" and p["sql"][0]["row_count"] == 0
    assert any("No records matched these filters: Status no_such_status" in x for x in p["limitations"])
    [prompt] = [u for s, u in seen if "business analyst" in s]
    assert "NO MATCHING RECORDS" in prompt


def test_a_counted_zero_is_a_result_but_nulls_are_not():
    def q(rows):
        return SQLOutcome(id="Q1", question="", connection_id="", connection_name="", status="ok", rows=rows, row_count=len(rows))

    assert Orchestrator._is_empty(q([])) and Orchestrator._is_empty(q([[None, None]]))
    assert not Orchestrator._is_empty(q([[0]])) and not Orchestrator._is_empty(q([[None, 0]]))


def test_whole_numbers_keep_their_zeros():
    assert _norm_num("1,160") == _norm_num("1160.0") == _norm_num("₹1,160.00") == "1160"
    assert _norm_num("92.50") == "92.5"
    assert _norm_num("1160") != _norm_num("116")
