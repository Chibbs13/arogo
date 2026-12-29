"""Opt-in, standard-tier text/tool inference. No discovery, retries or hosted tools."""

import hashlib
import json
import os
from importlib.resources import files
from typing import Literal

import httpx2 as httpx
from pydantic import Field, ValidationError

from .errors import ArogoError
from .models import Model, ModelName, ProviderResponse, ToolCall, Usage
from .money import USD, Price, nanos
from .providers import Capabilities, Request
from .routing import ModelProfile
from .streaming import STREAMED, allowance, lines, watch


class Rates(Model):
    input: USD
    output: USD
    cache_read: USD
    cache_write_5m: USD
    cache_write_1h: USD
    cache_write_30m: USD


class CloudModel(Model):
    provider: Literal["openai", "anthropic"]
    model: ModelName
    context_tokens: int = Field(ge=1, le=2_000_000)
    max_output_tokens: int = Field(ge=1, le=128_000)
    tools: bool
    price_revision: str = Field(min_length=1, max_length=128)
    valid_until: str = Field(min_length=1, max_length=64)
    # USD per million tokens: ceilings covering every enabled context tier/category.
    rates: Rates
    api_version: str = Field(default="2026-10-21", pattern=r"^\d{4}-\d{2}-\d{2}$")

    def price(self) -> Price:
        return Price(
            self.price_revision,
            self.valid_until,
            **{k: nanos(getattr(self.rates, k)) for k in type(self.rates).model_fields},
        )

    def digest(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def reviewed_models() -> list[CloudModel]:
    """The models offered with a key saved in Arogo. Prices come from the providers' own pages
    and expire; prompts are kept to a size below their long-prompt prices."""
    rows = json.loads(files("arogo").joinpath("cloud_models.json").read_text(encoding="utf-8"))
    return [CloudModel.model_validate(row) for row in rows]


def configured_models() -> list[CloudModel]:
    path = os.environ.get("AROGO_CLOUD_MODELS_PATH")
    if not path:
        return []
    try:
        from pathlib import Path

        raw = Path(path).read_bytes()
        if len(raw) > 65_536:
            raise ValueError("Oversized cloud configuration")
        rows = json.loads(raw)
        if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
            raise ValueError("Expected a bounded list")
        models = [CloudModel.model_validate(row) for row in rows]
        if len({(m.provider, m.model) for m in models}) != len(models):
            raise ValueError("Duplicate cloud models")
        for model in models:
            model.price().current()
        return models
    except (OSError, ValueError, ValidationError) as exc:
        raise ArogoError(
            "cloud_configuration", "Review AROGO_CLOUD_MODELS_PATH: invalid models or pricing."
        ) from exc


HELD = "Its cost is unknown, so the amount reserved for it stays held."
# The answer itself, as opposed to thinking, which may pause for longer.
ANSWER = {
    "text_delta",
    "input_json_delta",
    "response.output_text.delta",
    "response.function_call_arguments.delta",
}
DELTAS = {"text_delta": "text", "thinking_delta": "thinking", "signature_delta": "signature"}


class CloudProvider:
    """Shared bounded HTTP transport for two explicit wire protocols."""

    def __init__(self, provider: str, models: list[CloudModel], client: httpx.AsyncClient):
        self.id = provider
        self.models = {m.model: m for m in models if m.provider == provider}
        self.client = client
        self.capabilities = Capabilities(tuple(self.models), True, 0, "paid", True)

    def offer(self, model: str) -> CloudModel:
        if model not in self.models:
            raise ArogoError("unsupported_model", "Cloud model is not explicitly enabled.")
        return self.models[model]

    def model_capabilities(self, model: str) -> Capabilities:
        offer = self.offer(model)
        return Capabilities((model,), offer.tools, offer.context_tokens, "paid", True)

    def profiles(self, provider_id: str) -> list[ModelProfile]:
        result = []
        for m in self.models.values():
            current = m.price().current()
            result.append(
                ModelProfile(
                    provider_id,
                    m.model,
                    current,
                    unavailable_reason=None if current else "price approval expired",
                    context_tokens=m.context_tokens,
                    tools=m.tools,
                    tier_source="operator-declared cloud capabilities",
                )
            )
        return result

    def count_input_tokens(self, request: Request) -> int:
        # Conservative prompt-fit estimate, never the financial reservation bound.
        return len(request.context_bytes()) + 1024 + 128 * len(request.messages)

    def payload(self, request: Request) -> dict:
        if self.id == "openai":
            items = []
            for message in request.messages:
                state = message.provider_state
                if (
                    state
                    and state.get("provider") == self.id
                    and state.get("model") == request.model
                ):
                    items.extend(state["items"])
                elif message.role == "tool":
                    items.append(
                        {
                            "type": "function_call_output",
                            "call_id": message.tool_call_id,
                            "output": message.content,
                        }
                    )
                else:
                    if message.content:
                        items.append({"role": message.role, "content": message.content})
                    for call in message.tool_calls:
                        items.append(
                            {
                                "type": "function_call",
                                "call_id": call.id,
                                "name": call.name,
                                "arguments": json.dumps(call.arguments),
                            }
                        )
            return {
                "model": request.model,
                "instructions": request.instructions,
                "input": items,
                "tools": [{"type": "function", **s, "strict": False} for s in request.tools],
                "max_output_tokens": request.max_output_tokens,
                "store": False,
                "include": ["reasoning.encrypted_content"],
                "service_tier": "default",
                "stream": True,
            }
        messages = []
        for message in request.messages:
            state = message.provider_state
            if state and state.get("provider") == self.id and state.get("model") == request.model:
                blocks = state["items"]
            elif message.role == "tool":
                blocks = [
                    {
                        "type": "tool_result",
                        "tool_use_id": message.tool_call_id,
                        "content": message.content,
                    }
                ]
            else:
                blocks = [{"type": "text", "text": message.content}] if message.content else []
                blocks += [
                    {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                    for c in message.tool_calls
                ]
            role = "user" if message.role == "tool" else message.role
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"].extend(blocks)
            else:
                messages.append({"role": role, "content": list(blocks)})
        return {
            "model": request.model,
            "system": request.instructions,
            "messages": messages,
            "tools": [
                {
                    "name": s["name"],
                    "description": s.get("description", ""),
                    "input_schema": s["parameters"],
                }
                for s in request.tools
            ],
            "max_tokens": request.max_output_tokens,
            "service_tier": "standard_only",
            "stream": True,
        }

    def usage(self, raw: dict) -> Usage:
        usage = raw["usage"]
        if self.id == "openai" and raw.get("service_tier", "default") != "default":
            raise ValueError("Unexpected service tier")
        if self.id == "anthropic" and (
            usage.get("service_tier", "standard") != "standard"
            or usage.get("speed", "standard") != "standard"
            or any(usage.get("server_tool_use", {}).values())
        ):
            raise ValueError("Unapproved billing feature")
        if self.id == "openai":
            if (raw.get("prompt_cache_options") or {}).get("ttl", "30m") != "30m":
                raise ValueError("Unapproved cache lifetime")
            return Usage(
                cost_usd=None,
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                cache_read_input_tokens=usage.get("input_tokens_details", {}).get(
                    "cached_tokens", 0
                ),
                cache_write_30m_input_tokens=usage["input_tokens_details"]["cache_write_tokens"],
                reasoning_tokens=usage.get("output_tokens_details", {}).get("reasoning_tokens", 0),
            )
        read = usage.get("cache_read_input_tokens", 0)
        created = usage.get("cache_creation_input_tokens", 0)
        detail = usage.get("cache_creation", {})
        five = detail.get("ephemeral_5m_input_tokens", 0)
        hour = detail.get("ephemeral_1h_input_tokens", 0)
        if created != five + hour:
            raise ValueError("Unknown cache creation pricing")
        return Usage(
            cost_usd=None,
            input_tokens=usage["input_tokens"] + read + created,
            output_tokens=usage["output_tokens"],
            cache_read_input_tokens=read,
            cache_write_5m_input_tokens=five,
            cache_write_1h_input_tokens=hour,
            reasoning_tokens=usage.get("output_tokens_details", {}).get("thinking_tokens", 0),
        )

    async def _read(self, response, request: Request, alive) -> dict:
        """The finished reply, in the shape either service returns when it does not stream."""
        limit = allowance(1_000_000, request.max_output_tokens)
        too_large = ArogoError("provider_protocol", f"{self.id}'s reply is too large. {HELD}", 502)
        message, answering = {}, False
        blocks: dict[int, dict] = {}
        inputs: dict[int, str] = {}
        async for line in lines(response, limit, too_large):
            alive(answering)  # Keep-alive lines count: some models think without sending text.
            if not line.startswith(b"data:"):
                continue
            event = json.loads(line[5:])
            kind = event["type"]
            if kind in {"error", "response.failed"}:
                raise ArogoError(
                    "cloud_request_failed",
                    f"{self.id} reported an error while answering; the reply was discarded and "
                    f"nothing was retried. {HELD}",
                    502,
                )
            answering |= (
                event["delta"]["type"] if kind == "content_block_delta" else kind
            ) in ANSWER
            if self.id == "openai":
                if kind in {"response.completed", "response.incomplete"}:
                    return event["response"]
            elif kind == "message_start":
                message = event["message"]
            elif kind == "content_block_start":
                blocks[event["index"]] = event["content_block"]
            elif kind == "content_block_delta":
                block, delta = blocks[event["index"]], event["delta"]
                if delta["type"] == "input_json_delta":
                    inputs[event["index"]] = inputs.get(event["index"], "") + delta["partial_json"]
                elif delta["type"] in DELTAS:
                    key = DELTAS[delta["type"]]
                    block[key] = (block.get(key) or "") + delta[key]
                else:
                    block["type"] = "unsupported"  # Refused below, after its usage is recorded.
            elif kind == "message_delta":
                message |= event["delta"]
                counts = {k: v for k, v in (event.get("usage") or {}).items() if v is not None}
                if counts:
                    message["usage"] = message.get("usage", {}) | counts
            elif kind == "message_stop":
                for index, text in inputs.items():
                    if text:
                        try:
                            blocks[index]["input"] = json.loads(text)
                        except ValueError:
                            blocks[index]["input"] = text  # Unusable, and refused as a tool call.
                return message | {"content": [blocks[index] for index in sorted(blocks)]}
        raise ValueError("The stream ended before the reply did")

    async def complete(self, request: Request) -> ProviderResponse:
        offer = self.offer(request.model)
        payload = self.payload(request)
        path = (
            "https://api.openai.com/v1/responses"
            if self.id == "openai"
            else "https://api.anthropic.com/v1/messages"
        )
        headers = {} if self.id == "openai" else {"anthropic-version": offer.api_version}
        try:
            async with (
                watch(self.id, f" {HELD}") as alive,
                self.client.stream(
                    "POST", path, json=payload, headers=headers, timeout=STREAMED
                ) as response,
            ):
                if response.status_code != 200:
                    raise ArogoError(
                        "cloud_request_failed",
                        f"{self.id} returned HTTP {response.status_code}; "
                        "check account/model access. "
                        "Billing may be uncertain; no retry.",
                        502,
                    )
                raw = await self._read(response, request, alive)
            if raw.get("model") != request.model:
                raise ValueError("Unexpected response model")
            usage = self.usage(raw)
            # This receipt survives subsequent content/schema errors.
            metered = ProviderResponse(
                request_id=raw["id"], content="", finish_reason="stop", usage=usage
            )
        except ArogoError:
            raise
        except Exception as exc:
            raise ArogoError(
                "cloud_request_failed",
                f"The request to {self.id} did not finish; nothing was retried. {HELD}",
                502,
            ) from exc
        try:
            calls = []
            texts = []
            items = raw["output"] if self.id == "openai" else raw["content"]
            cut = "incomplete" if self.id == "openai" else "max_tokens"
            if raw["status" if self.id == "openai" else "stop_reason"] == cut:
                # Its last tool call may be cut in half; the engine discards the whole reply.
                return metered.model_copy(update={"finish_reason": "length"})
            for item in items:
                kind = item["type"]
                if self.id == "openai":
                    if kind == "function_call":
                        calls.append(
                            ToolCall(
                                id=item["call_id"],
                                name=item["name"],
                                arguments=json.loads(item["arguments"]),
                            )
                        )
                    elif kind == "message":
                        for block in item["content"]:
                            if block["type"] != "output_text":
                                raise ValueError("Unsupported response block")
                            texts.append(block["text"])
                    elif kind != "reasoning":
                        raise ValueError("Unsupported output")
                elif kind == "tool_use":
                    calls.append(
                        ToolCall(id=item["id"], name=item["name"], arguments=item["input"])
                    )
                elif kind == "text":
                    texts.append(item["text"])
                elif kind not in {"thinking", "redacted_thinking"}:
                    raise ValueError("Unsupported output")
            if self.id == "openai":
                if raw["status"] != "completed":
                    raise ValueError("Unexpected response status")
                finish = "tool_calls" if calls else "stop"
            else:
                finish = {"tool_use": "tool_calls", "end_turn": "stop"}[raw["stop_reason"]]
            return ProviderResponse(
                request_id=metered.request_id,
                content="\n".join(texts),
                tool_calls=tuple(calls),
                finish_reason=finish,
                usage=usage,
                provider_state={"provider": self.id, "model": request.model, "items": items},
            )
        except Exception as exc:
            error = ArogoError(
                "provider_protocol",
                "Cloud returned unsupported content; metered usage was retained.",
                502,
            )
            error.metered = metered
            raise error from exc
