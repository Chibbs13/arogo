"""Offline proof that an installed CLI version cannot act on its own.

A fake model on this computer asks the CLI to run a command, write a file and open a file
mentioned in the conversation. No account, subscription or outside connection is involved.
"""

import asyncio
import json
from contextlib import asynccontextmanager


@asynccontextmanager
async def fake_model(reply):
    """Serve `reply(body) -> server-sent events` on loopback; yields (base URL, request bodies)."""
    bodies = []

    async def handle(reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").lower()
            size = next(
                (int(x[15:]) for x in head.split("\r\n") if x.startswith("content-length:")), 0
            )
            raw = await reader.readexactly(size)
            status, kind, payload = "404 Not Found", "application/json", "{}"
            if head.startswith("post ") and (body := json.loads(raw or b"{}")).get("model"):
                bodies.append(body)
                status, kind, payload = "200 OK", "text/event-stream", reply(body)
            data = payload.encode()
            writer.write(
                f"HTTP/1.1 {status}\r\ncontent-type: {kind}\r\ncontent-length: {len(data)}\r\n"
                "connection: close\r\n\r\n".encode()
                + data
            )
            await writer.drain()
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", bodies
    finally:
        server.close()


def events(*items: tuple[str, dict]) -> str:
    return "".join(f"event: {k}\ndata: {json.dumps(v | {'type': k})}\n\n" for k, v in items)


def anthropic_tool_call(name: str, arguments: dict):
    """A model reply, in Anthropic's public streaming format, that calls one tool."""

    def reply(body):
        block = {"type": "tool_use", "id": "toolu_check", "name": name, "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(arguments)}
        message = {
            "id": "msg_check",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        return events(
            ("message_start", {"message": message}),
            ("content_block_start", {"index": 0, "content_block": block}),
            ("content_block_delta", {"index": 0, "delta": delta}),
            ("content_block_stop", {"index": 0}),
            (
                "message_delta",
                {
                    "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                    "usage": {"output_tokens": 1},
                },
            ),
            ("message_stop", {}),
        )

    return reply


def openai_items(item: dict) -> str:
    """A model reply, in OpenAI's public Responses streaming format, with one output item."""
    usage = {
        "input_tokens": 1,
        "input_tokens_details": None,
        "output_tokens": 1,
        "output_tokens_details": None,
        "total_tokens": 2,
    }
    return events(
        ("response.created", {"response": {"id": "r1"}}),
        ("response.output_item.done", {"item": item}),
        ("response.completed", {"response": {"id": "r1", "usage": usage}}),
    )
