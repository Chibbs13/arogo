"""Replies are read as they arrive: slow work continues, silence ends it, local work queues."""

import asyncio
import json
from dataclasses import replace

import httpx2 as httpx
import pytest
import test_claude_cli
import test_cloud
import test_codex_cli
from cloud_stream import events, streamed
from test_engine import response, set_limits
from test_ollama import CHAT, INFO, TAGS, request

from arogo.cloud import CloudProvider
from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import AgentConfig
from arogo.ollama import LocalModels, OllamaProvider
from arogo.providers import DeterministicProvider
from arogo.tools import default_registry


def limits(monkeypatch, start, silence):
    monkeypatch.setattr("arogo.streaming.START_SECONDS", start)
    monkeypatch.setattr("arogo.streaming.SILENCE_SECONDS", silence)


def body(*parts):
    """A response body: numbers are pauses in seconds, everything else is sent as it is."""

    async def send():
        for part in parts:
            if isinstance(part, int | float):
                await asyncio.sleep(part)
            else:
                yield part

    return send()


def chunk(done=False, **message):
    data = {"model": "qwen3:4b", "message": {"role": "assistant", "content": ""} | message}
    ending = {k: CHAT[k] for k in ("done_reason", "prompt_eval_count", "eval_count")}
    return (json.dumps(data | {"done": done} | (ending if done else {})) + "\n").encode()


def ollama(content, seen=None, *, client_timeout=120.0):
    def serve(req):
        if req.url.path == "/api/chat":
            if seen is not None:
                seen.append(req)
            return httpx.Response(200, content=content() if callable(content) else content)
        return httpx.Response(200, json=TAGS if req.url.path == "/api/tags" else INFO)

    return httpx.AsyncClient(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(serve),
        timeout=client_timeout,
    )


def local(content, seen=None, *, tokens=64):
    async def ask():
        async with ollama(content, seen) as client:
            provider = OllamaProvider(client, "qwen3:4b")
            return await provider.complete(replace(request(), max_output_tokens=tokens))

    return asyncio.run(ask())


def failure(call) -> ArogoError:
    with pytest.raises(ArogoError) as caught:
        call()
    return caught.value


# Local models


def test_a_local_reply_may_take_longer_than_any_single_wait(monkeypatch):
    limits(monkeypatch, 0.4, 0.4)
    slow = [part for _ in range(6) for part in (chunk(content="x"), 0.15)]
    seen = []
    assert local(body(*slow, chunk(done=True)), seen).content == "xxxxxx"
    waits = seen[0].extensions["timeout"]
    assert waits["read"] is None and waits["connect"] == 120  # No fixed limit on the whole reply.


def test_a_silent_local_reply_is_stopped_and_named_as_such(monkeypatch):
    limits(monkeypatch, 60, 0.2)
    error = failure(lambda: local(body(chunk(content="x"), 30, chunk(done=True))))
    assert error.code == "provider_stalled"  # Never "Ollama is not running".
    assert "Ollama stopped responding" in error.message and "retried" in error.message


def test_loading_a_model_may_take_longer_than_a_later_silence(monkeypatch):
    limits(monkeypatch, 5, 0.2)
    assert local(body(0.6, chunk(content="4"), chunk(done=True))).content == "4"
    limits(monkeypatch, 0.2, 5)
    assert failure(lambda: local(body(30, chunk(done=True)))).code == "provider_stalled"


def test_a_slow_computer_may_write_a_long_tool_call_in_silence(monkeypatch):
    # Measured: Ollama sends nothing while a tool call is written, then all of it at once.
    limits(monkeypatch, 0.2, 0.2)
    monkeypatch.setattr("arogo.ollama.SLOWEST_TOKENS_PER_SECOND", 64)  # 64 tokens: 1 second.
    tool = {"name": "add", "description": "", "parameters": {"type": "object"}}
    call = {"function": {"name": "add", "arguments": {"a": 1, "b": 2}}}

    async def ask(silence, tools):
        parts = body(chunk(thinking="Hm."), silence, chunk(tool_calls=[call]), chunk(done=True))
        async with ollama(parts) as client:
            return await OllamaProvider(client, "qwen3:4b").complete(request(tools=tools))

    assert asyncio.run(ask(0.6, (tool,))).finish_reason == "tool_calls"
    for silence, tools in ((0.6, ()), (30, (tool,))):  # No tools to write, or far too long.
        assert failure(lambda s=silence, t=tools: asyncio.run(ask(s, t))).code == "provider_stalled"


def test_local_pieces_become_one_reply():
    call = {"function": {"name": "add", "arguments": {"a": 1, "b": 2}}}
    other = {"function": {"name": "add", "arguments": {"a": 3, "b": 4}}}
    whole = b"".join(
        (
            chunk(thinking="Let me "),
            chunk(thinking="add."),
            chunk(content="Adding \u00e9"),
            chunk(tool_calls=[call]),
            chunk(tool_calls=[other]),
            chunk(done=True),
        )
    )
    # Cut anywhere, including inside a character and inside a line.
    reply = local(body(*(whole[i : i + 7] for i in range(0, len(whole), 7))))
    assert (reply.thinking, reply.content) == ("Let me add.", "Adding \u00e9")
    assert [c.arguments for c in reply.tool_calls] == [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    assert (reply.finish_reason, reply.usage.input_tokens) == ("tool_calls", 31)
    assert local(chunk(done=True, content="4")).thinking is None


@pytest.mark.parametrize(
    "content,code",
    [
        (chunk(content="x") + b'{"error":"PRIVATE runner crashed"}\n', "provider_failed"),
        (chunk(content="x"), "provider_protocol"),  # Ended without saying it was done.
        (b"", "provider_protocol"),
        (chunk(content="x") + b"not json\n", "provider_protocol"),
        (b'{"model":"other","message":{"role":"assistant","content":"x"}}\n', "provider_protocol"),
        (b"[]\n", "provider_protocol"),
        (b" " * 1_100_000, "provider_protocol"),  # No line end, so it could grow forever.
        (chunk(content="x" * 1000) * 1_100, "provider_protocol"),
    ],
)
def test_a_broken_local_reply_is_never_shown_as_an_answer(content, code):
    error = failure(lambda: local(content))
    assert error.code == code and "PRIVATE" not in error.message


# One local reply at a time


class Local(DeterministicProvider):
    """A local model that takes a while and records how many requests overlap."""

    def __init__(self, seconds=0.3):
        self.queue = asyncio.Lock()
        self.seconds, self.active, self.most, self.fail = seconds, 0, 0, False

    async def complete(self, request):
        self.active += 1
        self.most = max(self.most, self.active)
        try:
            await asyncio.sleep(self.seconds)
            if self.fail:
                self.fail = False
                raise ArogoError("provider_failed", "Broken.", 502)
            return response(request)
        finally:
            self.active -= 1


def engine_with(store, config, provider, **changes) -> Engine:
    for name in ("two", "three"):
        store.seed(AgentConfig.model_validate(config.model_dump() | {"id": name}))
    engine = Engine(store, {"deterministic": provider}, default_registry())
    with store.connect() as db:
        for row in db.execute("SELECT id, config FROM agents").fetchall():
            value = json.loads(row["config"])
            value["limits"] |= changes
            db.execute("UPDATE agents SET config=? WHERE id=?", (json.dumps(value), row["id"]))
    return engine


def test_the_local_model_registry_has_one_queue_for_all_its_models():
    assert isinstance(LocalModels(ollama(b""), "qwen3:4b").queue, asyncio.Lock)


def test_waiting_for_the_local_model_is_not_working_time(store, config):
    provider = Local()
    engine = engine_with(store, config, provider, timeout_seconds=0.7)

    async def all_three():
        return await asyncio.gather(*(engine.send(a, "Hi") for a in ("pip", "two", "three")))

    results = asyncio.run(all_three())  # The third waits 0.6 s, then needs 0.3 s of its 0.7 s.
    assert [r["run"]["status"] for r in results] == ["succeeded"] * 3
    assert provider.most == 1
    recorded = [r["run"]["provider_calls"][0]["duration_ms"] for r in results]
    assert max(recorded) < 550  # The time waited is not reported as inference time.


def test_the_time_limit_still_applies_after_waiting(store, config):
    engine = engine_with(store, config, Local(0.4), timeout_seconds=0.2)

    async def both():
        jobs = (engine.send(a, "Hi") for a in ("pip", "two"))
        return await asyncio.gather(*jobs, return_exceptions=True)

    assert [e.code for e in asyncio.run(both())] == ["execution_timeout"] * 2


def test_stopping_or_failing_never_blocks_the_queue(store, config):
    provider = Local()
    engine = engine_with(store, config, provider)
    provider.fail = True

    async def scenario():
        first = asyncio.create_task(engine.send("pip", "Hi"))
        await asyncio.sleep(0.05)
        waiting = asyncio.create_task(engine.send("two", "Hi"))
        last = asyncio.create_task(engine.send("three", "Hi"))
        await asyncio.sleep(0.05)
        waiting.cancel()
        return await asyncio.gather(first, waiting, last, return_exceptions=True)

    failed, stopped, answered = asyncio.run(scenario())
    assert failed.code == "provider_failed"
    assert isinstance(stopped, asyncio.CancelledError)
    assert answered["response"] == "Done"
    assert store.history("two")[-1]["run_status"] == "cancelled"


def test_the_time_limit_message_names_the_setting(store, config):
    engine = Engine(store, {"deterministic": Local(5)}, default_registry())
    set_limits(store, config, timeout_seconds=0.1)
    error = failure(lambda: asyncio.run(engine.send("pip", "Hi")))
    assert error.code == "execution_timeout"
    assert "\u201cTime limit per reply\u201d" in error.message and "retried" in error.message


# Paid APIs


def cloud(provider, content, **changes):
    async def ask():
        transport = httpx.MockTransport(
            lambda _: (
                content
                if isinstance(content, httpx.Response)
                else httpx.Response(200, content=content)
            )
        )
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = CloudProvider(provider, [test_cloud.model(provider)], client)
            return await adapter.complete(replace(request(), model="mock-model", **changes))

    return asyncio.run(ask())


PROVIDERS = pytest.mark.parametrize("provider", ["openai", "anthropic"])


@PROVIDERS
def test_a_paid_reply_may_take_longer_than_any_single_wait(provider, monkeypatch):
    limits(monkeypatch, 0.4, 0.4)
    parts = events(provider, test_cloud.raw_response(provider))
    slow = [part for event in parts for part in (event, 0.15)]
    assert len(parts) * 0.15 > 0.4
    reply = cloud(provider, body(*slow))
    assert (reply.content, reply.usage.output_tokens) == ("Five.", 10)


@PROVIDERS
@pytest.mark.parametrize("ending", ["stall", "error", "cut", "garbage"])
def test_an_unfinished_paid_reply_keeps_its_cost_held(store, provider, ending, monkeypatch):
    limits(monkeypatch, 0.3, 0.3)
    parts = events(provider, test_cloud.raw_response(provider))[:3]
    kind = "error" if provider == "anthropic" else "response.failed"
    parts += {
        "stall": [30],
        "error": [f'data: {{"type": "{kind}", "error": {{"message": "PRIVATE"}}}}\n\n'.encode()],
        "cut": [],
        "garbage": [b"data: {PRIVATE\n\n"],
    }[ending]
    requests = []

    def serve(req):
        requests.append(req)
        return httpx.Response(200, content=body(*parts))

    client = httpx.AsyncClient(transport=httpx.MockTransport(serve))
    adapter = CloudProvider(provider, [test_cloud.model(provider)], client)
    engine = Engine(
        store, {"deterministic": DeterministicProvider(), provider: adapter}, default_registry()
    )
    test_cloud.approve(engine, provider)
    error = failure(lambda: asyncio.run(engine.send("pip", "hello")))
    assert error.code == ("provider_stalled" if ending == "stall" else "cloud_request_failed")
    assert "held" in error.message and "PRIVATE" not in error.message
    assert len(requests) == 1 and json.loads(requests[0].content)["stream"] is True
    assert requests[0].extensions["timeout"]["read"] is None
    status = engine.billing.status()
    assert status["held_usd"] != 0 and status["spent_usd"] == 0


@PROVIDERS
def test_a_paid_tool_call_survives_any_cut(provider):
    raw = test_cloud.raw_response(provider, tool=True)
    whole = b"".join(events(provider, raw))
    reply = cloud(provider, body(*(whole[i : i + 5] for i in range(0, len(whole), 5))))
    assert [(c.id, c.arguments) for c in reply.tool_calls] == [("call_1", {"a": 2, "b": 3})]
    key = "output" if provider == "openai" else "content"
    assert reply.provider_state["items"] == raw[key]


def test_a_reply_cut_at_its_limit_inside_a_tool_call_is_reported_as_too_long():
    raw = test_cloud.raw_response("anthropic", tool=True) | {"stop_reason": "max_tokens"}
    parts = events("anthropic", raw)
    del parts[max(i for i, e in enumerate(parts) if b"input_json_delta" in e)]
    assert cloud("anthropic", b"".join(parts)).finish_reason == "length"
    raw = test_cloud.raw_response("openai", tool=True) | {"status": "incomplete"}
    raw["output"][0]["arguments"] = '{"a":2,'
    assert cloud("openai", streamed("openai", raw)).finish_reason == "length"


def test_unreadable_streamed_content_still_reports_what_was_used():
    parts = events("anthropic", test_cloud.raw_response("anthropic", tool=True))
    bad = b"".join(parts).replace(b"input_json_delta", b"new_kind_of_delta")
    error = failure(lambda: cloud("anthropic", bad))
    assert error.code == "provider_protocol" and error.metered.usage.output_tokens == 10


@PROVIDERS
def test_a_paid_stream_is_bounded(provider):
    error = failure(lambda: cloud(provider, b": ping\n" * 200_000))
    assert error.code == "provider_protocol" and "held" in error.message


# Subscriptions


@pytest.mark.parametrize("module", [test_claude_cli, test_codex_cli], ids=["claude", "codex"])
def test_subscription_progress_and_silence(module, tmp_path, monkeypatch):
    monkeypatch.setenv("AROGO_PROVIDER_HOME", str(tmp_path / "homes"))
    (tmp_path / "bin").mkdir()
    fake = module.Fake(tmp_path / "bin")
    asyncio.run(fake.provider.refresh(fake.provider.command))
    model = module.request().model
    asyncio.run(fake.provider.verified(model))
    limits(monkeypatch, 10, 1.5)
    fake.set(turns=[{"drip": 6, "every": 0.5, "reply": module.REPLY}])
    assert asyncio.run(fake.provider.complete(module.request())).content == "Hello."
    fake.set(turns=[{"drip": 1, "every": 60, "reply": module.REPLY}])
    error = failure(lambda: asyncio.run(fake.provider.complete(module.request())))
    assert error.code == "provider_stalled"
    assert f"{fake.provider.service} stopped responding" in error.message
    assert len(fake.requests()) == 2  # One each: a stalled request is never repeated.
