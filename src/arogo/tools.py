import asyncio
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


async def add(arguments: AddInput) -> AddOutput:
    return AddOutput(sum=arguments.a + arguments.b)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    permission: str
    input_model: type[Model]
    output_model: type[Model]
    handler: Callable[[Any], Awaitable[Model]]
    timeout_seconds: float = 1.0
    risk: Literal["read", "local_write"] = "read"
    idempotent: Literal[True] = True
    # Trusted, bounded host code. Only read tools may be assigned to specialists.


class ToolRegistry:
    def __init__(self, tools: tuple[Tool, ...], operator_grants: frozenset[str]):
        if len({t.name for t in tools}) != len(tools):
            raise ValueError("Duplicate tool registration")
        self.tools = {t.name: t for t in tools}
        self.operator_grants = operator_grants

    def authorized(self, agent: AgentConfig, name: str) -> Tool:
        tool = self.tools.get(name)
        if (
            tool is None
            or name not in agent.allowed_tools
            or tool.permission not in self.operator_grants
        ):
            raise ArogoError(
                "tool_denied",
                "Tool is unknown or unauthorized; check agent and operator grants.",
                403,
            )
        return tool

    def schemas(self, agent: AgentConfig) -> tuple[dict, ...]:
        schemas = []
        for name in agent.allowed_tools:
            tool = self.authorized(agent, name)
            schemas.append(
                {
                    "name": name,
                    "description": tool.description,
                    "parameters": tool.input_model.model_json_schema(),
                }
            )
        return tuple(schemas)

    def validate(self, agent: AgentConfig, call: ToolCall) -> tuple[Tool, Model]:
        tool = self.authorized(agent, call.name)
        try:
            args = tool.input_model.model_validate_json(json.dumps(call.arguments, allow_nan=False))
        except (ValidationError, ValueError, TypeError) as exc:
            raise ArogoError(
                "tool_arguments", "Invalid tool arguments; check the tool schema."
            ) from exc
        return tool, args

    async def execute(self, tool: Tool, args: Model, output_limit: int) -> str:
        try:
            async with asyncio.timeout(tool.timeout_seconds):
                result = await tool.handler(args)
            result = tool.output_model.model_validate(result)
            encoded = result.model_dump_json()
            if len(encoded.encode()) > output_limit:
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


def default_registry() -> ToolRegistry:
    return ToolRegistry(
        (Tool("add", "Add two bounded integers.", "arithmetic:add", AddInput, AddOutput, add),),
        frozenset({"arithmetic:add"}),
    )
