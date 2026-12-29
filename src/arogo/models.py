import re
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_serializer,
    model_validator,
)

from .money import USD

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
ModelName = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")]
Text = Annotated[str, Field(min_length=1, max_length=16_384, pattern=r"\S")]
# A bare ID names a host-configured skill; ID@revision pins an operator-approved stored revision.
SkillRef = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}(@[1-9][0-9]{0,5})?$")]
Keyword = Annotated[str, Field(max_length=64, pattern=r"^[a-z0-9]+( [a-z0-9]+){0,3}$")]


def explicit_true(value):
    if value is not True:
        raise ValueError("Explicit true approval is required")
    return value


ApprovalTrue = Annotated[Literal[True], BeforeValidator(explicit_true)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Limits(Model):
    """Per-run budget. Tokens and wall-clock time are the real bounds; step and tool-call
    counts are safety backstops. The operator can stop any run. Spending stays $0 unless
    separately authorized."""

    max_steps: int = Field(default=20, ge=1, le=100)
    max_tool_calls: int = Field(default=20, ge=0, le=100)
    max_total_tokens: int = Field(default=262_144, ge=1, le=1_000_000)
    max_output_tokens: int = Field(default=8_192, ge=1, le=32_768)
    max_context_bytes: int = Field(default=131_072, ge=1, le=1_000_000)
    max_tool_output_bytes: int = Field(default=16_384, ge=1, le=65_536)
    timeout_seconds: float = Field(default=600.0, gt=0, le=3_600, allow_inf_nan=False)
    max_cost_usd: USD = 0


class ToolGrant(Model):
    tool: Identifier
    digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    resources: Annotated[
        dict[Identifier, Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]], Field(max_length=16)
    ] = Field(default_factory=dict)
    justification: Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]


class Verification(Model):
    """Operator-defined check the engine runs in isolation after a reply changed files."""

    workspace: Identifier
    command: Annotated[str, Field(min_length=1, max_length=1_000, pattern=r"\S")]


# The provider and model of an agent whose operator has not chosen one. Nothing answers to it.
NOT_CHOSEN = "none"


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
    tool_grants: Annotated[tuple[ToolGrant, ...], Field(max_length=32)] = ()
    verification: Verification | None = None

    @model_serializer(mode="wrap")
    def _serialized(self, handler):
        data = handler(self)
        # Omitted defaults keep existing profiles and their digests unchanged.
        if not self.tool_grants:
            data.pop("tool_grants", None)
        if self.verification is None:
            data.pop("verification", None)
        return data

    @model_validator(mode="after")
    def _grants(self):
        names = [grant.tool for grant in self.tool_grants]
        if len(names) != len(set(names)) or any(name not in self.allowed_tools for name in names):
            raise ValueError("Tool grants must be unique and belong to allowed_tools")
        if self.verification and "execution_run" not in self.allowed_tools:
            raise ValueError("Verification runs through the agent's own execution_run grant")
        return self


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
    provider_state: dict[str, object] | None = None

    @model_serializer(mode="wrap")
    def _serialized(self, handler):
        data = handler(self)
        if self.provider_state is None:
            data.pop("provider_state", None)
        return data


class Usage(Model):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    # Legacy free providers report zero; cloud tokens remain unpriced here.
    # Only Billing prices them into the durable usage ledger.
    cost_usd: Literal[0] | None = 0
    cache_read_input_tokens: int = Field(default=0, ge=0)
    cache_write_5m_input_tokens: int = Field(default=0, ge=0)
    cache_write_1h_input_tokens: int = Field(default=0, ge=0)
    cache_write_30m_input_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _categories(self):
        if (
            self.cache_read_input_tokens
            + self.cache_write_5m_input_tokens
            + self.cache_write_1h_input_tokens
            + self.cache_write_30m_input_tokens
            > self.input_tokens
            or self.reasoning_tokens > self.output_tokens
        ):
            raise ValueError("Usage categories exceed their total")
        return self


class ProviderResponse(Model):
    request_id: Annotated[str, Field(min_length=1, max_length=128)]
    content: Annotated[str, Field(max_length=65_536)] = ""
    thinking: Annotated[str, Field(max_length=65_536)] | None = None
    tool_calls: Annotated[tuple[ToolCall, ...], Field(max_length=16)] = ()
    finish_reason: Literal["stop", "tool_calls", "length"]
    usage: Usage
    provider_state: dict[str, object] | None = None


class SendMessage(Model):
    content: Text


class SkillChoice(Model):
    skill_id: Identifier
    revision: int = Field(ge=1, le=999_999)


class ProfileUpdate(Model):
    """Operator edit of an agent's instructions, run budget and verification check.
    Identity, model, tools, skills and spending change only through their own flows."""

    purpose: Text
    personality: Text
    instructions: Text
    limits: Limits
    verification: Verification | None = None


class ModelPreference(Model):
    """Operator choice: the profile model, automatic selection, or one explicit model."""

    mode: Literal["profile", "auto", "model"] = "profile"
    model: ModelName | None = None
    provider: Literal["openai", "anthropic", "claude", "codex"] | None = None

    @model_serializer(mode="wrap")
    def _serialized(self, handler):
        data = handler(self)
        if self.provider is None:
            data.pop("provider", None)
        return data

    @model_validator(mode="after")
    def _explicit_model(self):
        if (self.mode == "model") != (self.model is not None):
            raise ValueError("model is required exactly when mode is 'model'")
        if self.provider is not None and self.mode != "model":
            raise ValueError("Cloud providers require explicit model selection")
        return self


class BudgetApproval(Model):
    limit_usd: USD
    expected_revision: int = Field(ge=0)
    approve: ApprovalTrue


class CloudApproval(Model):
    provider: Literal["openai", "anthropic"]
    model: ModelName
    run_limit_usd: USD
    profile_digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    offer_digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    approve: ApprovalTrue
    share_context: ApprovalTrue


class SubscriptionApproval(Model):
    """Consent to send one agent's exact configuration and context to a subscription."""

    provider: Literal["claude", "codex"]
    model: ModelName
    profile_digest: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    approve: ApprovalTrue
    share_context: ApprovalTrue


class ApiKey(Model):
    key: Annotated[SecretStr, Field(min_length=20, max_length=512)]

    @field_validator("key")
    @classmethod
    def _printable(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[\x21-\x7e]+", value.get_secret_value()):
            raise ValueError("Paste the key alone, without spaces")
        return value


class SignInCode(Model):
    code: Annotated[str, Field(pattern=r"^[\x21-\x7e]{1,1024}$")]


class VoicePreference(Model):
    voice_uri: Annotated[str, Field(min_length=1, max_length=512)] | None = None
    auto_read: bool = False
