"""Ollama's local native API. Cloud models, redirects and credentials are excluded."""

import json
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2 as httpx
from pydantic import TypeAdapter, ValidationError

from .errors import ArogoError
from .models import ModelName, ProviderResponse, ToolCall, Usage
from .providers import Capabilities, Request


def local_url(value: str) -> str:
    url = urlsplit(value)
    if (
        url.scheme != "http"
        or url.hostname not in {"127.0.0.1", "localhost", "::1"}
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path not in {"", "/"}
    ):
        raise ArogoError(
            "local_provider_only", "Ollama must use an HTTP loopback URL without credentials."
        )
    return value.rstrip("/")


class OllamaProvider:
    def __init__(self, client: httpx.AsyncClient, model: str):
        local_url(str(client.base_url))
        self.client = client
        self.model = TypeAdapter(ModelName).validate_python(model)
        self.digest: str | None = None
        self.think: bool | None = None
        self.capabilities = Capabilities((), False, 0, "unknown", inference=True)

    async def _json(self, path: str, payload: dict | None = None) -> dict:
        try:
            async with self.client.stream(
                "GET" if payload is None else "POST",
                path,
                json=payload,
                follow_redirects=False,
            ) as response:
                if response.status_code != 200:
                    raise ArogoError(
                        "provider_unavailable",
                        "Ollama rejected the request; check local service and model installation.",
                        503,
                    )
                parts = bytearray()
                async for chunk in response.aiter_bytes():
                    parts.extend(chunk)
                    if len(parts) > 1_048_576:
                        raise ArogoError("provider_protocol", "Ollama response exceeds 1 MiB.", 502)
                data = json.loads(parts)
                if not isinstance(data, dict):
                    raise ValueError("Expected JSON object")
                return data
        except httpx.TimeoutException as exc:
            raise ArogoError(
                "provider_timeout", "Ollama timed out; inspect the run before retrying.", 504
            ) from exc
        except httpx.HTTPError as exc:
            raise ArogoError(
                "provider_unavailable", "Cannot reach local Ollama; start ollama serve.", 503
            ) from exc
        except (ValueError, TypeError) as exc:
            raise ArogoError("provider_protocol", "Ollama returned invalid JSON.", 502) from exc

    async def verify(self) -> None:
        """Discover installed model/capabilities; never pull or select a fallback."""
        try:
            tags = await self._json("/api/tags")
            entry = next((m for m in tags["models"] if m["name"] == self.model), None)
            if entry is None:
                raise ArogoError(
                    "model_not_installed",
                    "Configured model is absent; pull it explicitly in Ollama.",
                    503,
                )
            info = await self._json("/api/show", {"model": self.model})
            if (
                "cloud" in self.model.lower()
                or entry.get("remote_host")
                or entry.get("remote_model")
                or info.get("remote_host")
                or info.get("remote_model")
                or info.get("details", {}).get("format") != "gguf"
                or type(entry.get("size")) is not int
                or entry["size"] <= 0
            ):
                raise ArogoError(
                    "spending_disabled",
                    "Only installed local GGUF models are permitted; cloud is disabled.",
                )
            digest = entry["digest"]
            if not isinstance(digest, str) or not digest:
                raise ValueError("Missing model digest")
            if self.digest is not None and digest != self.digest:
                raise ArogoError(
                    "model_changed",
                    "Ollama model changed; restart Arogo to verify its capabilities.",
                )
            metadata = info["model_info"]
            context = metadata[f"{metadata['general.architecture']}.context_length"]
            if type(context) is not int or context < 2:
                raise ValueError("Invalid context capacity")
            supported = info["capabilities"]
            if not isinstance(supported, list) or "completion" not in supported:
                raise ArogoError(
                    "unsupported_model", "Ollama model cannot generate chat responses."
                )
            self.digest = digest
            self.think = None
            if "thinking" in supported:
                controls = info.get("thinking", {}).get("values", [])
                self.think = not any(value is False for value in controls)
            self.capabilities = Capabilities(
                (self.model,),
                "tools" in supported,
                min(context, 32_768),
                "free",
                inference=True,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ArogoError(
                "provider_protocol", "Ollama model metadata is incomplete or invalid.", 502
            ) from exc

    def count_input_tokens(self, request: Request) -> int:
        # Conservative byte-based preflight with chat-template headroom. Actual usage is reconciled.
        return len(request.context_bytes()) + 1024 + 128 * len(request.messages)

    def _messages(self, request: Request) -> list[dict]:
        messages = [{"role": "system", "content": request.instructions}]
        names: dict[str, str] = {}
        for message in request.messages:
            item = {"role": message.role, "content": message.content}
            if message.thinking is not None:
                item["thinking"] = message.thinking
            if message.tool_calls:
                item["tool_calls"] = [
                    {
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for call in message.tool_calls
                ]
                names.update({call.id: call.name for call in message.tool_calls})
            if message.role == "tool":
                if message.tool_call_id not in names:
                    raise ArogoError(
                        "provider_protocol", "Tool response has no matching request.", 502
                    )
                item["tool_name"] = names[message.tool_call_id]
            messages.append(item)
        return messages

    async def complete(self, request: Request) -> ProviderResponse:
        if request.model != self.model:
            raise ArogoError("unsupported_model", "Model is not enabled on this Ollama adapter.")
        await self.verify()
        payload = {
            "model": self.model,
            "messages": self._messages(request),
            "stream": False,
            "options": {
                "num_predict": request.max_output_tokens,
                "num_ctx": self.capabilities.context_tokens,
                "temperature": 0,
            },
        }
        if request.tools:
            if not self.capabilities.supports_tools:
                raise ArogoError(
                    "unsupported_tools", "Selected Ollama model does not support tools."
                )
            payload["tools"] = [{"type": "function", "function": t} for t in request.tools]
        if self.think is not None:
            payload["think"] = self.think
        data = await self._json("/api/chat", payload)
        try:
            if (
                data["done"] is not True
                or data["model"] != self.model
                or data["message"]["role"] != "assistant"
            ):
                raise ValueError("Unexpected model or incomplete response")
            calls = tuple(
                ToolCall(
                    id=str(uuid4()),
                    name=c["function"]["name"],
                    arguments=c["function"]["arguments"],
                )
                for c in data["message"].get("tool_calls", ())
            )
            reason = data["done_reason"]
            if reason not in {"stop", "length"}:
                raise ValueError("Unknown finish reason")
            return ProviderResponse(
                request_id=str(uuid4()),
                content=data["message"].get("content", ""),
                thinking=data["message"].get("thinking"),
                tool_calls=calls,
                finish_reason="length" if reason == "length" else "tool_calls" if calls else "stop",
                usage=Usage(
                    input_tokens=data["prompt_eval_count"], output_tokens=data["eval_count"]
                ),
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise ArogoError(
                "provider_protocol", "Ollama returned an invalid chat response or usage.", 502
            ) from exc
