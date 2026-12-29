import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.errors import ArogoError
from arogo.providers import DeterministicProvider


def client_for(tmp_path, **kwargs):
    return TestClient(create_app(tmp_path / "api.sqlite3", **kwargs), base_url="http://localhost")


def test_public_api_and_restart(tmp_path):
    with client_for(tmp_path) as client:
        assert client.get("/health").json()["live_inference"] is False
        assert [a["id"] for a in client.get("/agents").json()] == ["arogo", "pip"]
        hello = client.post("/agents/pip/messages", json={"content": "Hello"})
        assert hello.status_code == 200
        assert hello.json()["response"] == "Offline demo: Hello"
        tool = client.post("/agents/pip/messages", json={"content": "/add 2 3"})
        assert tool.status_code == 200
        assert tool.json()["response"] == 'Result: {"sum":5}'
        run_id = tool.json()["run_id"]
        history = client.get("/agents/pip/messages").json()
        assert len(history) == 6
    with client_for(tmp_path) as restarted:
        assert restarted.get("/agents/pip/messages").json() == history
        assert restarted.get(f"/runs/{run_id}").json()["status"] == "succeeded"
        page = restarted.get("/agents/pip/messages", params={"limit": 1}).json()
        next_page = restarted.get("/agents/pip/messages", params={"after_id": page[0]["id"]}).json()
        assert page + next_page == history


def test_provider_failure_api_includes_run_and_safe_actionable_error(tmp_path):
    class Broken(DeterministicProvider):
        async def complete(self, request):
            raise RuntimeError("private provider credential")

    with client_for(tmp_path, providers={"deterministic": Broken()}) as client:
        result = client.post("/agents/pip/messages", json={"content": "hello"})
        assert result.status_code == 502
        error = result.json()["error"]
        assert error["code"] == "provider_failed"
        assert error["run_id"]
        run = client.get(f"/runs/{error['run_id']}").json()
        assert run["status"] == "failed"
        assert "private provider credential" not in str(run)


def test_unauthorized_tool_rejected_through_api(tmp_path, config):
    demo = config.model_copy(update={"allowed_tools": ()})
    with client_for(tmp_path, demo=demo) as client:
        result = client.post("/agents/pip/messages", json={"content": "/add 1 2"})
        assert result.status_code == 403
        assert result.json()["error"]["code"] == "tool_denied"


def test_limit_rejected_through_api(tmp_path, config):
    demo = config.model_copy(update={"limits": config.limits.model_copy(update={"max_steps": 1})})
    with client_for(tmp_path, demo=demo) as client:
        result = client.post("/agents/pip/messages", json={"content": "/add 1 2"})
        assert result.status_code == 400
        assert result.json()["error"]["code"] == "step_limit"
        run = client.get(f"/runs/{result.json()['error']['run_id']}").json()
        assert run["status"] == "failed"
        assert len(run["provider_calls"]) == 1


@pytest.mark.parametrize(
    "body",
    [{}, {"content": ""}, {"content": " "}, {"content": "x", "grant": "shell"}, {"content": 7}],
)
def test_api_validates_messages(tmp_path, body):
    with client_for(tmp_path) as client:
        assert client.post("/agents/pip/messages", json=body).status_code == 422


def test_browser_origin_and_host_checks(tmp_path):
    with client_for(tmp_path) as client:
        assert client.get("/agents", headers={"Host": "attacker.example"}).status_code == 400
        assert (
            client.post(
                "/agents/pip/messages",
                json={"content": "hello"},
                headers={"Origin": "https://attacker.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/agents/pip/messages",
                json={"content": "hello"},
                headers={"Origin": "http://localhost"},
            ).status_code
            == 200
        )


def test_not_found_and_bad_pagination(tmp_path):
    with client_for(tmp_path) as client:
        assert client.get("/agents/missing/messages").status_code == 404
        assert client.post("/agents/missing/messages", json={"content": "Hello"}).status_code == 404
        assert client.get("/runs/missing").status_code == 404
        assert client.get("/agents/pip/messages?limit=999").status_code == 422
        assert client.get("/agents/pip/messages?after_id=-1").status_code == 422


def test_second_api_instance_cannot_recover_active_run(tmp_path):
    with client_for(tmp_path) as first:
        store = first.app.state.engine.store
        run_id = store.start("pip", "active")
        with pytest.raises(ArogoError) as caught, client_for(tmp_path):
            pytest.fail("Second server started")
        assert caught.value.code == "instance_running"
        assert store.run(run_id)["status"] == "running"
