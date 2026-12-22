import asyncio
import json
from dataclasses import replace

import pytest

from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import Limits, ModelPreference, ProviderResponse, SkillDraft, Usage
from arogo.ollama import estimate_tokens
from arogo.providers import Capabilities, DeterministicProvider, Request
from arogo.routing import ModelProfile
from arogo.tools import default_registry


class Measured(DeterministicProvider):
    """Fake full-prompt counter: about four bytes per token, plus template overhead.

    Like Qwen3, it renders whatever thinking the request carries; Arogo only sends
    current-run thinking. Like Ollama, generated thinking counts as output tokens.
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
                "usage": Usage(
                    input_tokens=actual,
                    output_tokens=reply.usage.output_tokens + len(self.thinking or "") // 4,
                ),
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
    reply, question = (m for _, m in store.context_rows("atlas", "x")[1:3])
    # The first call's own reply is bounded by its measured output (2 tokens) with headroom;
    # the new question, which no call measured, by its bytes.
    asked = len(Request("m1", "", (question,), (), 0).context_bytes()) + 128
    assert reply.content == "Noted."
    assert second["estimated_input_tokens"] == first["input_tokens"] + asked + 2 * 5 // 4 + 128
    # The 4B context-fit check and the per-reply UI figure use the same estimate.
    assert result["run"]["selection"]["estimated_input_tokens"] == second["estimated_input_tokens"]
    row = store.history("atlas")[-1]
    assert row["run_usage"]["estimated_input_tokens"] == second["estimated_input_tokens"]


def test_tool_steps_in_one_run_calibrate_from_the_previous_step(calibrated, store):
    steps = calls(store, send(calibrated, "/add 2 3"))
    assert [c["estimate_basis"] for c in steps] == ["conservative", "calibrated"]
    assert all(c["input_tokens"] <= c["estimated_input_tokens"] for c in steps)


def test_dropping_earlier_thinking_keeps_the_base_an_upper_bound(store, config):
    # Default budgets: the 2,000 tokens of thinking per step count as output.
    store.seed(
        config.model_copy(
            update={"id": "atlas", "name": "Atlas", "model": "m1", "limits": Limits()}
        )
    )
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


class Thinker(Measured):
    """The live failure: a 32K window and a first step that reasons at length (~6,500
    tokens, ~26 KB), which the next step re-sends. Ollama measures that output exactly."""

    def __init__(self):
        super().__init__(thinking="t" * 26_000)
        self.capabilities = replace(self.capabilities, context_tokens=32_768)
        self.allowances = []

    def profiles(self, provider_id):
        return [replace(p, context_tokens=32_768) for p in super().profiles(provider_id)]

    async def complete(self, request):
        self.allowances.append(request.max_output_tokens)
        reply = await super().complete(request)
        self.thinking = None  # Only the first step reasons at length.
        return reply


def test_a_long_reasoning_step_leaves_the_next_step_its_output_budget(store, config):
    defaults = Limits()  # As the live agent had: 8,192 output tokens per call.
    store.seed(
        config.model_copy(
            update={"id": "atlas", "name": "Atlas", "model": "m1", "limits": defaults}
        )
    )
    provider = Thinker()
    engine = Engine(store, {"deterministic": provider}, default_registry())
    steps = calls(store, send(engine, "/add 2 3"))
    assert [c["estimate_basis"] for c in steps] == ["conservative", "calibrated"]
    # Before the correction the second step got 32,768 minus a ~28K estimate (~4.6K),
    # well under its 8,192 budget: live, that ended runs with output_limit.
    assert provider.allowances == [8_192, 8_192]
    # Still an upper bound of the real prompt, which re-sends the reasoning.
    assert all(c["input_tokens"] <= c["estimated_input_tokens"] for c in steps)


def estimate_with(engine, store, base, messages, monkeypatch):
    """`_estimate` for a context whose first message is the base call's whole context."""
    monkeypatch.setattr(store, "calibration_base", lambda *args: base)
    request = Request("m1", "Atlas", tuple(messages), (), 8_192)
    ids = list(range(1, len(messages) + 1))
    return engine._estimate(store.agent("atlas"), "run", OllamaCounted(), request, ids)


class OllamaCounted(Measured):
    """The production preflight formula of the only provider that calibrates."""

    def count_input_tokens(self, request):
        return estimate_tokens(request)


def size(*messages):
    return len(Request("m1", "", messages, (), 0).context_bytes()) + 128 * len(messages)


def test_only_the_base_calls_own_output_is_bounded_by_its_measurement(
    calibrated, store, monkeypatch
):
    from arogo.models import Message, ToolCall

    question = Message(role="user", content="Build it.")
    thinking = "r" * 20_000
    answer = Message(
        role="assistant",
        content="Done.",
        thinking=thinking,
        tool_calls=(ToolCall(id="c1", name="add", arguments={"a": 1, "b": 2}),),
    )
    result = Message(role="tool", content='{"data": 3}' + "x" * 3_000, tool_call_id="c1")
    base = {"input_tokens": 900, "output_tokens": 5_000, "first": 1, "last": 1, "count": 1}

    # The model's own response: measured output, 25% and fixed headroom; tool results,
    # which no call measured, by their bytes.
    tokens, basis = estimate_with(
        calibrated, store, base | {"latest": 1}, [question, answer, result], monkeypatch
    )
    assert basis["basis"] == "calibrated"
    assert tokens == 900 + 5_000 * 5 // 4 + 128 + 64 + size(result)
    assert tokens < 900 + size(answer, result)  # The bytes would have been the bound.

    # A later model call in that run (escalation, a summary): the next message may not be
    # this call's output, so nothing is credited.
    tokens, _ = estimate_with(
        calibrated, store, base | {"latest": 0}, [question, answer, result], monkeypatch
    )
    assert tokens == 900 + size(answer, result)

    # The bytes stay the ceiling: a large measured output never raises the bound.
    tokens, _ = estimate_with(
        calibrated,
        store,
        base | {"latest": 1, "output_tokens": 10**6},
        [question, answer, result],
        monkeypatch,
    )
    assert tokens == 900 + size(answer) + size(result)


def test_host_attached_verification_calls_and_state_are_counted_in_bytes(
    calibrated, store, monkeypatch
):
    from arogo.models import Message, ToolCall
    from arogo.runs import VERIFY

    check = ToolCall(
        id=f"{VERIFY}1",
        name="execution_run",
        arguments={"workspace": "w", "kind": "terminal", "program": "p" * 900, "seconds": 30},
    )
    state = {"opaque": "s" * 700}
    answer = Message(
        role="assistant",
        content="All done.",
        thinking="r" * 20_000,
        tool_calls=(check,),
        provider_state=state,
    )
    base = {"input_tokens": 900, "output_tokens": 5_000, "first": 1, "last": 1, "count": 1}
    tokens, _ = estimate_with(
        calibrated,
        store,
        base | {"latest": 1},
        [Message(role="user", content="Go."), answer],
        monkeypatch,
    )
    attached = len(check.model_dump_json().encode()) + len(json.dumps(state).encode())
    assert tokens == 900 + 5_000 * 5 // 4 + 128 + attached


def test_latest_is_false_once_another_call_follows_in_the_run(calibrated, store):
    store.save_model_preference("atlas", ModelPreference(mode="model", model="m1"))
    first = calls(store, send(calibrated, "hello"))[0]
    assert store.calibration_base("atlas", "other", first["prompt_key"])["latest"] == 1
    calibrated.providers["deterministic"].invalid = {"m1"}
    store.save_model_preference("atlas", ModelPreference(mode="auto"))
    steps = calls(store, send(calibrated, "again"))  # m1 fails validation; m2 answers.
    assert [c["model"] for c in steps] == ["m1", "m2"]
    assert store.calibration_base("atlas", "other", steps[0]["prompt_key"])["latest"] == 0


def test_a_missing_output_measurement_falls_back_to_bytes(calibrated, store, monkeypatch):
    from arogo.models import Message

    answer = Message(role="assistant", content="Done.", thinking="r" * 20_000)
    base = {"input_tokens": 900, "output_tokens": 0, "first": 1, "last": 1, "count": 1}
    tokens, _ = estimate_with(
        calibrated,
        store,
        base | {"latest": 1},
        [Message(role="user", content="Go."), answer],
        monkeypatch,
    )
    # A zero count for a non-empty response is no measurement: count its bytes.
    assert tokens == 900 + size(answer)
