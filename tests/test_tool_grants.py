import asyncio
from dataclasses import replace

import pytest

from arogo.architect import Architect, CreationRequest
from arogo.errors import ArogoError
from arogo.models import ToolGrant
from arogo.resources import WorkspaceApproval, approve_workspace, revoke_resource
from arogo.store import Store
from arogo.tool_proposals import GrantDecision, GrantRequest


def request(engine, name="memory_put", resources=None):
    return GrantRequest(
        agent_id="pip",
        tools=(
            ToolGrant(
                tool=name,
                digest=engine.tools.tools[name].digest(),
                resources=resources or {},
                justification="Keep researched facts with provenance for future lessons.",
            ),
        ),
    )


def decision(proposal, approve=True):
    return GrantDecision(approve=approve, digest=proposal["digest"])


def test_exact_approval_persists_and_revocation_removes_authority(engine):
    architect = Architect(engine)
    engine.tools = architect.registry()
    service = architect.grants
    proposed = service.propose(request(engine))
    assert "memory_put" not in engine.store.agent("pip").allowed_tools
    assert service.propose(request(engine))["id"] == proposed["id"]
    assert service.decide(proposed["id"], decision(proposed))["status"] == "approved"
    assert service.decide(proposed["id"], decision(proposed))["status"] == "approved"
    reloaded = Store(engine.store.path).agent("pip")
    assert reloaded.tool_grants[0].tool == "memory_put"
    assert reloaded.provider == "deterministic" and reloaded.limits.max_cost_usd == 0
    service.revoke("pip", "memory_put")
    assert "memory_put" not in engine.store.agent("pip").allowed_tools


@pytest.mark.parametrize("change", ["digest", "profile", "schema", "busy"])
def test_stale_or_active_proposals_cannot_grant(engine, change):
    service = Architect(engine).grants
    proposed = service.propose(request(engine))
    value = decision(proposed)
    if change == "digest":
        value = value.model_copy(update={"digest": "0" * 64})
    elif change == "profile":
        old = engine.store.agent("pip")
        engine.store.upgrade_agent(old, old.model_copy(update={"purpose": "Changed purpose"}))
    elif change == "schema":
        tool = engine.tools.tools["memory_put"]
        engine.tools.tools[tool.name] = replace(tool, version="2")
    else:
        engine.store.start("pip", "Busy run")
    with pytest.raises(ArogoError):
        service.decide(proposed["id"], value)
    assert "memory_put" not in engine.store.agent("pip").allowed_tools
    assert service.list()[0]["status"] == "pending"


def test_resource_revocation_prevents_approval_and_invalid_scope_is_atomic(engine, tmp_path):
    directory = tmp_path / "work"
    directory.mkdir()
    resource = approve_workspace(
        engine.store, WorkspaceApproval(id="work", path=str(directory), approve=True)
    )
    service = Architect(engine).grants
    proposed = service.propose(request(engine, "file_read", {"work": resource["digest"]}))
    revoke_resource(engine.store, "work")
    with pytest.raises(ArogoError):
        service.decide(proposed["id"], decision(proposed))
    with pytest.raises(ArogoError):
        service.propose(request(engine, "file_read", {"unknown": "0" * 64}))
    assert len(service.list()) == 1 and engine.store.agent("pip").tool_grants == ()


def test_management_tools_cannot_be_assigned_and_rejection_does_not_mutate(engine):
    architect = Architect(engine)
    engine.tools = architect.registry()
    with pytest.raises(ArogoError, match="Management"):
        architect.grants.propose(request(engine, "create_agent"))
    proposed = architect.grants.propose(request(engine))
    assert (
        architect.grants.decide(proposed["id"], decision(proposed, False))["status"] == "rejected"
    )
    assert engine.store.agent("pip").tool_grants == ()


def test_creation_normalizes_scoped_names_but_never_ignores_an_explicit_conflict(engine, config):
    import json

    from pydantic import ValidationError

    value = config.model_dump(mode="json")
    value.pop("allowed_tools")
    value["tool_grants"] = [request(engine).tools[0].model_dump(mode="json")]
    normalized = CreationRequest.model_validate_json(json.dumps({"config": value})).config
    assert normalized.allowed_tools == ("memory_put",)
    assert normalized.limits.max_cost_usd == 0
    value["allowed_tools"] = []
    with pytest.raises(ValidationError):
        CreationRequest.model_validate_json(json.dumps({"config": value}))


@pytest.mark.parametrize(
    "change,code", [("resource", "resource_denied"), ("manifest", "tool_grant_required")]
)
def test_stale_capability_blocks_inference_until_operator_removes_it(
    engine, tmp_path, change, code
):
    from test_engine import response, with_provider

    directory = tmp_path / "work"
    directory.mkdir()
    resource = approve_workspace(
        engine.store, WorkspaceApproval(id="work", path=str(directory), approve=True)
    )
    service = Architect(engine).grants
    proposal = service.propose(request(engine, "file_read", {"work": resource["digest"]}))
    service.decide(proposal["id"], decision(proposal))
    if change == "resource":
        revoke_resource(engine.store, "work")
    else:
        tool = engine.tools.tools["file_read"]
        engine.tools.tools[tool.name] = replace(tool, version="2")
    provider = with_provider(engine, lambda r: response(r, text="Text chat recovered."))
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "No inference with stale authority"))
    assert caught.value.code == code and not provider.requests
    failed = engine.store.run(caught.value.run_id)
    assert failed["status"] == "failed" and not failed["provider_calls"]
    service.revoke("pip", "file_read")
    assert asyncio.run(engine.send("pip", "Hello"))["response"] == "Text chat recovered."
    assert len(provider.requests) == 1
