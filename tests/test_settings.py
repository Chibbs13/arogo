from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.architect import master_config
from arogo.providers import DeterministicProvider


class Recording(DeterministicProvider):
    def __init__(self):
        self.requests = []

    async def complete(self, request):
        self.requests.append(request)
        return await super().complete(request)


def client_for(tmp_path, provider=None):
    return TestClient(
        create_app(
            tmp_path / "s.sqlite3",
            providers={"deterministic": provider or DeterministicProvider()},
            master=master_config("deterministic", "deterministic-v1"),
        ),
        base_url="http://localhost",
    )


def edit(agent, **changes):
    limits = {k: v for k, v in agent["limits"].items() if k != "max_cost_usd"}
    body = {
        "purpose": agent["purpose"],
        "personality": agent["personality"],
        "instructions": agent["instructions"],
        "limits": limits,
    }
    for key, value in changes.items():
        if key in limits:
            body["limits"][key] = value
        else:
            body[key] = value
    return body


def agent(client, agent_id):
    return next(a for a in client.get("/agents").json() if a["id"] == agent_id)


def test_operator_edits_instructions_and_budget_and_the_next_run_uses_them(tmp_path):
    provider = Recording()
    with client_for(tmp_path, provider) as client:
        pip = agent(client, "pip")
        body = edit(pip, instructions="Answer in French.", max_steps=12, timeout_seconds=300)
        saved = client.post("/agents/pip/profile", json=body)
        assert saved.status_code == 200, saved.text
        assert saved.json()["limits"]["max_steps"] == 12
        unchanged = {k: v for k, v in pip.items() if k not in {"instructions", "limits"}}
        assert {k: saved.json()[k] for k in unchanged} == unchanged  # Tools, model, identity.
        client.post("/agents/pip/messages", json={"content": "Hello"})
        assert provider.requests[-1].instructions.endswith("Answer in French.")
    with client_for(tmp_path) as restarted:
        assert agent(restarted, "pip")["limits"]["timeout_seconds"] == 300


def test_the_master_is_editable_too(tmp_path):
    with client_for(tmp_path) as client:
        master = agent(client, "arogo")
        body = edit(master, max_tool_calls=40, personality="Brief and warm.")
        assert client.post("/agents/arogo/profile", json=body).status_code == 200
        saved = agent(client, "arogo")
        assert saved["limits"]["max_tool_calls"] == 40
        assert saved["allowed_tools"] == master["allowed_tools"]
    with client_for(tmp_path) as restarted:  # Startup keeps the operator's edit.
        assert agent(restarted, "arogo")["personality"] == "Brief and warm."


def test_spending_and_invalid_budgets_are_refused_without_change(tmp_path):
    with client_for(tmp_path) as client:
        pip = agent(client, "pip")
        paid = edit(pip)
        paid["limits"]["max_cost_usd"] = "1"
        refused = client.post("/agents/pip/profile", json=paid)
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "spending_disabled"
        for bad in ({"max_steps": 0}, {"max_tool_calls": 101}, {"timeout_seconds": 3601}):
            assert client.post("/agents/pip/profile", json=edit(pip, **bad)).status_code == 422
        assert (
            client.post("/agents/pip/profile", json=edit(pip, instructions=" ")).status_code == 422
        )
        extra = edit(pip) | {"allowed_tools": ["shell"]}
        assert client.post("/agents/pip/profile", json=extra).status_code == 422
        assert agent(client, "pip") == pip


def test_operator_adds_only_approved_skill_revisions(tmp_path):
    from arogo.models import SkillDraft

    with client_for(tmp_path) as client:
        store = client.app.state.engine.store
        draft = SkillDraft(id="tidy", description="Tidy answers", instructions="Use lists.")
        pending = store.propose_skill(draft, "arogo")
        refused = client.post("/agents/pip/skills", json={"skill_id": "tidy", "revision": 1})
        assert refused.json()["error"]["code"] == "skill_unavailable"
        assert agent(client, "pip")["skills"] == []
        store.decide_skill("tidy", 1, True, pending["digest"])
        added = client.post("/agents/pip/skills", json={"skill_id": "tidy", "revision": 1})
        assert added.status_code == 200, added.text
        pip = agent(client, "pip")
        assert added.json() == pip
        assert pip["skills"] == ["tidy@1"] and pip["allowed_tools"] == ["add"]
        second = store.propose_skill(
            draft.model_copy(update={"instructions": "Use bullets."}), "arogo"
        )
        store.decide_skill("tidy", 2, True, second["digest"])
        client.post("/agents/pip/skills", json={"skill_id": "tidy", "revision": 2})
        assert agent(client, "pip")["skills"] == ["tidy@2"]  # One revision per skill.
        again = client.post("/agents/pip/skills", json={"skill_id": "tidy", "revision": 2})
        assert again.json()["error"]["code"] == "skill_assigned"


def test_settings_wait_for_an_idle_agent_and_need_the_operator(tmp_path):
    with client_for(tmp_path) as client:
        pip = agent(client, "pip")
        store = client.app.state.engine.store
        run = store.start("pip", "still working")
        busy = client.post("/agents/pip/profile", json=edit(pip, max_steps=9))
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "agent_busy"
        store.finish(run, "succeeded")
        assert client.post("/agents/missing/profile", json=edit(pip)).status_code == 404
        cross = client.post(
            "/agents/pip/profile", json=edit(pip), headers={"Origin": "http://evil.example"}
        )
        assert cross.status_code == 403
        anonymous = client.post(
            "/agents/pip/profile", json=edit(pip), headers={"Authorization": ""}
        )
        assert anonymous.status_code == 401
        assert agent(client, "pip") == pip
