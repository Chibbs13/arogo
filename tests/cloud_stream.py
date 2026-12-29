"""Both cloud providers' public streaming formats, built from a finished reply."""

import json

import httpx2 as httpx


def _event(kind: str, **fields) -> bytes:
    return f"event: {kind}\ndata: {json.dumps({'type': kind} | fields)}\n\n".encode()


def events(provider: str, raw: dict) -> list[bytes]:
    if provider == "openai":
        started = {k: v for k, v in raw.items() if k not in ("output", "usage")}
        result = [_event("response.created", response=started | {"output": []})]
        for number, item in enumerate(raw["output"]):
            for block in item.get("content") or ():
                text = block.get("text", "")
                for part in (text[:3], text[3:]):
                    result.append(
                        _event("response.output_text.delta", output_index=number, delta=part)
                    )
        done = "incomplete" if raw["status"] == "incomplete" else "completed"
        return result + [_event(f"response.{done}", response=raw)]
    started = raw | {"content": [], "stop_reason": None}
    if "usage" in raw:
        started["usage"] = raw["usage"] | {"output_tokens": 1}
    result = [_event("message_start", message=started), _event("ping")]
    for index, block in enumerate(raw["content"]):
        kind, empty, deltas = block["type"], block, []
        if kind == "text":
            empty = block | {"text": ""}
            parts = (block["text"][:3], block["text"][3:])
            deltas = [{"type": "text_delta", "text": part} for part in parts]
        elif kind == "tool_use":
            empty, whole = block | {"input": {}}, json.dumps(block["input"])
            parts = ("", whole[:4], whole[4:])
            deltas = [{"type": "input_json_delta", "partial_json": part} for part in parts]
        elif kind == "thinking":
            empty = block | {"thinking": "", "signature": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        result.append(_event("content_block_start", index=index, content_block=empty))
        result += [_event("content_block_delta", index=index, delta=delta) for delta in deltas]
        result.append(_event("content_block_stop", index=index))
    ending = {"delta": {"stop_reason": raw["stop_reason"], "stop_sequence": None}}
    if "usage" in raw:
        ending["usage"] = {"output_tokens": raw["usage"]["output_tokens"]}
    return result + [_event("message_delta", **ending), _event("message_stop")]


def streamed(provider: str, raw: dict) -> httpx.Response:
    headers = {"content-type": "text/event-stream"}
    return httpx.Response(200, headers=headers, content=b"".join(events(provider, raw)))
