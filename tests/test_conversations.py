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
    run = store.start("pip", "Earlier " + "x" * 20_000)
    store.append("pip", run, Message(role="assistant", content="Noted."))
    store.finish(run, "succeeded")
    before = send(engine, "hello")["run"]["selection"]["estimated_input_tokens"]
    store.new_conversation("pip")
    after = send(engine, "hello")["run"]["selection"]["estimated_input_tokens"]
    assert before > 20_000 > after


def test_full_history_leaves_out_the_oldest_runs_but_keeps_them(engine, store):
    provider = Recording()
    engine.providers["deterministic"] = provider
    for number in range(8):
        run = store.start("pip", f"note {number} " + "x" * 15_000)
        store.append("pip", run, Message(role="assistant", content=f"Noted {number}."))
        store.finish(run, "succeeded")
    result = send(engine, "latest question")
    assert result["response"] == "Offline demo: latest question"
    sent = [m.content for m in provider.requests[-1].messages]
    assert sent[-1] == "latest question" and sent[-2] == "Noted 7."
    assert not any(c.startswith("note 0 ") for c in sent)  # Oldest run left out whole.
    assert all(
        sent.count(f"Noted {n}.") == any(c.startswith(f"note {n} ") for c in sent) for n in range(8)
    )  # Never half a run.
    assert len(store.history("pip")) == 8 * 2 + 2  # Nothing is deleted.
    assert store.context_starts() == {}  # No hidden boundary was set.
    # Never silent: the reply says how many earlier messages it did not send.
    reply = store.history("pip")[-1]
    left_out = 8 * 2 - (len(sent) - 1)
    assert left_out > 0 and reply["left_out"] == left_out
    assert store.history("pip")[-3]["left_out"] == 0  # Earlier seeded runs sent nothing.


def test_a_reply_that_sends_everything_reports_nothing_left_out(engine, store):
    send(engine, "first")
    send(engine, "second")
    assert all(row["left_out"] == 0 for row in store.history("pip"))
    store.new_conversation("pip")  # A deliberate boundary is not "left out".
    send(engine, "fresh start")
    assert store.history("pip")[-1]["left_out"] == 0


def test_compaction_keeps_the_newest_runs_that_fit_with_few_checks(store):
    for number in range(500):
        run = store.start("pip", f"note {number}")
        store.append("pip", run, Message(role="assistant", content=f"ok {number}"))
        store.finish(run, "succeeded")
    current = store.start("pip", "now")
    calls = []

    def fits(messages):
        calls.append(len(messages))
        return len(messages) <= 21  # Ten earlier runs plus the current message.

    kept = [m.content for _, m in store.context_rows("pip", current, fits)]
    assert kept[0] == "note 490" and kept[-1] == "now" and len(kept) == 21
    assert len(calls) <= 10  # Binary search, not one check per run.
    assert [m.content for _, m in store.context_rows("pip", current, lambda m: False)] == ["now"]


def test_a_reply_that_outgrows_the_limit_still_stops(engine, store):
    pip = store.agent("pip")
    limits = pip.limits.model_copy(update={"max_context_bytes": 2_000})
    store.upgrade_agent(pip, pip.model_copy(update={"limits": limits}))
    run = store.start("pip", "short earlier note")
    store.finish(run, "succeeded")
    with pytest.raises(ArogoError) as caught:
        send(engine, "y" * 3_000)
    assert caught.value.code == "context_limit"  # The current run is never cut.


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
