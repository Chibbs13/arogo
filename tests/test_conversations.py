import asyncio

import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.errors import ArogoError
from arogo.models import Message, ModelPreference
from arogo.providers import DeterministicProvider
from arogo.store import Store


class Recording(DeterministicProvider):
    def __init__(self):
        self.requests = []

    async def complete(self, request):
        self.requests.append(request)
        return await super().complete(request)


def send(engine, content, agent="pip"):
    return asyncio.run(engine.send(agent, content))


def test_new_conversation_limits_model_context_but_keeps_history(engine, store):
    provider = Recording()
    engine.providers["deterministic"] = provider
    send(engine, "first topic")
    send(engine, "/add 2 3")
    before = store.history("pip")
    boundary = store.new_conversation("pip")
    assert boundary == before[-1]["id"]
    send(engine, "second topic")
    sent = provider.requests[-1].messages
    assert [m.content for m in sent] == ["second topic"]
    history = store.history("pip")
    assert history[: len(before)] == before
    assert len(history) == len(before) + 2
    receipts = [r for row in before for r in store.run(row["run_id"])["tool_receipts"]]
    assert {r["status"] for r in receipts} == {"succeeded"}


def test_new_conversation_is_refused_during_an_active_run(store):
    run_id = store.start("pip", "still working")
    with pytest.raises(ArogoError) as caught:
        store.new_conversation("pip")
    assert caught.value.code == "agent_busy"
    assert store.context_starts() == {}
    store.finish(run_id, "succeeded")
    assert store.new_conversation("pip") > 0


def test_new_conversation_and_model_choice_are_independent(store):
    store.save_model_preference("pip", ModelPreference(mode="auto"))
    store.new_conversation("pip")
    assert store.model_preference("pip") == ModelPreference(mode="auto")
    starts = store.context_starts()
    store.save_model_preference("pip", ModelPreference(mode="profile"))
    assert store.context_starts() == starts


def test_assessment_and_context_fit_see_only_the_new_conversation(engine, store):
    run = store.start("pip", "Earlier " + "x" * 30_000)
    store.append("pip", run, Message(role="assistant", content="Noted."))
    store.finish(run, "succeeded")
    before = send(engine, "hello")["run"]["selection"]["estimated_input_tokens"]
    store.new_conversation("pip")
    after = send(engine, "hello")["run"]["selection"]["estimated_input_tokens"]
    assert before > 30_000 > after


def test_full_conversation_recovers_only_after_explicit_reset(engine, store):
    for number in range(5):
        run = store.start("pip", f"note {number} " + "x" * 15_000)
        store.finish(run, "succeeded")
    with pytest.raises(ArogoError) as caught:
        send(engine, "New conversation please")
    assert caught.value.code == "context_limit"
    assert store.context_starts() == {}  # Chat text cannot move the boundary.
    store.new_conversation("pip")
    assert send(engine, "hello")["response"] == "Offline demo: hello"


def test_operator_endpoint_and_restart_persistence(tmp_path):
    path = tmp_path / "s.sqlite3"
    with TestClient(create_app(path), base_url="http://localhost") as api:
        api.post("/agents/pip/messages", json={"content": "before"})
        reset = api.post("/agents/pip/conversation/new")
        assert reset.status_code == 200
        boundary = reset.json()["after_message_id"]
        assert api.get("/conversation-starts").json() == {"pip": boundary}
        assert api.post("/agents/missing/conversation/new").status_code == 404
        cross = api.post("/agents/pip/conversation/new", headers={"Origin": "http://evil.example"})
        assert cross.status_code == 403
        tools = [t for a in api.get("/agents").json() for t in a["allowed_tools"]]
        assert not any("conversation" in t for t in tools)
    with TestClient(create_app(path), base_url="http://localhost") as api:
        assert api.get("/conversation-starts").json() == {"pip": boundary}
        api.post("/agents/pip/messages", json={"content": "after"})
        assert len(api.get("/agents/pip/messages").json()) == 4
    assert [m.content for m in Store(path).context("pip", "none", 65_536)] == [
        "after",
        "Offline demo: after",
    ]
