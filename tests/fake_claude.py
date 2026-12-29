"""A stand-in Claude Code program for offline tests. It never contacts a provider."""

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
STATE = HERE / "state.json"


def emit(event):
    print(json.dumps(event), flush=True)


def option(name):
    return sys.argv[sys.argv.index(name) + 1]


state = json.loads(STATE.read_text())
if sys.argv[1] == "auth":
    if sys.argv[2] == "login":
        print("Opening browser. If it does not open, visit: https://claude.example/authorize?x=1")
        print("Paste code here if prompted > ", flush=True)
        state["login"] = "claude.ai" if sys.stdin.readline().strip() == "good" else "none"
        STATE.write_text(json.dumps(state))
    elif sys.argv[2] == "logout":
        STATE.write_text(json.dumps(state | {"login": "none"}))
    else:
        method = state["login"]
        emit(
            {
                "loggedIn": method != "none",
                "authMethod": method,
                "email": "private@example.test",
                "subscriptionType": "pro",
            }
        )
    sys.exit()

alias, prompt = option("--model"), sys.stdin.read()
model = f"claude-{alias}-5-5"
offline = os.environ.get("ANTHROPIC_BASE_URL")
servers = json.loads(Path(option("--mcp-config")).read_text())["mcpServers"]
listed = json.loads(Path(servers["arogo"]["args"][-1]).read_text()) if servers else []
names = ["mcp__arogo__" + tool["name"] for tool in listed]
init = {
    "type": "system",
    "subtype": "init",
    "tools": names,
    "mcp_servers": [{"name": "arogo", "status": "connected"}] if servers else [],
    "model": model,
    "apiKeySource": "ANTHROPIC_API_KEY" if offline else "none",
}


def answer(turn):
    """Assistant and result events in the shapes the real program was observed to emit."""
    reply = turn.get("reply") or {}
    blocks = [{"type": "text", "text": reply["content"]}] if reply.get("content") else []
    for call in reply.get("tool_calls", []):
        name = turn.get("prefix", "mcp__arogo__") + call["name"]
        blocks.append({"type": "tool_use", "name": name, "input": call["arguments"]})
    message = {"id": "msg_1", "model": model, "content": blocks, "stop_reason": None}
    message |= turn.get("message", {})
    emit({"type": "assistant", "message": message, "error": turn.get("error")})
    end = {"subtype": "error_max_turns", "is_error": True} if reply.get("tool_calls") else {}
    emit(result | end | turn.get("result", {}))


usage = {"input_tokens": 50, "cache_read_input_tokens": 20, "output_tokens": 7}
result = {"type": "result", "subtype": "success", "is_error": False, "usage": usage}
if offline:  # The lockdown check's fake model.
    tools = [{"name": x} for x in names + state.get("leaked_tools", [])]
    if state.get("expands_files"):
        prompt += (Path(prompt.split("@")[1].split(" and")[0])).read_text()
    body = json.dumps({"model": model, "tools": tools, "messages": [prompt]}).encode()
    with urllib.request.urlopen(urllib.request.Request(offline + "/v1/messages", body)) as reply:
        block = json.loads(reply.read().decode().split("data: ")[2].split("\n")[0])
    emit(init)
    call = {"name": block["content_block"]["name"], "arguments": {"x": 1}}
    answer({"reply": {"tool_calls": [call]}, "prefix": ""})
    sys.exit()

with (HERE / "requests.jsonl").open("a") as log:
    record = {
        "argv": sys.argv[1:],
        "prompt": prompt,
        "listed": listed,
        "system": Path(option("--system-prompt-file")).read_text(encoding="utf-8"),
        "env": dict(os.environ),
        "cwd": os.listdir("."),
    }
    log.write(json.dumps(record) + "\n")
turns = state["turns"]
turn = turns.pop(0) if len(turns) > 1 else turns[0]
STATE.write_text(json.dumps(state))
if turn.get("hang"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    (HERE / "pids").write_text(f"{os.getpid()} {child.pid}")
    emit(init)
    time.sleep(60)
if "raw" in turn:
    print(turn["raw"], end="", flush=True)
    sys.exit()
emit(init | turn.get("init", {}))
for _ in range(turn.get("drip", 0)):  # Only sent with --include-partial-messages.
    if "--include-partial-messages" in sys.argv:
        delta = {"type": "text_delta", "text": "x"}
        emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": delta}})
    time.sleep(turn.get("every", 0.5))
if "limit" in turn:
    emit({"type": "rate_limit_event", "rate_limit_info": turn["limit"]})
if turn.get("crash"):
    sys.exit(1)
answer(turn)
if turn.get("lingers"):  # A finished reply must not wait for a program that stays open.
    time.sleep(60)
