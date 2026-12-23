import asyncio
import copy
import json

import httpx2 as httpx
import pytest

from arogo.architect import CreationRequest
from arogo.errors import ArogoError
from arogo.models import Message
from arogo.ollama import OllamaProvider, local_url
from arogo.providers import Request

TAGS = {"models": [{"name": "qwen3:4b", "size": 2_500_000_000, "digest": "local-model-digest"}]}
INFO = {
    "capabilities": ["completion", "tools", "thinking"],
    "details": {"format": "gguf"},
    "thinking": {"values": [False, True], "default": True},
    "model_info": {"general.architecture": "qwen3", "qwen3.context_length": 262_144},
}
CHAT = {
    "model": "qwen3:4b",
    "done": True,
    "done_reason": "stop",
    "message": {"role": "assistant", "content": "4"},
    "prompt_eval_count": 31,
    "eval_count": 1,
}


def run_scenario(check, *, tags=None, info=None, chat=None, handler=None):
    seen = []

    def serve(request):
        seen.append(request)
        if handler:
            return handler(request)
        data = {
            "/api/tags": TAGS if tags is None else tags,
            "/api/show": INFO if info is None else info,
            "/api/chat": CHAT if chat is None else chat,
        }[request.url.path]
        return httpx.Response(200, json=data)

    async def execute():
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=httpx.MockTransport(serve),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            provider = OllamaProvider(client, "qwen3:4b")
            await check(provider, seen)

    asyncio.run(execute())


def request(messages=None, tools=()):
    return Request(
        model="qwen3:4b",
        instructions="Teach mathematics.",
        messages=messages or (Message(role="user", content="2+2?"),),
        tools=tools,
        max_output_tokens=64,
    )


def test_discovery_chat_normalization_and_limits():
    async def check(provider, seen):
        await provider.verify()
        assert provider.capabilities.models == ("qwen3:4b",)
        assert provider.capabilities.supports_tools
        assert provider.capabilities.cost == "free"
        assert provider.capabilities.context_tokens == 32_768
        reply = await provider.complete(request())
        assert reply.content == "4"
        assert reply.usage.input_tokens == 31
        assert reply.usage.output_tokens == 1
        assert reply.usage.cost_usd == 0
        payload = json.loads(seen[-1].content)
        assert payload["options"] == {"num_predict": 64, "num_ctx": 32_768, "temperature": 0}
        assert payload["stream"] is False and payload["think"] is False
        assert not seen[-1].headers.get("authorization")
        assert provider.count_input_tokens(request()) > len(request().context_bytes())

    run_scenario(check)


def test_tools_round_trip_names_arguments_and_receipts():
    chat = copy.deepcopy(CHAT)
    chat["message"] = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "add", "arguments": {"a": 2, "b": 2}}}],
    }

    async def check(provider, seen):
        await provider.verify()
        reply = await provider.complete(request())
        assert reply.finish_reason == "tool_calls"
        call = reply.tool_calls[0]
        assert call.name == "add" and call.arguments == {"a": 2, "b": 2}
        messages = (
            Message(role="user", content="Add two and two"),
            Message(role="assistant", content="", tool_calls=(call,)),
            Message(role="tool", content='{"sum":4}', tool_call_id=call.id),
        )
        await provider.complete(
            request(messages, ({"name": "add", "description": "Add", "parameters": {}},))
        )
        payload = json.loads(seen[-1].content)
        assert payload["messages"][-1]["tool_name"] == "add"
        assert payload["messages"][-2]["tool_calls"][0]["function"]["arguments"] == {"a": 2, "b": 2}
        assert payload["tools"][0]["type"] == "function"

    run_scenario(check, chat=chat)


def test_referenced_parameters_are_sent_with_their_type():
    # Ollama converts untyped XML arguments (qwen3.5) by the property's own `type`; a bare
    # `$ref` made it return the model's correct object as a string.
    parameters = CreationRequest.model_json_schema()
    original = copy.deepcopy(parameters)

    async def check(provider, seen):
        await provider.verify()
        tool = {"name": "create_agent", "description": "Propose", "parameters": parameters}
        await provider.complete(request(tools=(tool,)))
        sent = json.loads(seen[-1].content)["tools"][0]["function"]["parameters"]
        assert sent["properties"]["config"] == {"$ref": "#/$defs/AgentConfig", "type": "object"}
        assert sent["$defs"] == original["$defs"] and sent["required"] == ["config"]
        assert parameters == original  # The approved schema itself is untouched.

    run_scenario(check)


@pytest.mark.parametrize(
    "url",
    [
        "https://ollama.com",
        "http://192.0.2.1:11434",
        "http://127.0.0.1:11434/path",
        "http://user:secret@localhost",
        "http://localhost?key=secret",
        "http://localhost/#fragment",
    ],
)
def test_remote_and_credential_urls_denied(url):
    with pytest.raises(ArogoError) as caught:
        local_url(url)
    assert caught.value.code == "local_provider_only"


@pytest.mark.parametrize(
    "change,code",
    [
        ({"remote_host": "https://ollama.com"}, "spending_disabled"),
        ({"remote_model": "paid-cloud"}, "spending_disabled"),
        ({"details": {"format": "unknown"}}, "spending_disabled"),
        ({"model_info": {}}, "provider_protocol"),
        ({"capabilities": []}, "unsupported_model"),
    ],
)
def test_untrusted_model_metadata_prevents_inference(change, code):
    async def check(provider, seen):
        with pytest.raises(ArogoError) as caught:
            await provider.verify()
        assert caught.value.code == code
        assert not any(r.url.path == "/api/chat" for r in seen)

    run_scenario(check, info={**INFO, **change})


def test_missing_model_and_changed_digest_have_no_fallback():
    async def missing(provider, seen):
        with pytest.raises(ArogoError) as caught:
            await provider.verify()
        assert caught.value.code == "model_not_installed"
        assert len(seen) == 1

    run_scenario(missing, tags={"models": []})

    async def changed(provider, seen):
        await provider.verify()
        provider.digest = "previous-digest"
        with pytest.raises(ArogoError) as caught:
            await provider.complete(request())
        assert caught.value.code == "model_changed"
        assert not any(r.url.path == "/api/chat" for r in seen)

    run_scenario(changed)


@pytest.mark.parametrize(
    "change",
    [
        {"done": False},
        {"model": "different"},
        {"done_reason": "unknown"},
        {"eval_count": -1},
        {"prompt_eval_count": None},
        {"message": {"role": "user"}},
    ],
)
def test_malformed_chat_is_not_successful(change):
    async def check(provider, seen):
        with pytest.raises(ArogoError) as caught:
            await provider.complete(request())
        assert caught.value.code == "provider_protocol"

    run_scenario(check, chat={**CHAT, **change})


def test_truncation_is_normalized():
    async def check(provider, seen):
        assert (await provider.complete(request())).finish_reason == "length"

    run_scenario(check, chat={**CHAT, "done_reason": "length"})


@pytest.mark.parametrize(
    "kind,code",
    [
        ("timeout", "provider_timeout"),
        ("connection", "provider_unavailable"),
        ("redirect", "provider_unavailable"),
        ("invalid", "provider_protocol"),
        ("oversize", "provider_protocol"),
    ],
)
def test_transport_errors_are_visible_and_bounded(kind, code):
    def handler(req):
        if kind == "timeout":
            raise httpx.ReadTimeout("secret detail")
        if kind == "connection":
            raise httpx.ConnectError("secret detail")
        if kind == "redirect":
            return httpx.Response(302, headers={"Location": "https://ollama.com"})
        return httpx.Response(200, content=b"x" * 1_048_577 if kind == "oversize" else b"invalid")

    async def check(provider, seen):
        with pytest.raises(ArogoError) as caught:
            await provider.verify()
        assert caught.value.code == code
        assert "secret detail" not in caught.value.message
        assert len(seen) == 1

    run_scenario(check, handler=handler)


def test_provider_cancellation_is_not_wrapped():
    async def execute():
        async def wait(req):
            raise asyncio.CancelledError

        async with httpx.AsyncClient(
            base_url="http://localhost:11434", transport=httpx.MockTransport(wait)
        ) as client:
            with pytest.raises(asyncio.CancelledError):
                await OllamaProvider(client, "qwen3:4b").verify()

    asyncio.run(execute())


def test_configured_api_uses_adapter_for_creation_and_specialist(tmp_path, config, monkeypatch):
    from fastapi.testclient import TestClient

    from arogo.api import create_app

    profile = config.model_copy(
        update={"id": "euclid", "name": "Euclid", "provider": "ollama", "model": "qwen3:4b"}
    )
    chats = []

    def serve(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json=TAGS)
        if req.url.path == "/api/show":
            return httpx.Response(200, json=INFO)
        payload = json.loads(req.content)
        chats.append(payload)
        last = payload["messages"][-1]
        message = {"role": "assistant", "content": "4"}
        if payload["messages"][0]["content"].startswith("Arogo\n"):
            name = "read_catalog" if last["role"] == "user" else "create_agent"
            if last["role"] == "tool" and "proposal_id" in json.loads(last["content"]):
                message["content"] = "Please approve the pending proposal."
            else:
                arguments = (
                    {} if name == "read_catalog" else {"config": profile.model_dump(mode="json")}
                )
                message = {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
                }
        return httpx.Response(200, json={**CHAT, "message": message})

    original = httpx.AsyncClient

    def client(**kwargs):
        return original(transport=httpx.MockTransport(serve), **kwargs)

    monkeypatch.setattr("arogo.api.httpx.AsyncClient", client)
    monkeypatch.setenv("AROGO_OLLAMA_MODEL", "qwen3:4b")

    def app():
        return create_app(tmp_path / "adapter.sqlite3")

    with TestClient(app(), base_url="http://localhost") as api:
        assert api.get("/health").json()["live_inference"] is True
        creation = api.post("/agents/arogo/messages", json={"content": "Create Euclid"})
        assert creation.status_code == 200, creation.text
        pending = api.get("/agent-proposals").json()[0]
        assert pending["config"]["model"] == "qwen3:4b"
        assert (
            api.post(
                f"/agent-proposals/{pending['id']}/decision", json={"approve": True}
            ).status_code
            == 200
        )
        answer = api.post("/agents/euclid/messages", json={"content": "2+2?"})
        assert answer.json()["response"] == "4"
        history = api.get("/agents/euclid/messages").json()
    with TestClient(app(), base_url="http://localhost") as api:
        assert api.get("/agents/euclid/messages").json() == history
    assert len(chats) == 4
    assert all(p["model"] == "qwen3:4b" for p in chats)


def test_reasoning_stays_on_only_for_models_that_need_it():
    # The policy is unchanged for every other model that offers think=false.
    name = "qwen3.5:9b-q4_K_M"
    tags = {"models": [{**TAGS["models"][0], "name": n} for n in (name, "other:9b")]}

    async def check(provider, seen):
        for model, expected in ((name, True), ("other:9b", False)):
            adapter = OllamaProvider(provider.client, model)
            await adapter.verify()
            assert adapter.think is expected

    run_scenario(check, tags=tags)


@pytest.mark.parametrize("metadata", [{"values": [True], "default": True}, {}])
def test_thinking_only_and_legacy_models_preserve_thinking_turns(metadata):
    chat = copy.deepcopy(CHAT)
    chat["message"]["thinking"] = "Test-only continuation state."
    info = {**INFO, "thinking": metadata}

    async def check(provider, seen):
        reply = await provider.complete(request())
        assert json.loads(seen[-1].content)["think"] is True
        assert reply.thinking == "Test-only continuation state."
        history = (
            Message(role="assistant", content=reply.content, thinking=reply.thinking),
            Message(role="user", content="Continue"),
        )
        await provider.complete(request(history))
        assert json.loads(seen[-1].content)["messages"][-2]["thinking"] == reply.thinking

    run_scenario(check, info=info, chat=chat)


def test_engine_persists_thinking_without_showing_it_as_the_answer(engine, store):
    from arogo.models import ProviderResponse, Usage
    from arogo.providers import DeterministicProvider

    class Thinking(DeterministicProvider):
        async def complete(self, req):
            return ProviderResponse(
                request_id="local-test",
                content="4",
                thinking="Test-only continuation state.",
                finish_reason="stop",
                usage=Usage(input_tokens=self.count_input_tokens(req), output_tokens=8),
            )

    engine.providers["deterministic"] = Thinking()
    result = asyncio.run(engine.send("pip", "2+2?"))
    assert result["response"] == "4"
    assert store.history("pip")[-1]["payload"]["thinking"] == "Test-only continuation state."
    assert "Test-only" not in str(result)
