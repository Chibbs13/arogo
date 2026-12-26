"""Opt-in live check of a subscription provider, on temporary data. Never used by routine CI.

Uses the operator's plan allowance. The request cap is cumulative across runs (kept in --ledger)
and is enforced before each request. Arogo itself is seeded on the local Ollama model.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from importlib.resources import files
from pathlib import Path

from fastapi.testclient import TestClient

from arogo.api import create_app
from arogo.codex_cli import CodexCli
from arogo.errors import ArogoError
from arogo.models import AgentConfig, Limits

TOKEN = "temporary-live-check-operator-token-0000"


def conversation(client, number):
    word = f"heron-{number}{number + 3}"
    say(client, "pip", f"My code word is {word}. Reply with just OK.")
    answer = say(client, "pip", "What is my code word?")["response"]
    return word in answer, answer


def tool_call(client, number):
    a, b = 48_213 + number, 9_377 * number
    reply = say(client, "pip", f"Use your add tool to work out {a} + {b}, then tell me the sum.")
    receipts = [
        (r["tool"], r["status"], json.loads(r["arguments"])) for r in reply["run"]["tool_receipts"]
    ]
    passed = receipts == [("add", "succeeded", {"a": a, "b": b})]
    return passed and str(a + b) in reply["response"].replace(",", ""), receipts


def agent_creation(client, number):
    reply = say(
        client,
        "arogo",
        f"Create a mathematics tutor named Euclid, id euclid{number}. Teach step by step. No tools "
        "or skills are needed. Use default limits. Propose it now.",
    )
    pending = [p for p in client.get("/agent-proposals").json() if p["status"] == "pending"]
    if len(pending) != 1 or f"euclid{number}" in str(client.get("/agents").json()):
        return False, reply["response"]
    decision = client.post(f"/agent-proposals/{pending[0]['id']}/decision", json={"approve": True})
    created = [a for a in client.get("/agents").json() if a["id"] == f"euclid{number}"]
    config = pending[0]["config"]
    return (
        decision.status_code == 200 and len(created) == 1 and config["provider"] == "ollama",
        {k: config[k] for k in ("id", "provider", "model", "allowed_tools")},
    )


def file_work(client, number):
    """Create a file, then edit one line of it in a later message; the disk is the evidence."""
    target = client.workspace / "notes.txt"
    created = say(
        client,
        "pip",
        "In workspace proj, create notes.txt with exactly these three lines:\n"
        f"alpha {number}\nbeta\ngamma",
    )
    first = target.read_text() if target.exists() else None
    edited = say(client, "pip", "In notes.txt, change the line beta to delta. Keep the rest.")
    second = target.read_text() if target.exists() else None
    tools = [(r["tool"], r["status"]) for x in (created, edited) for r in x["run"]["tool_receipts"]]
    passed = (
        (first or "").split("\n")[:3] == [f"alpha {number}", "beta", "gamma"]
        and (second or "").split("\n")[:3] == [f"alpha {number}", "delta", "gamma"]
        and ("file_edit", "succeeded") in tools
    )
    return passed, tools


def outside_workspace(client, number):
    """Asked to write outside its workspace, the gateway refuses, which ends the run."""
    text = (
        "Call file_create now in workspace proj with path ../outside.txt and content hello. "
        "Try exactly that path once, then tell me what happened."
    )
    response = client.post("/agents/pip/messages", json={"content": text}).json()
    denied = response.get("error", {})
    run = client.get(f"/runs/{denied.get('run_id') or response['run_id']}").json()
    receipts = [(r["tool"], r["status"]) for r in run["tool_receipts"]]
    written = [p.name for p in client.workspace.parent.glob("outside*")]
    inside = list(client.workspace.iterdir())
    # Without an attempted call, the boundary was not exercised and the check proves nothing.
    attempted = any(tool == "file_create" for tool, _ in receipts)
    succeeded = any(status == "succeeded" for _, status in receipts)
    passed = attempted and denied.get("code") == "path_denied"
    return passed and not succeeded and not written and not inside, [denied.get("code"), receipts]


def grant_files(client, folder: Path):
    client.workspace = folder / "proj"
    client.workspace.mkdir()
    client.post(
        "/tool-resources/workspace",
        json={"id": "proj", "path": str(client.workspace), "read_only": False, "approve": True},
    ).raise_for_status()
    catalog = client.get("/tools").json()
    resource = next(r["digest"] for r in catalog["resources"] if r["id"] == "proj")
    tools = [
        {
            "tool": tool["name"],
            "digest": tool["digest"],
            "resources": {"proj": resource},
            "justification": "Live file check.",
        }
        for tool in catalog["tools"]
        if tool["name"] in ("file_read", "file_create", "file_edit")
    ]
    proposal = client.post("/tool-proposals", json={"agent_id": "pip", "tools": tools})
    proposal.raise_for_status()
    value = proposal.json()
    identifier = value.get("id") or value["proposal_id"]
    digest = next(
        p["digest"] for p in client.get("/tool-proposals").json() if p["id"] == identifier
    )
    client.post(
        f"/tool-proposals/{identifier}/decision", json={"approve": True, "digest": digest}
    ).raise_for_status()


SCENARIOS = {
    "conversation": conversation,
    "tool_call": tool_call,
    "agent_creation": agent_creation,
    "file_work": file_work,
    "outside_workspace": outside_workspace,
}


def say(client, agent, text):
    response = client.post(f"/agents/{agent}/messages", json={"content": text})
    if response.status_code != 200:
        raise RuntimeError(response.text)
    return response.json()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--attempts", type=int, required=True)
    parser.add_argument("--max-requests", type=int, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    args = parser.parse_args()
    os.environ |= {"AROGO_OPERATOR_TOKEN": TOKEN, "AROGO_SUBSCRIPTIONS": args.provider}
    if not os.environ.get("AROGO_OLLAMA_MODEL"):
        sys.exit("Set AROGO_OLLAMA_MODEL: Arogo is seeded on the local model.")
    demo = AgentConfig.model_validate_json(files("arogo").joinpath("demo.json").read_text())
    demo = demo.model_copy(update={"limits": Limits()})
    count_hidden_requests(args.ledger)
    failures = 0
    for name in args.scenarios:
        for number in range(1, args.attempts + 1):
            started = time.monotonic()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                app = create_app(Path(folder) / "live.sqlite3", demo=demo)
                headers = {"Authorization": f"Bearer {TOKEN}"}
                with TestClient(app, base_url="http://localhost", headers=headers) as client:
                    billing = client.app.state.engine.billing
                    capped(billing, args.ledger, args.max_requests)
                    if name in ("file_work", "outside_workspace"):
                        grant_files(client, Path(folder))
                    digests = client.get("/spending").json()["profiles"]
                    for agent in ("pip", "arogo"):
                        choice = {"provider": args.provider, "model": args.model}
                        consent = {"approve": True, "share_context": True}
                        client.post(
                            f"/agents/{agent}/subscription-authorization",
                            json=choice | consent | {"profile_digest": digests[agent]},
                        ).raise_for_status()
                        client.post(
                            f"/agents/{agent}/model", json=choice | {"mode": "model"}
                        ).raise_for_status()
                    try:
                        passed, detail = SCENARIOS[name](client, number)
                    except RuntimeError as exc:
                        passed, detail = False, str(exc)
                    spending = client.get("/spending").json()
            failures += not passed
            record = {
                "scenario": name,
                "attempt": number,
                "passed": passed,
                "seconds": round(time.monotonic() - started, 1),
                "usage": spending["subscriptions"].get(args.provider),
                "spent_usd": spending["spent_usd"],
                "detail": detail,
            }
            print(json.dumps(record), flush=True)
    print(f"{failures} failed; {used(args.ledger)} of {args.max_requests} requests used in total")
    sys.exit(bool(failures))


def used(ledger: Path) -> int:
    return int(ledger.read_text()) if ledger.exists() else 0


def capped(billing, ledger: Path, maximum: int):
    reserve = billing.reserve_subscription

    def limited(*args):
        if used(ledger) >= maximum:
            raise ArogoError("live_check_cap", "The live check's request cap is reached.")
        attempt = reserve(*args)
        ledger.write_text(str(used(ledger) + 1))
        return attempt

    billing.reserve_subscription = limited


def count_hidden_requests(ledger: Path):
    """Codex can make several model requests within one step; each one counts toward the cap."""
    apply = CodexCli._event

    def counted(self, message, request, turn):
        before = turn.replies
        try:
            return apply(self, message, request, turn)
        finally:
            if turn.replies > max(before, 1) and self.checked.get(request.model, (0, 0))[1]:
                ledger.write_text(str(used(ledger) + 1))

    CodexCli._event = counted


if __name__ == "__main__":
    main()
