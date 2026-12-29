"""Suggested questions are a workspace setting, off by default. When off, the model is never asked for any."""

from tests.conftest import add_member
from tests.test_brief import _conv, _spy
from tests.test_chat import _ask


def _calls(seen):
    return [s for s, _ in seen if "follow-up questions" in s]


def _planner_told_off(seen):
    return ["Suggested questions: switched OFF" in u for s, u in seen if "planning component" in s]


def test_off_by_default_and_no_model_call(owner_with_org, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    assert api.get("/v1/org").json()["settings"]["suggestions_enabled"] is False
    seen = _spy(fake_llm, monkeypatch)
    ok, _ = _ask(api, _conv(api), "give me the saler of year")
    assert ok["payload"]["status"] == "ok" and ok["payload"]["suggestions"] == [] and ok["payload"]["brief"]["alternatives"] == []
    gap, _ = _ask(api, _conv(api), "Which bus route is latest?")
    assert gap["payload"]["status"] == "abstained" and gap["payload"]["suggestions"] == []
    assert "- bus routes" in gap["content"] and "related questions" not in gap["content"]
    assert _calls(seen) == [] and _planner_told_off(seen) == [True, True]


def test_can_be_switched_on_and_off_by_admins_only(owner_with_org, new_user, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    analyst = new_user()
    add_member(api, analyst, "analyst")
    analyst.patch("/v1/org", 403, json={"suggestions_enabled": True})
    seen = _spy(fake_llm, monkeypatch)
    assert api.patch("/v1/org", json={"suggestions_enabled": True}).json()["settings"]["suggestions_enabled"] is True
    done, _ = _ask(api, _conv(api), "What is our monthly revenue?")
    assert len(done["payload"]["suggestions"]) == 3 and len(_calls(seen)) == 1 and _planner_told_off(seen) == [False]
    api.patch("/v1/org", json={"web_research_enabled": False})  # other settings leave it alone
    assert api.get("/v1/org").json()["settings"]["suggestions_enabled"] is True
    api.patch("/v1/org", json={"suggestions_enabled": False})
    done, _ = _ask(api, _conv(api), "What is our monthly revenue?")
    assert done["payload"]["suggestions"] == [] and len(_calls(seen)) == 1
