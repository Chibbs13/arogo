"""A stand-in Codex app-server for offline tests. It never contacts a provider."""

import json
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
STATE = HERE / "state.json"
state = json.loads(STATE.read_text())
joined = " ".join(sys.argv)
offline = re.search(r'base_url="([^"]+)"', joined)


def emit(message):
    print(json.dumps(message), flush=True)


def note(method, **params):
    if method.startswith("rawResponse") and state.get("no_raw_events"):
        return
    emit({"method": method, "params": params})


def item(kind, **fields):
    note("item/completed", item={"type": kind, "id": "i"} | fields)


def model_request(body):
    body = json.dumps(body).encode()
    with urllib.request.urlopen(
        urllib.request.Request(offline[1] + "/responses", body)
    ) as response:
        return response.read().decode()


def call_tools(calls):
    """Ask the host to run tools while the reply is still arriving, as Codex does.

    Returns whether the host let the reply finish; Codex reports no usage otherwise.
    """
    note("rawResponseItem/completed", item={"type": "custom_tool_call"})
    for number, (tool, arguments) in enumerate(calls):
        # Codex numbers its own requests from 0, so they can equal the host's numbers.
        params = {"threadId": "t1", "turnId": "u1", "callId": "c", "tool": tool}
        emit(
            {"method": "item/tool/call", "id": number, "params": params | {"arguments": arguments}}
        )
    lines = []
    reader = threading.Thread(target=lambda: lines.append(sys.stdin.readline()))
    reader.start()
    reader.join(0.2)
    finished = not lines
    if finished:
        note("rawResponse/completed")
    reader.join()
    message = json.loads(lines[0])
    assert message["method"] == "turn/interrupt" and message["params"]["turnId"] == "u1"
    emit({"id": message["id"], "result": {}})
    return finished


def lockdown_turn(model, prompt):
    names = ["exec", "wait", *state.get("leaked_tools", [])]
    tools = {"type": "additional_tools", "tools": [{"name": n} for n in names]}
    if state.get("expands_skills") and "$canary" in prompt:
        prompt += "CANARY-CONTENT"
    first = model_request({"model": model, "input": [tools, {"text": prompt}]})
    if "tools.allowed(" in first and not state.get("runs_tools_itself"):
        call_tools([("allowed", {"x": 1})])
        return "interrupted"
    listed = [t["name"] for t in thread["dynamicTools"]]
    inner = json.dumps(["apply_patch", *listed, *state.get("leaked_exec_tools", [])])
    output = [{"text": "Output:\n"}, {"text": inner if "ALL_TOOLS" in first else "refused"}]
    result = {"type": "custom_tool_call_output", "output": output}
    note("rawResponse/completed")
    model_request({"model": model, "input": [tools, result]})
    note("rawResponse/completed")
    item("agentMessage", text="ok")
    return "completed"


def turn(params):
    text = params["input"][0]["text"]
    if offline:
        note("turn/completed", turn={"status": lockdown_turn(thread["model"], text)})
        return
    with (HERE / "requests.jsonl").open("a") as log:
        log.write(json.dumps({"thread": thread, "turn": params, "argv": sys.argv[1:]}) + "\n")
    step = state["turns"].pop(0) if len(state["turns"]) > 1 else state["turns"][0]
    STATE.write_text(json.dumps(state))
    if step.get("hang"):
        time.sleep(60)
    if step.get("writes"):
        Path(step["writes"]).write_text("x")
    counts = {"inputTokens": 90, "cachedInputTokens": 30, "outputTokens": 9}
    counts |= {"reasoningOutputTokens": 2}
    when = step.get("usage")  # "before" or "after" all reply text, or "never".
    if when == "before":
        note("thread/tokenUsage/updated", tokenUsage={"total": counts})
    for extra in step.get("events", []):
        emit(extra)
    for _ in range(step.get("drip", 0)):
        note("item/agentMessage/delta", delta="x")
        time.sleep(step.get("every", 0.5))
    for _ in range(step.get("lookups", 0)):
        note("rawResponseItem/completed", item={"type": "custom_tool_call"})
        note("rawResponse/completed")
    if ("calls" not in step or call_tools(step["calls"])) and when is None:
        note("thread/tokenUsage/updated", tokenUsage={"total": counts})
    if "reply" in step:
        item("agentMessage", text=step["reply"])
    if when == "after":
        note("thread/tokenUsage/updated", tokenUsage={"total": counts})
    error = {"message": "x", "codexErrorInfo": step["error"]} if "error" in step else None
    status = "failed" if error else "interrupted" if "calls" in step else "completed"
    note("turn/completed", turn={"status": status, "error": error})


for line in sys.stdin:
    message = json.loads(line)
    method, params, result = message["method"], message.get("params"), {}
    if "id" not in message:
        continue
    if method == "account/read":
        kinds = {"chatgpt": {"type": "chatgpt", "email": "private@x.test", "planType": "plus"}}
        login = state["login"]
        result = {"account": kinds.get(login, {"type": login}) if login != "none" else None}
    elif method == "model/list":
        result = {
            "data": [{"model": m, "hidden": m == "hidden"} for m in ("gpt-a", "gpt-b", "hidden")]
        }
    elif method == "account/rateLimits/read":
        result = state["limits"]
    elif method == "account/login/start":
        result = {"type": "chatgpt", "loginId": "1", "authUrl": "https://openai.example/login"}
    elif method == "account/logout":
        STATE.write_text(json.dumps(state | {"login": "none"}))
    elif method == "thread/start":
        thread = params
        result = {
            "thread": {"id": "t1", "ephemeral": True},
            "model": params["model"],
            "approvalPolicy": "never",
            "sandbox": {"type": "readOnly", "networkAccess": False},
            "instructionSources": [],
        } | ({} if offline else state.get("started", {}))
    elif method == "turn/start":
        result = {"turn": {"id": "u1"}}
    emit({"id": message["id"], "result": result})
    if method == "account/login/start":
        time.sleep(0.3)
        state["login"] = "chatgpt"
        STATE.write_text(json.dumps(state))
        note("account/login/completed", success=True, loginId="1")
    if method == "turn/start":
        turn(params)
