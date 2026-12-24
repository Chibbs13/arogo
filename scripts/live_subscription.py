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


SCENARIOS = {
    "conversation": conversation,
    "tool_call": tool_call,
    "agent_creation": agent_creation,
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


if __name__ == "__main__":
    main()
