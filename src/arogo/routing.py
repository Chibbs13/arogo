"""Deterministic difficulty assessment and local model selection; no inference involved."""

import re
from dataclasses import asdict, dataclass, field

from .errors import ArogoError
from .models import AgentConfig, ModelPreference

LEVELS = ("simple", "moderate", "complex")
MAX_ESCALATIONS = 1
# Escalation causes. tool_denied, output_limit and timeouts stay fatal.
ESCALATE_ON = {
    "provider_protocol": "invalid model output",
    "tool_arguments": "malformed tool arguments",
    "provider_failed": "inference failure",
    "model_not_installed": "model became unavailable",
}

CODE_BLOCK = re.compile(r"```|^(?: {4}|\t)\S|[;{}]\s*$", re.MULTILINE)
CODING = re.compile(
    r"\b(code|coding|program|function|class|bug|debug|refactor|compile|stack ?trace|regex|sql|"
    r"python|javascript|typescript|rust|java|c\+\+|api|unit tests?)\b",
    re.IGNORECASE,
)
PROOF = re.compile(
    r"\b(prove|proof|derive|derivation|theorem|lemma|integral|derivative|eigen\w*|"
    r"probability|optimi[sz]e)\b",
    re.IGNORECASE,
)
EQUATION = re.compile(r"[a-z]\s*[\^=]\s*[\w(]|[∫∑√≤≥≠]", re.IGNORECASE)
PLANNING = re.compile(
    r"\b(plan|design|architect\w*|compare|analy[sz]e|evaluate|trade-?offs?|strategy|"
    r"investigate|diagnose)\b",
    re.IGNORECASE,
)
SEQUENCE = re.compile(r"\b(then|after that|finally|step by step|afterwards)\b", re.IGNORECASE)
ENUMERATED = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+\S", re.MULTILINE)


@dataclass(frozen=True)
class Assessment:
    difficulty: str
    score: int
    signals: tuple[str, ...]
    needs_tools: bool
    domain: str | None
    estimated_input_tokens: int
    # Per-model input estimates for the context-fit check (calibration is model-specific).
    estimates: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ModelProfile:
    """One local model. Each group states where its values came from."""

    provider: str
    model: str
    available: bool
    unavailable_reason: str | None = None
    # Verified from provider metadata.
    context_tokens: int = 0
    tools: bool = False
    thinking: bool = False
    parameters: str | None = None
    quantization: str | None = None
    family: str | None = None
    size_bytes: int | None = None
    # Configured by the operator, otherwise inferred from metadata.
    tier: str = "moderate"
    tier_source: str = "inferred"
    domains: tuple[str, ...] = ()
    memory_estimate_bytes: int | None = None


@dataclass
class Selection:
    mode: str
    model: str
    reason: str
    difficulty: str
    signals: tuple[str, ...]
    estimated_input_tokens: int
    rejected: dict[str, str] = field(default_factory=dict)
    escalations: list[dict] = field(default_factory=list)

    def record(self) -> dict:
        return asdict(self)


def assess(
    agent: AgentConfig,
    message: str,
    schemas: tuple[dict, ...],
    estimate: int,
    context: int,
    estimates: dict | None = None,
) -> Assessment:
    """Explainable additive score over structural, content and agent signals."""
    signals: list[tuple[int, str]] = []
    domain = None
    if CODE_BLOCK.search(message):
        signals.append((2, "contains code"))
        domain = "code"
    elif CODING.search(message):
        signals.append((1, "coding request"))
        domain = "code"
    if PROOF.search(message):
        signals.append((2, "proof or advanced mathematics"))
        domain = domain or "math"
    elif EQUATION.search(message):
        signals.append((1, "equation"))
        domain = domain or "math"
    parts = max(len(ENUMERATED.findall(message)), message.count("?")) + len(
        SEQUENCE.findall(message)
    )
    if parts >= 3:
        signals.append((2, f"{parts} requested parts or steps"))
    elif parts == 2:
        signals.append((1, "two requested parts or steps"))
    if PLANNING.search(message):
        signals.append((1, "planning or analysis"))
    if schemas:
        signals.append((1, "tool-assisted agent"))
        if any("$defs" in s["parameters"] or _nested(s["parameters"]) for s in schemas):
            signals.append((1, "structured tool arguments"))
    if context and estimate > context // 2:
        signals.append((1, "large context"))
    if len(message) > 1_500:
        signals.append((1, "long request"))
    score = sum(points for points, _ in signals)
    level = 0 if score <= 1 else 1 if score <= 3 else 2
    reasons = [f"{reason} (+{points})" for points, reason in signals]
    floor = LEVELS.index(agent.min_difficulty)
    if floor > level:
        level = floor
        reasons.append(f"agent minimum {agent.min_difficulty}")
    return Assessment(
        LEVELS[level], score, tuple(reasons), bool(schemas), domain, estimate, estimates or {}
    )


def _nested(schema: dict) -> bool:
    return any(p.get("type") == "object" for p in schema.get("properties", {}).values())


def eligible(
    agent: AgentConfig,
    assessment: Assessment,
    profiles: list[ModelProfile],
    output_reserve: int,
    memory_budget: int | None,
) -> tuple[list[ModelProfile], dict[str, str]]:
    """Hard requirements only: availability, restriction, tools, context and memory."""
    keep, rejected = [], {}
    for p in profiles:
        if not p.available:
            rejected[p.model] = f"unavailable ({p.unavailable_reason})"
        elif agent.allowed_models and p.model not in agent.allowed_models:
            rejected[p.model] = "not allowed by agent profile"
        elif assessment.needs_tools and not p.tools:
            rejected[p.model] = "no verified tool support"
        elif (
            assessment.estimates.get(p.model, assessment.estimated_input_tokens) + output_reserve
            > p.context_tokens
        ):
            rejected[p.model] = "insufficient context capacity"
        elif memory_budget and p.memory_estimate_bytes and p.memory_estimate_bytes > memory_budget:
            rejected[p.model] = "estimated memory exceeds the resource limit"
        else:
            keep.append(p)
    return keep, rejected


def _rank(p: ModelProfile, assessment: Assessment) -> tuple:
    # Prefer a matching specialty, then thinking for complex work, then the smallest footprint.
    return (
        assessment.domain is not None and assessment.domain not in p.domains,
        assessment.difficulty == "complex" and not p.thinking,
        p.size_bytes if p.size_bytes is not None else float("inf"),
        p.model,
    )


def select(
    agent: AgentConfig,
    preference: ModelPreference,
    assessment: Assessment,
    profiles: list[ModelProfile],
    output_reserve: int,
    memory_budget: int | None,
) -> Selection:
    base = {
        "difficulty": assessment.difficulty,
        "signals": assessment.signals,
        "estimated_input_tokens": assessment.estimated_input_tokens,
    }
    if preference.mode == "profile":
        return Selection(
            "profile", agent.model, "Profile model; automatic selection is off.", **base
        )
    if preference.mode == "model":
        keep, rejected = eligible(agent, assessment, profiles, output_reserve, None)
        if preference.model not in {p.model for p in keep}:
            reason = rejected.get(preference.model, "not offered by this agent's provider")
            raise ArogoError(
                "model_unavailable",
                f"Your selected model cannot run this request: {reason}. Choose another.",
                409,
            )
        return Selection("model", preference.model, "Explicit user selection.", **base)
    keep, rejected = eligible(agent, assessment, profiles, output_reserve, memory_budget)
    if not keep:
        raise ArogoError(
            "no_compatible_model", "No installed local model meets this request's needs.", 409
        )
    need = LEVELS.index(assessment.difficulty)
    suitable = [p for p in keep if LEVELS.index(p.tier) >= need]
    note = ""
    if not suitable:
        best = max(LEVELS.index(p.tier) for p in keep)
        suitable = [p for p in keep if LEVELS.index(p.tier) == best]
        note = f" No model is rated {assessment.difficulty}; using the highest rating available."
    chosen = min(suitable, key=lambda p: _rank(p, assessment))
    if len(keep) == 1:
        reason = f"Only compatible local model (tier {chosen.tier}, {chosen.tier_source})."
    else:
        reason = (
            f"Smallest suitable model for {assessment.difficulty} work "
            f"(tier {chosen.tier}, {chosen.tier_source})."
        )
    return Selection("auto", chosen.model, reason + note, rejected=rejected, **base)


def escalate(
    selection: Selection,
    code: str,
    assessment: Assessment,
    profiles: list[ModelProfile],
    agent: AgentConfig,
    output_reserve: int,
    memory_budget: int | None,
    capacity: bool = False,
) -> str | None:
    """Pick one stronger (or larger-context) model after an identifiable model failure."""
    if selection.mode != "auto" or len(selection.escalations) >= MAX_ESCALATIONS:
        return None
    cause = "insufficient context capacity" if capacity else ESCALATE_ON.get(code)
    if cause is None:
        return None
    keep, _ = eligible(agent, assessment, profiles, output_reserve, memory_budget)
    tried = {selection.model, *(e["from"] for e in selection.escalations)}
    current = next((p for p in profiles if p.model == selection.model), None)
    if current is None:
        return None
    if capacity:
        better = [p for p in keep if p.context_tokens > current.context_tokens]
    elif code in {"provider_failed", "model_not_installed"}:
        better = [p for p in keep if p.model not in tried]
    else:
        better = [
            p
            for p in keep
            if p.model not in tried
            and (LEVELS.index(p.tier), p.size_bytes or 0)
            > (LEVELS.index(current.tier), current.size_bytes or 0)
        ]
    if not better:
        return None
    target = min(better, key=lambda p: (LEVELS.index(p.tier), p.size_bytes or 0, p.model))
    selection.escalations.append({"from": selection.model, "to": target.model, "cause": cause})
    selection.model = target.model
    return target.model
