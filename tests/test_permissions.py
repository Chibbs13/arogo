"""Authorization decisions of the assembled application gateway, tool by tool.

The expected outcomes are written out, not derived from the implementation, so the
same table must hold before and after any simplification of the permission layers.
"""

import asyncio
import hashlib
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.errors import ArogoError
from arogo.models import AgentConfig, ToolGrant
from arogo.providers import DeterministicProvider
from arogo.resources import WorkspaceApproval, approve_workspace, save_resource

SCOPED = {
    "file_list": "workspace",
    "file_search": "workspace",
    "file_read": "workspace",
    "file_create": "workspace",
    "file_edit": "workspace",
    "execution_run": "workspace",
    "memory_put": "memory",
    "memory_get": "memory",
    "memory_search": "memory",
    "execution_status": "memory",
    "execution_output": "memory",
    "http_request": "http",
}
UNSCOPED = {"add", "read_catalog", "create_agent", "propose_skill", "propose_skill_assignment"}
UNSCOPED |= {"propose_tools", "read_run_evidence", "propose_handoff"}
ASSIGNABLE = {"add", *SCOPED} - {"execution_run"}  # execution_run until isolation verifies
UNAVAILABLE = {"execution_run"}  # isolation is not verified in routine tests


@pytest.fixture
def app(tmp_path, config):
    app = create_app(
        tmp_path / "permissions.db", providers={"deterministic": DeterministicProvider()}
    )
    with TestClient(app, base_url="http://127.0.0.1"):
        store = app.state.engine.store
        (tmp_path / "work").mkdir()
        approve_workspace(
            store,
            WorkspaceApproval(
                id="work", path=str(tmp_path / "work"), read_only=False, approve=True
            ),
        )
        save_resource(store, "site", "http", {"origin": "https://example.org"})
        yield app


def decision(registry, agent, name):
    try:
        registry.authorized(agent, name)
    except ArogoError as exc:
        return exc.code
    return "allowed"


def profile(config, name, grant=None):
    data = config.model_dump(mode="json") | {"id": "probe", "allowed_tools": [name]}
    if grant:
        data["tool_grants"] = [grant]
    return AgentConfig.model_validate_json(json.dumps(data))


def grant(registry, name, digest=None):
    resources = {"workspace": ["work"], "http": ["site"], "memory": []}[SCOPED[name]]
    return ToolGrant(
        tool=name,
        digest=digest or registry.tools[name].digest(),
        resources={r: registry.store.resource(r)["digest"] for r in resources},
        justification="Authorization equivalence probe.",
    ).model_dump(mode="json")


def test_registry_holds_exactly_the_known_tools(app):
    assert set(app.state.engine.tools.tools) == set(SCOPED) | UNSCOPED


def test_assignable_tools_are_unchanged(app):
    assert set(app.state.architect.specialist_tools()) == ASSIGNABLE


@pytest.mark.parametrize("name", sorted(set(SCOPED) | UNSCOPED))
def test_gateway_decision_table(app, config, name):
    registry = app.state.engine.tools
    unavailable = "tool_unavailable" if name in UNAVAILABLE else None
    without = config.model_copy(update={"id": "probe", "allowed_tools": ()})
    assert decision(registry, without, name) == "tool_denied"
    if name in UNSCOPED:
        assert decision(registry, profile(config, name), name) == "allowed"
        return
    required = unavailable or "tool_grant_required"
    assert decision(registry, profile(config, name), name) == required
    stale = grant(registry, name, digest="0" * 64)
    assert decision(registry, profile(config, name, stale), name) == required
    assert decision(registry, profile(config, name, grant(registry, name)), name) == (
        unavailable or "allowed"
    )


def test_unregistered_tool_is_denied_even_when_listed(app, config):
    registry = app.state.engine.tools
    assert decision(registry, profile(config, "shell"), "shell") == "tool_denied"


def test_verified_isolation_makes_execution_assignable_and_grantable(app, config):
    app.state.execution.reason = None
    registry = app.state.engine.tools
    assert set(app.state.architect.specialist_tools()) == ASSIGNABLE | {"execution_run"}
    assert decision(registry, profile(config, "execution_run"), "execution_run") == (
        "tool_grant_required"
    )
    approved = profile(config, "execution_run", grant(registry, "execution_run"))
    assert decision(registry, approved, "execution_run") == "allowed"


def full_manifest_digest(tool):
    """The digest grants were approved against before prose stopped counting."""
    return hashlib.sha256(json.dumps(tool.manifest(), sort_keys=True).encode()).hexdigest()


def test_reworded_description_keeps_an_approved_grant(app, config):
    registry = app.state.engine.tools
    approved = profile(config, "memory_put", grant(registry, "memory_put"))
    tool = registry.tools["memory_put"]
    registry.tools["memory_put"] = replace(
        tool, description="Remember a fact, reworded.", guidance="New usage advice."
    )
    assert decision(registry, approved, "memory_put") == "allowed"


@pytest.mark.parametrize(
    "change",
    [
        {"version": "2"},
        {"risk": "external_write"},
        {"idempotent": "flip"},
        {"timeout_seconds": 99.0},
        {"max_output_bytes": 1},
        {"permission": "memory:other"},
        {"input_schema": {"type": "object", "properties": {}}},
        {"resource_kind": "workspace", "resource_field": "workspace"},
    ],
)
def test_changed_authority_needs_fresh_approval(app, config, change):
    registry = app.state.engine.tools
    approved = profile(config, "memory_put", grant(registry, "memory_put"))
    tool = registry.tools["memory_put"]
    if change.get("idempotent") == "flip":
        change = {"idempotent": not tool.idempotent}
    registry.tools["memory_put"] = replace(tool, **change)
    assert decision(registry, approved, "memory_put") == "tool_grant_required"


def test_startup_keeps_only_grants_for_the_identical_definition(tmp_path, config):
    from arogo.memory import memory_tools
    from arogo.store import Store

    tools = {t.name: t for t in memory_tools()}
    current = full_manifest_digest(tools["memory_put"])
    older = full_manifest_digest(replace(tools["memory_get"], version="0"))
    store = Store(tmp_path / "legacy.db")
    data = config.model_dump(mode="json") | {
        "allowed_tools": ["memory_put", "memory_get"],
        "tool_grants": [
            {"tool": "memory_put", "digest": current, "justification": "Approved earlier."},
            {"tool": "memory_get", "digest": older, "justification": "Older definition."},
        ],
    }
    store.seed(AgentConfig.model_validate_json(json.dumps(data)))
    path = tmp_path / "legacy.db"
    for _ in range(2):  # A second start changes nothing more.
        app = create_app(path, providers={"deterministic": DeterministicProvider()})
        with TestClient(app, base_url="http://127.0.0.1"):
            registry = app.state.engine.tools
            agent = app.state.engine.store.agent("pip")
            digests = {g.tool: g.digest for g in agent.tool_grants}
            assert digests == {
                "memory_put": registry.tools["memory_put"].digest(),
                "memory_get": older,
            }
            assert decision(registry, agent, "memory_put") == "allowed"
            assert decision(registry, agent, "memory_get") == "tool_grant_required"


def test_an_agent_cannot_reach_another_agents_workspace(app, config, tmp_path):
    from arogo.models import ToolCall

    registry = app.state.engine.tools
    store = app.state.engine.store
    (tmp_path / "theirs").mkdir()
    approve_workspace(
        store,
        WorkspaceApproval(
            id="theirs", path=str(tmp_path / "theirs"), read_only=False, approve=True
        ),
    )
    # The probe agent holds file_create for its own workspace only.
    store.seed(profile(config, "file_create", grant(registry, "file_create")))
    agent = store.agent("probe")
    run = store.start("probe", "Write elsewhere")
    call = ToolCall(
        id="c1", name="file_create", arguments={"workspace": "theirs", "path": "x", "content": "x"}
    )
    with pytest.raises(ArogoError) as caught:
        asyncio.run(registry.invoke(agent, run, call, 16_384))
    assert caught.value.code == "resource_denied"
    assert not list((tmp_path / "theirs").iterdir())
    assert store.run(run)["tool_receipts"][0]["status"] == "denied"
