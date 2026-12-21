"""Opt-in, bounded live acceptance. Requires local Ollama; never used by routine CI."""

import argparse
import json
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from smoke_api import TEST_TOKEN, server


def smoke(model: str, approved_tools: frozenset[str]) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def request(path, body=None):
        req = Request(
            f"http://127.0.0.1:{port}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {TEST_TOKEN}"},
        )
        try:
            with urlopen(req, timeout=130) as result:
                return json.load(result)
        except HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code}: {exc.read().decode()}") from exc

    with TemporaryDirectory(prefix="arogo-live-") as directory:
        path = Path(directory) / "state.sqlite3"
        with server(path, port, model):
            creation = request(
                "/agents/arogo/messages",
                {
                    "content": (
                        "Create a mathematics tutor named Euclid, id euclid. Teach step by step. "
                        f"Use provider ollama, exact model {model}. No tools or skills are needed. "
                        "Use default limits except timeout_seconds=120.0. Propose the config now."
                    )
                },
            )
            proposals = request("/agent-proposals")
            assert len(proposals) == 1, proposals
            proposal = proposals[0]
            config = proposal["config"]
            assert config["id"] == "euclid" and config["name"] == "Euclid"
            assert config["provider"] == "ollama" and config["model"] == model
            assert not config["skills"] and config["limits"]["max_cost_usd"] == 0
            if not set(config["allowed_tools"]) <= approved_tools:
                raise RuntimeError("Proposal requests unapproved tools; no agent was created.")
            assert "euclid" not in [a["id"] for a in request("/agents")]
            approved = request(f"/agent-proposals/{proposal['id']}/decision", {"approve": True})
            assert approved["status"] == "approved"
            assert request("/agents/euclid/messages") == []
            answer = request(
                "/agents/euclid/messages", {"content": "What is 2 + 2? Explain briefly."}
            )
            assert "4" in answer["response"], answer["response"]
            history = request("/agents/euclid/messages")
            assert len(history) == 2
            assert all(m["run_id"] != creation["run_id"] for m in history)
            tutor = next(a for a in request("/agents") if a["id"] == "euclid")
        with server(path, port, model):
            assert next(a for a in request("/agents") if a["id"] == "euclid") == tutor
            assert request("/agents/euclid/messages") == history
        calls = creation["run"]["provider_calls"] + answer["run"]["provider_calls"]
        print(
            json.dumps(
                {
                    "result": "PASS",
                    "model": model,
                    "agent": "euclid",
                    "restart": True,
                    "provider_calls": len(calls),
                    "input_tokens": sum(c["input_tokens"] for c in calls),
                    "output_tokens": sum(c["output_tokens"] for c in calls),
                    "cost_usd": sum(c["cost_usd"] for c in calls),
                    "answer": answer["response"],
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="An already installed local Ollama model")
    parser.add_argument(
        "--approve-tools",
        nargs="*",
        default=[],
        help="Explicit tool grants permitted for this isolated acceptance test",
    )
    args = parser.parse_args()
    smoke(args.model, frozenset(args.approve_tools))
