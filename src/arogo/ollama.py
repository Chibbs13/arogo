"""Ollama's local native API. Cloud models, redirects and credentials are excluded."""

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2 as httpx
from pydantic import TypeAdapter, ValidationError

from .errors import ArogoError
from .models import ModelName, ProviderResponse, ToolCall, Usage
from .providers import Capabilities, Request
from .routing import ModelProfile
from .streaming import STREAMED, allowance, lines, watch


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


def estimate_tokens(request: Request) -> int:
    # Conservative byte-based preflight with chat-template headroom. Actual usage is reconciled.
    return len(request.context_bytes()) + 1024 + 128 * len(request.messages)


# Ollama sends nothing while a tool call is written, however long it is, so its silence is only
# a stall once a slow computer would have finished. The run's own time limit still applies.
SLOWEST_TOKENS_PER_SECOND = 5

# Measured exceptions to "reasoning off when a model offers it": without reasoning this one
# often describes a tool call in prose instead of making it (docs/local-model-evaluation.md).
REASONING_MODELS = frozenset({"qwen3.5:9b-q4_K_M"})


def typed_parameters(schema: dict) -> dict:
    """Repeat a referenced definition's `type` beside a top-level `$ref`; same constraints.

    Models such as qwen3.5 write arguments as untyped XML text, which Ollama converts by
    the property's own `type`. It does not resolve `$ref`, so without this a correct JSON
    object reaches the gateway as a string.
    """
    definitions = schema.get("$defs", {})
    properties = {}
    for name, value in schema.get("properties", {}).items():
        reference = value.get("$ref", "") if isinstance(value, dict) else ""
        target = definitions.get(reference.removeprefix("#/$defs/"), {})
        if "type" in target and "type" not in value:
            value = value | {"type": target["type"]}
        properties[name] = value
    return schema | {"properties": properties} if properties else schema


class OllamaProvider:
    def __init__(self, client: httpx.AsyncClient, model: str):
        local_url(str(client.base_url))
        self.client = client
        self.model = TypeAdapter(ModelName).validate_python(model)
        self.digest: str | None = None
        self.think: bool | None = None
        self.capabilities = Capabilities((), False, 0, "unknown", inference=True)
        self.details: dict = {}
        self.size: int | None = None

    @asynccontextmanager
    async def _open(self, path: str, payload: dict | None, **options):
        try:
            async with self.client.stream(
                "GET" if payload is None else "POST",
                path,
                json=payload,
                follow_redirects=False,
                **options,
            ) as response:
                if response.status_code != 200:
                    raise ArogoError(
                        "provider_unavailable",
                        "Ollama rejected the request; check local service and model installation.",
                        503,
                    )
                yield response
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

    async def _json(self, path: str, payload: dict | None = None) -> dict:
        async with self._open(path, payload) as response:
            parts = bytearray()
            async for chunk in response.aiter_bytes():
                parts.extend(chunk)
                if len(parts) > 1_048_576:
                    raise ArogoError("provider_protocol", "Ollama response exceeds 1 MiB.", 502)
            data = json.loads(parts)
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            return data

    async def _chat(self, payload: dict, max_output_tokens: int) -> dict:
        """One streamed reply, joined into the shape Ollama returns when it does not stream."""
        message: dict = {}
        limit = allowance(1_048_576, max_output_tokens)
        too_large = ArogoError("provider_protocol", "Ollama's reply is too large.", 502)
        writing = max_output_tokens / SLOWEST_TOKENS_PER_SECOND if payload.get("tools") else 0
        async with (
            watch("Ollama", patience=writing) as alive,
            self._open("/api/chat", payload, timeout=STREAMED) as response,
        ):
            async for line in lines(response, limit, too_large):
                piece = json.loads(line)
                if piece.get("error"):
                    raise ArogoError(
                        "provider_failed",
                        "Ollama reported an error while answering; the reply was discarded.",
                        502,
                    )
                if piece["model"] != self.model or piece["message"]["role"] != "assistant":
                    raise ValueError("Unexpected model or role")
                for key, value in piece["message"].items():
                    if key in ("content", "thinking", "tool_calls") and value:
                        message[key] = message[key] + value if key in message else value
                alive(bool(message.get("content") or message.get("tool_calls")))
                if piece["done"] is True:
                    return piece | {"message": message}
        raise ArogoError("provider_protocol", "Ollama stopped before finishing its reply.", 502)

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
            details = info.get("details", {})
            self.details = {
                key: details[key]
                for key in ("parameter_size", "quantization_level", "family")
                if isinstance(details.get(key), str)
            }
            self.size = entry["size"]
            self.think = None
            if "thinking" in supported:
                controls = info.get("thinking", {}).get("values", [])
                self.think = self.model in REASONING_MODELS or not any(
                    value is False for value in controls
                )
            self.capabilities = Capabilities(
                (self.model,),
                "tools" in supported,
                min(context, 32_768),
                "free",
                inference=True,
                prompt_revision=digest,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ArogoError(
                "provider_protocol", "Ollama model metadata is incomplete or invalid.", 502
            ) from exc

    def count_input_tokens(self, request: Request) -> int:
        return estimate_tokens(request)

    def model_capabilities(self, model: str) -> Capabilities:
        if model not in self.capabilities.models:
            raise ArogoError("unsupported_model", "Model is not enabled on this Ollama adapter.")
        return self.capabilities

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
            "stream": True,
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
            payload["tools"] = [
                {
                    "type": "function",
                    "function": t | {"parameters": typed_parameters(t["parameters"])},
                }
                for t in request.tools
            ]
        if self.think is not None:
            payload["think"] = self.think
        try:
            data = await self._chat(payload, request.max_output_tokens)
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
        except (AttributeError, KeyError, TypeError, ValueError, ValidationError) as exc:
            raise ArogoError(
                "provider_protocol", "Ollama returned an invalid chat response or usage.", 502
            ) from exc


def physical_memory_bytes() -> int | None:
    """Detected system memory, the default ceiling for estimated model memory."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong),
                    ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong),
                    ("available", ctypes.c_ulonglong),
                    ("page_total", ctypes.c_ulonglong),
                    ("page_available", ctypes.c_ulonglong),
                    ("virtual_total", ctypes.c_ulonglong),
                    ("virtual_available", ctypes.c_ulonglong),
                    ("extended", ctypes.c_ulonglong),
                ]

            status = Status(length=ctypes.sizeof(Status))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.total)
            return None
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None


def parameters_billions(value: str | None) -> float | None:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([MBT])", value or "")
    if match is None:
        return None
    return float(match[1]) * {"M": 0.001, "B": 1, "T": 1000}[match[2]]


class LocalModels:
    """Registry of installed local Ollama models behind the existing provider contract.

    Discovery runs at startup and on explicit refresh, never per execution step. Each model
    keeps its own verified adapter, which still re-verifies before every request. Nothing is
    downloaded, installed or deleted.
    """

    MAX_MODELS = 32

    def __init__(
        self,
        client: httpx.AsyncClient,
        selected: str,
        *,
        allowed: tuple[str, ...] = (),
        tiers: dict[str, str] | None = None,
        memory_limit: int | None = None,
    ):
        self.client = client
        self.selected = TypeAdapter(ModelName).validate_python(selected)
        self.allowed = allowed
        self.tiers = dict(tiers or {})
        self.memory_budget = memory_limit or physical_memory_bytes()
        self.memory_source = "configured" if memory_limit else "detected system memory"
        self.adapters: dict[str, OllamaProvider] = {}
        self.unavailable: dict[str, str] = {}
        self.queue = asyncio.Lock()  # Local models share one computer, so they take turns.
        self.capabilities = Capabilities((), False, 0, "unknown", inference=True)

    async def verify(self) -> None:
        """Discover installed models; fail like one adapter if `selected` is unusable."""
        tags = await OllamaProvider(self.client, self.selected)._json("/api/tags")
        try:
            names = [m["name"] for m in tags["models"] if isinstance(m["name"], str)]
        except (KeyError, TypeError) as exc:
            raise ArogoError(
                "provider_protocol", "Ollama returned an invalid model list.", 502
            ) from exc
        if self.allowed:
            names = [n for n in names if n in self.allowed or n == self.selected]
        adapters, unavailable, failure = {}, {}, None
        for name in names[: self.MAX_MODELS]:
            try:
                adapter = OllamaProvider(self.client, name)
                await adapter.verify()
                adapters[name] = adapter
            except (ArogoError, ValidationError) as exc:
                unavailable[name] = exc.code if isinstance(exc, ArogoError) else "invalid_name"
                if name == self.selected:
                    failure = exc
        if self.selected not in adapters:
            if isinstance(failure, ArogoError):
                raise failure
            raise ArogoError(
                "model_not_installed",
                "Configured model is absent; pull it explicitly in Ollama.",
                503,
            )
        self.adapters, self.unavailable = adapters, unavailable
        self.capabilities = Capabilities(
            tuple(adapters),
            any(a.capabilities.supports_tools for a in adapters.values()),
            max(a.capabilities.context_tokens for a in adapters.values()),
            "free",
            inference=True,
        )

    def _adapter(self, model: str) -> OllamaProvider:
        adapter = self.adapters.get(model)
        if adapter is None:
            raise ArogoError("unsupported_model", "Model is not an enabled local model.")
        return adapter

    def model_capabilities(self, model: str) -> Capabilities:
        return self._adapter(model).capabilities

    def count_input_tokens(self, request: Request) -> int:
        return estimate_tokens(request)

    async def complete(self, request: Request) -> ProviderResponse:
        return await self._adapter(request.model).complete(request)

    def profiles(self, provider_id: str) -> list[ModelProfile]:
        result = []
        for name, adapter in self.adapters.items():
            details = adapter.details
            billions = parameters_billions(details.get("parameter_size"))
            if name in self.tiers:
                tier, source = self.tiers[name], "configured"
            elif billions is None:
                tier, source = "moderate", "inferred default (size unknown)"
            else:
                tier = "simple" if billions < 2.5 else "moderate" if billions < 10 else "complex"
                source = "inferred from parameters"
            label = f"{name} {details.get('family', '')}".lower()
            domains = tuple(
                domain
                for domain, words in (("code", ("coder", "code")), ("math", ("math",)))
                if any(word in label for word in words)
            )
            result.append(
                ModelProfile(
                    provider_id,
                    name,
                    True,
                    context_tokens=adapter.capabilities.context_tokens,
                    tools=adapter.capabilities.supports_tools,
                    thinking=adapter.think is not None,
                    parameters=details.get("parameter_size"),
                    quantization=details.get("quantization_level"),
                    family=details.get("family"),
                    size_bytes=adapter.size,
                    tier=tier,
                    tier_source=source,
                    domains=domains,
                    # Weights plus 20% for context cache and runtime: an estimate.
                    memory_estimate_bytes=int(adapter.size * 1.2) if adapter.size else None,
                )
            )
        result += [
            ModelProfile(provider_id, name, False, unavailable_reason=code)
            for name, code in self.unavailable.items()
        ]
        return result
