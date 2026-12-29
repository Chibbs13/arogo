"""Choosing a provider, keeping keys safe, agents on outside providers and sharing a folder."""

import json
import logging
import os
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from arogo import credentials, folders
from arogo.api import SUBSCRIPTIONS, create_app
from arogo.cloud import reviewed_models
from arogo.errors import ArogoError
from arogo.local_setup import DOWNLOAD_BYTES, RECOMMENDED
from arogo.models import ProviderResponse, ToolCall, Usage
from arogo.providers import DeterministicProvider

KEY = "test-key-SECRET-0123456789"


class Codex(DeterministicProvider):
    """A subscription stand-in whose next reply a test may script."""

    capabilities = replace(DeterministicProvider.capabilities, cost="subscription")
    sent, script = [], []

    async def complete(self, request):
        self.sent.append(request)
        if self.script:
            return self.script.pop(0)
        return await super().complete(request)


class World:
    """Everything outside Arogo. Any request a test did not expect is recorded."""

    def __init__(self):
        self.cloud, self.pulls, self.models = [], 0, []
        self.running, self.pull = False, None

    def serve(self, request):
        if request.url.host != "127.0.0.1":
            self.cloud.append(request)
            return httpx.Response(503)
        if not self.running:
            raise httpx.ConnectError("Ollama is not installed", request=request)
        path = request.url.path
        if path == "/api/tags":
            names = [{"name": m, "size": 5, "digest": "d"} for m in self.models]
            return httpx.Response(200, json={"models": names})
        if path == "/api/show":
            name = json.loads(request.content)["model"]
            return httpx.Response(
                200,
                json={
                    "details": {"format": "gguf"},
                    "model_info": {"general.architecture": "q", "q.context_length": 32768},
                    "capabilities": ["completion"] + ([] if "plain" in name else ["tools"]),
                },
            )
        if path == "/api/pull":
            self.pulls += 1
            return httpx.Response(200, content="\n".join(map(json.dumps, self.pull)))
        raise AssertionError(path)


@pytest.fixture
def world(monkeypatch):
    for name in (
        "AROGO_OLLAMA_MODEL AROGO_SUBSCRIPTIONS AROGO_CLOUD_MODELS_PATH OPENAI_API_KEY "
        "ANTHROPIC_API_KEY AROGO_OLLAMA_MODELS"
    ).split():
        monkeypatch.delenv(name, raising=False)
    outside, original = World(), httpx.AsyncClient
    monkeypatch.setattr(
        "arogo.api.httpx.AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(outside.serve), **kw),
    )
    monkeypatch.setitem(SUBSCRIPTIONS, "codex", Codex)
    Codex.sent, Codex.script = [], []
    return outside


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data/a.sqlite3"


def start(path):
    return TestClient(create_app(path), base_url="http://localhost")


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def approve_codex(api, agent):
    return api.post(
        f"/agents/{agent}/subscription-authorization",
        json={
            "provider": "codex",
            "model": "deterministic-v1",
            "profile_digest": ok(api.get("/spending"))["profiles"][agent],
            "approve": True,
            "share_context": True,
        },
    )


def use_codex(api):
    ok(approve_codex(api, "arogo"))
    choice = {"mode": "model", "provider": "codex", "model": "deterministic-v1"}
    ok(api.post("/agents/arogo/model", json=choice))


# Providers offered


def test_only_chatgpt_is_offered_unless_the_host_enables_claude(world, path, monkeypatch):
    with start(path) as api:
        assert ok(api.get("/health"))["providers"] == ["deterministic", "codex"]
    monkeypatch.setenv("AROGO_SUBSCRIPTIONS", "")
    with start(path) as api:
        assert ok(api.get("/health"))["providers"] == ["deterministic"]
    assert not Codex.sent and not world.cloud


# API keys


def test_a_key_is_kept_only_in_credential_manager(world, path, vault, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    with start(path) as api:
        before = ok(api.get("/cloud-keys"))
        assert before == {"storage": True, "providers": {"openai": None, "anthropic": None}}
        assert ok(api.get("/spending"))["models"] == []
        saved = api.post("/cloud-keys/openai", json={"key": KEY})
        assert ok(saved)["providers"] == {"openai": "saved", "anthropic": None}
        everywhere = saved.text + "".join(
            api.get(p).text
            for p in ("/cloud-keys", "/spending", "/models", "/health", "/agents", "/tools")
        )
        assert {m["provider"] for m in ok(api.get("/spending"))["models"]} == {"openai"}
        # Saving a key spends nothing, shares nothing and contacts nobody.
        assert ok(api.get("/spending"))["limit_usd"] == 0
        assert world.cloud == []
    with start(path) as api:
        assert ok(api.get("/cloud-keys"))["providers"]["openai"] == "saved"
        removed = api.delete("/cloud-keys/openai")
        assert ok(removed)["providers"]["openai"] is None
        assert ok(api.get("/spending"))["models"] == []
    assert vault.saved == {}
    output = capsys.readouterr()
    assert KEY not in everywhere + caplog.text + output.out + output.err
    for file in path.parent.rglob("*"):
        if file.is_file() and not file.name.endswith(".lock"):
            assert KEY.encode() not in file.read_bytes(), file


@pytest.mark.parametrize("key", ["SECRET", KEY + " with spaces", KEY + "\n", 7, KEY * 40])
def test_a_refused_key_is_never_repeated(world, path, vault, key):
    with start(path) as api:
        refused = api.post("/cloud-keys/openai", json={"key": key})
        assert refused.status_code == 422 and "SECRET" not in refused.text
    assert vault.saved == {}


def test_without_credential_manager_nothing_is_saved(world, path, monkeypatch):
    def missing():
        raise credentials.unavailable()

    monkeypatch.setattr(credentials, "_store", missing)
    with start(path) as api:
        assert ok(api.get("/cloud-keys"))["storage"] is False
        refused = api.post("/cloud-keys/openai", json={"key": KEY})
        assert refused.status_code == 503 and KEY not in refused.text
        assert refused.json()["error"]["code"] == "credential_storage"
        assert ok(api.get("/spending"))["models"] == []


def test_the_new_routes_need_the_operator(world, path):
    app = create_app(path)
    with TestClient(app, base_url="http://localhost", headers={"Authorization": ""}) as api:
        for route in ("cloud-keys", "local-setup", "execution/setup", "agents/pip/folder"):
            assert api.get(f"/{route}").status_code == 401, route
        for route in (
            "cloud-keys/openai",
            "local-setup/download",
            "agents/pip/folder",
            "agents/pip/local-model",
        ):
            assert api.post(f"/{route}", json={}).status_code == 401, route
        assert api.delete("/cloud-keys/openai").status_code == 401


def test_a_failed_save_is_reported_and_not_used(world, path, vault, monkeypatch):
    def full(credential):
        raise vault.error(8)

    monkeypatch.setattr(vault, "CredWrite", full)
    with start(path) as api:
        assert api.post("/cloud-keys/openai", json={"key": KEY}).status_code == 503
        assert ok(api.get("/cloud-keys"))["providers"]["openai"] is None


def test_a_key_in_the_environment_is_not_used_by_itself(world, path, monkeypatch):
    # Other programs set these; only a host models file or a key saved in Arogo enables cloud use.
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    with start(path) as api:
        assert ok(api.get("/cloud-keys"))["providers"]["openai"] is None


def test_a_provider_set_up_outside_arogo_is_not_changed_inside(world, path, tmp_path, monkeypatch):
    file = tmp_path / "models.json"
    file.write_text(json.dumps([reviewed_models()[0].model_dump(mode="json")]))
    monkeypatch.setenv("AROGO_CLOUD_MODELS_PATH", str(file))
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    with start(path) as api:
        assert ok(api.get("/cloud-keys"))["providers"] == {"openai": "host", "anthropic": None}
        assert api.post("/cloud-keys/openai", json={"key": KEY}).status_code == 409
        assert api.delete("/cloud-keys/openai").status_code == 409


def test_removing_a_key_withdraws_consent(world, path):
    with start(path) as api:
        ok(api.post("/cloud-keys/openai", json={"key": KEY}))
        ok(authorize_cloud(api, "arogo"))
        ok(api.delete("/cloud-keys/openai"))
        ok(api.post("/cloud-keys/openai", json={"key": KEY}))
        assert not ok(api.get("/spending"))["authorizations"]["arogo"]["active"]


def authorize_cloud(api, agent, limit="0.50"):
    spending = ok(api.get("/spending"))
    offer = next(m for m in spending["models"] if m["model"] == "gpt-6-luna")
    return api.post(
        f"/agents/{agent}/cloud-authorization",
        json={
            "provider": "openai",
            "model": offer["model"],
            "run_limit_usd": limit,
            "profile_digest": spending["profiles"][agent],
            "offer_digest": offer["digest"],
            "approve": True,
            "share_context": True,
        },
    )


def test_cloud_needs_consent_and_a_budget_before_anything_is_sent(world, path):
    choice = {"mode": "model", "provider": "openai", "model": "gpt-6-luna"}
    with start(path) as api:
        ok(api.post("/cloud-keys/openai", json={"key": KEY}))
        assert api.post("/agents/arogo/model", json=choice).status_code == 403
        ok(authorize_cloud(api, "arogo"))
        ok(api.post("/agents/arogo/model", json=choice))
        refused = api.post("/agents/arogo/messages", json={"content": "Hello"})
        assert refused.json()["error"]["code"] == "spending_limit" and world.cloud == []
        budget = {"limit_usd": "1", "expected_revision": 0, "approve": True}
        budget["expected_revision"] = ok(api.get("/spending"))["revision"]
        ok(api.post("/spending/budget", json=budget))
        api.post("/agents/arogo/messages", json={"content": "Hello"})
        assert len(world.cloud) == 1  # Only now, with the saved key.
        assert world.cloud[0].headers["authorization"] == f"Bearer {KEY}"


def test_reviewed_prices_are_complete_and_expire():
    models = reviewed_models()
    assert len({(m.provider, m.model) for m in models}) == len(models)
    for model in models:
        expiry = datetime.fromisoformat(model.valid_until)
        assert datetime.now(UTC) < expiry < datetime.now(UTC) + timedelta(days=120)
        # A prompt over these sizes costs more than the reviewed price.
        assert model.context_tokens <= 100_000 and "docs" in model.price_revision


@pytest.mark.skipif(os.name != "nt", reason="Windows Credential Manager")
def test_the_real_credential_manager_round_trip(monkeypatch):
    import pywintypes
    import win32cred

    name = f"test-{uuid4()}"
    monkeypatch.setattr(credentials, "_store", lambda: (win32cred, pywintypes.error))
    try:
        assert credentials.read(name) is None
        credentials.save(name, KEY)
        assert credentials.read(name) == KEY
    finally:
        credentials.delete(name)
    assert credentials.read(name) is None


# Local models


def test_nothing_local_is_required_or_downloaded_unasked(world, path):
    with start(path) as api:
        found = ok(api.get("/local-setup"))
        assert found["running"] is False and found["models"] == []
        world.running = True
        found = ok(api.get("/local-setup"))
        assert found["running"] and not found["recommended"]["installed"]
        assert found["recommended"]["size_bytes"] == DOWNLOAD_BYTES
        exact = {"model": RECOMMENDED, "size_bytes": DOWNLOAD_BYTES, "approve": True}
        assert api.post("/local-setup/download", json=exact | {"approve": False}).status_code == 422
        for change in ({"model": "other:70b"}, {"size_bytes": 1}):
            assert api.post("/local-setup/download", json=exact | change).status_code == 409
    assert world.pulls == 0


@pytest.mark.parametrize(
    ("events", "state"),
    [
        ([{"digest": "a", "total": 6_000_000_000}, {"status": "success"}], "done"),
        ([{"digest": "a", "total": 9_000_000_000}, {"status": "success"}], "failed"),
        ([{"error": "no space left"}], "failed"),
        (["not an event"], "failed"),
        ([{"digest": "a", "total": 6_000_000_000}], "failed"),
    ],
)
def test_an_approved_download_reports_how_it_ended(world, path, events, state):
    world.running, world.pull = True, events
    with start(path) as api:
        exact = {"model": RECOMMENDED, "size_bytes": DOWNLOAD_BYTES, "approve": True}
        ok(api.post("/local-setup/download", json=exact))
        for _ in range(100):
            progress = ok(api.get("/local-setup"))["download"]
            if progress["state"] != "downloading":
                break
        assert progress["state"] == state and bool(progress["error"]) == (state == "failed")


def test_choosing_and_changing_a_local_model_inside_arogo(world, path):
    world.running, world.models = True, ["one:4b", "plain:1b"]
    with start(path) as api:
        plain = api.post("/agents/arogo/local-model", json={"model": "plain:1b"})
        assert plain.json()["error"]["code"] == "unsupported_tools"
        missing = api.post("/agents/arogo/local-model", json={"model": "absent:4b"})
        assert missing.json()["error"]["code"] == "model_not_installed"
        assert ok(api.get("/agents"))[0]["provider"] == "none"
        chosen = ok(api.post("/agents/arogo/local-model", json={"model": "one:4b"}))
        assert "provider ollama and exact model one:4b;" in chosen["instructions"]
        assert ok(api.get("/health"))["provider_error"] is None
        # Leaving for a subscription and coming back are both explicit.
        use_codex(api)
        ok(api.post("/agents/arogo/local-model", json={"model": "one:4b"}))
        assert ok(api.get("/models"))["preferences"]["arogo"] == {"mode": "profile", "model": None}
    with start(path) as api:
        assert ok(api.get("/health"))["provider_error"] is None


@pytest.mark.parametrize("running", [True, False])
def test_an_agent_on_a_local_model_still_works_after_a_restart(world, path, running):
    # Arogo itself uses a subscription, so its own profile names no local model.
    world.running, world.models = True, ["one:4b"]
    with start(path) as api:
        use_codex(api)
        ok(api.post("/agents/pip/local-model", json={"model": "one:4b"}))
    world.running = running
    with start(path) as api:
        assert ok(api.get("/health"))["provider_error"] is None
        assert ("ollama" in ok(api.get("/health"))["providers"]) == running
        world.running = True
        api.post("/agents/pip/messages", json={"content": "Hello"})
        assert "ollama" in ok(api.get("/health"))["providers"]
        assert next(a for a in ok(api.get("/agents")) if a["id"] == "arogo")["provider"] == "none"
    assert not Codex.sent


# New agents on outside providers


def config(**changes):
    return {
        "id": "ada",
        "name": "Ada",
        "purpose": "Teach",
        "personality": "Kind",
        "instructions": "Teach mathematics.",
        "provider": "none",
        "model": "none",
    } | changes


def create(api, **changes):
    call = ToolCall(id="c1", name="create_agent", arguments={"config": config(**changes)})
    usage = Usage(input_tokens=1, output_tokens=1)
    Codex.script[:] = [
        ProviderResponse(
            request_id="1", tool_calls=(call,), finish_reason="tool_calls", usage=usage
        ),
        ProviderResponse(request_id="2", content="Proposed.", finish_reason="stop", usage=usage),
    ]
    api.post("/agents/arogo/messages", json={"content": "Make Ada"})
    return ok(api.get("/agent-proposals"))


def test_a_new_agent_can_use_arogos_subscription_only_after_its_own_approval(world, path):
    with start(path) as api:
        use_codex(api)
        proposal = create(api)[0]
        assert proposal["config"]["provider"] == "codex"
        assert proposal["config"]["model"] == "deterministic-v1"
        assert proposal["config"]["limits"]["max_cost_usd"] == 0
        ok(api.post(f"/agent-proposals/{proposal['id']}/decision", json={"approve": True}))
        before = len(Codex.sent)
        refused = api.post("/agents/ada/messages", json={"content": "Private"})
        assert refused.json()["error"]["code"] == "cloud_authorization_required"
        assert len(Codex.sent) == before
        ok(approve_codex(api, "ada"))
        ok(api.post("/agents/ada/messages", json={"content": "Hello"}))
        assert len(Codex.sent) == before + 1
        # A changed profile needs a new approval, as for every other agent.
        world.running, world.models = True, ["one:4b"]
        ok(api.post("/agents/ada/local-model", json={"model": "one:4b"}))
        assert ok(api.get("/agents"))[0]["provider"] == "ollama"


@pytest.mark.parametrize(
    "changes",
    [
        {"provider": "openai", "model": "gpt-6-luna"},  # No key was saved.
        {"provider": "codex", "model": "invented"},
        {"provider": "codex", "model": "deterministic-v1", "limits": {"max_cost_usd": "1"}},
    ],
)
def test_an_agent_cannot_be_proposed_on_what_is_not_set_up(world, path, changes):
    with start(path) as api:
        use_codex(api)
        assert create(api, **changes) == []


@pytest.mark.parametrize("expired", [True, False])
def test_an_agent_is_not_proposed_at_an_expired_price(world, path, monkeypatch, expired):
    if expired:
        old = [
            m.model_copy(update={"valid_until": "2026-01-01T00:00:00Z"}) for m in reviewed_models()
        ]
        monkeypatch.setattr("arogo.api.reviewed_models", lambda: old)
    with start(path) as api:
        use_codex(api)
        ok(api.post("/cloud-keys/openai", json={"key": KEY}))
        assert len(create(api, provider="openai", model="gpt-6-luna")) == (not expired)
    assert world.cloud == []


def test_the_catalogue_says_which_models_leave_this_computer(world, path):
    with start(path) as api:
        use_codex(api)
        call = ToolCall(id="c", name="read_catalog", arguments={})
        usage = Usage(input_tokens=1, output_tokens=1)
        Codex.script[:] = [
            ProviderResponse(
                request_id="1", tool_calls=(call,), finish_reason="tool_calls", usage=usage
            )
        ]
        api.post("/agents/arogo/messages", json={"content": "Look"})
        data = json.loads(Codex.sent[-1].messages[-1].content)["data"]
        assert data["your_model"] == {"provider": "codex", "model": "deterministic-v1"}
        assert {m["provider"]: m["outside"] for m in data["models"]} == {
            "codex": True,
            "deterministic": False,
        }


# One confirmation for a folder


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


def records(path):
    with sqlite3.connect(path) as db:
        kinds = [r[0] for r in db.execute("SELECT kind FROM spending_decisions ORDER BY rowid")]
        grants = db.execute("SELECT created_by,status FROM tool_grant_proposals").fetchall()
    return kinds, grants


def test_one_confirmation_makes_both_records(world, path, home):
    with start(path) as api:
        shown = ok(api.get("/agents/pip/folder"))
        assert shown == {"suggested": str(home / "Arogo Files/pip"), "programs": False}
        assert not (home / "Arogo Files").exists()  # Looking creates nothing.
        body = {"path": shown["suggested"], "access": ["read", "write"], "create": True}
        assert api.post("/agents/pip/folder", json=body).status_code == 422
        assert not (home / "Arogo Files").exists()
        shared = ok(api.post("/agents/pip/folder", json=body | {"approve": True}))
        assert shared == {"workspace": "pip", "path": str(home / "Arogo Files/pip")}
        pip = next(a for a in ok(api.get("/agents")) if a["id"] == "pip")
        tools = {t["name"]: t for t in ok(api.get("/tools"))["tools"]}
        granted = {g["tool"] for g in pip["tool_grants"]}
        assert granted == {
            n
            for n, t in tools.items()
            if t["resource_kind"] == "workspace" and t["effects"] in {"none", "local_write"}
        }
        assert "execution_run" not in granted
        assert records(path) == (["resource_approval"], [("operator", "approved")])


def test_reading_alone_never_allows_changes(world, path, home, tmp_path):
    folder = tmp_path / "Tax papers"
    folder.mkdir()
    with start(path) as api:
        body = {"path": f'"{folder}"', "access": ["read"], "approve": True}
        shared = ok(api.post("/agents/pip/folder", json=body))
        assert shared["workspace"] == "tax-papers"
        resource = ok(api.get("/tools"))["resources"][0]
        assert resource["config"]["read_only"] is True
        # Asking for more later is a new approval; what others were given does not change.
        ok(api.post("/agents/pip/folder", json=body | {"access": ["read", "write"]}))
        resources = {r["id"]: r for r in ok(api.get("/tools"))["resources"]}
        assert resources["tax-papers"] == resource
        assert resources["tax-papers-2"]["config"]["read_only"] is False
        pip = next(a for a in ok(api.get("/agents")) if a["id"] == "pip")
        scopes = {g["tool"]: set(g["resources"]) for g in pip["tool_grants"]}
        assert scopes["file_read"] == {"tax-papers", "tax-papers-2"}
        assert scopes["file_create"] == {"tax-papers-2"}


@pytest.mark.parametrize("case", ["missing", "relative", "own data", "programs", "other new"])
def test_a_refused_folder_leaves_nothing_behind(world, path, home, tmp_path, case):
    folder = tmp_path / "files"
    folder.mkdir()
    body = {"path": str(folder), "access": ["read", "write"], "approve": True}
    body |= {
        "missing": {"path": str(tmp_path / "absent")},
        "relative": {"path": "files"},
        "own data": {"path": str(path.parent)},
        "programs": {"access": ["read", "write", "run"]},  # No verified isolation here.
        "other new": {"path": str(tmp_path / "elsewhere"), "create": True},
    }[case]
    with start(path) as api:
        assert api.post("/agents/pip/folder", json=body).status_code >= 400
        assert ok(api.get("/tools"))["resources"] == []
        assert not next(a for a in ok(api.get("/agents")) if a["id"] == "pip").get("tool_grants")
    assert not (tmp_path / "elsewhere").exists()


def test_a_folder_is_withdrawn_if_the_access_cannot_be_given(world, path, home, monkeypatch):
    def busy(*args):
        raise ArogoError("agent_busy", "Busy", 409)

    with start(path) as api:
        monkeypatch.setattr(api.app.state.architect.grants, "decide", busy)
        body = {"path": str(home / "Arogo Files/pip"), "access": ["read"], "create": True}
        assert api.post("/agents/pip/folder", json=body | {"approve": True}).status_code == 409
        assert not (home / "Arogo Files/pip").exists()
        assert not [r for r in ok(api.get("/tools"))["resources"] if r["active"]]


def test_a_new_folder_never_reuses_an_existing_one(home):
    agent = type("Agent", (), {"name": "Ada Lovelace!"})
    assert folders.suggested(agent).name == "ada-lovelace"
    folders.suggested(agent).mkdir(parents=True)
    assert folders.suggested(agent).name == "ada-lovelace-2"


# Running programs


@pytest.mark.skipif(os.name != "nt", reason="Windows guidance")
@pytest.mark.parametrize(
    ("answer", "state"),
    [
        ((1, "Windows Subsystem for Linux is not installed"), "wsl"),
        ((0, "packages\n"), "packages"),
        ((0, "systemd\n"), "systemd"),
        ((0, "complete\n"), "blocked"),
        (TimeoutError(), "wsl"),
    ],
)
def test_the_missing_piece_for_programs_is_named(world, path, monkeypatch, answer, state):
    async def utility(self, arguments):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("arogo.execution.ExecutionBackend.utility", utility)
    with start(path) as api:
        assert ok(api.get("/execution/setup")) == {"state": state}
        api.app.state.execution.reason = None
        assert ok(api.get("/execution/setup")) == {"state": "ready"}
