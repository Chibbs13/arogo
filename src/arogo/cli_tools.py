"""A list-only MCP server: shows an agent's tools to a provider CLI and never runs one.

The CLI starts it for a single model turn. Requested calls go back to Arogo's engine as data.
"""

import json
import sys


def answer(method: str, params: dict, tools: list) -> dict:
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "arogo", "version": "1"},
        }
    if method == "tools/list":
        return {"tools": tools}
    if method == "tools/call":
        text = "Not run here. Arogo runs its own tools."
        return {"content": [{"type": "text", "text": text}], "isError": True}
    return {}


def main():
    with open(sys.argv[1], encoding="utf-8") as file:
        tools = json.load(file)
    for line in sys.stdin.buffer:
        message = json.loads(line)
        if "id" in message and "method" in message:
            result = answer(message["method"], message.get("params") or {}, tools)
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
            sys.stdout.buffer.write(json.dumps(reply).encode() + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
