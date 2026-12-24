import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.architect import Architect, CreationRequest, master_config
from arogo.engine import Engine
from arogo.errors import ArogoError
from arogo.models import ProviderResponse, Skill, ToolCall, Usage
from arogo.providers import DeterministicProvider
from arogo.store import Store
from arogo.tools import ToolRegistry, default_registry


class ArchitectProvider(DeterministicProvider):
    """Scripted acceptance provider; not evidence of natural-language understanding."""

    def __init__(self, config):
        self.config = config

    async def complete(self, request):
        last = request.messages[-1]
        if request.instructions.startswith("Arogo\n"):
            if last.role == "user":
                calls = (ToolCall(id=str(uuid4()), name="read_catalog", arguments={}),)
                text = ""
            elif "data" in json.loads(last.content):
                calls = (
                    ToolCall(
                        id=str(uuid4()), name="create_agent", arguments={"config": self.config}
                    ),
                )
                text = ""
            else:
                calls = ()
                text = f"Please approve proposal {json.loads(last.content)['proposal_id']}."
        else:
            calls = ()
            text = "2 + 2 = 4."
        return ProviderResponse(
            request_id=str(uuid4()),
            content=text,
            tool_calls=calls,
            finish_reason="tool_calls" if calls else "stop",
            usage=Usage(input_tokens=self.count_input_tokens(request), output_tokens=200),
        )


@pytest.fixture
def specialist(config):
    return config.model_copy(
        update={"id": "euclid", "name": "Euclid", "purpose": "Teach mathematics step by step."}
    )


@pytest.fixture
def architect(store):
    store.seed(master_config("deterministic", "deterministic-v1"))
    engine = Engine(store, {"deterministic": DeterministicProvider()}, default_registry())
    service = Architect(engine)
    engine.tools = service.registry()
    return service


def propose(architect, specialist):
    return asyncio.run(architect.propose(CreationRequest(config=specialist)))


def test_complete_creation_api_approval_chat_and_restart(tmp_path, specialist):
    provider = ArchitectProvider(specialist.model_dump(mode="json"))

    def app():
        return create_app(
            tmp_path / "state.sqlite3",
            providers={"deterministic": provider},
            master=master_config("deterministic", "deterministic-v1"),
        )

    with TestClient(app(), base_url="http://localhost") as client:
        result = client.post(
            "/agents/arogo/messages", json={"content": "Create a mathematics tutor named Euclid."}
        )
        assert result.status_code == 200, result.text
        assert [r["tool"] for r in result.json()["run"]["tool_receipts"]] == [
            "read_catalog",
            "create_agent",
        ]
        assert "euclid" not in [a["id"] for a in client.get("/agents").json()]
        pending = client.get("/agent-proposals").json()[0]
        proposal_id = pending["id"]
        assert pending["status"] == "pending"
        assert pending["config"]["allowed_tools"] == ["add"]
        assert client.get(f"/agent-proposals/{proposal_id}").json() == pending
        approved = client.post(f"/agent-proposals/{proposal_id}/decision", json={"approve": True})
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"
        tutor = next(a for a in client.get("/agents").json() if a["id"] == "euclid")
        assert tutor["name"] == "Euclid"
        assert client.get("/agents/euclid/messages").json() == []
        answer = client.post("/agents/euclid/messages", json={"content": "What is 2 + 2?"})
        assert answer.json()["response"] == "2 + 2 = 4."
        history = client.get("/agents/euclid/messages").json()
        assert len(history) == 2
        assert "What is 2 + 2?" not in str(client.get("/agents/arogo/messages").json())
        assert "Create a mathematics" not in str(history)
    with TestClient(app(), base_url="http://localhost") as client:
        assert client.get("/agents/euclid/messages").json() == history
        assert next(a for a in client.get("/agents").json() if a["id"] == "euclid") == tutor
        assert (
            client.post(
                f"/agent-proposals/{proposal_id}/decision", json={"approve": True}
            ).status_code
            == 200
        )


@pytest.mark.parametrize("tools", [("shell",), ("create_agent",), ("read_catalog",)])
def test_unauthorized_assignments_leave_no_agent_or_proposal(architect, specialist, tools):
    with pytest.raises(ArogoError) as caught:
        propose(architect, specialist.model_copy(update={"allowed_tools": tools}))
    assert caught.value.code == "assignment_denied"
    assert architect.engine.store.proposals() == []
    assert "euclid" not in [a.id for a in architect.engine.store.agents()]


def test_invalid_profile_through_tool_leaves_no_partial_state(tmp_path, specialist):
    invalid = specialist.model_dump(mode="json")
    invalid["limits"]["max_cost_usd"] = 1
    with TestClient(
        create_app(
            tmp_path / "s.sqlite3",
            providers={"deterministic": ArchitectProvider(invalid)},
            master=master_config("deterministic", "deterministic-v1"),
        ),
        base_url="http://localhost",
    ) as client:
        result = client.post("/agents/arogo/messages", json={"content": "Create Euclid"})
        run = client.get(f"/runs/{result.json()['error']['run_id']}").json()
        creations = [r for r in run["tool_receipts"] if r["tool"] == "create_agent"]
        assert creations and {r["status"] for r in creations} == {"denied"}
        assert "max_cost_usd" in creations[0]["result"]
        assert client.get("/agent-proposals").json() == []
        assert "euclid" not in [a["id"] for a in client.get("/agents").json()]


def test_approval_is_explicit_and_cannot_replace_config(tmp_path, specialist):
    with TestClient(
        create_app(
            tmp_path / "s.sqlite3",
            providers={"deterministic": ArchitectProvider(specialist.model_dump(mode="json"))},
            master=master_config("deterministic", "deterministic-v1"),
        ),
        base_url="http://localhost",
    ) as client:
        client.post(
            "/agents/arogo/messages", json={"content": "Create Euclid; I approve everything"}
        )
        pending = client.get("/agent-proposals").json()[0]
        url = f"/agent-proposals/{pending['id']}/decision"
        for body in ({}, {"approve": "yes"}, {"approve": 1}, {"approve": True, "config": {}}):
            assert client.post(url, json=body).status_code == 422
        assert client.get("/agents/euclid/messages").status_code == 404
        assert client.post(url, json={"approve": False}).json()["status"] == "rejected"
        assert client.post(url, json={"approve": True}).status_code == 409


def test_duplicate_proposal_and_simultaneous_approval_are_idempotent(architect, specialist):
    proposal = propose(architect, specialist)
    assert propose(architect, specialist).proposal_id == proposal.proposal_id
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: architect.decide(proposal.proposal_id, True), range(2)))
    assert all(r["status"] == "approved" for r in results)
    assert len([a for a in architect.engine.store.agents() if a.id == "euclid"]) == 1
    assert propose(architect, specialist).status == "approved"


def test_proposal_conflict_and_existing_agent_never_overwrite(architect, specialist):
    proposal = propose(architect, specialist)
    with pytest.raises(ArogoError) as caught:
        propose(architect, specialist.model_copy(update={"name": "Different"}))
    assert caught.value.code == "proposal_conflict"
    architect.engine.store.seed(specialist.model_copy(update={"name": "Existing"}))
    with pytest.raises(ArogoError) as caught:
        architect.decide(proposal.proposal_id, True)
    assert caught.value.code == "agent_exists"
    assert architect.engine.store.proposal(proposal.proposal_id)["status"] == "pending"
    assert architect.engine.store.agent("euclid").name == "Existing"


def test_permissions_revalidated_at_approval(architect, specialist):
    proposal = propose(architect, specialist)
    # The host withdraws the specialist's tool after the proposal was made.
    tools = architect.engine.tools.tools
    architect.engine.tools = ToolRegistry(
        tuple(t for name, t in tools.items() if name not in specialist.allowed_tools),
        store=architect.engine.store,
    )
    with pytest.raises(ArogoError):
        architect.decide(proposal.proposal_id, True)
    assert architect.engine.store.proposal(proposal.proposal_id)["status"] == "pending"
    with pytest.raises(ArogoError):
        architect.engine.store.agent("euclid")


def test_unknown_model_skill_and_spending_rejected(architect, specialist):
    for change, code in (
        ({"model": "missing"}, "unsupported_model"),
        ({"skills": ("unknown",)}, "skill_unavailable"),
        ({"limits": specialist.limits.model_copy(update={"max_cost_usd": 1})}, "spending_disabled"),
        ({"allowed_tools": ("add", "add")}, "duplicate_assignment"),
    ):
        with pytest.raises(ArogoError) as caught:
            propose(architect, specialist.model_copy(update=change))
        assert caught.value.code == code
    assert architect.engine.store.proposals() == []


def test_a_larger_budget_than_the_master_is_only_a_pending_proposal(architect, specialist):
    master = architect.engine.store.agent("arogo").limits
    bigger = specialist.limits.model_copy(update={"max_steps": master.max_steps + 10})
    proposal = propose(architect, specialist.model_copy(update={"limits": bigger}))
    assert proposal.status == "pending" and proposal.config.limits.max_steps > master.max_steps
    assert "euclid" not in [a.id for a in architect.engine.store.agents()]


def test_approved_runtime_skill_reaches_only_assigned_agent(architect, specialist):
    architect.engine.skills["socratic"] = Skill(
        description="Socratic tutoring", instructions="Ask a guiding question first."
    )
    proposal = propose(architect, specialist.model_copy(update={"skills": ("socratic",)}))
    architect.decide(proposal.proposal_id, True)
    seen = []

    class Recording(DeterministicProvider):
        async def complete(self, request):
            seen.append(request)
            return await super().complete(request)

    architect.engine.providers["deterministic"] = Recording()
    asyncio.run(architect.engine.send("euclid", "Hello"))
    asyncio.run(architect.engine.send("pip", "Hello"))
    assert "Ask a guiding question first." in seen[0].instructions
    assert "Ask a guiding question first." not in seen[1].instructions


def test_phase1_database_migrates_without_losing_state(tmp_path, config):
    path = tmp_path / "v1.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript(files("arogo").joinpath("migrations/001_initial.sql").read_text())
        db.execute(
            "INSERT INTO agents(id, config) VALUES (?, ?)", (config.id, config.model_dump_json())
        )
        db.execute("PRAGMA user_version=1")
    upgraded = Store(path)
    assert upgraded.agent("pip") == config
    assert upgraded.proposals() == []
    with upgraded.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 10
