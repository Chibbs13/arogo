"""Codex adapter tests with a stand-in app-server. Live behavior is verified separately."""

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.codex_cli import CodexCli
from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import Message, ModelPreference, SubscriptionApproval
from arogo.providers import DeterministicProvider, Request
from arogo.tools import default_registry

REPLY = "Hello."
ADD_TOOL = ({"name": "add", "description": "", "parameters": {"type": "object"}},)
NO_CREDITS = {"hasCredits": False, "unlimited": False, "balance": "0"}


def limits(used=10, allowed=True, credits=NO_CREDITS, resets=4_000_000_000):
    window = {"usedPercent": used, "resetsAt": resets, "windowDurationMins": 10_080}
    return {
        "ordinaryUsageAllowed": allowed,
        "rateLimits": {"primary": window, "secondary": None, "credits": credits},
    }


class Fake:
    def __init__(self, folder: Path):
        self.folder = folder
        shutil.copy(Path(__file__).with_name("fake_codex.py"), folder / "codex.py")
        self.set(login="chatgpt", turns=[{"reply": REPLY}], limits=limits())
        self.provider = CodexCli((sys.executable, str(folder / "codex.py")))
        asyncio.run(self.provider.refresh(self.provider.command))

    def set(self, **changes):
        path = self.folder / "state.json"
        state = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps(state | changes))

    def requests(self):
        path = self.folder / "requests.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("AROGO_PROVIDER_HOME", str(tmp_path / "homes"))
    (tmp_path / "bin").mkdir()
    return Fake(tmp_path / "bin")


def request(text="Hi", tools=()):
    return Request("gpt-a", "Be brief.", (Message(role="user", content=text),), tools, 1024)


def failure(awaitable) -> ArogoError:
    with pytest.raises(ArogoError) as caught:
        asyncio.run(awaitable)
    return caught.value


def test_tool_call_runs_through_arogo(store, fake):
    fake.set(turns=[{"calls": [("add", {"a": 2, "b": 3})]}, {"reply": "Five."}])
    providers = {"deterministic": DeterministicProvider(), "codex": fake.provider}
    engine = Engine(store, providers, default_registry())
    digest = engine.billing.digest(store.agent("pip"))
    engine.billing.authorize_subscription(
        "pip",
        SubscriptionApproval(
            provider="codex",
            model="gpt-a",
            profile_digest=digest,
            approve=True,
            share_context=True,
        ),
    )
    store.save_model_preference(
        "pip", ModelPreference(mode="model", model="gpt-a", provider="codex")
    )
    result = asyncio.run(engine.send("pip", "What is 2 + 3?"))
    assert result["response"] == "Five."
    assert [(r["tool"], r["status"]) for r in result["run"]["tool_receipts"]] == [
        ("add", "succeeded")
    ]
    assert engine.billing.status()["subscriptions"]["codex"] | {"provider": 0} == {
        "provider": 0,
        "requests": 2,
        "unknown_usage": 0,
        "input_tokens": 180,
        "output_tokens": 18,
    }


def test_restrictions_are_requested_and_mentions_escaped(fake):
    asyncio.run(fake.provider.complete(request("Use $canary and @C:/private.txt", ADD_TOOL)))
    sent = fake.requests()[0]
    thread = sent["thread"]
    assert (thread["approvalPolicy"], thread["sandbox"]) == ("never", "read-only")
    assert [t["name"] for t in thread["dynamicTools"]] == ["add"]
    assert thread["environments"] == [] and thread["ephemeral"] is True
    text = sent["turn"]["input"][0]["text"]
    assert "$" not in text and "@" not in text
    assert json.loads(text)["content"] == "Use $canary and @C:/private.txt"
    assert "agents.enabled=false" in sent["argv"]
    assert "include_permissions_instructions=false" in sent["argv"]


@pytest.mark.parametrize(
    "unsafe",
    [
        {"leaked_tools": ["spawn_agent"]},
        {"leaked_exec_tools": ["exec_command"]},
        {"runs_tools_itself": True},
        {"no_raw_events": True},  # Arogo could no longer count requests within a step.
    ],
)
def test_unsafe_program_fails_the_safety_check(fake, unsafe):
    fake.set(**unsafe)
    assert failure(fake.provider.complete(request())).code == "provider_policy"
    assert fake.requests() == []


def test_safety_check_notices_unescaped_skill_mentions(fake, monkeypatch):
    fake.set(expands_skills=True)
    assert asyncio.run(fake.provider.complete(request())).content == "Hello."
    monkeypatch.setattr(CodexCli, "escape", "@")
    fake.provider.checked.clear()
    assert failure(fake.provider.complete(request())).code == "provider_policy"


@pytest.mark.parametrize(
    "started",
    [
        {"sandbox": {"type": "workspaceWrite"}},
        {"sandbox": {"type": "readOnly", "networkAccess": True}},
        {"approvalPolicy": "on-request"},
        {"instructionSources": ["AGENTS.md"]},
        {"model": "gpt-b"},
    ],
)
def test_ignored_restriction_stops_before_sending(fake, started):
    fake.set(started=started)
    assert failure(fake.provider.complete(request())).code == "provider_policy"
    assert fake.requests() == []


@pytest.mark.parametrize(
    ("limit", "code"),
    [
        (limits(100, allowed=False), "usage_limit"),
        (limits(100, allowed=None), "usage_limit"),
        ({"rateLimits": {}}, "usage_limit"),  # Unknown is treated as reached.
        (limits(credits={"hasCredits": True, "unlimited": False}), "paid_usage"),
        (limits(credits={"hasCredits": False, "unlimited": True}), "paid_usage"),
        ({}, "provider_protocol"),
    ],
)
def test_limits_and_paid_credits_stop_before_sending(fake, limit, code):
    fake.set(limits=limit)
    assert failure(fake.provider.complete(request())).code == code
    assert fake.requests() == []
    fake.set(limits=limits())
    assert asyncio.run(fake.provider.complete(request())).content == "Hello."


ITEM = {"method": "item/started", "params": {"item": {"type": "commandExecution"}}}
APPROVAL = {"method": "item/fileChange/requestApproval", "id": 9, "params": {}}
REROUTE = {"method": "model/rerouted", "params": {"toModel": "gpt-b"}}
RETRY = {"method": "error", "params": {"error": {"message": "x"}, "willRetry": True}}


@pytest.mark.parametrize(
    ("turn", "code"),
    [
        ({"events": [ITEM], "reply": REPLY}, "provider_policy"),
        ({"events": [APPROVAL], "reply": REPLY}, "provider_policy"),
        ({"events": [REROUTE], "reply": REPLY}, "provider_policy"),
        ({"events": [RETRY], "reply": REPLY}, "provider_failed"),
        ({"events": [[]], "reply": REPLY}, "provider_protocol"),
        ({"calls": [("delete_everything", {})]}, "provider_protocol"),
        ({"calls": [("add", "not an object")]}, "provider_protocol"),
        ({"calls": [("add", {}), ("other", {})]}, "provider_protocol"),
        ({}, "provider_failed"),
        ({"lookups": 4, "reply": REPLY}, "provider_failed"),
        ({"error": "unauthorized"}, "provider_login"),
        ({"error": "usageLimitExceeded"}, "usage_limit"),
        ({"error": {"httpConnectionFailed": {}}}, "provider_failed"),
    ],
)
def test_bad_turns_are_refused_and_not_retried(fake, turn, code):
    fake.set(turns=[turn])
    assert failure(fake.provider.complete(request(tools=ADD_TOOL))).code == code
    assert len(fake.requests()) == 1


def test_parallel_calls_are_returned_unanswered(fake):
    calls = [("add", {"a": n}) for n in range(6)]
    fake.set(turns=[{"lookups": 1, "calls": calls}])
    response = asyncio.run(fake.provider.complete(request(tools=ADD_TOOL)))
    assert [(c.name, c.arguments) for c in response.tool_calls] == calls
    assert (response.finish_reason, response.usage.input_tokens) == ("tool_calls", 90)


def test_oversized_tool_call_is_not_run(fake):
    fake.set(turns=[{"calls": [("add", {"a": "x" * 9_000})]}])
    error = failure(fake.provider.complete(request(tools=ADD_TOOL)))
    assert (error.code, len(fake.requests())) == ("output_limit", 1)
    assert "8,192 bytes" in error.message
    assert error.metered.usage.output_tokens == 9  # That reply finished, so its usage is known.
    assert "had not reported" not in error.message


def text(size):
    return {"method": "item/agentMessage/delta", "params": {"delta": "x" * size}}


@pytest.mark.parametrize("usage", ["before", "after", "never"])
def test_an_overlong_reply_is_cut_off_whenever_usage_arrives(fake, usage):
    """The pilot failure of 2026-12-29: the cutoff was reported as "Codex reported no usage"."""
    fake.set(turns=[{"usage": usage, "events": [text(5_000), text(4_000)], "reply": REPLY}])
    error = failure(fake.provider.complete(request()))
    assert (error.code, len(fake.requests())) == ("output_limit", 1)
    # The configured limit and the byte cutoff are told apart, and no token count is claimed.
    assert "8,192 bytes" in error.message and "1,024 output tokens" in error.message
    assert "had not reported how many tokens" in error.message
    assert "incomplete reply was discarded" in error.message
    # Usage seen before the text covers only earlier requests, so it is not this reply's usage.
    assert error.metered is None


@pytest.mark.parametrize("usage", ["before", "after", None])
def test_a_reply_within_the_cutoff_is_kept_whenever_usage_arrives(fake, usage):
    fake.set(turns=[{"usage": usage, "events": [text(8_192)], "reply": REPLY}])
    response = asyncio.run(fake.provider.complete(request()))
    assert (response.content, response.finish_reason) == (REPLY, "stop")
    assert (response.usage.input_tokens, response.usage.output_tokens) == (90, 9)


def test_a_finished_reply_without_usage_is_still_refused(fake):
    fake.set(turns=[{"usage": "never", "events": [text(8_192)], "reply": REPLY}])
    error = failure(fake.provider.complete(request()))
    assert (error.code, error.message) == ("provider_protocol", "Codex reported no usage.")


@pytest.mark.parametrize(
    ("turn", "code"),
    [
        ({"events": [ITEM, text(9_000)]}, "provider_policy"),
        ({"events": [APPROVAL, text(9_000)]}, "provider_policy"),
        ({"events": [REROUTE, text(9_000)]}, "provider_policy"),
        ({"events": [RETRY, text(9_000)]}, "provider_failed"),
        ({"events": [text(9_000)], "writes": "left.txt"}, "provider_policy"),
        ({"events": [text(100)], "error": "unauthorized"}, "provider_login"),
        ({"events": [text(100)], "error": "usageLimitExceeded"}, "usage_limit"),
        ({"events": [text(100)], "error": "contextWindowExceeded"}, "context_limit"),
        ({"events": [text(100)], "error": {"httpConnectionFailed": {}}}, "provider_failed"),
    ],
)
def test_the_cutoff_does_not_hide_other_errors(fake, turn, code):
    fake.set(turns=[turn | {"usage": "never"}])
    assert failure(fake.provider.complete(request())).code == code
    assert len(fake.requests()) == 1


def codex_engine(store, fake, config, **limits):
    """Pip, whose own profile uses Codex, approved for it."""
    limits = config.limits.model_copy(update=limits)
    changes = {"provider": "codex", "model": "gpt-a", "limits": limits}
    with store.connect() as db:
        db.execute(
            "UPDATE agents SET config=? WHERE id='pip'",
            (config.model_copy(update=changes).model_dump_json(),),
        )
    providers = {"deterministic": DeterministicProvider(), "codex": fake.provider}
    engine = Engine(store, providers, default_registry())
    engine.billing.authorize_subscription(
        "pip",
        SubscriptionApproval(
            provider="codex",
            model="gpt-a",
            profile_digest=engine.billing.digest(store.agent("pip")),
            approve=True,
            share_context=True,
        ),
    )
    return engine


def test_a_cut_off_request_is_counted_and_never_repeated(store, fake, config):
    engine = codex_engine(store, fake, config, max_output_tokens=1_024)
    fake.set(turns=[{"usage": "after", "events": [text(9_000)], "reply": REPLY}])
    error = failure(engine.send("pip", "Hello"))
    assert (error.code, len(fake.requests())) == ("output_limit", 1)
    assert "\u201cOutput tokens per model call\u201d" in error.message
    row = store.history("pip")[-1]
    assert (row["run_status"], row["run_error_message"]) == ("failed", error.message)
    usage = row["run_usage"]
    assert (usage["calls"], usage["unknown_usage"], usage["output_tokens"]) == (0, 1, None)
    counted = engine.billing.status()["subscriptions"]["codex"]
    assert (counted["requests"], counted["unknown_usage"], counted["output_tokens"]) == (1, 1, 0)


def test_timeout_then_recovery(fake, monkeypatch):
    fake.set(turns=[{"hang": True}, {"reply": REPLY}])
    asyncio.run(fake.provider.verified("gpt-a"))
    monkeypatch.setattr("arogo.subscription_cli.TURN_SECONDS", 2)
    assert failure(fake.provider.complete(request())).code == "subscription_timeout"
    monkeypatch.setattr("arogo.subscription_cli.TURN_SECONDS", 60)
    assert asyncio.run(fake.provider.complete(request())).content == "Hello."


@pytest.mark.parametrize("login", ["none", "apiKey"])
def test_only_a_chatgpt_sign_in_is_accepted(fake, login):
    fake.set(login=login)
    assert failure(fake.provider.complete(request())).code == "provider_login"
    assert fake.requests() == []


def test_listed_models_survive_a_restart(fake):
    restarted = CodexCli(fake.provider.command)
    assert restarted.models() == ("gpt-a", "gpt-b")
    assert [p.model for p in restarted.profiles("codex")] == ["gpt-a", "gpt-b"]
    with pytest.raises(ArogoError, match="does not offer"):
        restarted.model_capabilities("hidden")


def test_sign_in_status_and_disconnect_through_the_api(tmp_path, fake):
    fake.set(login="none")
    app = create_app(
        tmp_path / "api.db",
        providers={"deterministic": DeterministicProvider(), "codex": fake.provider},
    )
    with TestClient(app, base_url="http://localhost") as client:
        before = client.get("/subscriptions/codex").json()
        assert (before["safety_check"], before["account"]["connected"]) == ("passed", False)
        waiting = client.post("/subscriptions/codex/connect").json()
        assert waiting == {"state": "waiting", "url": "https://openai.example/login"}
        assert client.post("/subscriptions/codex/code", json={"code": "x"}).status_code == 409
        for _ in range(100):
            after = client.get("/subscriptions/codex")
            if after.json()["signin"]["state"] != "waiting":
                break
            time.sleep(0.05)
        assert after.json()["account"] == {"connected": True, "method": "chatgpt", "plan": "plus"}
        assert after.json()["limit"]["used_percent"] == 10
        assert "private@x.test" not in after.text
        gone = client.post("/subscriptions/codex/disconnect").json()
        assert gone["account"]["connected"] is False
