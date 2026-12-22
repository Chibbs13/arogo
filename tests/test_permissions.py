"""Authorization decisions of the assembled application gateway, tool by tool.

The expected outcomes are written out, not derived from the implementation, so the
same table must hold before and after any simplification of the permission layers.
"""

import json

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
UNSCOPED |= {"propose_tools"}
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
