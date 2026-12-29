"""Claude Code adapter, consent and process-lifecycle tests with a stand-in program."""

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import time
from importlib.resources import files
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.claude_cli import ClaudeCli
from arogo.cli_codec import conversation
from arogo.cli_process import environment, find
from arogo.cli_tools import answer
from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import Message, ModelPreference, SubscriptionApproval
from arogo.providers import DeterministicProvider, Request
from arogo.store import Store
from arogo.tools import default_registry

REPLY = {"content": "Hello.", "tool_calls": []}
ADD = {"content": "", "tool_calls": [{"name": "add", "arguments": {"a": 2, "b": 3}}]}


class Fake:
    def __init__(self, folder: Path):
        self.folder = folder
        shutil.copy(Path(__file__).with_name("fake_claude.py"), folder / "claude.py")
        self.set(login="claude.ai", turns=[{"reply": REPLY}])
        self.provider = ClaudeCli((sys.executable, str(folder / "claude.py")))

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


@pytest.fixture
def claude_engine(store, fake):
    providers = {"deterministic": DeterministicProvider(), "claude": fake.provider}
    return Engine(store, providers, default_registry())


def consent(engine, model="haiku", agent_id="pip"):
    engine.billing.authorize_subscription(
        agent_id,
        SubscriptionApproval(
            provider="claude",
            model=model,
            profile_digest=engine.billing.digest(engine.store.agent(agent_id)),
            approve=True,
            share_context=True,
        ),
    )
    engine.store.save_model_preference(
        agent_id, ModelPreference(mode="model", model=model, provider="claude")
    )


def request(*messages, tools=()):
    messages = messages or (Message(role="user", content="Hi"),)
    return Request("haiku", "Be brief.", messages, tools, 1024)


ADD_TOOL = ({"name": "add", "description": "", "parameters": {"type": "object"}},)


def failure(awaitable) -> ArogoError:
    with pytest.raises(ArogoError) as caught:
        asyncio.run(awaitable)
    return caught.value


def test_tool_call_runs_through_arogo_and_usage_is_counted_without_dollars(claude_engine, fake):
    fake.set(turns=[{"reply": ADD}, {"reply": {"content": "Five.", "tool_calls": []}}])
    consent(claude_engine)
    result = asyncio.run(claude_engine.send("pip", "What is 2 + 3?"))
    run = result["run"]
    assert result["response"] == "Five."
    assert [(r["tool"], r["status"]) for r in run["tool_receipts"]] == [("add", "succeeded")]
    assert [a["status"] for a in run["cloud_attempts"]] == ["settled", "settled"]
    assert [c["input_tokens"] for c in run["provider_calls"]] == [70, 70]
    status = claude_engine.billing.status()
    assert status["subscriptions"]["claude"] == {
        "provider": "claude",
        "requests": 2,
        "unknown_usage": 0,
        "input_tokens": 140,
        "output_tokens": 14,
    }
    assert (status["limit_usd"], status["spent_usd"], status["held_usd"]) == (0, 0, 0)
    first, second = fake.requests()
    assert '"role": "tool"' in second["prompt"] and first["cwd"] == []


def test_nothing_is_sent_without_exact_consent(claude_engine, fake):
    claude_engine.store.save_model_preference(
        "pip", ModelPreference(mode="model", model="haiku", provider="claude")
    )
    assert failure(claude_engine.send("pip", "Hi")).code == "cloud_authorization_required"
    consent(claude_engine)
    claude_engine.store.save_model_preference(
        "pip", ModelPreference(mode="model", model="opus", provider="claude")
    )
    assert failure(claude_engine.send("pip", "Hi")).code == "cloud_authorization_required"
    consent(claude_engine)
    agent = claude_engine.store.agent("pip")
    claude_engine.store.upgrade_agent(agent, agent.model_copy(update={"purpose": "Changed."}))
    assert failure(claude_engine.send("pip", "Hi")).code == "cloud_authorization_required"
    consent(claude_engine)
    claude_engine.billing.revoke("pip")
    assert failure(claude_engine.send("pip", "Hi")).code == "cloud_authorization_required"
    assert fake.requests() == []


def test_child_gets_no_keys_and_file_mentions_are_escaped(fake, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.setenv(name, "SECRET-VALUE")
    monkeypatch.setenv("AROGO_OPERATOR_TOKEN", "SECRET-VALUE")
    message = Message(role="user", content="Open @C:/private.txt")
    asyncio.run(fake.provider.complete(request(message)))
    sent = fake.requests()[0]
    assert "SECRET-VALUE" not in json.dumps(sent)
    assert "@" not in sent["prompt"]
    assert json.loads(sent["prompt"])["content"] == "Open @C:/private.txt"
    assert sent["env"]["CLAUDE_CODE_DISABLE_ATTACHMENTS"] == "1"
    assert sent["argv"][sent["argv"].index("--tools") + 1] == ""


@pytest.mark.parametrize("unsafe", [{"leaked_tools": ["Bash"]}, {"expands_files": True}])
def test_failed_lockdown_check_blocks_every_request(fake, unsafe):
    fake.set(**unsafe)
    assert failure(fake.provider.complete(request())).code == "provider_policy"
    assert asyncio.run(fake.provider.status())["safety_check"] == "failed"
    assert fake.requests() == []


def test_replaced_program_is_checked_again(fake):
    asyncio.run(fake.provider.complete(request()))
    fake.set(leaked_tools=["Bash"])
    program = fake.folder / "claude.py"
    program.write_text(program.read_text() + "\n# new version\n")
    assert failure(fake.provider.complete(request())).code == "provider_policy"
    assert len(fake.requests()) == 1


@pytest.mark.parametrize(
    ("turn", "code"),
    [
        ({"raw": "not json"}, "provider_protocol"),
        ({"raw": "[]"}, "provider_protocol"),
        ({"raw": ""}, "provider_failed"),
        ({"crash": True}, "provider_failed"),
        ({"reply": REPLY, "result": {"subtype": "error_max_turns"}}, "provider_failed"),
        ({"reply": REPLY, "result": {"is_error": True}}, "provider_failed"),
        (
            {"reply": ADD | {"tool_calls": [{"name": "add", "arguments": "{}"}]}},
            "provider_protocol",
        ),
        ({"reply": {"content": "x" * 70_000, "tool_calls": []}}, "provider_protocol"),
        ({"reply": REPLY, "result": {"usage": {}}}, "provider_protocol"),
        ({"reply": ADD, "prefix": ""}, "provider_protocol"),
        ({"reply": {"tool_calls": [{"name": "rm", "arguments": {}}]}}, "provider_protocol"),
        ({"init": {"tools": ["Bash"]}}, "provider_policy"),
        ({"init": {"tools": []}}, "provider_policy"),
        ({"init": {"mcp_servers": [{"name": "x", "status": "connected"}]}}, "provider_policy"),
        ({"init": {"apiKeySource": "ANTHROPIC_API_KEY"}}, "provider_policy"),
        ({"init": {"model": "claude-opus-5-6"}}, "provider_policy"),
        ({"reply": REPLY, "message": {"model": "claude-opus-5-6"}}, "provider_policy"),
        ({"error": "authentication_failed"}, "provider_login"),
        ({"error": "rate_limit"}, "usage_limit"),
        ({"error": "server_error"}, "provider_failed"),
        ({"message": {"stop_reason": "refusal"}}, "provider_refusal"),
    ],
)
def test_bad_output_is_refused_never_repaired(fake, turn, code):
    fake.set(turns=[turn])
    assert failure(fake.provider.complete(request(tools=ADD_TOOL))).code == code
    assert len(fake.requests()) == 1  # No automatic retry.


def test_wrong_argument_types_reach_strict_validation(claude_engine, fake):
    wrong = {"tool_calls": [{"name": "add", "arguments": {"a": "2", "b": 3}}]}
    fake.set(turns=[{"reply": wrong}, {"reply": {"content": "Sorry."}}])
    consent(claude_engine)
    run = asyncio.run(claude_engine.send("pip", "Hi"))["run"]
    assert [(r["tool"], r["status"]) for r in run["tool_receipts"]] == [("add", "denied")]


def test_several_calls_in_one_reply_keep_their_order(fake):
    calls = [{"name": "add", "arguments": {"a": n, "b": 0}} for n in range(3)]
    fake.set(turns=[{"reply": {"content": "Adding.", "tool_calls": calls}}])
    response = asyncio.run(fake.provider.complete(request(tools=ADD_TOOL)))
    assert (response.content, response.finish_reason) == ("Adding.", "tool_calls")
    assert [c.arguments["a"] for c in response.tool_calls] == [0, 1, 2]
    assert len({c.id for c in response.tool_calls}) == 3


def test_tool_list_server_never_runs_a_tool():
    listed = [{"name": "add", "inputSchema": {"type": "object"}}]
    assert answer("tools/list", {}, listed) == {"tools": listed}
    result = answer("tools/call", {"name": "add", "arguments": {}}, listed)
    assert result["isError"] is True and "Not run" in result["content"][0]["text"]


def test_truncated_reply_is_a_length_limit(fake):
    fake.set(turns=[{"reply": REPLY, "result": {"stop_reason": "max_tokens"}}])
    assert asyncio.run(fake.provider.complete(request())).finish_reason == "length"


def test_plan_limit_blocks_until_reset_and_survives_restart(fake):
    reset = time.time() + 3600
    limit = {"status": "rejected", "resetsAt": reset, "rateLimitType": "five_hour"}
    fake.set(turns=[{"limit": limit, "error": "rate_limit"}])
    assert failure(fake.provider.complete(request())).code == "usage_limit"
    restarted = ClaudeCli(fake.provider.command)
    error = failure(restarted.complete(request()))
    assert error.code == "usage_limit" and "resets at" in error.message
    assert len(fake.requests()) == 1
    held = fake.provider._hold_file()
    held.write_text(json.dumps(json.loads(held.read_text()) | {"resets_at": "2020-01-01T00:00Z"}))
    fake.set(turns=[{"reply": REPLY}])
    assert asyncio.run(restarted.complete(request())).content == "Hello."


@pytest.mark.parametrize("extra", [{"isUsingOverage": True}, {"rateLimitType": "overage"}])
def test_paid_extra_usage_stops_claude_until_reconnected(claude_engine, fake, extra):
    fake.set(turns=[{"reply": REPLY, "limit": {"status": "allowed"} | extra}])
    consent(claude_engine)
    error = failure(claude_engine.send("pip", "Hi"))
    assert error.code == "paid_usage"
    # The reply that revealed it is still counted.
    assert claude_engine.store.run(error.run_id)["provider_calls"][0]["input_tokens"] == 70
    assert failure(claude_engine.send("pip", "Hi")).code == "paid_usage"
    assert len(fake.requests()) == 1


@pytest.mark.parametrize("login", ["none", "api_key"])
def test_only_a_subscription_sign_in_is_accepted(fake, login):
    fake.set(login=login)
    assert failure(fake.provider.complete(request())).code == "provider_login"
    assert fake.requests() == []
    fake.set(login="claude.ai")
    assert asyncio.run(fake.provider.complete(request())).content == "Hello."


def alive(pid):
    if os.name == "nt":
        import win32api
        import win32con
        import win32process

        try:
            handle = win32api.OpenProcess(
                win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
        except win32api.error:
            return False
        return win32process.GetExitCodeProcess(handle) == win32con.STILL_ACTIVE
    try:
        return "State:\tZ" not in Path(f"/proc/{pid}/status").read_text()
    except FileNotFoundError:
        return False


@pytest.mark.parametrize("how", ["stop", "timeout"])
def test_stop_and_timeout_end_the_whole_process_tree(claude_engine, fake, monkeypatch, how):
    fake.set(turns=[{"hang": True}, {"reply": REPLY}])
    consent(claude_engine)
    pids = fake.folder / "pids"
    if how == "timeout":
        monkeypatch.setattr("arogo.subscription_cli.TURN_SECONDS", 3)

    async def scenario():
        await fake.provider.verified("haiku")
        task = asyncio.create_task(claude_engine.send("pip", "Hi"))
        for _ in range(200):
            if pids.exists() and len(pids.read_text().split()) == 2:
                break
            await asyncio.sleep(0.05)
        started = pids.read_text().split()
        assert all(alive(pid) for pid in started)
        if how == "stop":
            task.cancel()
        with pytest.raises((asyncio.CancelledError, ArogoError)):
            await task
        return started

    started = asyncio.run(scenario())
    for _ in range(40):
        if not any(alive(pid) for pid in started):
            break
        time.sleep(0.05)
    assert not any(alive(pid) for pid in started)
    status = claude_engine.billing.status()["subscriptions"]["claude"]
    assert (status["requests"], status["unknown_usage"]) == (1, 1)
    assert asyncio.run(claude_engine.send("pip", "Again"))["response"] == "Hello."


def test_finished_reply_does_not_wait_for_the_program(fake):
    fake.set(turns=[{"reply": REPLY, "lingers": True}])
    asyncio.run(fake.provider.refresh(fake.provider.command))
    started = time.monotonic()
    asyncio.run(fake.provider.complete(request()))
    assert time.monotonic() - started < 20


def test_sign_in_status_and_disconnect_through_the_api(tmp_path, fake, config):
    fake.set(login="none")
    app = create_app(
        tmp_path / "api.db",
        providers={"deterministic": DeterministicProvider(), "claude": fake.provider},
    )
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/subscriptions/codex").status_code == 404
        before = client.get("/subscriptions/claude").json()
        assert (before["safety_check"], before["account"]["connected"]) == ("passed", False)
        waiting = client.post("/subscriptions/claude/connect").json()
        assert waiting == {"state": "waiting", "url": "https://claude.example/authorize?x=1"}
        code = client.post("/subscriptions/claude/code", json={"code": "good"})
        assert code.status_code == 204
        for _ in range(100):
            after = client.get("/subscriptions/claude")
            if after.json()["signin"]["state"] != "waiting":
                break
            time.sleep(0.05)
        assert after.json()["account"] == {"connected": True, "method": "claude.ai", "plan": "pro"}
        assert after.json()["signin"] == {"state": "connected", "url": None}
        assert "private@example.test" not in after.text
        assert client.post("/subscriptions/claude/code", json={"code": "late"}).status_code == 409
        gone = client.post("/subscriptions/claude/disconnect").json()
        assert gone["account"]["connected"] is False


def test_api_requires_explicit_consent(tmp_path, fake):
    app = create_app(
        tmp_path / "api.db",
        providers={"deterministic": DeterministicProvider(), "claude": fake.provider},
    )
    with TestClient(app, base_url="http://localhost") as client:
        choice = {"mode": "model", "model": "haiku", "provider": "claude"}
        assert client.post("/agents/pip/model", json=choice).status_code == 403
        digest = client.get("/spending").json()["profiles"]["pip"]
        approval = {"provider": "claude", "model": "haiku", "profile_digest": digest}
        path = "/agents/pip/subscription-authorization"
        assert client.post(path, json=approval).status_code == 422
        approval |= {"approve": True, "share_context": True}
        assert client.post(path, json=approval | {"provider": "codex"}).status_code == 503
        assert client.post(path, json=approval).status_code == 200
        assert client.post("/agents/pip/model", json=choice).status_code == 200


def test_subscriptions_are_off_unless_the_host_enables_them(tmp_path, monkeypatch):
    monkeypatch.delenv("AROGO_SUBSCRIPTIONS", raising=False)
    monkeypatch.delenv("AROGO_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("AROGO_CLOUD_MODELS_PATH", raising=False)
    with TestClient(create_app(tmp_path / "off.db"), base_url="http://localhost") as client:
        assert "claude" not in client.get("/health").json()["providers"]
    monkeypatch.setenv("AROGO_SUBSCRIPTIONS", "claude")
    with TestClient(create_app(tmp_path / "on.db"), base_url="http://localhost") as client:
        assert "claude" in client.get("/health").json()["providers"]


def test_reasoning_and_provider_state_are_not_forwarded():
    message = Message(role="assistant", content="Hi", thinking="PRIVATE", provider_state={"x": 1})
    assert "PRIVATE" not in conversation(request(message), "")


def test_program_lookup_and_environment_are_explicit(tmp_path, monkeypatch):
    monkeypatch.setenv("AROGO_CLAUDE_PATH", "")
    assert find("claude") is None
    monkeypatch.delenv("AROGO_CLAUDE_PATH")
    monkeypatch.setenv("PATH", "." + os.pathsep + str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("arogo.cli_process._registered_path", lambda: [".", "relative"])
    assert find("claude") is None
    # A program installed while Arogo is open is found without restarting it.
    program = tmp_path / "new" / ("claude.exe" if os.name == "nt" else "claude")
    program.parent.mkdir()
    program.write_text("")
    program.chmod(0o755)
    monkeypatch.setattr("arogo.cli_process._registered_path", lambda: [str(program.parent)])
    assert find("claude") == str(program)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert "OPENAI_API_KEY" not in environment()


def test_schema_9_database_keeps_choices_and_consent(tmp_path, config):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        for item in sorted(files("arogo").joinpath("migrations").iterdir(), key=lambda p: p.name):
            if item.name < "010":
                db.executescript(item.read_text())
        db.execute(
            "INSERT INTO agents(id, config) VALUES (?,?)", (config.id, config.model_dump_json())
        )
        db.execute(
            "INSERT INTO model_preferences(agent_id,mode,model,provider) "
            "VALUES ('pip','model','m','openai')"
        )
        db.execute("INSERT INTO cloud_authorizations VALUES ('pip','openai','m','p','r',1)")
        db.execute("PRAGMA user_version=9")
    store = Store(path)
    assert store.model_preference("pip").provider == "openai"
    with store.connect() as db:
        assert tuple(db.execute("SELECT * FROM cloud_authorizations").fetchone()) == (
            "pip",
            "openai",
            "m",
            "p",
            "r",
            1,
        )
    store.save_model_preference(
        "pip", ModelPreference(mode="model", model="haiku", provider="claude")
    )
