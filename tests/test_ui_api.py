import httpx2 as httpx
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.models import Message


def test_history_tail_cursor_and_durable_run_status(tmp_path):
    with TestClient(create_app(tmp_path / "state.sqlite3"), base_url="http://localhost") as api:
        store = api.app.state.engine.store
        for number in range(6):
            run_id = store.start("pip", f"Question {number}")
            store.append("pip", run_id, Message(role="assistant", content=f"Answer {number}"))
            store.finish(run_id, "succeeded")
        all_rows = api.get("/agents/pip/messages").json()
        tail = api.get("/agents/pip/messages?latest=true&limit=4").json()
        assert tail == all_rows[-4:]
        assert tail[-1]["run_status"] == "succeeded"
        previous = api.get(f"/agents/pip/messages?before_id={tail[0]['id']}&limit=4").json()
        assert previous == all_rows[-8:-4]
        assert api.get("/agents/pip/messages?before_id=0").status_code == 422
        assert api.get(f"/agents/pip/messages?after_id={all_rows[3]['id']}").json() == all_rows[4:]


def test_built_ui_is_same_origin_and_preserves_host_and_origin_checks(tmp_path):
    site = tmp_path / "web"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text('<!doctype html><div id="root">Arogo</div>')
    (site / "assets/app.js").write_text('document.title = "Arogo";')
    with TestClient(
        create_app(tmp_path / "s.sqlite3", ui_path=site), base_url="http://localhost"
    ) as api:
        page = api.get("/")
        assert page.status_code == 200 and 'id="root"' in page.text
        assert page.headers["cache-control"] == "no-store"
        assert "connect-src 'self'" in page.headers["content-security-policy"]
        assert api.get("/assets/app.js").status_code == 200
        assert api.get("/agents").status_code == 200
        assert api.get("/", headers={"Host": "attacker.example"}).status_code == 400
        assert (
            api.post(
                "/agents/pip/messages",
                json={"content": "hello"},
                headers={"Origin": "https://attacker.example"},
            ).status_code
            == 403
        )
        assert api.get("/assets/../demo.json").status_code == 404


def test_unavailable_ollama_at_startup_keeps_app_readable_and_recovers(tmp_path, monkeypatch):
    available = False
    calls = []

    def serve(req):
        calls.append(req.url.path)
        if not available:
            raise httpx.ConnectError("test-only outage")
        if req.url.path == "/api/tags":
            data = {"models": [{"name": "qwen3:4b", "size": 1000, "digest": "test-model"}]}
        elif req.url.path == "/api/show":
            data = {
                "capabilities": ["completion", "tools"],
                "details": {"format": "gguf"},
                "model_info": {"general.architecture": "qwen3", "qwen3.context_length": 32768},
            }
        else:
            data = {
                "model": "qwen3:4b",
                "done": True,
                "done_reason": "stop",
                "message": {"role": "assistant", "content": "Ready again."},
                "prompt_eval_count": 100,
                "eval_count": 4,
            }
        return httpx.Response(200, json=data)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "arogo.api.httpx.AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(serve), **kwargs),
    )
    monkeypatch.setenv("AROGO_OLLAMA_MODEL", "qwen3:4b")
    with TestClient(create_app(tmp_path / "s.sqlite3"), base_url="http://localhost") as api:
        assert api.get("/health").json()["provider_error"]["code"] == "provider_unavailable"
        assert "arogo" in [a["id"] for a in api.get("/agents").json()]
        failed = api.post("/agents/arogo/messages", json={"content": "Are you there?"})
        assert failed.status_code == 503
        history = api.get("/agents/arogo/messages").json()
        assert history[-1]["run_status"] == "failed"
        assert history[-1]["run_error_code"] == "provider_unavailable"
        before = len(calls)
        assert (
            api.post("/agents/pip/messages", json={"content": "Offline hello"}).status_code == 200
        )
        assert len(calls) == before
        available = True
        result = api.post("/agents/arogo/messages", json={"content": "Try again"})
        assert result.status_code == 200 and result.json()["response"] == "Ready again."
        assert api.get("/health").json()["provider_error"] is None
        assert len(api.get("/agents/arogo/messages").json()) == 3
