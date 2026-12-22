"""Operator views of an approved workspace: files, execution history and a sandboxed preview."""

import json

import pytest
from conftest import TEST_TOKEN
from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.models import Message, ToolCall
from arogo.providers import DeterministicProvider


@pytest.fixture
def setup(tmp_path):
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)
    (work / "index.html").write_text('<script src="app.js"></script><h1>Habits</h1>')
    (work / "app.js").write_text("document.title = 'ok';")
    (work / "src" / "data.json").write_text('{"a": 1}')
    (work / "image.bin").write_bytes(b"\x00\xff\x00")
    app = create_app(tmp_path / "view.db", providers={"deterministic": DeterministicProvider()})
    with TestClient(app, base_url="http://127.0.0.1") as api:
        approved = api.post(
            "/tool-resources/workspace",
            json={"id": "work", "path": str(work), "read_only": False, "approve": True},
        )
        assert approved.status_code == 200, approved.text
        yield app, api, work, tmp_path


def test_entries_and_text_content_of_an_approved_workspace(setup):
    _, api, _, _ = setup
    listing = api.get("/workspaces/work/entries", params={"path": "."}).json()
    assert [(e["name"], e["directory"]) for e in listing["entries"]] == [
        ("app.js", False),
        ("image.bin", False),
        ("index.html", False),
        ("src", True),
    ]
    assert api.get("/workspaces/work/entries", params={"path": "src"}).json()["entries"][0][
        "name"
    ] == ("data.json")
    content = api.get("/workspaces/work/content", params={"path": "src/data.json"}).json()
    assert content["text"] == '{"a": 1}' and len(content["sha256"]) == 64
    binary = api.get("/workspaces/work/content", params={"path": "image.bin"}).json()
    assert binary["text"] is None and binary["size"] == 3


@pytest.mark.parametrize("path", ["../view.db", "..", "/etc/passwd", ".ssh/id_rsa"])
def test_paths_outside_or_protected_are_denied(setup, path):
    _, api, _, _ = setup
    response = api.get("/workspaces/work/content", params={"path": path})
    assert response.status_code in {400, 403, 422}


def test_unknown_or_revoked_workspaces_are_denied(setup):
    _, api, _, _ = setup
    assert api.get("/workspaces/other/entries").status_code == 403
    api.delete("/tool-resources/work")
    assert api.get("/workspaces/work/entries").status_code == 403


def test_views_require_the_operator(setup):
    app, _, _, _ = setup
    anonymous = TestClient(app, base_url="http://127.0.0.1", headers={})
    assert anonymous.get("/workspaces/work/entries").status_code == 401
    assert anonymous.get("/workspaces/work/preview").status_code == 401
    assert anonymous.get("/agents/pip/executions").status_code == 401


def preview_url(api):
    return api.get("/workspaces/work/preview").json()["url"]


def test_preview_serves_real_files_sandboxed_without_session(setup):
    app, api, _, _ = setup
    url = preview_url(api)
    assert url.startswith("/preview/work/") and url.endswith("/")
    # Subresources of an opaque-origin frame carry no cookie and Origin: null.
    frame = TestClient(app, base_url="http://127.0.0.1", headers={"Origin": "null"})
    page = frame.get(url)
    assert page.status_code == 200 and "<h1>Habits</h1>" in page.text
    assert page.headers["content-type"].startswith("text/html")
    policy = page.headers["content-security-policy"]
    assert "sandbox allow-scripts" in policy and "allow-same-origin" not in policy
    assert "connect-src 'none'" in policy and "default-src 'none'" in policy
    assert f"script-src http://127.0.0.1{url}" in policy
    assert page.headers["x-content-type-options"] == "nosniff"
    script = frame.get(url + "app.js")
    assert script.headers["content-type"].startswith("text/javascript")
    assert frame.get(url + "src/data.json").headers["content-type"].startswith("application/json")
    # The exemption is only for preview reads: the API still refuses Origin: null.
    assert frame.get("/agents").status_code == 403
    assert frame.post(url, content=b"x").status_code in {403, 405}


@pytest.mark.parametrize("suffix", ["../view.db", "%2e%2e/view.db", "missing.html"])
def test_preview_cannot_leave_the_workspace(setup, suffix):
    app, api, _, _ = setup
    frame = TestClient(app, base_url="http://127.0.0.1", headers={})
    assert frame.get(preview_url(api) + suffix).status_code in {400, 403, 404}


def test_preview_tokens_end_with_the_approval_or_the_session(setup):
    app, api, work, _ = setup
    frame = TestClient(app, base_url="http://127.0.0.1", headers={})
    url = preview_url(api)
    forged = url.replace(url.split("/")[3], "0" * 64)
    assert frame.get(forged).status_code == 404
    other = frame.get(url.replace("/work/", "/other/"))
    assert other.status_code == 404
    # Re-approving the workspace (a new digest) invalidates earlier previews.
    digest = next(r for r in api.get("/tools").json()["resources"] if r["id"] == "work")["digest"]
    api.post(
        "/tool-resources/workspace",
        json={
            "id": "work",
            "path": str(work),
            "read_only": True,
            "expected_digest": digest,
            "approve": True,
        },
    )
    assert frame.get(url).status_code == 404
    url = preview_url(api)
    assert frame.get(url).status_code == 200
    # Signing in again (a new session) also ends earlier previews.
    api.post("/session", json={"token": TEST_TOKEN})
    assert frame.get(url).status_code == 404


def test_execution_history_lists_only_this_agents_runs(setup, config):
    app, api, _, _ = setup
    store = app.state.engine.store
    store.seed(config.model_copy(update={"id": "other"}))
    for agent, program in (("pip", "python3 -m pytest -q"), ("other", "cat secret")):
        run = store.start(agent, "Run tests")
        call = ToolCall(
            id="c1", name="execution_run", arguments={"workspace": "work", "program": program}
        )
        store.append(agent, run, Message(role="assistant", content="", tool_calls=(call,)))
        result = {
            "data": {
                "execution_id": "a" * 32,
                "status": "failed",
                "return_code": 1,
                "output": "1 failed",
            }
        }
        with store.connect() as db:
            db.execute(
                "INSERT INTO tool_receipts(run_id,call_id,tool,status,result,effects,arguments,"
                "dispatched_at,finished_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    run,
                    "c1",
                    "execution_run",
                    "succeeded",
                    json.dumps(result),
                    "execute",
                    json.dumps(call.arguments | {"kind": "terminal"}),
                    "2026-12-22T10:00:00.000Z",
                    "2026-12-22T10:00:01.500Z",
                ),
            )
        store.finish(run, "succeeded")
    rows = api.get("/agents/pip/executions").json()
    assert [r["program"] for r in rows] == ["python3 -m pytest -q"]
    assert rows[0]["output"] == "1 failed" and rows[0]["return_code"] == 1
    # The call completed (receipt), but the program failed (its own outcome).
    assert rows[0]["status"] == "succeeded" and rows[0]["outcome"] == "failed"
    assert rows[0]["workspace"] == "work"
