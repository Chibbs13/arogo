import asyncio
import copy
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, ValidationError

from .errors import ArogoError
from .models import AgentConfig, Model, ToolCall


class AddInput(Model):
    a: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    b: int = Field(ge=-1_000_000_000, le=1_000_000_000)


class AddOutput(Model):
    sum: int = Field(ge=-2_000_000_000, le=2_000_000_000)


class Result[Data](Model):
    data: Data


async def add(arguments: AddInput) -> AddOutput:
    return AddOutput(sum=arguments.a + arguments.b)


PROSE = ("purpose", "guidance")
JSON_KINDS = {str: "a string", dict: "an object", list: "an array", bool: "a boolean"}


def argument_errors(exc: ValidationError) -> str:
    """Field paths, error kinds and the expected shape; never the argument values."""
    lines = []
    for error in exc.errors(include_url=False)[:10]:
        expected = error["msg"][:160]
        if error["type"].endswith("_type") and type(error["input"]) in JSON_KINDS:
            expected += f"; received {JSON_KINDS[type(error['input'])]}"
        path = ".".join(map(str, error["loc"]))[:64]
        lines.append(f"{path}: {error['type']} ({expected})")
    return "; ".join(lines)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    permission: str
    input_model: type[Model]
    output_model: type[Model]
    handler: Callable[[Any], Awaitable[Model]]
    timeout_seconds: float = 1.0
    risk: Literal["read", "local_write", "external_write", "execute"] = "read"
    idempotent: bool = True
    version: str = "1"
    guidance: str = ""
    resource_kind: Literal["none", "workspace", "memory", "http", "mcp"] = "none"
    resource_field: str | None = None
    resource_id: str | None = None
    contextual: bool = False
    max_output_bytes: int = 65_536
    cancellation: str = "cooperative; inspect incomplete work"
    recovery: str = "never automatically replay uncertain effects"
    availability: Callable[[], str | None] | None = None
    input_schema: dict | None = None

    @property
    def effects(self):
        return "none" if self.risk == "read" else self.risk

    def manifest(self):
        return {
            "name": self.name,
            "version": self.version,
            "purpose": self.description,
            "guidance": self.guidance,
            "input_schema": self.input_schema or self.input_model.model_json_schema(),
            "output_schema": self.output_model.model_json_schema(),
            "capability": self.permission,
            "resource_kind": self.resource_kind,
            "resource_field": self.resource_field,
            "resource_id": self.resource_id,
            "effects": self.effects,
            "idempotent": self.idempotent,
            "timeout_seconds": self.timeout_seconds,
            "max_output_bytes": self.max_output_bytes,
            "cancellation": self.cancellation,
            "recovery": self.recovery,
        }

    def digest(self):
        """What a grant approves: everything but purpose and guidance, which are prose for
        the model and confer no authority. Schemas, effects, scope and limits all count."""
        authority = {k: v for k, v in self.manifest().items() if k not in PROSE}
        return hashlib.sha256(json.dumps(authority, sort_keys=True).encode()).hexdigest()

    def full_digest(self):
        """The earlier grant digest, prose included; only for carrying grants forward."""
        return hashlib.sha256(json.dumps(self.manifest(), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class ToolContext:
    agent_id: str
    run_id: str
    call_id: str
    store: object
    resources: dict
    check: Callable[[], None] | None = None
    # The byte limit the gateway applies to this call's encoded result, so a tool with
    # effects can decline before acting rather than fail after.
    output_limit: int | None = None


class ToolRegistry:
    """Registration is the host's grant: only registered tools exist for any agent."""

    def __init__(self, tools: tuple[Tool, ...], *, store=None):
        if len({t.name for t in tools}) != len(tools):
            raise ValueError("Duplicate tool registration")
        self.tools = {t.name: t for t in tools}
        self.store = store

    def carry_forward_grants(self, store) -> None:
        """A grant approved against the full digest of the definition registered now
        approved exactly this authority; keep it under the prose-free digest. Any other
        digest stays stale and needs fresh approval."""
        for agent in store.agents():
            grants = tuple(
                grant.model_copy(update={"digest": tool.digest()})
                if (tool := self.tools.get(grant.tool)) and grant.digest == tool.full_digest()
                else grant
                for grant in agent.tool_grants
            )
            if grants != agent.tool_grants:
                store.upgrade_agent(agent, agent.model_copy(update={"tool_grants": grants}))

    def authorized(self, agent: AgentConfig, name: str) -> Tool:
        tool = self.tools.get(name)
        if tool is None or name not in agent.allowed_tools:
            raise ArogoError(
                "tool_denied",
                "Tool is unknown or unauthorized; check agent and operator grants.",
                403,
            )
        if tool.availability and (reason := tool.availability()):
            raise ArogoError("tool_unavailable", reason, 503)
        if tool.resource_kind != "none":
            grant = next((g for g in agent.tool_grants if g.tool == name), None)
            if grant is None or grant.digest != tool.digest():
                raise ArogoError(
                    "tool_grant_required",
                    "Review and approve this tool's exact version and scopes.",
                    403,
                )
            if tool.resource_kind not in {"memory"} and not grant.resources:
                raise ArogoError(
                    "resource_denied", "This tool requires an approved resource scope.", 403
                )
            if tool.resource_id and set(grant.resources) != {tool.resource_id}:
                raise ArogoError(
                    "resource_denied",
                    "This namespaced tool requires its exact integration scope.",
                    403,
                )
            for resource_id, digest in grant.resources.items():
                if self.store is None:
                    raise ArogoError("resource_denied", "Resource authority is unavailable.", 403)
                resource = self.store.resource(resource_id)
                if resource["kind"] != tool.resource_kind or resource["digest"] != digest:
                    raise ArogoError(
                        "resource_changed", "Resource changed; renewed approval is required.", 403
                    )
        return tool

    def schemas(self, agent: AgentConfig) -> tuple[dict, ...]:
        schemas = []
        for name in agent.allowed_tools:
            tool = self.authorized(agent, name)
            parameters = copy.deepcopy(tool.input_schema or tool.input_model.model_json_schema())
            if tool.resource_field:
                grant = next(g for g in agent.tool_grants if g.tool == name)
                parameters["properties"][tool.resource_field]["enum"] = list(grant.resources)
            schemas.append(
                {
                    "name": name,
                    "description": tool.description
                    + (" " + tool.guidance if tool.guidance else ""),
                    "parameters": parameters,
                }
            )
        return tuple(schemas)

    def validate(self, agent: AgentConfig, call: ToolCall) -> tuple[Tool, Model]:
        tool = self.authorized(agent, call.name)
        try:
            encoded = json.dumps(call.arguments, allow_nan=False)
            if len(encoded.encode()) > 65_536:
                raise ValueError("Tool arguments exceed 64 KiB")
            args = tool.input_model.model_validate_json(encoded)
            self.effective_resources(agent, tool, args)
            if tool.input_schema:
                from jsonschema import Draft202012Validator
                from jsonschema import ValidationError as SchemaError

                try:
                    Draft202012Validator(tool.input_schema).validate(call.arguments)
                except SchemaError as exc:
                    path = ".".join(map(str, exc.absolute_path))[:64] or "arguments"
                    rule = json.dumps(exc.validator_value)[:160]
                    raise ArogoError(
                        "tool_arguments",
                        "Arguments do not match the approved integration schema. "
                        f"Fields: {path}: must satisfy {exc.validator} {rule}.",
                    ) from exc
        except (ValidationError, ValueError, TypeError) as exc:
            fields = argument_errors(exc) if isinstance(exc, ValidationError) else ""
            raise ArogoError(
                "tool_arguments",
                "Invalid tool arguments; check the tool schema."
                + (f" Fields: {fields}." if fields else ""),
            ) from exc
        return tool, args

    def effective_resources(self, agent, tool, args):
        current = self.store.agent(agent.id) if self.store else agent
        self.authorized(current, tool.name)
        if tool.resource_kind == "none":
            return {}
        old = next(g for g in agent.tool_grants if g.tool == tool.name)
        fresh = next(g for g in current.tool_grants if g.tool == tool.name)
        resources = {
            key: self.store.resource(key)
            for key, digest in old.resources.items()
            if fresh.resources.get(key) == digest
        }
        if tool.resource_field:
            resource_id = getattr(args, tool.resource_field)
            if resource_id not in resources:
                raise ArogoError(
                    "resource_denied",
                    "The requested resource is outside this agent's approved scope.",
                    403,
                )
            if (
                tool.resource_kind == "workspace"
                and tool.effects != "none"
                and resources[resource_id]["config"].get("read_only", True)
            ):
                raise ArogoError(
                    "resource_denied", "This workspace is approved for reads only.", 403
                )
        return resources

    async def execute(self, tool: Tool, args: Model, output_limit: int) -> str:
        return await self._execute(tool, args, output_limit, None)

    async def _execute(self, tool, args, output_limit, context):
        try:
            async with asyncio.timeout(tool.timeout_seconds):
                result = (
                    await tool.handler(args, context)
                    if tool.contextual
                    else await tool.handler(args)
                )
            result = tool.output_model.model_validate(
                result.model_dump() if hasattr(result, "model_dump") else result
            )
            encoded = result.model_dump_json()
            if len(encoded.encode()) > min(output_limit, tool.max_output_bytes):
                raise ArogoError(
                    "tool_output_limit", "Tool output exceeds its configured byte limit."
                )
            return encoded
        except TimeoutError as exc:
            raise ArogoError(
                "tool_timeout", "Tool timed out; inspect the run before retrying.", 504
            ) from exc
        except ArogoError:
            raise
        except Exception as exc:
            raise ArogoError(
                "tool_failed", "Tool failed; check its implementation and schema.", 502
            ) from exc

    async def invoke(self, agent, run_id, call, output_limit):
        """The sole dispatch gateway; fresh grants and scope checks precede the receipt."""
        try:
            tool, args = self.validate(agent, call)
            resources = self.effective_resources(agent, tool, args)

            def recheck():
                self.effective_resources(agent, tool, args)

            context = ToolContext(
                agent.id,
                run_id,
                call.id,
                self.store,
                resources,
                recheck,
                min(output_limit, tool.max_output_bytes),
            )
        except ArogoError as exc:
            self.store.receipt(run_id, call.id, call.name, "denied", exc.message, call.arguments)
            raise
        self.store.dispatch_tool(
            run_id,
            call.id,
            tool,
            args.model_dump(mode="json"),
            {key: r["digest"] for key, r in resources.items()},
        )
        try:
            result = await self._execute(tool, args, output_limit, context)
        except BaseException as exc:
            uncertain = tool.effects != "none" and not getattr(exc, "no_effect", False)
            cancelled = isinstance(exc, asyncio.CancelledError)
            status = (
                "uncertain"
                if uncertain
                else "cancelled"
                if cancelled and tool.contextual
                else "failed"
            )
            if (
                not uncertain
                and isinstance(exc, ArogoError)
                and exc.code
                in {
                    "path_denied",
                    "resource_denied",
                    "destination_denied",
                    "method_denied",
                    "private_network_denied",
                    "mcp_schema_changed",
                }
            ):
                status = "denied"
            self.store.receipt(
                run_id,
                call.id,
                call.name,
                status,
                exc.message
                if isinstance(exc, ArogoError)
                else "Tool did not complete; inspect before retrying.",
            )
            raise
        self.store.receipt(run_id, call.id, call.name, "succeeded", result)
        return result


def default_registry() -> ToolRegistry:
    from .filesystem import file_tools
    from .memory import memory_tools

    return ToolRegistry(
        (
            Tool("add", "Add two bounded integers.", "arithmetic:add", AddInput, AddOutput, add),
            *file_tools(),
            *memory_tools(),
        )
    )
