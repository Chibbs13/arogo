import asyncio
import json
from uuid import uuid4

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import ModelPreference, ProviderResponse, ToolCall, Usage
from arogo.ollama import LocalModels
from arogo.providers import Capabilities, DeterministicProvider
from arogo.routing import ModelProfile, assess, escalate, select
from arogo.store import Store
from arogo.tools import default_registry

SCHEMAS = default_registry().schemas


def profile(model, tier, size, **extra):
    defaults = {"context_tokens": 32_768, "tools": True, "tier_source": "configured"}
    return ModelProfile("ollama", model, True, tier=tier, size_bytes=size, **(defaults | extra))


FLEET = [
    profile("small:1b", "simple", 1_000),
    profile("mid:4b", "moderate", 4_000, thinking=True),
    profile("coder:7b", "moderate", 7_000, domains=("code",)),
    profile("large:14b", "complex", 14_000, thinking=True),
]


@pytest.fixture
def agent(config):
    return config.model_copy(
        update={"id": "atlas", "provider": "ollama", "model": "mid:4b", "allowed_tools": ()}
    )


def judged(agent, message, schemas=(), estimate=1_000, context=32_768):
    return assess(agent, message, schemas, estimate, context)


def choose(agent, message, profiles=FLEET, mode="auto", model=None, budget=None, schemas=()):
    preference = ModelPreference(mode=mode, model=model)
    return select(agent, preference, judged(agent, message, schemas), profiles, 1_024, budget)


# Difficulty assessment


def test_assessment_is_deterministic_and_explains_its_signals(agent):
    assert judged(agent, "Hello there").difficulty == "simple"
    proof = judged(agent, "Prove that the sum of two even numbers is even.")
    assert (proof.difficulty, proof.domain) == ("moderate", "math")
    assert "proof or advanced mathematics (+2)" in proof.signals
    hard = judged(
        agent,
        "Design and implement a cache:\n1. write the class\n2. add tests\n3. compare trade-offs"
        "\n```python\ndef get(key):\n    pass\n```",
    )
    assert hard.difficulty == "complex" and hard.domain == "code"
    assert judged(agent, "Prove it").signals == judged(agent, "Prove it").signals


def test_length_alone_and_simple_arithmetic_stay_simple(agent):
    assert judged(agent, "words " * 400).difficulty == "simple"
    assert judged(agent, "What is 7 times 8? 2 + 2").difficulty == "simple"


def test_structural_and_agent_signals(agent, config):
    tools = SCHEMAS(config)
    assert "tool-assisted agent (+1)" in judged(agent, "add these", tools).signals
    assert "large context (+1)" in judged(agent, "hi", estimate=20_000).signals
    floored = judged(agent.model_copy(update={"min_difficulty": "complex"}), "hi")
    assert floored.difficulty == "complex" and "agent minimum complex" in floored.signals


# Selection policy


def test_least_expensive_suitable_model_per_difficulty(agent):
    assert choose(agent, "Hello").model == "small:1b"
    assert choose(agent, "Prove that 2 is prime.").model == "mid:4b"
    assert choose(agent, "Fix this bug in my python function").model == "coder:7b"
    hard = "Plan, then derive the integral, then compare trade-offs and finally prove it."
    chosen = choose(agent, hard)
    assert chosen.model == "large:14b" and chosen.difficulty == "complex"
    assert "Smallest suitable model" in chosen.reason


def test_single_installed_model_needs_no_routing_choice(agent):
    only = [profile("mid:4b", "moderate", 4_000)]
    chosen = choose(agent, "Plan, then derive, then prove and compare.", only)
    assert chosen.model == "mid:4b"
    assert chosen.reason.startswith("Only compatible local model")
    assert "No model is rated complex" in chosen.reason


def test_unavailable_incompatible_and_oversized_models_are_rejected(agent, config):
    fleet = [
        ModelProfile("ollama", "gone:1b", False, unavailable_reason="spending_disabled"),
        profile("notools:1b", "simple", 500, tools=False),
        profile("tiny-context:1b", "simple", 600, context_tokens=1_500),
        *FLEET,
    ]
    tools = SCHEMAS(config)
    chosen = choose(agent, "add 2 and 3", fleet, schemas=tools)
    assert chosen.model == "small:1b"
    assert chosen.rejected["gone:1b"].startswith("unavailable")
    assert chosen.rejected["notools:1b"] == "no verified tool support"
    assert chosen.rejected["tiny-context:1b"] == "insufficient context capacity"
    sized = [profile("big:70b", "complex", 40, memory_estimate_bytes=10**12)]
    with pytest.raises(ArogoError) as caught:
        choose(agent, "hello", sized, budget=10**9)
    assert caught.value.code == "no_compatible_model"


def test_agent_restriction_profile_mode_and_explicit_override(agent):
    restricted = agent.model_copy(update={"allowed_models": ("mid:4b", "large:14b")})
    assert choose(restricted, "Hello").model == "mid:4b"
    assert choose(agent, "Plan, derive, prove, compare.", mode="profile").model == "mid:4b"
    explicit = choose(agent, "Hello", mode="model", model="large:14b")
    assert (explicit.model, explicit.reason) == ("large:14b", "Explicit user selection.")
    for missing in ("absent:1b", "small:1b"):
        fleet = [p for p in FLEET if p.model != "small:1b"] if missing == "small:1b" else FLEET
        with pytest.raises(ArogoError) as caught:
            choose(agent, "Hello", fleet, mode="model", model=missing)
        assert caught.value.code == "model_unavailable"


def test_escalation_is_bounded_and_limited_to_identifiable_failures(agent):
    picked = choose(agent, "Hello")
    args = (judged(agent, "Hello"), FLEET, agent, 1_024, None)
    assert escalate(picked, "tool_denied", *args) is None
    assert escalate(picked, "output_limit", *args) is None
    assert escalate(picked, "provider_protocol", *args) == "mid:4b"
    assert picked.escalations == [
        {"from": "small:1b", "to": "mid:4b", "cause": "invalid model output"}
    ]
    assert escalate(picked, "provider_protocol", *args) is None
    pinned = choose(agent, "Hello", mode="model", model="small:1b")
    assert escalate(pinned, "provider_protocol", *args) is None
    wide = [
        profile("small:1b", "simple", 1),
        profile("wide:4b", "simple", 2, context_tokens=65_536),
    ]
    narrow = choose(agent, "Hello", wide)
    assert escalate(narrow, "", judged(agent, "Hello"), wide, agent, 1_024, None, True) == "wide:4b"


# Engine integration with a controlled two-model provider (not live measurements)


def reply(request, content="", calls=(), finish=None):
    return ProviderResponse(
        request_id=str(uuid4()),
        content=content,
        tool_calls=calls,
        finish_reason=finish or ("tool_calls" if calls else "stop"),
        usage=Usage(input_tokens=10, output_tokens=5),
    )


class Fleet(DeterministicProvider):
    def __init__(self, script):
        self.capabilities = Capabilities(("small", "large"), True, 1_000_000, "free")
        self.script = script
        self.requests = []

    def profiles(self, provider_id):
        return [
            profile("small", "simple", 1, context_tokens=1_000_000),
            profile("large", "complex", 9, context_tokens=1_000_000, thinking=True),
        ]

    async def complete(self, request):
        self.requests.append(request)
        return self.script(request)


@pytest.fixture
def fleet_engine(store, config):
    store.seed(config.model_copy(update={"id": "atlas", "name": "Atlas", "model": "small"}))
    store.save_model_preference("atlas", ModelPreference(mode="auto"))
    return Engine(store, {"deterministic": Fleet(lambda r: reply(r, "ok"))}, default_registry())


def send(engine, content, agent="atlas"):
    return asyncio.run(engine.send(agent, content))


def test_engine_routes_and_records_measured_and_estimated_usage(fleet_engine, store):
    result = send(fleet_engine, "Hello")
    selection = result["run"]["selection"]
    assert (selection["mode"], selection["model"]) == ("auto", "small")
    call = result["run"]["provider_calls"][0]
    assert call["model"] == "small" and call["duration_ms"] >= 0
    assert call["estimated_input_tokens"] >= call["input_tokens"]
    row = store.history("atlas")[-1]
    assert row["run_selection"]["difficulty"] == "simple"
    assert row["run_usage"]["calls"] == 1


def test_malformed_tool_call_escalates_once_without_executing(fleet_engine, store):
    def script(request):
        if request.model == "small":
            bad = ToolCall(id=str(uuid4()), name="add", arguments={"a": "two"})
            return reply(request, calls=(bad,))
        return reply(request, "Escalated answer.")

    fleet_engine.providers["deterministic"].script = script
    result = send(fleet_engine, "Hello")
    assert result["response"] == "Escalated answer."
    run = result["run"]
    assert [c["model"] for c in run["provider_calls"]] == ["small", "large"]
    assert [r["status"] for r in run["tool_receipts"]] == ["denied"]
    assert run["selection"]["escalations"][0]["cause"] == "malformed tool arguments"


def test_escalation_never_replays_completed_tool_calls(fleet_engine, store):
    def script(request):
        last = request.messages[-1]
        if last.role == "user":
            return reply(
                request, calls=(ToolCall(id=str(uuid4()), name="add", arguments={"a": 2, "b": 3}),)
            )
        if request.model == "small":
            return reply(request, "   ")  # Invalid empty final answer.
        return reply(request, f"Result {last.content}")

    fleet_engine.providers["deterministic"].script = script
    result = send(fleet_engine, "add 2 and 3")
    receipts = result["run"]["tool_receipts"]
    assert [r["status"] for r in receipts] == ["succeeded"]
    assert result["response"] == 'Result {"sum":5}'
    large = fleet_engine.providers["deterministic"].requests[-1]
    assert large.model == "large" and large.messages[-1].role == "tool"


def test_escalation_is_bounded_and_explicit_selection_is_never_replaced(fleet_engine, store):
    provider = fleet_engine.providers["deterministic"]
    provider.script = lambda r: reply(r, "   ")
    with pytest.raises(ArogoError) as caught:
        send(fleet_engine, "Hello")
    assert caught.value.code == "provider_protocol"
    assert [r.model for r in provider.requests] == ["small", "large"]
    provider.requests.clear()
    store.save_model_preference("atlas", ModelPreference(mode="model", model="small"))
    with pytest.raises(ArogoError):
        send(fleet_engine, "Hello")
    assert [r.model for r in provider.requests] == ["small"]


def test_profile_mode_keeps_existing_behavior_and_grants_nothing(fleet_engine, store, config):
    store.save_model_preference("atlas", ModelPreference(mode="profile"))
    before = store.agent("atlas")
    provider = fleet_engine.providers["deterministic"]
    send(fleet_engine, "Plan, derive, prove and compare the trade-offs.")
    store.save_model_preference("atlas", ModelPreference(mode="auto"))
    send(fleet_engine, "Plan, derive, prove and compare the trade-offs.")
    assert [r.model for r in provider.requests] == ["small", "large"]
    assert provider.requests[0].tools == provider.requests[1].tools
    assert store.agent("atlas") == before


# API, registry discovery and configuration


TAGS = {
    "models": [
        {"name": "qwen3:4b", "size": 2_500_000_000, "digest": "d1"},
        {"name": "qwen3:1.7b", "size": 1_400_000_000, "digest": "d2"},
        {"name": "gpt-oss:120b-cloud", "size": 384, "digest": "d3"},
    ]
}


def show(model):
    size = {"qwen3:4b": "4.0B", "qwen3:1.7b": "2.0B"}.get(model, "116.8B")
    return {
        "capabilities": ["completion", "tools", "thinking"],
        "details": {
            "format": "gguf",
            "parameter_size": size,
            "quantization_level": "Q4_K_M",
            "family": "qwen3",
        },
        "thinking": {"values": [False, True]},
        "model_info": {"general.architecture": "qwen3", "qwen3.context_length": 40_960},
    }


def ollama(monkeypatch, chats):
    def serve(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json=TAGS)
        if req.url.path == "/api/show":
            return httpx.Response(200, json=show(json.loads(req.content)["model"]))
        payload = json.loads(req.content)
        chats.append(payload["model"])
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": "Hi."},
                "prompt_eval_count": 50,
                "eval_count": 3,
            },
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "arogo.api.httpx.AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(serve), **kw),
    )
    monkeypatch.setenv("AROGO_OLLAMA_MODEL", "qwen3:4b")


def test_master_adopts_an_explicitly_selected_local_model(tmp_path, monkeypatch):
    chats = []
    ollama(monkeypatch, chats)
    path = tmp_path / "s.sqlite3"

    def start(model):
        monkeypatch.setenv("AROGO_OLLAMA_MODEL", model)
        return TestClient(create_app(path), base_url="http://localhost")

    with start("qwen3:4b") as api:
        api.post("/agents/arogo/messages", json={"content": "Hello"})
    store = Store(path)
    before = store.agent("arogo")
    edited = before.model_copy(
        update={
            "instructions": before.instructions + " Operator note.",
            "allowed_tools": ("read_catalog", "create_agent", "propose_tools"),
        }
    )
    store.upgrade_agent(before, edited)
    history = store.history("arogo")
    with start("qwen3:1.7b") as api:
        api.post("/agents/arogo/messages", json={"content": "Again"})
    after = store.agent("arogo")
    # Only the model changes: operator edits, tools, limits and history are preserved.
    assert after == edited.model_copy(
        update={
            "model": "qwen3:1.7b",
            "instructions": edited.instructions.replace("qwen3:4b", "qwen3:1.7b"),
        }
    )
    assert after.instructions.endswith("Operator note.")
    assert store.history("arogo")[: len(history)] == history
    assert chats == ["qwen3:4b", "qwen3:1.7b"]
    # An unverified model never replaces the working one.
    with pytest.raises(ArogoError) as caught, start("absent:1b"):
        pass
    assert caught.value.code == "master_model_mismatch"
    assert store.agent("arogo") == after


def test_discovery_registry_and_operator_model_control(tmp_path, config, monkeypatch):
    chats = []
    ollama(monkeypatch, chats)
    monkeypatch.setenv("AROGO_MODEL_MEMORY_GB", "8")
    with TestClient(create_app(tmp_path / "s.sqlite3"), base_url="http://localhost") as api:
        listed = {m["model"]: m for m in api.get("/models").json()["models"]}
        assert listed["qwen3:4b"]["tier"] == "moderate"
        assert listed["qwen3:1.7b"]["tier"] == "simple"
        assert listed["qwen3:1.7b"]["tier_source"] == "inferred from parameters"
        assert listed["gpt-oss:120b-cloud"]["available"] is False
        assert listed["gpt-oss:120b-cloud"]["unavailable_reason"] == "spending_disabled"
        assert api.get("/models").json()["memory_budget_source"] == "configured"
        engine = api.app.state.engine
        engine.store.seed(
            config.model_copy(
                update={
                    "id": "euclid",
                    "provider": "ollama",
                    "model": "qwen3:4b",
                    "allowed_tools": (),
                    "allowed_models": ("qwen3:4b",),
                }
            )
        )
        denied = api.post("/agents/euclid/model", json={"mode": "model", "model": "qwen3:1.7b"})
        assert denied.status_code == 403
        bad = api.post("/agents/arogo/model", json={"mode": "model", "model": "absent:1b"})
        assert bad.json()["error"]["code"] == "unsupported_model"
        assert api.post("/agents/arogo/model", json={"mode": "auto"}).status_code == 200
        assert api.post("/agents/arogo/messages", json={"content": "Hello"}).status_code == 200
        assert chats[-1] == "qwen3:4b"  # Arogo's tools mark the work moderate.
        assert api.post("/agents/euclid/model", json={"mode": "auto"}).status_code == 200
        api.post("/agents/euclid/messages", json={"content": "Hello"})
        assert chats[-1] == "qwen3:4b"  # Restricted to its allowed model.
        observed = {m["model"]: m for m in api.get("/models").json()["models"]}
        assert observed["qwen3:4b"]["observed"]["calls"] == 2
        assert api.get("/models").json()["preferences"]["arogo"]["mode"] == "auto"
        assert api.post("/models/refresh").status_code == 200


def test_legacy_profile_text_without_new_fields_still_upgrades(tmp_path, config):
    from arogo.architect import LEGACY_MASTER_TOOLS, master_config
    from arogo.store import Store

    store = Store(tmp_path / "legacy.sqlite3")
    legacy = master_config("deterministic", "deterministic-v1").model_copy(
        update={"allowed_tools": LEGACY_MASTER_TOOLS}
    )
    raw = json.loads(legacy.model_dump_json())
    del raw["allowed_models"], raw["min_difficulty"]
    with store.connect() as db:
        db.execute("INSERT INTO agents(id, config) VALUES ('arogo', ?)", (json.dumps(raw),))
    with TestClient(
        create_app(store.path, master=master_config("deterministic", "deterministic-v1")),
        base_url="http://localhost",
    ) as api:
        assert "propose_skill" in api.get("/agents").json()[0]["allowed_tools"]


def test_architect_rejects_unknown_or_inconsistent_model_restrictions(store, config):
    from arogo.architect import Architect, CreationRequest, master_config

    store.seed(master_config("deterministic", "deterministic-v1"))
    engine = Engine(store, {"deterministic": DeterministicProvider()}, default_registry())
    architect = Architect(engine)
    engine.tools = architect.registry()
    for allowed in (("absent",), ("deterministic-v1", "absent")):
        candidate = config.model_copy(update={"id": "nova", "allowed_models": allowed})
        with pytest.raises(ArogoError) as caught:
            asyncio.run(architect.propose(CreationRequest(config=candidate)))
        assert caught.value.code == "unsupported_model"


def test_local_models_requires_selected_model_and_never_falls_back(monkeypatch):
    async def check():
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    json=TAGS
                    if req.url.path == "/api/tags"
                    else show(json.loads(req.content)["model"]),
                )
            ),
            trust_env=False,
        ) as client:
            registry = LocalModels(client, "absent:1b")
            with pytest.raises(ArogoError) as caught:
                await registry.verify()
            assert caught.value.code == "model_not_installed"
            restricted = LocalModels(client, "qwen3:4b", allowed=("qwen3:4b",))
            await restricted.verify()
            assert restricted.capabilities.models == ("qwen3:4b",)

    asyncio.run(check())
