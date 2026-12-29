"""Loopback browser fixture: real API/SQLite/engine with an explicitly fake model."""

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path
from uuid import uuid4

import httpx2 as httpx
import uvicorn
from cloud_stream import streamed

from arogo.api import create_app
from arogo.architect import master_config
from arogo.claude_cli import ClaudeCli
from arogo.cloud import CloudModel, CloudProvider
from arogo.codex_cli import CodexCli
from arogo.errors import ArogoError
from arogo.execution import ExecutionBackend
from arogo.models import AgentConfig, Message, ProviderResponse, ToolCall, Usage
from arogo.providers import DeterministicProvider
from arogo.speech import OfflineSpeech


class BrowserSpeech(OfflineSpeech):
    """Deterministic decoder for browser tests; real capture/WAV validation still runs."""

    def status(self):
        return {"available": True, "reason": None, "max_seconds": 60}

    def _recognize(self, frames):
        return "One two three. A local message."


# A generated page that reports, from inside the preview frame, what it can reach.
BUILD = {
    "index.html": (
        '<!doctype html><html><head><link rel="stylesheet" href="styles/site.css"></head>'
        '<body><h1>Habit tracker</h1><ul id="habits"></ul><p id="checks">checking</p>'
        '<script src="app.js"></script></body></html>'
    ),
    "app.js": (
        "document.getElementById('habits').innerHTML = ['Read', 'Walk']"
        ".map(h => `<li>${h}</li>`).join('');\n"
        "const checks = [];\n"
        "try { parent.document.title; checks.push('parent readable'); }"
        " catch { checks.push('parent blocked'); }\n"
        "try { localStorage.length; checks.push('storage available'); }"
        " catch { checks.push('storage blocked'); }\n"
        "fetch('/agents')"
        ".then(() => checks.push('api reachable'), () => checks.push('api blocked'))"
        ".finally(() => { document.getElementById('checks').textContent = checks.join(', '); });\n"
    ),
    "styles/site.css": "h1 { color: rgb(63, 94, 68); }\n",
}


class BrowserProvider(DeterministicProvider):
    def __init__(self, unavailable: Path):
        self.unavailable = unavailable

    async def complete(self, request):
        async with asyncio.timeout(20):
            # The browser controls a file across processes; there is no in-process event.
            while (self.unavailable.parent / "pause").exists():  # noqa: ASYNC110
                await asyncio.sleep(0.05)
        await asyncio.sleep(0.35)
        if self.unavailable.exists():
            raise ArogoError(
                "provider_unavailable", "The deterministic test provider is unavailable.", 503
            )
        last = request.messages[-1]
        calls = ()
        result = json.loads(last.content) if last.role == "tool" else {}
        asked = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        arogo = request.instructions.startswith("Arogo\n")
        if arogo and result.get("handoff_id"):
            text = "The task has started."  # False on purpose; only the backend state counts.
        elif arogo and "Leave it as it is" in asked:
            text = "No change is needed."
        elif arogo and (asked.startswith("/handoff") or "wants changes to the task" in asked):
            goal = "Add 2 and 3 again." if "changes" in asked else "Add 2 and 3."
            place = "work" if asked.endswith("work") else None
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="propose_handoff",
                    arguments={
                        "agent_id": "pip",
                        "goal": goal,
                        "expected_result": "The sum.",
                        "workspace": place,
                    },
                ),
            )
            text = ""
        elif asked.startswith("Task from Arogo"):
            text = "The sum is 5."
        elif asked == "/build" and last.role == "tool":
            text = "I built a small habit page in work."
        elif asked == "/build":
            calls = tuple(
                ToolCall(
                    id=str(uuid4()),
                    name="file_create",
                    arguments={"workspace": "work", "path": path, "content": content},
                )
                for path, content in BUILD.items()
            )
            text = ""
        elif last.role == "user" and last.content == "/grant-memory":
            calls = (ToolCall(id=str(uuid4()), name="read_catalog", arguments={"query": "memory"}),)
            text = ""
        elif "tools" in result.get("data", {}):
            definition = next(t for t in result["data"]["tools"] if t["name"] == "memory_search")
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="propose_tools",
                    arguments={
                        "agent_id": "pip",
                        "tools": [
                            {
                                "tool": "memory_search",
                                "digest": definition["digest"],
                                "resources": {},
                                "justification": "Find only this agent's stored notes.",
                            }
                        ],
                    },
                ),
            )
            text = ""
        elif "proposal_id" in result and "config" not in result:
            # An intentionally false claim must not replace the backend approval state.
            text = "Pip's permissions are enabled."
        elif asked.startswith("Operator request: decide") and last.role == "user":
            run_id = re.search(r"finished run (\S+) ", asked)[1]
            calls = (
                ToolCall(id=str(uuid4()), name="read_run_evidence", arguments={"run_id": run_id}),
            )
            text = ""
        elif "steps" in result.get("data", {}):
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="propose_skill",
                    arguments={
                        "id": "geometry-rules",
                        "description": "Geometry project conventions.",
                        "instructions": "Return every area in square metres.",
                        "keywords": ["geometry"],
                    },
                ),
            )
            text = ""
        elif result.get("skill_id") == "geometry-rules" and "assignment_id" not in result:
            assignment = {k: result[k] for k in ("skill_id", "revision")} | {"agent_id": "pip"}
            calls = (
                ToolCall(id=str(uuid4()), name="propose_skill_assignment", arguments=assignment),
            )
            text = ""
        elif result.get("assignment_id") and asked.startswith("Operator request: decide"):
            text = "I proposed one geometry skill for Pip."
        elif "data" in result:
            text = "Knowledge stored with provenance."
        elif "assignment_id" in result:
            text = "The proof skill and its assignment are waiting for your approval."
        elif "revision" in result:
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="propose_skill_assignment",
                    arguments={"agent_id": "euclid", "skill_id": "proof-steps", "revision": 1},
                ),
            )
            text = ""
        elif (
            last.role == "user"
            and request.instructions.startswith("Arogo\n")
            and "skill" in last.content.lower()
        ):
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="propose_skill",
                    arguments={
                        "id": "proof-steps",
                        "description": "Explain proofs as numbered, justified steps.",
                        "instructions": "Number every proof step and justify each one.",
                        "keywords": ["proof", "prove"],
                    },
                ),
            )
            text = ""
        elif request.instructions.startswith("Euclid\n") and "Number every proof step" in (
            request.instructions
        ):
            text = "Step 1. State the claim. Step 2. Justify it."
        elif last.role == "tool":
            profile = json.loads(last.content)["config"]
            text = f"{profile['name']} is ready for your review. Add the agent when it looks right."
        elif last.content == "/remember":
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="memory_put",
                    arguments={
                        "key": "browser",
                        "content": "A bounded browser check.",
                        "source": "operator browser test",
                        "expected_revision": 0,
                    },
                ),
            )
            text = ""
        elif request.instructions.startswith("Arogo\n") and "create" in last.content.lower():
            match = re.search(r"named\s+([A-Za-z]+)", last.content, re.IGNORECASE)
            name = match[1] if match else "Euclid"
            profile = AgentConfig(
                id=name.lower(),
                name=name,
                personality="A thoughtful little robot with a patient manner.",
                purpose="A patient mathematics tutor."
                if name == "Euclid"
                else "A thoughtful writing partner.",
                instructions="Teach mathematics step by step."
                if name == "Euclid"
                else "Help with careful, clear writing.",
                provider="deterministic",
                model="deterministic-v1",
            )
            calls = (
                ToolCall(
                    id=str(uuid4()),
                    name="create_agent",
                    arguments={"config": profile.model_dump(mode="json")},
                ),
            )
            text = ""
        elif "/markup" in last.content:
            text = '**A safe reply.**\n\n![Tracker](https://example.invalid/tracker.png)\n\n<script>alert("unsafe")</script>'
        elif request.instructions.startswith("Euclid\n"):
            text = "**2 + 2 = 4.** Two pairs make four."
        elif request.instructions.startswith("Moss\n"):
            text = "Cedar is a lovely word. What would you like to write?"
        else:
            text = "Hello. What would you like to make?"
        return ProviderResponse(
            request_id=str(uuid4()),
            content=text,
            tool_calls=calls,
            finish_reason="tool_calls" if calls else "stop",
            usage=Usage(input_tokens=self.count_input_tokens(request), output_tokens=100),
        )


def stand_ins(directory: Path) -> dict:
    """The real subscription adapters driving the offline stand-in programs."""
    os.environ["AROGO_PROVIDER_HOME"] = str(directory / "homes")
    window = {"usedPercent": 40, "resetsAt": 4_000_000_000, "windowDurationMins": 10_080}
    credits = {"hasCredits": False, "unlimited": False}
    limits = {"ordinaryUsageAllowed": True, "rateLimits": {"primary": window, "credits": credits}}
    reply = {"content": "Hello from the stand-in program."}
    result = {}
    for name, adapter in (("claude", ClaudeCli), ("codex", CodexCli)):
        folder = directory / name
        folder.mkdir(exist_ok=True)
        program = folder / f"{name}.py"
        shutil.copy(Path(__file__).with_name(f"fake_{name}.py"), program)
        state = folder / "state.json"
        if not state.exists():
            turns = [{"reply": reply if name == "claude" else reply | {"tool_calls": []}}]
            state.write_text(json.dumps({"login": "none", "turns": turns, "limits": limits}))
        result[name] = adapter((sys.executable, str(program)))
    return result


def new_installation(directory: Path) -> None:
    """A new installation whose surroundings the browser test controls: Ollama runs while the
    `ollama` file exists and lists the models named in it. Nothing real is reached or changed."""
    from arogo import api, credentials

    keys = {}

    class Vault:
        CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE = 1, 2

        class error(Exception):
            winerror = 1168

        def CredRead(self, target, kind):
            if target not in keys:
                raise self.error()
            return {"CredentialBlob": keys[target].encode("utf-16-le")}

        def CredWrite(self, credential):
            keys[credential["TargetName"]] = credential["CredentialBlob"]

        def CredDelete(self, target, kind):
            del keys[target]

    vault, installed = Vault(), directory / "ollama"
    credentials._store = lambda: (vault, vault.error)

    async def pull():
        for done in (1, 3, 6):
            event = {"digest": "a", "total": 6_600_000_000, "completed": done * 10**9}
            yield json.dumps(event).encode() + b"\n"
            await asyncio.sleep(0.6)
        installed.write_text("qwen3.5:9b-q4_K_M")
        yield b'{"status": "success"}'

    def cloud(request):
        """OpenAI's reply format: Arogo creates Moss, then both answer in one sentence."""
        body = json.loads(request.content)
        arogo = body["instructions"].startswith("Arogo\n")
        text = {"type": "output_text", "text": "Here is Moss." if arogo else "Hello from Moss."}
        output = [{"type": "message", "content": [text]}]
        if arogo and body["input"][-1].get("type") != "function_call_output":
            moss = {"id": "moss", "name": "Moss", "purpose": "Write.", "personality": "Calm."}
            moss |= {"instructions": "Write clearly.", "provider": "none", "model": "none"}
            call = {"type": "function_call", "call_id": "c1", "name": "create_agent"}
            output = [call | {"arguments": json.dumps({"config": moss})}]
        usage = {"input_tokens": 1000, "output_tokens": 100}
        usage["input_tokens_details"] = {"cached_tokens": 0, "cache_write_tokens": 0}
        reply = {"id": "r", "model": body["model"], "status": "completed", "output": output}
        return streamed("openai", reply | {"usage": usage})

    def serve(request):
        if request.url.host == "api.openai.com":
            return cloud(request)
        if request.url.host != "127.0.0.1" or not installed.exists():
            raise httpx.ConnectError("Not reachable in tests", request=request)
        if request.url.path == "/api/pull":
            return httpx.Response(200, content=pull())
        if request.url.path == "/api/tags":
            names = [
                {"name": n, "size": 6_600_000_000, "digest": "d"}
                for n in installed.read_text().split()
            ]
            return httpx.Response(200, json={"models": names})
        return httpx.Response(
            200,
            json={
                "details": {"format": "gguf"},
                "model_info": {"general.architecture": "q", "q.context_length": 32768},
                "capabilities": ["completion", "tools"],
            },
        )

    client = httpx.AsyncClient
    api.httpx.AsyncClient = lambda **kw: client(transport=httpx.MockTransport(serve), **kw)
    codex = stand_ins(directory)["codex"]
    api.SUBSCRIPTIONS["codex"] = lambda: codex
    home = directory / "home"
    home.mkdir(exist_ok=True)
    Path.home = lambda: home

    async def missing(self, *args):
        return "wsl"

    async def refused(self):
        return {"available": False, "reason": "WSL is not installed."}

    ExecutionBackend.diagnose, ExecutionBackend.verify = missing, refused


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--unavailable", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--speech-test", action="store_true")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--cloud-test", action="store_true")
    parser.add_argument("--evidence", action="store_true")
    parser.add_argument("--subscription-test", action="store_true")
    parser.add_argument("--onboarding", action="store_true")
    args = parser.parse_args()
    providers = {"deterministic": BrowserProvider(args.unavailable)}
    if args.cloud_test:

        async def respond(request):
            async with asyncio.timeout(20):
                while (args.unavailable.parent / "pause").exists():  # noqa: ASYNC110
                    await asyncio.sleep(0.05)
            if args.unavailable.exists():
                return httpx.Response(503, text="Test provider unavailable")
            return streamed(
                "openai",
                {
                    "id": "mock_response",
                    "model": "mock-cloud",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "Mock cloud reply. No paid inference.",
                                }
                            ],
                        }
                    ],
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 10,
                        "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                    },
                },
            )

        offer = CloudModel.model_validate(
            {
                "provider": "openai",
                "model": "mock-cloud",
                "context_tokens": 20000,
                "max_output_tokens": 2048,
                "tools": True,
                "price_revision": "test-only",
                "valid_until": "2099-01-01T00:00:00Z",
                "rates": {
                    "input": "1",
                    "output": "2",
                    "cache_read": "0.1",
                    "cache_write_5m": "1.25",
                    "cache_write_1h": "2",
                    "cache_write_30m": "1.25",
                },
            }
        )
        providers["openai"] = CloudProvider(
            "openai", [offer], httpx.AsyncClient(transport=httpx.MockTransport(respond))
        )

    if args.subscription_test:
        providers |= stand_ins(args.db.parent)

    async def no_probe(self):
        return None  # Browser tests never launch WSL; execution stays disabled.

    ExecutionBackend.startup_check = no_probe
    if args.onboarding:
        new_installation(args.db.parent)
    app = create_app(
        args.db,
        providers=None if args.onboarding else providers,
        master=None if args.onboarding else master_config("deterministic", "deterministic-v1"),
        speech=BrowserSpeech(None) if args.speech_test else None,
    )
    if args.evidence and not args.db.exists():
        from importlib.resources import files

        from arogo.store import Store

        store = Store(args.db)
        store.seed(master_config("deterministic", "deterministic-v1"))
        store.seed(
            AgentConfig.model_validate_json(files("arogo").joinpath("demo.json").read_text())
        )
        verify = {"workspace": "work", "kind": "terminal", "program": "python3 -m unittest"}
        edit = {"workspace": "work", "path": "area.py", "old": "a", "new": "b", "sha256": "0" * 64}
        for agent, claim, calls in (
            ("arogo", "All tests pass.", (("edit-1", "file_edit", "local_write", None),)),
            *(
                (
                    agent,
                    "Fixed the area function.",
                    (
                        ("edit-2", "file_edit", "local_write", None),
                        ("verify-1", "execution_run", "execute", 0),
                    ),
                )
                for agent in ("arogo", "pip")
            ),
        ):
            run = store.start(agent, "Fix the geometry bug")
            for call_id, tool, effects, code in calls:
                arguments = edit if code is None else verify
                result = (
                    json.dumps(
                        {
                            "data": {
                                "status": "succeeded",
                                "return_code": code,
                                "output": "Ran 3 tests\n\nOK",
                            }
                        }
                    )
                    if code is not None
                    else "{}"
                )
                store.append(
                    agent,
                    run,
                    Message(
                        role="assistant",
                        content=claim if call_id.startswith("verify-") else "",
                        tool_calls=(ToolCall(id=call_id, name=tool, arguments=arguments),),
                    ),
                )
                store.append(agent, run, Message(role="tool", content=result, tool_call_id=call_id))
                with store.connect() as db:
                    db.execute(
                        "INSERT INTO tool_receipts"
                        "(run_id,call_id,tool,status,result,effects,arguments)"
                        " VALUES (?,?,?,?,?,?,?)",
                        (run, call_id, tool, "succeeded", result, effects, json.dumps(arguments)),
                    )
            if not calls[-1][0].startswith("verify-"):
                store.append(agent, run, Message(role="assistant", content=claim))
            store.finish(run, "succeeded")
    if args.history and not args.db.exists():
        from arogo.store import Store

        store = Store(args.db)
        store.seed(master_config("deterministic", "deterministic-v1"))
        for number in range(65):
            run = store.start("arogo", f"Earlier question {number}")
            store.append(
                "arogo", run, Message(role="assistant", content=f"Earlier answer {number}")
            )
            store.finish(run, "succeeded")
    if args.full and not args.db.exists():
        from importlib.resources import files

        from arogo.store import Store

        # Pip's history alone exceeds its 64 KiB context; the oldest runs are left out.
        store = Store(args.db)
        store.seed(
            AgentConfig.model_validate_json(files("arogo").joinpath("demo.json").read_text())
        )
        for number in range(5):
            run = store.start("pip", f"Long note {number}: " + "x" * 15_000)
            store.append("pip", run, Message(role="assistant", content=f"Noted {number}."))
            store.finish(run, "succeeded")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
