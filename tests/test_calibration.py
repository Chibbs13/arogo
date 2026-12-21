import asyncio
from dataclasses import replace

import pytest

from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import ModelPreference, ProviderResponse, SkillDraft, Usage
from arogo.providers import Capabilities, DeterministicProvider, Request
from arogo.routing import ModelProfile
from arogo.tools import default_registry


class Measured(DeterministicProvider):
    """Fake full-prompt counter: about four bytes per token, plus template overhead.

    Like Qwen3, it renders whatever thinking the request carries; Arogo only sends
    current-run thinking.
    """

    def __init__(self, thinking=None, invalid=()):
        self.capabilities = Capabilities(
            ("m1", "m2"), True, 1_000_000, "free", prompt_revision="digest-1"
        )
        self.thinking = thinking
        self.invalid = set(invalid)
        self.actual = []

    def profiles(self, provider_id):
        return [
            ModelProfile(
                provider_id,
                "m1",
                True,
                context_tokens=1_000_000,
                tools=True,
                size_bytes=1,
                tier="simple",
                tier_source="configured",
            ),
            ModelProfile(
                provider_id,
                "m2",
                True,
                context_tokens=1_000_000,
                tools=True,
                size_bytes=2,
                tier="complex",
                tier_source="configured",
            ),
        ]

    async def complete(self, request):
        last = request.messages[-1]
        if last.role == "user" and not last.content.startswith("/add"):
            reply = ProviderResponse(
                request_id="measured",
                content="Noted.",
                finish_reason="stop",
                usage=Usage(input_tokens=0, output_tokens=2),
            )
        else:
            reply = await super().complete(request)
        actual = 200 + len(request.context_bytes()) // 4
        self.actual.append(actual)
        content = "" if request.model in self.invalid and not reply.tool_calls else reply.content
        return reply.model_copy(
            update={
                "content": content,
                "thinking": self.thinking,
                "usage": Usage(input_tokens=actual, output_tokens=reply.usage.output_tokens),
            }
        )


@pytest.fixture
def calibrated(store, config):
    store.seed(config.model_copy(update={"id": "atlas", "name": "Atlas", "model": "m1"}))
    return Engine(store, {"deterministic": Measured()}, default_registry())


def send(engine, content, agent="atlas"):
    return asyncio.run(engine.send(agent, content))


def calls(store, result):
    return store.run(result["run_id"])["provider_calls"]


def test_estimate_is_calibrated_from_the_previous_measured_call(calibrated, store):
    first = calls(store, send(calibrated, "hello"))[0]
    assert first["estimate_basis"] == "conservative"
    result = send(calibrated, "hello again")
    second = calls(store, result)[0]
    assert second["estimate_basis"] == "calibrated"
    assert second["input_tokens"] <= second["estimated_input_tokens"]
    added = Request(
        "m1", "", tuple(m for _, m in store.context_rows("atlas", "x", 10**6)[1:3]), (), 0
    )
    assert second["estimated_input_tokens"] == (
        first["input_tokens"] + len(added.context_bytes()) + 128 * 2
    )
    # The 4B context-fit check and the per-reply UI figure use the same estimate.
    assert result["run"]["selection"]["estimated_input_tokens"] == second["estimated_input_tokens"]
    row = store.history("atlas")[-1]
    assert row["run_usage"]["estimated_input_tokens"] == second["estimated_input_tokens"]


def test_tool_steps_in_one_run_calibrate_from_the_previous_step(calibrated, store):
    steps = calls(store, send(calibrated, "/add 2 3"))
    assert [c["estimate_basis"] for c in steps] == ["conservative", "calibrated"]
    assert all(c["input_tokens"] <= c["estimated_input_tokens"] for c in steps)


def test_dropping_earlier_thinking_keeps_the_base_an_upper_bound(store, config):
    store.seed(config.model_copy(update={"id": "atlas", "name": "Atlas", "model": "m1"}))
    provider = Measured(thinking="t" * 8_000)
    engine = Engine(store, {"deterministic": provider}, default_registry())
    send(engine, "background " + "b" * 12_000)
    base = calls(store, send(engine, "/add 2 3"))  # Step 2 sends step 1's 8 KB of thinking.
    later = calls(store, send(engine, "next"))[0]
    assert later["estimate_basis"] == "calibrated"
    assert later["input_tokens"] < base[-1]["input_tokens"]  # Thinking no longer sent.
    assert later["input_tokens"] <= later["estimated_input_tokens"]


def test_fallbacks_use_the_conservative_formula(calibrated, store, config):
    provider = calibrated.providers["deterministic"]
    send(calibrated, "warm up " + "w" * 6_000)  # Enough history for calibration to pay off.

    # A different model has no base, even with identical instructions and tools.
    store.save_model_preference("atlas", ModelPreference(mode="model", model="m2"))
    assert calls(store, send(calibrated, "hi"))[0]["estimate_basis"] == "conservative"
    store.save_model_preference("atlas", ModelPreference(mode="profile"))
    assert calls(store, send(calibrated, "hi"))[0]["estimate_basis"] == "calibrated"

    # A new model build (digest) invalidates earlier measurements.
    provider.capabilities = replace(provider.capabilities, prompt_revision="digest-2")
    assert calls(store, send(calibrated, "hi"))[0]["estimate_basis"] == "conservative"

    # Changed tool schemas change the prompt shape.
    store.upgrade_agent(
        store.agent("atlas"), store.agent("atlas").model_copy(update={"allowed_tools": ()})
    )
    assert calls(store, send(calibrated, "hi"))[0]["estimate_basis"] == "conservative"

    # An activated skill changes the instructions; an inactive one does not.
    draft = SkillDraft(
        id="tidy", description="Tidy answers.", instructions="Be tidy.", keywords=("tidy",)
    )
    revision = store.propose_skill(draft, "pip")
    store.decide_skill("tidy", 1, True, revision["digest"])
    store.upgrade_agent(
        store.agent("atlas"), store.agent("atlas").model_copy(update={"skills": ("tidy@1",)})
    )
    assert calls(store, send(calibrated, "plain"))[0]["estimate_basis"] == "calibrated"
    assert calls(store, send(calibrated, "make it tidy"))[0]["estimate_basis"] == "conservative"

    # A new conversation puts every earlier measurement before the boundary.
    store.new_conversation("atlas")
    assert calls(store, send(calibrated, "fresh"))[0]["estimate_basis"] == "conservative"


def test_escalation_falls_back_for_the_new_model(store, config):
    store.seed(config.model_copy(update={"id": "atlas", "name": "Atlas", "model": "m1"}))
    engine = Engine(store, {"deterministic": Measured(invalid={"m1"})}, default_registry())
    store.save_model_preference("atlas", ModelPreference(mode="auto"))
    result = send(engine, "hello")  # m1 returns an empty answer; one escalation to m2.
    steps = calls(store, result)
    assert [c["model"] for c in steps] == ["m1", "m2"]
    assert steps[1]["estimate_basis"] == "conservative"


def test_failed_runs_and_providers_without_revisions_are_never_a_base(calibrated, store, engine):
    first = calls(store, send(calibrated, "hello"))[0]
    provider = calibrated.providers["deterministic"]
    provider.invalid = {"m1"}
    with pytest.raises(ArogoError):
        send(calibrated, "this run fails after a measured call")
    base = store.calibration_base("atlas", "another-run", first["prompt_key"])
    assert base["input_tokens"] == first["input_tokens"]
    plain = calls(store, asyncio.run(engine.send("pip", "hello")))[0]
    assert plain["estimate_basis"] == "conservative" and plain["prompt_key"] is None


def test_an_estimate_below_actual_still_fails_the_run(calibrated, store):
    send(calibrated, "hello")
    provider = calibrated.providers["deterministic"]
    original = provider.complete

    async def overreport(request):
        reply = await original(request)
        return reply.model_copy(update={"usage": Usage(input_tokens=10**6, output_tokens=1)})

    provider.complete = overreport
    with pytest.raises(ArogoError) as caught:
        send(calibrated, "hello again")
    assert caught.value.code == "token_limit"
