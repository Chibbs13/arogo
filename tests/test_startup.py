"""Arogo opens without a provider, keeps the one it had, and never picks one itself."""

import sys
from dataclasses import replace

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from arogo import __main__ as launcher
from arogo.api import SUBSCRIPTIONS, create_app
from arogo.architect import master_config
from arogo.providers import DeterministicProvider
from arogo.store import Store

MODEL = "qwen3.5:9b-q4_K_M"


@pytest.fixture(autouse=True)
def nothing_configured(monkeypatch):
    for name in ("AROGO_OLLAMA_MODEL", "AROGO_SUBSCRIPTIONS", "AROGO_CLOUD_MODELS_PATH"):
        monkeypatch.delenv(name, raising=False)

    def refuse(request):
        raise httpx.ConnectError("Ollama is not installed", request=request)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "arogo.api.httpx.AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(refuse), **kw),
    )


def start(path):
    return TestClient(create_app(path), base_url="http://localhost")


def test_arogo_opens_with_no_provider_and_says_what_is_missing(tmp_path, monkeypatch):
    def no_client(**kwargs):
        raise AssertionError("No provider was chosen, so none may be contacted.")

    monkeypatch.setattr("arogo.api.LocalModels", no_client)
    with start(tmp_path / "a.sqlite3") as api:
        assert [a["id"] for a in api.get("/agents").json()] == ["arogo", "pip"]
        health = api.get("/health").json()
        assert health["providers"] == ["deterministic"] and not health["live_inference"]
        assert health["provider_error"]["code"] == "provider_not_chosen"
        refused = api.post("/agents/arogo/messages", json={"content": "Hello"})
        assert refused.status_code == 503
        assert refused.json()["error"]["code"] == "provider_not_chosen"
        assert api.post("/agents/pip/messages", json={"content": "Hi"}).status_code == 200


def test_an_existing_agent_keeps_its_model_when_none_is_named(tmp_path):
    path = tmp_path / "a.sqlite3"
    Store(path).seed(master_config("ollama", MODEL))
    before = Store(path).agent("arogo")
    with start(path) as api:
        assert api.get("/health").json()["provider_error"]["code"] == "provider_unavailable"
    assert Store(path).agent("arogo") == before


def test_naming_a_model_later_keeps_everything_else(tmp_path, monkeypatch):
    path = tmp_path / "a.sqlite3"
    with start(path) as api:
        api.post("/agents/arogo/messages", json={"content": "Hello"})
    store = Store(path)
    before, history = store.agent("arogo"), store.history("arogo")
    edited = before.model_copy(update={"instructions": before.instructions + " My note."})
    store.upgrade_agent(before, edited)
    monkeypatch.setenv("AROGO_OLLAMA_MODEL", MODEL)
    with start(path) as api:
        assert api.get("/health").json()["provider_error"]["code"] == "provider_unavailable"
    chosen = store.agent("arogo")
    assert (chosen.provider, chosen.model) == ("ollama", MODEL)
    assert f"provider ollama and exact model {MODEL};" in chosen.instructions
    assert chosen.instructions.endswith(" My note.")
    assert store.history("arogo") == history
    monkeypatch.delenv("AROGO_OLLAMA_MODEL")
    with start(path):
        assert store.agent("arogo") == chosen


def test_an_approved_subscription_needs_no_local_model(tmp_path, monkeypatch):
    sent = []

    class Subscription(DeterministicProvider):
        capabilities = replace(DeterministicProvider.capabilities, cost="subscription")

        async def complete(self, request):
            sent.append(request.messages[-1].content)
            return await super().complete(request)

    path = tmp_path / "a.sqlite3"
    monkeypatch.setitem(SUBSCRIPTIONS, "codex", Subscription)
    monkeypatch.setenv("AROGO_SUBSCRIPTIONS", "codex")
    with start(path) as api:
        # Being available is not being chosen.
        assert api.get("/health").json()["provider_error"]["code"] == "provider_not_chosen"
        assert api.post("/agents/arogo/messages", json={"content": "Hi"}).status_code == 503
        choice = {"mode": "model", "provider": "codex", "model": "deterministic-v1"}
        assert api.post("/agents/arogo/model", json=choice).status_code == 403
        assert sent == []
        approval = {
            "provider": "codex",
            "model": "deterministic-v1",
            "profile_digest": api.get("/spending").json()["profiles"]["arogo"],
            "approve": True,
            "share_context": True,
        }
        url = "/agents/arogo/subscription-authorization"
        assert api.post(url, json=approval).status_code == 200
        assert api.post("/agents/arogo/model", json=choice).status_code == 200
        assert api.get("/health").json()["provider_error"] is None
        assert api.post("/agents/arogo/messages", json={"content": "Hello"}).status_code == 200
    assert sent == ["Hello"]
    with start(path) as api:  # The choice and its approval survive a restart.
        assert api.get("/health").json()["provider_error"] is None
        assert api.post("/agents/arogo/messages", json={"content": "Again"}).status_code == 200


def test_the_launcher_starts_without_a_model(tmp_path, monkeypatch, capsys):
    ran = []
    monkeypatch.setenv("AROGO_DB_PATH", str(tmp_path / "a.sqlite3"))
    monkeypatch.setattr(sys, "argv", ["arogo", "--port", "18619"])
    monkeypatch.setattr(launcher.Path, "is_file", lambda self: True)
    monkeypatch.setattr(launcher, "create_app", lambda: None)  # The interface may be unbuilt.
    monkeypatch.setattr(launcher, "refuse_second_server", lambda port, database: None)
    monkeypatch.setattr(launcher.uvicorn, "run", lambda app, **kw: ran.append(kw["port"]))
    launcher.main()
    assert ran == [18619] and "AROGO_OLLAMA_MODEL" not in launcher.os.environ
