from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
ModelName = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")]
Text = Annotated[str, Field(min_length=1, max_length=16_384, pattern=r"\S")]
# A bare ID names a host-configured skill; ID@revision pins an operator-approved stored revision.
SkillRef = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}(@[1-9][0-9]{0,5})?$")]
Keyword = Annotated[str, Field(max_length=64, pattern=r"^[a-z0-9]+( [a-z0-9]+){0,3}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Limits(Model):
    max_steps: int = Field(default=4, ge=1, le=32)
    max_tool_calls: int = Field(default=2, ge=0, le=16)
    max_total_tokens: int = Field(default=32_768, ge=1, le=1_000_000)
    max_output_tokens: int = Field(default=2_048, ge=1, le=16_384)
    max_context_bytes: int = Field(default=65_536, ge=1, le=1_000_000)
    max_tool_output_bytes: int = Field(default=4_096, ge=1, le=65_536)
    timeout_seconds: float = Field(default=10.0, gt=0, le=120, allow_inf_nan=False)
    # Paid adapters need reservation accounting and operator authorization first.
    max_cost_usd: Literal[0] = 0


class AgentConfig(Model):
    version: Literal[1] = 1
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
    purpose: Text
    personality: Text
    instructions: Text
    provider: Identifier
    model: ModelName
    allowed_tools: tuple[Identifier, ...] = ()
    skills: tuple[SkillRef, ...] = ()
    limits: Limits = Field(default_factory=Limits)
    # Automatic selection may use only these models (empty: any enabled model of `provider`).
    allowed_models: Annotated[tuple[ModelName, ...], Field(max_length=16)] = ()
    min_difficulty: Literal["simple", "moderate", "complex"] = "simple"


class Skill(Model):
    """Host-approved instructions; project development skills are not runtime skills."""

    description: Text
    instructions: Text


class SkillDraft(Model):
    """Proposed stored skill. It holds instructions only and cannot carry tools or grants."""

    id: Identifier
    description: Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]
    instructions: Text
    keywords: Annotated[tuple[Keyword, ...], Field(max_length=16)] = ()


class ToolCall(Model):
    id: Annotated[str, Field(min_length=1, max_length=128)]
    name: Identifier
    arguments: dict[str, object]


class Message(Model):
    role: Literal["user", "assistant", "tool"]
    content: str
    thinking: Annotated[str, Field(max_length=65_536)] | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None


class Usage(Model):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: Literal[0] = 0


class ProviderResponse(Model):
    request_id: Annotated[str, Field(min_length=1, max_length=128)]
    content: Annotated[str, Field(max_length=65_536)] = ""
    thinking: Annotated[str, Field(max_length=65_536)] | None = None
    tool_calls: Annotated[tuple[ToolCall, ...], Field(max_length=16)] = ()
    finish_reason: Literal["stop", "tool_calls", "length"]
    usage: Usage


class SendMessage(Model):
    content: Text


class ModelPreference(Model):
    """Operator choice: the profile model, automatic selection, or one explicit model."""

    mode: Literal["profile", "auto", "model"] = "profile"
    model: ModelName | None = None

    @model_validator(mode="after")
    def _explicit_model(self):
        if (self.mode == "model") != (self.model is not None):
            raise ValueError("model is required exactly when mode is 'model'")
        return self


class VoicePreference(Model):
    voice_uri: Annotated[str, Field(min_length=1, max_length=512)] | None = None
    auto_read: bool = False
