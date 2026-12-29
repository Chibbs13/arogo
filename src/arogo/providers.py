import json
import re
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import uuid4

from .errors import ArogoError
from .models import Message, ProviderResponse, ToolCall, Usage
from .routing import ModelProfile


@dataclass(frozen=True)
class Capabilities:
    models: tuple[str, ...]
    supports_tools: bool
    context_tokens: int
    cost: str  # "paid" requires independent authorization and a reservation; unknown is denied.
    inference: bool = False
    # Set only when the provider reports full-prompt input tokens even with prompt caching
    # (verified for Ollama); identifies the exact model build. Enables calibrated estimates.
    prompt_revision: str | None = None


@dataclass(frozen=True)
class Request:
    model: str
    instructions: str
    messages: tuple[Message, ...]
    tools: tuple[dict, ...]
    max_output_tokens: int

    def context_bytes(self) -> bytes:
        return json.dumps(
            {
                "instructions": self.instructions,
                "messages": [m.model_dump(mode="json") for m in self.messages],
                "tools": self.tools,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")


class Provider(Protocol):
    """A provider that answers one request at a time also has `queue`, an `asyncio.Lock`."""

    capabilities: Capabilities

    def model_capabilities(self, model: str) -> Capabilities:
        """Capabilities of one declared model; raise unsupported_model otherwise."""
        ...

    def profiles(self, provider_id: str) -> list[ModelProfile]:
        """Registry entries for model selection; built once, not per execution step."""
        ...

    def count_input_tokens(self, request: Request) -> int:
        """Conservative preflight token bound including schemas; actual usage is reconciled."""
        ...

    async def complete(self, request: Request) -> ProviderResponse:
        """Honor output limit and cancellation, and stop a silent reply (`streaming.watch`).
        Raise ArogoError with a sanitized message."""
        ...


class DeterministicProvider:
    """Offline protocol demonstration, not an AI model. One UTF-8 byte is one test token."""

    capabilities = Capabilities(("deterministic-v1",), True, 1_000_000, "free")

    def model_capabilities(self, model: str) -> Capabilities:
        if model not in self.capabilities.models:
            raise ArogoError(
                "unsupported_model", "Model is not declared by the configured provider."
            )
        return replace(self.capabilities, models=(model,))

    def profiles(self, provider_id: str) -> list[ModelProfile]:
        return [
            ModelProfile(
                provider_id,
                model,
                True,
                context_tokens=self.capabilities.context_tokens,
                tools=self.capabilities.supports_tools,
                tier_source="default (no model metadata)",
            )
            for model in self.capabilities.models
        ]

    def count_input_tokens(self, request: Request) -> int:
        return len(request.context_bytes())

    async def complete(self, request: Request) -> ProviderResponse:
        last = request.messages[-1]
        calls: tuple[ToolCall, ...] = ()
        if last.role == "tool":
            content = f"Result: {last.content}"
        elif match := re.fullmatch(r"/add (-?\d{1,10}) (-?\d{1,10})", last.content):
            content = ""
            calls = (
                ToolCall(
                    id=str(uuid4()), name="add", arguments={"a": int(match[1]), "b": int(match[2])}
                ),
            )
        elif last.content.startswith("/add"):
            content = "Use /add <integer> <integer>, for example /add 2 3."
        else:
            content = f"Offline demo: {last.content}"
        output_tokens = len(content.encode()) + sum(
            len(c.model_dump_json().encode()) for c in calls
        )
        if output_tokens > request.max_output_tokens:
            raise ArogoError("output_limit", "Response exceeds output limit; shorten your message.")
        return ProviderResponse(
            request_id=str(uuid4()),
            content=content,
            tool_calls=calls,
            finish_reason="tool_calls" if calls else "stop",
            usage=Usage(input_tokens=self.count_input_tokens(request), output_tokens=output_tokens),
        )
