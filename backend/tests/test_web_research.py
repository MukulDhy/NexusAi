"""Web research next to the planner that can also answer from general knowledge."""

import pytest

from app.ai.research import WebSource
from tests.test_brief import _spy
from tests.test_chat import _ask


@pytest.fixture
def web(monkeypatch):
    searched = []

    def run(question, start_index=1, k=4):
        searched.append(question)
        return [WebSource(id=f"W{start_index}", url="https://example.com/a", title="Trends", snippet="Demand is up", content="Demand is up")]

    monkeypatch.setattr("app.ai.orchestrator.research_available", lambda: True)
    monkeypatch.setattr("app.ai.orchestrator.run_research", run)
    return searched


def _conv(api, sources):
    return api.post("/v1/conversations", 201, json={"source_ids": sources}).json()["id"]


def test_web_only_conversation_searches_instead_of_answering_from_memory(owner_with_org, web):
    api = owner_with_org(demo=True)
    api.patch("/v1/org", json={"web_research_enabled": True})
    cid = _conv(api, ["web"])
    done, _ = _ask(api, cid, "What are the market trends in India?")
    p = done["payload"]
    assert p["status"] == "ok" and p["intent"] == "research" and p["sql"] == []
    assert [w["id"] for w in p["web"]] == ["W1"] and "[W1]" in done["content"]
    assert web == ["What are the market trends in India?"]
    _ask(api, cid, "Draw a flowchart of that")  # a follow-up is not sent to a search engine
    assert len(web) == 1


def test_planner_is_told_about_the_web_only_when_it_may_be_used(owner_with_org, web, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    seen = _spy(fake_llm, monkeypatch)
    _ask(api, _conv(api, []), "What are the market trends in India?")
    api.patch("/v1/org", json={"web_research_enabled": True})
    _ask(api, _conv(api, []), "What are the market trends in India?")
    off, on = [u for s, u in seen if "planning component" in s]
    assert "Web research: NOT available" in off and "Web research: available" in on
    assert web == []  # only a conversation limited to the web forces a search
