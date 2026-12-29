"""Offline cloud wire, authorization and cumulative exposure regression tests."""

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.resources import files

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from arogo.api import create_app
from arogo.architect import Architect, master_config
from arogo.cloud import CloudModel, CloudProvider, configured_models
from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import BudgetApproval, CloudApproval, ModelPreference, Skill, ToolGrant, Usage
from arogo.money import Price, nanos, parse_usd
from arogo.providers import DeterministicProvider
from arogo.store import Store
from arogo.tool_proposals import GrantDecision, GrantRequest
from arogo.tools import default_registry


def model(provider="openai", **changes):
    return CloudModel.model_validate(
        {
            "provider": provider,
            "model": "mock-model",
            "context_tokens": 20_000,
            "max_output_tokens": 2048,
            "tools": True,
            "price_revision": "test-only",
            "valid_until": "2099-01-01T00:00:00Z",
            "rates": {
                "input": "1",
                "output": "2",
                "cache_read": "0.1",
                "cache_write_5m": "1.25",
                "cache_write_1h": "2",
                "cache_write_30m": "1.25",
            },
            **changes,
        }
    )


def raw_response(provider, *, tool=False, usage=None):
    if provider == "openai":
        items = (
            [
                {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "add",
                    "arguments": '{"a":2,"b":3}',
                }
            ]
            if tool
            else [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Five."}],
                }
            ]
        )
        return {
            "id": "resp_1",
            "model": "mock-model",
            "status": "completed",
            "output": items,
            "usage": usage
            or {
                "input_tokens": 100,
                "output_tokens": 10,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            },
        }
    return {
        "id": "msg_1",
        "model": "mock-model",
        "stop_reason": "tool_use" if tool else "end_turn",
        "content": [{"type": "tool_use", "id": "call_1", "name": "add", "input": {"a": 2, "b": 3}}]
        if tool
        else [{"type": "text", "text": "Five."}],
        "usage": usage or {"input_tokens": 100, "output_tokens": 10},
    }


def approve(engine, provider="openai", agent_id="pip", *, run_limit="1", budget="1"):
    billing = engine.billing
    billing.budget(
        BudgetApproval(
            limit_usd=budget, expected_revision=billing.status()["revision"], approve=True
        )
    )
    billing.authorize(
        agent_id,
        CloudApproval(
            provider=provider,
            model="mock-model",
            run_limit_usd=run_limit,
            profile_digest=billing.digest(engine.store.agent(agent_id)),
            offer_digest=engine.providers[provider].offer("mock-model").digest(),
            approve=True,
            share_context=True,
        ),
    )
    engine.store.save_model_preference(
        agent_id, ModelPreference(mode="model", model="mock-model", provider=provider)
    )


@pytest.fixture(params=["openai", "anthropic"])
def cloud_engine(request, store):
    provider = request.param
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(200, json=raw_response(provider, tool=len(requests) == 1))

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), headers={"Authorization": "Bearer TEST_ONLY"}
    )
    adapter = CloudProvider(provider, [model(provider)], client)
    engine = Engine(
        store, {"deterministic": DeterministicProvider(), provider: adapter}, default_registry()
    )
    yield engine, provider, requests
    asyncio.run(client.aclose())


def test_zero_default_and_cloud_model_selection_never_authorizes_egress(cloud_engine):
    engine, provider, requests = cloud_engine
    assert engine.billing.status()["limit_usd"] == 0
    assert engine.store.agent("pip").limits.max_cost_usd == 0
    engine.store.save_model_preference(
        "pip", ModelPreference(mode="model", model="mock-model", provider=provider)
    )
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "hello"))
    assert caught.value.code == "cloud_authorization_required"
    assert not requests


def test_new_capability_requires_new_cloud_context_consent_without_resetting_budget(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)
    service = Architect(engine).grants
    tool = engine.tools.tools["memory_get"]
    proposal = service.propose(
        GrantRequest(
            agent_id="pip",
            tools=(
                ToolGrant(
                    tool=tool.name,
                    digest=tool.digest(),
                    justification="Read own notes with provenance.",
                ),
            ),
        )
    )
    service.decide(proposal["id"], GrantDecision(approve=True, digest=proposal["digest"]))
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "This expanded context is not approved for cloud use."))
    assert caught.value.code == "cloud_authorization_required" and not requests
    assert engine.billing.status()["limit_usd"] == "1"
    assert engine.billing.status()["held_usd"] == 0


def test_tools_shared_engine_usage_and_independent_local_defaults(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)
    result = asyncio.run(engine.send("pip", "add two and three"))
    assert result["response"] == "Five."
    run = result["run"]
    assert run["selection"]["provider"] == provider
    assert run["tool_receipts"][0]["result"] == '{"sum":5}'
    assert len(run["provider_calls"]) == 2
    assert all(c["cost_nanos"] == 120_000 for c in run["provider_calls"])
    assert all(c["status"] == "settled" for c in run["cloud_attempts"])
    assert engine.billing.status()["spent_usd"] == "0.00024"
    assert engine.billing.status()["held_usd"] == 0
    assert len(requests) == 2
    payload = json.loads(requests[1].content)
    if provider == "openai":
        assert requests[0].url == "https://api.openai.com/v1/responses"
        assert payload["store"] is False
        assert payload["tools"][0]["strict"] is False
        assert payload["input"][-1] == {
            "type": "function_call_output",
            "call_id": "call_1",
            "output": '{"sum":5}',
        }
        assert payload["service_tier"] == "default"
    else:
        assert requests[0].url == "https://api.anthropic.com/v1/messages"
        assert requests[0].headers["anthropic-version"] == "2026-10-21"
        assert payload["messages"][-1]["content"][0]["tool_use_id"] == "call_1"
        assert payload["service_tier"] == "standard_only"
    assert requests[0].headers["authorization"] == "Bearer TEST_ONLY"
    # Returning to local never invokes the cloud or forgets cumulative costs.
    engine.store.save_model_preference("pip", ModelPreference())
    asyncio.run(engine.send("pip", "hello again"))
    assert len(requests) == 2
    restarted = Store(engine.store.path)
    assert restarted.agent("pip").provider == "deterministic"
    assert restarted.history("pip")[-1]["payload"]["content"] == "Offline demo: hello again"
    assert (
        Engine(restarted, engine.providers, engine.tools).billing.status()["spent_usd"] == "0.00024"
    )


@pytest.mark.parametrize(
    "run_limit,budget,code",
    [
        ("0", "1", "spending_disabled"),
        ("1", "0", "spending_limit"),
        ("0.001", "1", "run_spending_limit"),
    ],
)
def test_limits_block_before_http(cloud_engine, run_limit, budget, code):
    engine, provider, requests = cloud_engine
    approve(engine, provider, run_limit=run_limit, budget=budget)
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "hello"))
    assert caught.value.code == code
    assert not requests
    assert engine.billing.status()["held_usd"] == 0


def test_revocation_and_profile_changes_invalidate_context_consent(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)
    engine.billing.revoke("pip")
    with pytest.raises(ArogoError):
        asyncio.run(engine.send("pip", "hello"))
    approve(engine, provider)
    old = engine.store.agent("pip")
    engine.store.upgrade_agent(old, old.model_copy(update={"instructions": "Changed instructions"}))
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "hello"))
    assert caught.value.code == "cloud_authorization_required"
    assert not requests


def test_atomic_cross_agent_reservations_survive_restart(cloud_engine, config):
    engine, provider, _ = cloud_engine
    engine.store.seed(config.model_copy(update={"id": "second"}))
    approve(engine, provider, budget="0.05")
    approve(engine, provider, agent_id="second", budget="0.05")
    runs = {a: engine.store.start(a, "hello") for a in ("pip", "second")}

    def reserve(agent_id):
        try:
            return engine.billing.reserve(
                engine.store.agent(agent_id), runs[agent_id], 0, provider, "mock-model", 1000
            )
        except ArogoError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, runs))
    assert results.count("spending_limit") == 1
    assert engine.billing.status()["held_usd"] == "0.042"
    engine.store.recover()
    assert engine.billing.status()["held_usd"] == "0.042"
    with engine.store.connect() as db:
        assert db.execute("SELECT status FROM cloud_attempts").fetchone()[0] == "uncertain"
    with pytest.raises(ArogoError) as caught:
        engine.billing.budget(BudgetApproval(limit_usd=0, expected_revision=2, approve=True))
    assert caught.value.code == "budget_exposure"
    # Starting a new conversation never resets exposure.
    engine.store.new_conversation("pip")
    assert engine.billing.status()["held_usd"] == "0.042"


def test_cancellation_holds_exposure_without_retry(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)

    async def exercise():
        entered = asyncio.Event()

        async def handler(request):
            requests.append(request)
            entered.set()
            await asyncio.Event().wait()

        engine.providers[provider].client._transport = httpx.MockTransport(handler)
        task = asyncio.create_task(engine.send("pip", "hello"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert len(requests) == 1
    status = engine.billing.status()
    assert status["spent_usd"] == 0 and status["held_usd"] != 0
    engine.store.recover()
    assert engine.billing.status()["held_usd"] == status["held_usd"]


@pytest.mark.parametrize(
    "failure", ["http", "usage", "content", "length", "overrun", "tool_denied"]
)
def test_failure_usage_is_settled_or_held_honestly(cloud_engine, failure):
    engine, provider, requests = cloud_engine
    approve(engine, provider)

    def handler(request):
        requests.append(request)
        raw = raw_response(provider, tool=failure == "tool_denied")
        if failure == "http":
            return httpx.Response(429, text="PRIVATE RAW ERROR")
        if failure == "usage":
            raw.pop("usage")
        if failure == "content":
            raw["output" if provider == "openai" else "content"] = [{"type": "unsupported"}]
        if failure == "length":
            raw["status" if provider == "openai" else "stop_reason"] = (
                "incomplete" if provider == "openai" else "max_tokens"
            )
        if failure == "overrun":
            raw["usage"]["input_tokens"] = 30_000
        if failure == "tool_denied":
            items = raw["output" if provider == "openai" else "content"]
            items[0]["name"] = "delete_files"
        return httpx.Response(200, json=raw)

    engine.providers[provider].client._transport = httpx.MockTransport(handler)
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "hello"))
    assert "PRIVATE" not in caught.value.message
    assert len(requests) == 1
    status = engine.billing.status()
    if failure in {"http", "usage"}:
        assert status["held_usd"] != 0 and status["spent_usd"] == 0
    else:
        assert status["held_usd"] == 0 and status["spent_usd"] != 0
    assert status["suspended"] == (failure == "overrun")
    if failure == "overrun":
        engine.store.recover()
        with pytest.raises(ArogoError) as stopped:
            asyncio.run(engine.send("pip", "hello again"))
        assert stopped.value.code == "spending_suspended"
        assert len(requests) == 1
        engine.store.save_model_preference("pip", ModelPreference())
        assert asyncio.run(engine.send("pip", "local still works"))["response"] == (
            "Offline demo: local still works"
        )


def test_exact_prices_cache_categories_and_rounding():
    price = Price("test", "2099-01-01T00:00:00Z", 1000, 2000, 100, 1250, 2000)
    usage = Usage(
        input_tokens=100,
        output_tokens=10,
        cache_read_input_tokens=20,
        cache_write_5m_input_tokens=10,
        cache_write_1h_input_tokens=5,
        reasoning_tokens=4,
    )
    assert price.charge(usage) == 1
    assert price.reserve(100, 10) == 1
    assert nanos(parse_usd("0.000000001")) == 1
    for invalid in (1, 0.1, True, "-1", "1e-3", "0.0000000001", "NaN"):
        with pytest.raises(ValueError):
            parse_usd(invalid)
    with pytest.raises(ValidationError):
        Usage(input_tokens=1, output_tokens=0, cache_read_input_tokens=2)


def test_host_configuration_does_not_discover_or_assume_models(tmp_path, monkeypatch):
    monkeypatch.delenv("AROGO_CLOUD_MODELS_PATH", raising=False)
    assert configured_models() == []
    path = tmp_path / "cloud.json"
    monkeypatch.setenv("AROGO_CLOUD_MODELS_PATH", str(path))
    path.write_text(json.dumps([model().model_dump(mode="json")]))
    assert configured_models() == [model()]
    path.write_text("[{}]")
    with pytest.raises(ArogoError, match="invalid models"):
        configured_models()


def test_operator_api_requires_exact_approval_and_keeps_text_default(tmp_path):
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=raw_response("openai")))
    )
    provider = CloudProvider("openai", [model()], client)
    with TestClient(
        create_app(
            tmp_path / "state.db",
            providers={"deterministic": DeterministicProvider(), "openai": provider},
            master=master_config("deterministic", "deterministic-v1"),
        ),
        base_url="http://127.0.0.1",
    ) as api:
        state = api.get("/spending").json()
        assert state["limit_usd"] == 0
        for invalid in (False, 1, "true"):
            assert (
                api.post(
                    "/spending/budget",
                    json={"limit_usd": "1", "expected_revision": 0, "approve": invalid},
                ).status_code
                == 422
            )
        assert (
            api.post(
                "/spending/budget", json={"limit_usd": "1", "expected_revision": 0, "approve": True}
            ).status_code
            == 200
        )
        assert (
            api.post(
                "/spending/budget", json={"limit_usd": "2", "expected_revision": 0, "approve": True}
            ).status_code
            == 409
        )
        approval = {
            "provider": "openai",
            "model": "mock-model",
            "run_limit_usd": "0.1",
            "profile_digest": state["profiles"]["arogo"],
            "offer_digest": state["models"][0]["digest"],
            "approve": True,
            "share_context": True,
        }
        assert (
            api.post(
                "/agents/arogo/cloud-authorization", json=approval | {"share_context": False}
            ).status_code
            == 422
        )
        assert (
            api.post(
                "/agents/arogo/cloud-authorization", json=approval | {"offer_digest": "0" * 64}
            ).status_code
            == 409
        )
        assert api.post("/agents/arogo/cloud-authorization", json=approval).status_code == 200
        # Authorization does not silently select a cloud model.
        assert api.get("/models").json()["preferences"] == {}
        assert (
            api.post("/agents/arogo/model", json={"mode": "auto", "provider": "openai"}).status_code
            == 422
        )
        assert (
            api.post(
                "/agents/arogo/model",
                json={"mode": "model", "provider": "openai", "model": "mock-model"},
            ).status_code
            == 200
        )
        assert (
            api.post("/agents/arogo/messages", json={"content": "hello"}).json()["response"]
            == "Five."
        )
        assert api.delete("/agents/arogo/cloud-authorization").status_code == 200
        assert api.post("/agents/arogo/messages", json={"content": "hello"}).status_code == 403
    asyncio.run(client.aclose())


def test_schema_7_migration_retains_usage_calibration_and_preferences(tmp_path, config):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        for migration in sorted(
            files("arogo").joinpath("migrations").iterdir(), key=lambda p: p.name
        ):
            if migration.name.startswith("008"):
                break
            db.executescript(migration.read_text())
        db.execute(
            "INSERT INTO agents(id,config) VALUES (?,?)", (config.id, config.model_dump_json())
        )
        db.execute("INSERT INTO runs(id,agent_id,status) VALUES ('r','pip','succeeded')")
        db.execute(
            "INSERT INTO provider_calls(run_id,provider,model,request_id,input_tokens,"
            "output_tokens,cost_usd,prompt_key,context_count) "
            "VALUES ('r','deterministic','deterministic-v1','receipt',123,9,0,'key',1)"
        )
        db.execute("INSERT INTO model_preferences(agent_id,mode,model) VALUES ('pip','auto',NULL)")
        db.execute(
            "INSERT INTO voice_preferences(agent_id,voice_uri,auto_read) "
            "VALUES ('pip','local-test',1)"
        )
        db.execute("PRAGMA user_version=7")
    store = Store(path)
    assert store.agent("pip") == config
    call = store.run("r")["provider_calls"][0]
    assert (call["request_id"], call["input_tokens"], call["prompt_key"], call["cost_usd"]) == (
        "receipt",
        123,
        "key",
        0,
    )
    assert store.model_preference("pip").mode == "auto"
    assert store.voice_preferences()["pip"].voice_uri == "local-test"


def test_new_agent_cannot_inherit_master_spending_authority(store, config):
    store.seed(master_config("deterministic", "deterministic-v1"))
    engine = Engine(store, {"deterministic": DeterministicProvider()}, default_registry())
    architect = Architect(engine)
    master = store.agent("arogo")
    store.upgrade_agent(
        master,
        master.model_copy(
            update={"limits": master.limits.model_copy(update={"max_cost_usd": parse_usd("1")})}
        ),
    )
    with pytest.raises(ArogoError, match="New agents"):
        architect.validate(
            config.model_copy(
                update={
                    "limits": config.limits.model_copy(update={"max_cost_usd": parse_usd("0.1")})
                }
            )
        )


def test_host_skill_content_change_requires_fresh_consent(cloud_engine):
    engine, provider, requests = cloud_engine
    old = engine.store.agent("pip")
    engine.skills["math"] = Skill(description="Math", instructions="Explain numbers")
    engine.store.upgrade_agent(old, old.model_copy(update={"skills": ("math",)}))
    approve(engine, provider)
    engine.skills["math"] = Skill(description="Math", instructions="Changed contents")
    with pytest.raises(ArogoError):
        asyncio.run(engine.send("pip", "hello"))
    assert not requests


def test_signed_continuation_is_preserved_only_within_its_run(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)
    state = (
        {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"}
        if provider == "openai"
        else {"type": "thinking", "thinking": "A short thought", "signature": "signed"}
    )

    def handler(request):
        requests.append(request)
        raw = raw_response(provider, tool=len(requests) == 1)
        if len(requests) == 1:
            raw["output" if provider == "openai" else "content"].insert(0, state)
        return httpx.Response(200, json=raw)

    engine.providers[provider].client._transport = httpx.MockTransport(handler)
    asyncio.run(engine.send("pip", "add numbers"))
    second = json.loads(requests[1].content)
    items = second["input"] if provider == "openai" else second["messages"][-2]["content"]
    assert state in items
    asyncio.run(engine.send("pip", "hello again"))
    assert "opaque" not in requests[2].content.decode()
    assert "signed" not in requests[2].content.decode()


def test_cache_and_reasoning_usage_normalization(cloud_engine):
    engine, provider, _ = cloud_engine
    adapter = engine.providers[provider]
    usage = {
        "input_tokens": 100,
        "output_tokens": 10,
        "input_tokens_details": {"cached_tokens": 20, "cache_write_tokens": 10},
        "output_tokens_details": {"reasoning_tokens": 4},
    }
    if provider == "anthropic":
        usage = {
            "input_tokens": 65,
            "output_tokens": 10,
            "cache_read_input_tokens": 20,
            "cache_creation_input_tokens": 15,
            "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 5},
            "output_tokens_details": {"thinking_tokens": 4},
        }
    measured = adapter.usage({"usage": usage})
    assert measured.input_tokens == 100 and measured.output_tokens == 10
    assert measured.cache_read_input_tokens == 20
    assert measured.reasoning_tokens == 4
    expected = 104_500 if provider == "openai" else 109_500
    assert adapter.offer("mock-model").price().charge(measured) == expected


def test_revoke_between_tool_steps_prevents_tool_result_egress(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)
    tool = engine.tools.tools["add"]

    async def revoke_during_tool(args):
        engine.billing.revoke("pip")
        return await tool.handler(args)

    engine.tools.tools["add"] = replace(tool, handler=revoke_during_tool)
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "add numbers"))
    assert caught.value.code == "cloud_authorization_required"
    assert len(requests) == 1
    assert engine.store.history("pip")[-1]["payload"]["role"] == "tool"


def test_price_changes_and_expiry_require_new_approval(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)
    adapter = engine.providers[provider]
    adapter.models["mock-model"] = model(provider, price_revision="changed")
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "hello"))
    assert caught.value.code == "cloud_authorization_required"
    adapter.models["mock-model"] = model(provider, valid_until="2000-01-01T00:00:00Z")
    with pytest.raises(ArogoError):
        asyncio.run(engine.send("pip", "hello"))
    assert not requests


def test_exact_cap_and_duplicate_settlement_are_idempotent(cloud_engine):
    engine, provider, _ = cloud_engine
    approve(engine, provider, budget="0.042", run_limit="0.042")
    run_id = engine.store.start("pip", "hello")
    attempt = engine.billing.reserve(
        engine.store.agent("pip"), run_id, 0, provider, "mock-model", 1000
    )
    assert engine.billing.status()["available_usd"] == 0

    async def metered():
        from arogo.models import Message
        from arogo.providers import Request

        request = Request(
            "mock-model", "instructions", (Message(role="user", content="test"),), (), 1000
        )
        return await engine.providers[provider].complete(request)

    response = asyncio.run(metered())
    for _ in range(2):
        engine.billing.settle(attempt, response, 1000, 1, {})
    assert len(engine.store.run(run_id)["provider_calls"]) == 1
    assert engine.billing.status()["spent_usd"] == "0.00012"
    assert engine.billing.status()["held_usd"] == 0


def test_transport_timeout_is_uncertain_and_has_no_retry(cloud_engine):
    engine, provider, requests = cloud_engine
    approve(engine, provider)

    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout("PRIVATE provider detail", request=request)

    engine.providers[provider].client._transport = httpx.MockTransport(timeout)
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "hello"))
    assert "PRIVATE" not in caught.value.message
    assert len(requests) == 1
    assert engine.billing.status()["held_usd"] != 0


def test_zero_keys_alone_and_invalid_config_never_trigger_cloud_http(tmp_path, monkeypatch):
    monkeypatch.delenv("AROGO_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("AROGO_CLOUD_MODELS_PATH", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "TEST_ONLY")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "TEST_ONLY")
    with TestClient(create_app(tmp_path / "keys.db"), base_url="http://127.0.0.1") as api:
        assert api.get("/health").json()["providers"] == ["deterministic"]
        assert api.get("/spending").json()["limit_usd"] == 0
        assert api.post("/agents/pip/messages", json={"content": "hello"}).status_code == 200
    monkeypatch.setenv("AROGO_CLOUD_MODELS_PATH", str(tmp_path / "missing.json"))
    with TestClient(create_app(tmp_path / "invalid.db"), base_url="http://127.0.0.1") as api:
        assert api.get("/spending").json()["configuration_error"]["code"] == "cloud_configuration"
        assert api.post("/agents/pip/messages", json={"content": "hello"}).status_code == 200


@pytest.mark.parametrize(
    "problem", ["missing_write_count", "wrong_model", "wrong_tier", "long_cache"]
)
def test_unapproved_openai_billing_cannot_settle_as_free(store, problem):
    requests = []

    def handler(request):
        requests.append(request)
        raw = raw_response("openai")
        if problem == "missing_write_count":
            raw["usage"]["input_tokens_details"].pop("cache_write_tokens")
        elif problem == "wrong_model":
            raw["model"] = "unapproved-model"
        elif problem == "wrong_tier":
            raw["service_tier"] = "priority"
        else:
            raw["prompt_cache_options"] = {"ttl": "12h"}
        return httpx.Response(200, json=raw)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    engine = Engine(
        store, {"openai": CloudProvider("openai", [model()], client)}, default_registry()
    )
    approve(engine)
    with pytest.raises(ArogoError):
        asyncio.run(engine.send("pip", "hello"))
    assert len(requests) == 1
    assert engine.billing.status()["held_usd"] != 0
    assert engine.billing.status()["spent_usd"] == 0
    asyncio.run(client.aclose())


def test_enabled_transport_is_secure_and_configuration_never_sends_on_startup(
    tmp_path, monkeypatch
):
    from arogo import api as api_module

    calls = []
    kwargs = []
    original = httpx.AsyncClient

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=raw_response("openai"))

    def client(**options):
        kwargs.append(options)
        return original(**options, transport=httpx.MockTransport(handler))

    path = tmp_path / "configured.json"
    path.write_text(json.dumps([model().model_dump(mode="json")]))
    monkeypatch.setenv("AROGO_CLOUD_MODELS_PATH", str(path))
    monkeypatch.setenv("OPENAI_API_KEY", "SECRET_TEST_VALUE")
    monkeypatch.delenv("AROGO_OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(api_module.httpx, "AsyncClient", client)
    with TestClient(create_app(tmp_path / "configured.db"), base_url="http://127.0.0.1") as api:
        assert not calls
        # The other client is the loopback one that looks for Ollama; it never holds a key.
        assert [k.get("base_url") for k in kwargs] == [None, "http://127.0.0.1:11434"]
        assert "headers" not in kwargs[1]
        for options in kwargs:
            assert options["trust_env"] is False
            assert options["follow_redirects"] is False
        assert "SECRET_TEST_VALUE" not in api.get("/spending").text
        assert "SECRET_TEST_VALUE" not in api.get("/models").text
        assert (
            api.post(
                "/agents/pip/model",
                json={"mode": "model", "model": "mock-model", "provider": "openai"},
            ).status_code
            == 403
        )
        assert not calls


def test_large_provider_overrun_totals_remain_inspectable(cloud_engine):
    engine, provider, _ = cloud_engine
    approve(engine, provider)
    run_id = engine.store.start("pip", "hello")
    first = engine.billing.reserve(
        engine.store.agent("pip"), run_id, 0, provider, "mock-model", 1000
    )
    with engine.store.connect() as db:
        db.execute(
            "UPDATE cloud_attempts SET status='settled',actual_nanos=? WHERE id=?",
            (9_000_000_000_000_000_000, first),
        )
        db.execute(
            "INSERT INTO cloud_attempts(id,run_id,step,provider,model,price,input_bound,"
            "output_bound,reserved_nanos,actual_nanos,status) "
            "SELECT 'other',run_id,1,provider,model,price,input_bound,output_bound,0,"
            "actual_nanos,'settled' FROM cloud_attempts WHERE id=?",
            (first,),
        )
    assert engine.billing.status()["spent_usd"] == "18000000000"
