import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import arogo
from arogo.api import create_app
from arogo.architect import master_config
from arogo.errors import ArogoError
from arogo.mcp_tools import ServerApproval
from arogo.resources import WorkspaceApproval, approve_workspace


def test_json_grant_proposal_approval_revocation_and_catalog(tmp_path):
    app = create_app(tmp_path / "api.db", master=master_config("deterministic", "deterministic-v1"))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        catalog = client.get("/tools").json()
        tool = next(t for t in catalog["tools"] if t["name"] == "memory_put")
        assert tool["assignable"] and tool["effects"] == "local_write"
        body = {
            "agent_id": "pip",
            "tools": [
                {
                    "tool": "memory_put",
                    "digest": tool["digest"],
                    "resources": {},
                    "justification": "Store operator notes",
                }
            ],
        }
        response = client.post("/tool-proposals", json=body)
        assert response.status_code == 200, response.text
        proposal = response.json()

        def current():
            return next(a for a in client.get("/agents").json() if a["id"] == "pip")

        before = current()
        assert "memory_put" not in before["allowed_tools"]
        assert (
            client.post(
                f"/tool-proposals/{proposal['id']}/decision",
                json={"approve": True, "digest": proposal["digest"]},
            ).status_code
            == 200
        )
        assert "memory_put" in current()["allowed_tools"]
        assert client.delete("/agents/pip/tools/memory_put").status_code == 200
        assert "memory_put" not in current()["allowed_tools"]
        assert client.delete("/agents/arogo/tools/create_agent").status_code == 403


def test_resource_json_validation_and_explicit_approval(tmp_path):
    directory = tmp_path / "work"
    directory.mkdir()
    with TestClient(create_app(tmp_path / "api.db"), base_url="http://127.0.0.1") as client:
        assert (
            client.post(
                "/tool-resources/workspace",
                json={"id": "work", "path": str(directory), "approve": False},
            ).status_code
            == 422
        )
        resource = client.post(
            "/tool-resources/workspace",
            json={"id": "work", "path": str(directory), "approve": True},
        ).json()
        assert resource["config"]["read_only"]
        assert (
            client.post(
                "/tool-resources/workspace",
                json={"id": "missing", "path": str(directory / "missing"), "approve": True},
            ).status_code
            == 400
        )
        http = client.post(
            "/tool-resources/http",
            json={
                "id": "docs",
                "origin": "https://example.org",
                "methods": ["GET"],
                "approve": True,
                "share_data": True,
            },
        )
        assert http.status_code == 200, http.text
        assert client.delete("/tool-resources/docs").status_code == 200


def test_json_mcp_configuration_has_strict_items_but_accepts_json_arrays():
    body = {
        "id": "time",
        "command": sys.executable,
        "args": ["-m", "mcp_server_time"],
        "tools": [
            {
                "name": "get_current_time",
                "effects": "read",
                "idempotent": True,
                "arguments": {"/timezone": ["UTC"]},
            }
        ],
        "approve": True,
        "share_data": True,
        "trust_host_process": True,
    }
    assert ServerApproval.model_validate(body).args == ("-m", "mcp_server_time")


def test_protected_workspace_approval_fails_through_authenticated_api(tmp_path):
    directory = tmp_path / ".git" / "ordinary"
    directory.mkdir(parents=True)
    with TestClient(create_app(tmp_path / "api.db"), base_url="http://127.0.0.1") as client:
        response = client.post(
            "/tool-resources/workspace",
            json={"id": "work", "path": str(directory), "approve": True},
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "workspace_configuration"
        assert client.get("/tools").json()["resources"] == []


@pytest.mark.parametrize(
    "path", [Path(sys.prefix), Path(sys.base_prefix), Path(arogo.__file__).parent]
)
def test_application_and_interpreter_installations_cannot_be_agent_workspaces(store, path):
    with pytest.raises(ArogoError, match="separate workspace"):
        approve_workspace(
            store,
            WorkspaceApproval(
                id="runtime", path=str(path.resolve()), read_only=False, approve=True
            ),
        )
    assert not store.resources()


@pytest.mark.parametrize("status", ["succeeded", "running", "uncertain"])
def test_old_execution_stop_cannot_cancel_an_agents_new_run(tmp_path, monkeypatch, status):
    directory = tmp_path / "work"
    directory.mkdir()
    with TestClient(create_app(tmp_path / "api.db"), base_url="http://127.0.0.1") as client:
        store = client.app.state.engine.store
        approve_workspace(store, WorkspaceApproval(id="work", path=str(directory), approve=True))
        old = store.start("pip", "Previous computation")
        store.finish(old, "succeeded")
        current = store.start("pip", "New computation")
        with store.connect() as db:
            db.execute(
                "INSERT INTO executions(id,agent_id,run_id,resource_id,status) VALUES(?,?,?,?,?)",
                ("a" * 32, "pip", old, "work", status),
            )
            db.execute(
                "INSERT INTO executions(id,agent_id,run_id,resource_id,status) VALUES(?,?,?,?,?)",
                ("b" * 32, "pip", current, "work", "running"),
            )
        cancelled = []
        monkeypatch.setattr(client.app.state.runs, "stop", cancelled.append)
        assert client.post("/executions/" + "a" * 32 + "/stop").status_code == 409
        assert cancelled == []
        assert client.post("/executions/" + "b" * 32 + "/stop").status_code == 200
        assert cancelled == ["pip"]
