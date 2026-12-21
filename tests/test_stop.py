import asyncio
import threading
from uuid import uuid4

from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.models import ModelPreference, ProviderResponse, ToolCall, Usage
from arogo.providers import Capabilities, DeterministicProvider
from arogo.routing import ModelProfile
from arogo.tools import AddInput, AddOutput, Tool, ToolRegistry


class Gate(DeterministicProvider):
    """Scripted two-model provider. Requests to `block` wait until the run is stopped."""

    def __init__(self, block=("small", "large"), invalid=(), tool=None):
        self.capabilities = Capabilities(("small", "large"), True, 1_000_000, "free")
        self.block, self.invalid, self.tool = set(block), set(invalid), tool
        self.requests = []
        self.waiting = threading.Event()

    def profiles(self, provider_id):
        return [
            ModelProfile(
                provider_id,
                "small",
                True,
                context_tokens=1_000_000,
                tools=True,
                size_bytes=1,
                tier="simple",
                tier_source="configured",
            ),
            ModelProfile(
                provider_id,
                "large",
                True,
                context_tokens=1_000_000,
                tools=True,
                size_bytes=2,
                tier="complex",
                tier_source="configured",
            ),
        ]

    async def complete(self, request):
        self.requests.append(request.model)
        calls, content = (), "Done."
        if self.tool and request.messages[-1].role == "user":
            calls, content = (
                (ToolCall(id=str(uuid4()), name=self.tool, arguments={"a": 1, "b": 2}),),
                "",
            )
        elif request.model in self.invalid:
            content = ""  # Invalid empty final answer: an escalation cause.
        elif request.model in self.block:
            self.waiting.set()
            await asyncio.sleep(60)
        return ProviderResponse(
            request_id=str(uuid4()),
            content=content,
            tool_calls=calls,
            finish_reason="tool_calls" if calls else "stop",
            usage=Usage(input_tokens=1, output_tokens=1),
        )


def app_with(tmp_path, config, provider, tools=None, auto=False):
    client = TestClient(
        create_app(tmp_path / "s.sqlite3", providers={"deterministic": provider}, tools=tools),
        base_url="http://localhost",
    )
    client.__enter__()
    store = client.app.state.engine.store
    store.seed(
        config.model_copy(
            update={
                "id": "atlas",
                "name": "Atlas",
                "model": "small",
                "allowed_tools": ("add", "slow_add") if tools else ("add",),
            }
        )
    )
    if auto:
        store.save_model_preference("atlas", ModelPreference(mode="auto"))
    return client, store


def send_in_background(client, content="Hello"):
    result = {}
    thread = threading.Thread(
        target=lambda: result.update(
            response=client.post("/agents/atlas/messages", json={"content": content})
        )
    )
    thread.start()
    return thread, result


def stop_when(client, event):
    assert event.wait(10)
    stopped = client.post("/agents/atlas/stop")
    assert stopped.status_code == 200


def last_run(client, store):
    run_id = client.get("/agents/atlas/messages").json()[-1]["run_id"]
    return store.run(run_id)


def test_stop_cancels_the_active_run_once_without_retry(tmp_path, config):
    provider = Gate()
    client, store = app_with(tmp_path, config, provider)
    try:
        thread, result = send_in_background(client)
        stop_when(client, provider.waiting)
        thread.join(10)
        error = result["response"].json()["error"]
        assert (result["response"].status_code, error["code"]) == (409, "cancelled")
        run = last_run(client, store)
        assert (run["status"], run["error_code"]) == ("cancelled", "cancelled")
        assert provider.requests == ["small"]
        assert client.post("/agents/atlas/stop").json()["error"]["code"] == "no_active_run"
        # The agent works normally afterwards.
        provider.block.clear()
        assert client.post("/agents/atlas/messages", json={"content": "Again"}).status_code == 200
    finally:
        client.__exit__(None, None, None)


def test_stop_never_escalates_in_automatic_mode(tmp_path, config):
    provider = Gate(block=("small",))
    client, store = app_with(tmp_path, config, provider, auto=True)
    try:
        thread, result = send_in_background(client)
        stop_when(client, provider.waiting)
        thread.join(10)
        run = last_run(client, store)
        assert run["status"] == "cancelled"
        assert run["selection"]["escalations"] == []
        assert provider.requests == ["small"]
    finally:
        client.__exit__(None, None, None)


def test_stop_during_an_escalated_step(tmp_path, config):
    provider = Gate(block=("large",), invalid=("small",))
    client, store = app_with(tmp_path, config, provider, auto=True)
    try:
        thread, result = send_in_background(client)
        stop_when(client, provider.waiting)
        thread.join(10)
        run = last_run(client, store)
        assert run["status"] == "cancelled"
        assert [e["to"] for e in run["selection"]["escalations"]] == ["large"]
        assert provider.requests == ["small", "large"]  # No further attempt after the stop.
    finally:
        client.__exit__(None, None, None)


def test_stop_during_a_tool_marks_the_receipt_and_never_replays(tmp_path, config):
    started = threading.Event()
    executions = []

    async def slow_add(arguments: AddInput) -> AddOutput:
        executions.append(arguments)
        started.set()
        await asyncio.sleep(60)
        return AddOutput(sum=arguments.a + arguments.b)

    tools = ToolRegistry(
        (
            Tool(
                "slow_add",
                "Slowly add.",
                "arithmetic:add",
                AddInput,
                AddOutput,
                slow_add,
                timeout_seconds=90,
            ),
        ),
        frozenset({"arithmetic:add"}),
    )
    provider = Gate(block=(), tool="slow_add")
    client, store = app_with(tmp_path, config, provider, tools=tools)
    try:
        store.upgrade_agent(
            store.agent("atlas"),
            store.agent("atlas").model_copy(update={"allowed_tools": ("slow_add",)}),
        )
        thread, result = send_in_background(client)
        stop_when(client, started)
        thread.join(10)
        run = last_run(client, store)
        assert run["status"] == "cancelled"
        assert [(r["tool"], r["status"]) for r in run["tool_receipts"]] == [("slow_add", "failed")]
        assert len(executions) == 1 and provider.requests == ["small"]
    finally:
        client.__exit__(None, None, None)


def test_chat_text_cannot_stop_and_stop_needs_a_known_agent(tmp_path, config):
    provider = Gate(block=())
    client, store = app_with(tmp_path, config, provider)
    try:
        reply = client.post("/agents/atlas/messages", json={"content": "Stop the run now"})
        assert reply.status_code == 200
        assert last_run(client, store)["status"] == "succeeded"
        assert client.post("/agents/missing/stop").status_code == 404
        cross = client.post("/agents/atlas/stop", headers={"Origin": "http://evil.example"})
        assert cross.status_code == 403
    finally:
        client.__exit__(None, None, None)
