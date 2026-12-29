import asyncio
import hashlib
import json
import time
from dataclasses import replace

from .billing import Billing
from .errors import ArogoError, provider_not_chosen
from .models import (
    NOT_CHOSEN,
    AgentConfig,
    Message,
    ProviderResponse,
    SendMessage,
    Skill,
    ToolCall,
)
from .providers import Provider, Request
from .routing import assess, escalate, select
from .runs import VERIFY
from .skills import active, split_ref
from .store import Store
from .streaming import queued
from .tools import ToolRegistry

# Providers that run outside this computer; everything else is local or a test stand-in.
OUTSIDE = {"openai", "anthropic", "claude", "codex"}


class Engine:
    def __init__(
        self,
        store: Store,
        providers: dict[str, Provider],
        tools: ToolRegistry,
        skills: dict[str, Skill] | None = None,
    ):
        self.store = store
        self.providers = providers
        self.tools = tools
        self.tools.store = store
        self.skills = dict(skills or {})
        self.billing = Billing(
            store, self.providers, self.skills, lambda agent: self.tools.schemas(agent)
        )

    async def send(
        self, agent_id: str, content: str, learned_from: str | None = None, **link
    ) -> dict:
        self.tools.store = self.store
        content = SendMessage(content=content).content
        agent = self.store.agent(agent_id)
        run_id = self.store.start(agent_id, content, learned_from, **link)
        try:
            async with asyncio.timeout(agent.limits.timeout_seconds) as deadline:
                text = await self._loop(agent, run_id, content, deadline)
        except asyncio.CancelledError:
            self.store.finish(
                run_id,
                "cancelled",
                ArogoError("cancelled", "Request cancelled; no automatic retry."),
            )
            raise
        except Exception as exc:
            if isinstance(exc, ArogoError):
                error = exc
            elif isinstance(exc, TimeoutError):
                error = ArogoError(
                    "execution_timeout",
                    f"This reply reached its limit of {agent.limits.timeout_seconds:g} seconds and "
                    "was stopped; nothing was retried. Ask for less, or raise \u201cTime limit per "
                    "reply\u201d in this agent\u2019s settings.",
                    504,
                )
            else:
                error = ArogoError(
                    "execution_failed",
                    "Execution failed; inspect the run and local configuration.",
                    500,
                )
            error.run_id = run_id
            self.store.finish(run_id, "failed", error)
            raise error from exc
        self.store.finish(run_id, "succeeded")
        return {"run_id": run_id, "response": text, "run": self.store.run(run_id)}

    def provider(self, agent: AgentConfig, provider_id: str | None = None) -> Provider:
        provider = self.providers.get(provider_id or agent.provider)
        if provider is None and (provider_id or agent.provider) == NOT_CHOSEN:
            raise provider_not_chosen()
        if provider is None and (provider_id or agent.provider) in OUTSIDE:
            raise ArogoError(
                "provider_not_set_up",
                f"{agent.name}'s provider is not set up here any more. Set it up again under "
                "Providers, or choose another model under About.",
                503,
            )
        if provider is None:
            raise ArogoError(
                "provider_unavailable",
                "Configured provider is not enabled; install an approved adapter.",
                503,
            )
        return provider

    def validate_agent(
        self,
        agent: AgentConfig,
        model: str | None = None,
        provider_id: str | None = None,
        *,
        proposed: bool = False,
    ) -> tuple[Provider, tuple[dict, ...]]:
        """Shared capability validation for execution and profile proposals. A `proposed` agent
        cannot have the operator's consent yet; it is checked before anything is sent."""
        provider = self.provider(agent, provider_id)
        capabilities = provider.model_capabilities(model or agent.model)
        if proposed and capabilities.cost in {"paid", "subscription"}:
            pass
        elif capabilities.cost == "paid":
            self.billing.check(agent, provider_id or agent.provider, model or agent.model)
        elif capabilities.cost == "subscription":
            self.billing.check_subscription(
                agent, provider_id or agent.provider, model or agent.model
            )
        elif capabilities.cost != "free":
            raise ArogoError("spending_disabled", "Paid or unknown-cost providers are disabled.")
        schemas = self.tools.schemas(agent)
        if schemas and not capabilities.supports_tools:
            raise ArogoError(
                "unsupported_tools", "Configured provider does not support assigned tools."
            )
        for ref in agent.skills:
            skill_id, revision = split_ref(ref)
            if revision is not None:
                self.store.approved_skill(skill_id, revision)
            elif ref not in self.skills:
                raise ArogoError("skill_unavailable", "Assign only host-approved runtime skills.")
        return provider, schemas

    @staticmethod
    def _conservative(provider: Provider, request: Request) -> int:
        tokens = provider.count_input_tokens(request)
        if type(tokens) is not int or tokens < 0:
            raise ArogoError(
                "provider_protocol", "Provider returned invalid input token accounting.", 502
            )
        return tokens

    def _estimate(
        self, agent: AgentConfig, run_id: str, provider: Provider, request: Request, ids: list
    ) -> tuple[int, dict]:
        """Input-token upper bound for `request`, calibrated when a measured base exists.

        Base: the latest call with the same model build, instructions (including activated
        skills) and tool schemas, whose context is an exact prefix of this one. Its measured
        prompt size plus the conservative byte bound of the messages added since stays an
        upper bound; dropping earlier runs' thinking only shrinks the real prompt. Otherwise
        the conservative formula is used unchanged. No inference or tokenizer is involved.

        The base call's own response, when it is the first added message, is bounded by
        that call's measured output instead of its bytes: the model produced exactly those
        tokens. Re-rendering by the chat template can differ, so 25% plus fixed headroom
        is added, and anything the host attached (verification calls, provider state) is
        still counted in bytes. The byte bound remains the ceiling.
        """
        conservative = self._conservative(provider, request)
        revision = provider.model_capabilities(request.model).prompt_revision
        if not ids:
            return conservative, {"basis": "conservative"}
        # The context range is recorded for every call, so the history can say which
        # earlier messages a reply left out; only calibrating providers get a prompt key.
        sent = {"first": ids[0], "last": ids[-1], "count": len(ids), "basis": "conservative"}
        if revision is None:
            return conservative, sent
        shape = json.dumps(
            [request.model, revision, request.instructions, request.tools], sort_keys=True
        )
        prompt = {
            "key": hashlib.sha256(shape.encode()).hexdigest(),
            "first": ids[0],
            "last": ids[-1],
            "count": len(ids),
            "basis": "conservative",
        }
        base = self.store.calibration_base(agent.id, run_id, prompt["key"])
        if (
            base is None
            or base["first"] != ids[0]
            or sum(1 for message_id in ids if message_id <= base["last"]) != base["count"]
        ):
            return conservative, prompt
        added = [m for i, m in zip(ids, request.messages, strict=True) if i > base["last"]]

        def size(messages):
            if not messages:
                return 0
            return len(Request(request.model, "", tuple(messages), (), 0).context_bytes()) + (
                128 * len(messages)
            )

        # Only a real measurement counts: a zero output count for a response is none.
        response = (
            added[0]
            if base["latest"] and added[0].role == "assistant" and base["output_tokens"] > 0
            else None
        )
        rest = added[1:] if response else added
        calibrated = base["input_tokens"] + size(rest)
        if response:
            own = [c for c in response.tool_calls if not c.id.startswith(VERIFY)]
            host = [c for c in response.tool_calls if c.id.startswith(VERIFY)]
            measured = (
                base["output_tokens"] * 5 // 4
                + 128
                + 64 * len(own)
                + sum(len(c.model_dump_json().encode()) for c in host)
                + (
                    len(json.dumps(response.provider_state).encode())
                    if response.provider_state
                    else 0
                )
            )
            calibrated += min(size([response]), measured)
        if calibrated >= conservative:
            return conservative, prompt
        return calibrated, prompt | {"basis": "calibrated"}

    async def _loop(
        self, agent: AgentConfig, run_id: str, content: str, deadline: asyncio.Timeout
    ) -> str:
        preference = self.store.model_preference(agent.id)
        provider_id = preference.provider or agent.provider
        provider = self.provider(agent, provider_id)
        routing_agent = (
            agent
            if not preference.provider
            else agent.model_copy(
                update={"provider": provider_id, "model": preference.model, "allowed_models": ()}
            )
        )
        schemas = self.tools.schemas(agent)
        instructions = f"{agent.name}\n{agent.purpose}\n{agent.personality}\n{agent.instructions}"
        # Host skills load as before. Stored revisions load only when this message activates them.
        # Skill text never changes tool schemas, which come solely from authorized grants.
        loaded = []
        for ref in agent.skills:
            skill_id, revision = split_ref(ref)
            if revision is None:
                if ref not in self.skills:
                    raise ArogoError(
                        "skill_unavailable", "Assign only host-approved runtime skills."
                    )
                text = self.skills[ref].instructions
            else:
                draft = self.store.approved_skill(skill_id, revision)
                if not active(draft, content):
                    continue
                text = draft.instructions
            loaded.append(ref)
            instructions += f"\nApproved skill {ref}:\n{text}"
        if loaded:
            self.store.record_run_skills(run_id, loaded)

        limits = agent.limits
        first = Request(
            model=routing_agent.model,
            instructions=instructions,
            messages=(),
            tools=schemas,
            max_output_tokens=limits.max_output_tokens,
        )

        def context(request: Request, context_tokens: int, used: int):
            """History that fits: earlier runs are left out, oldest first, until the request
            fits the byte limit and the conservative input bound leaves the full output
            budget (at most half the window) within the model window and the run budget."""
            window = min(context_tokens, limits.max_total_tokens - used)
            reserve = min(limits.max_output_tokens, context_tokens // 2)

            def fits(messages):
                candidate = replace(request, messages=tuple(messages))
                return (
                    len(candidate.context_bytes()) <= limits.max_context_bytes
                    and self._conservative(provider, candidate) + reserve <= window
                )

            rows = self.store.context_rows(agent.id, run_id, fits)
            ids = [message_id for message_id, _ in rows]
            return replace(request, messages=tuple(message for _, message in rows)), ids

        first, ids = context(
            first, provider.model_capabilities(routing_agent.model).context_tokens, 0
        )
        # Deterministic selection once per run, from the registry discovered at startup.
        profiles = provider.profiles(provider_id)
        budget = getattr(provider, "memory_budget", None)
        reserve = min(limits.max_output_tokens, 1_024)
        # Each candidate gets its own estimate: a measurement on one model bounds only it.
        estimates = {
            p.model: self._estimate(agent, run_id, provider, replace(first, model=p.model), ids)[0]
            for p in profiles
            if p.available
        }
        assessment = assess(
            agent,
            content,
            schemas,
            estimates.get(routing_agent.model, self._conservative(provider, first)),
            max((p.context_tokens for p in profiles if p.available), default=0),
            estimates,
        )
        selection = select(routing_agent, preference, assessment, profiles, reserve, budget)
        selection.estimated_input_tokens = estimates.get(
            selection.model, selection.estimated_input_tokens
        )
        self.store.record_selection(run_id, selection.record() | {"provider": provider_id})
        provider, schemas = self.validate_agent(agent, selection.model, provider_id)
        capabilities = provider.model_capabilities(selection.model)

        def escalated(code: str, capacity: bool = False) -> bool:
            # Bounded and automatic-mode only. Completed tool calls stay in context, unreplayed.
            nonlocal capabilities
            target = escalate(
                selection, code, assessment, profiles, agent, reserve, budget, capacity
            )
            if target is None:
                return False
            self.validate_agent(agent, target)  # Same capability checks as the first model.
            self.store.record_selection(run_id, selection.record() | {"provider": provider_id})
            capabilities = provider.model_capabilities(target)
            return True

        used_tokens = 0
        tool_calls = 0
        verifications = 0
        seen_call_ids: set[str] = set()
        for step in range(limits.max_steps):
            request, ids = context(
                replace(first, model=selection.model), capabilities.context_tokens, used_tokens
            )
            if len(request.context_bytes()) > limits.max_context_bytes:
                raise ArogoError(
                    "context_limit",
                    "This reply's own messages and tool results exceed the context limit.",
                )
            input_tokens, prompt = self._estimate(agent, run_id, provider, request, ids)
            budget = limits.max_total_tokens - used_tokens - input_tokens
            remaining = min(
                budget,
                capabilities.context_tokens - input_tokens,
                limits.max_output_tokens,
            )
            if remaining <= 0:
                if capabilities.context_tokens - input_tokens <= 0 and escalated("", True):
                    continue
                raise ArogoError("token_limit", "Token budget exhausted; shorten the conversation.")
            if capabilities.cost == "paid":
                remaining = min(
                    remaining, self.billing.offer(provider_id, selection.model).max_output_tokens
                )
            request = replace(request, max_output_tokens=remaining)
            # The setting behind this limit, as the interface names it; otherwise it is the model's.
            setting = {
                budget: "Total tokens per reply",
                limits.max_output_tokens: "Output tokens per model call",
            }.get(remaining)
            advice = " Ask for less" + (
                f", or raise \u201c{setting}\u201d in this agent\u2019s settings."
                if setting
                else "."
            )
            try:
                # Model request and output validation only: no tool has run in this block.
                async with queued(provider, deadline):
                    response = await self._complete(
                        agent, run_id, step, provider_id, provider, request, input_tokens, prompt
                    )
                used_tokens += response.usage.input_tokens + response.usage.output_tokens
                if response.usage.output_tokens > remaining:
                    raise ArogoError(
                        "token_limit",
                        f"This reply used {response.usage.output_tokens:,} output tokens, over the "
                        f"{remaining:,} it was allowed. It was discarded and nothing was retried."
                        + advice,
                    )
                if (
                    response.usage.input_tokens > input_tokens
                    or used_tokens > limits.max_total_tokens
                ):
                    raise ArogoError(
                        "token_limit", "Provider exceeded its declared token bound; run stopped."
                    )
                if response.finish_reason == "length":
                    raise ArogoError(
                        "output_limit",
                        f"The model reached its limit of {remaining:,} output tokens before "
                        "finishing. The incomplete reply was discarded and nothing was retried.",
                    )
                if (
                    len(response.content.encode())
                    + len((response.thinking or "").encode())
                    + sum(len(c.model_dump_json().encode()) for c in response.tool_calls)
                    + (
                        len(json.dumps(response.provider_state).encode())
                        if response.provider_state
                        else 0
                    )
                    > limits.max_context_bytes
                ):
                    raise ArogoError(
                        "provider_protocol", "Provider response exceeds the byte limit.", 502
                    )
                if response.finish_reason == "stop":
                    if response.tool_calls or not response.content.strip():
                        raise ArogoError(
                            "provider_protocol",
                            "Provider returned an invalid final response.",
                            502,
                        )
                elif not response.tool_calls:
                    raise ArogoError(
                        "provider_protocol", "Provider requested tools without any calls.", 502
                    )

                # Validate the whole batch before any tool executes. Output cannot grant rights.
                if tool_calls + len(response.tool_calls) > limits.max_tool_calls:
                    raise ArogoError(
                        "tool_limit", "Tool call limit reached; run stopped before execution."
                    )
                validated = []
                for call in response.tool_calls:
                    if call.id in seen_call_ids:
                        raise ArogoError(
                            "duplicate_tool_call",
                            "Repeated tool call ID; inspect before retrying.",
                        )
                    if call.id.startswith(VERIFY):  # Model output cannot pose as evidence.
                        raise ArogoError(
                            "provider_protocol", "Tool call ID uses a reserved prefix.", 502
                        )
                    seen_call_ids.add(call.id)
                    try:
                        self.tools.validate(agent, call)
                        validated.append((call, None))
                    except ArogoError as exc:
                        self.store.receipt(
                            run_id, call.id, call.name, "denied", exc.message, call.arguments
                        )
                        # Malformed arguments for an authorized tool ran nothing: the model
                        # sees the error and may correct the call. Unauthorized calls end the run.
                        if exc.code != "tool_arguments":
                            raise
                        validated.append((call, exc))
                if any(invalid for _, invalid in validated) and escalated("tool_arguments"):
                    continue  # A larger model retries the step; nothing executed.
            except ArogoError as exc:
                if escalated(exc.code):
                    continue
                if exc.code == "output_limit":
                    exc.message += advice
                raise
            if response.finish_reason == "stop":
                check = agent.verification
                found = self.store.run(run_id)["evidence"] if check else None
                if (
                    found
                    and verifications < 3
                    and found["changed_files"]
                    and not (found["verification"] and found["verification"]["current"])
                ):  # Files changed since the last check (or none ran yet).
                    # Deterministic verification: the operator's command, run through the
                    # gateway with the agent's own execution grant. A pass ends the reply;
                    # a failure goes back to the model. Never counted as a model tool call.
                    verifications += 1
                    call = ToolCall(
                        id=f"{VERIFY}{verifications}",
                        name="execution_run",
                        arguments={
                            "workspace": check.workspace,
                            "kind": "terminal",
                            "program": check.command,
                            "seconds": 30,
                        },
                    )
                    self.store.append(
                        agent.id,
                        run_id,
                        Message(
                            role="assistant",
                            content=response.content,
                            tool_calls=(call,),
                            thinking=response.thinking,
                            provider_state=response.provider_state,
                        ),
                    )
                    try:
                        result = await self.tools.invoke(
                            agent, run_id, call, limits.max_tool_output_bytes
                        )
                    except ArogoError as exc:
                        # The check runs on a staged copy and never writes the workspace, so
                        # a check that cannot run ends the reply; the evidence says so.
                        result = json.dumps({"error": {"code": exc.code, "message": exc.message}})
                    self.store.append(
                        agent.id,
                        run_id,
                        Message(role="tool", content=result, tool_call_id=call.id),
                    )
                    checked = self.store.run(run_id)["evidence"]["verification"]
                    if checked["passed"] or checked["return_code"] is None:
                        return response.content  # Passed, or could not run: evidence shows it.
                    continue
                self.store.append(
                    agent.id,
                    run_id,
                    Message(
                        role="assistant",
                        content=response.content,
                        thinking=response.thinking,
                        provider_state=response.provider_state,
                    ),
                )
                return response.content
            self.store.append(
                agent.id,
                run_id,
                Message(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls,
                    thinking=response.thinking,
                    provider_state=response.provider_state,
                ),
            )
            for call, invalid in validated:
                tool_calls += 1
                try:
                    if invalid:
                        raise invalid
                    result = await self.tools.invoke(
                        agent, run_id, call, limits.max_tool_output_bytes
                    )
                except ArogoError as exc:
                    if not (invalid or (exc.recoverable and exc.no_effect)):
                        raise
                    result = json.dumps(
                        {"error": {"code": exc.code, "message": exc.message}, "untrusted": True}
                    )
                self.store.append(
                    agent.id, run_id, Message(role="tool", content=result, tool_call_id=call.id)
                )
        raise ArogoError(
            "step_limit", "Maximum provider steps reached; run stopped without a final answer."
        )

    async def _complete(
        self, agent, run_id, step, provider_id, provider, request, estimate, prompt
    ):
        attempt = None
        started = time.monotonic()
        cost = provider.model_capabilities(request.model).cost
        if cost != "free":
            reserve = self.billing.reserve if cost == "paid" else self.billing.reserve_subscription
            attempt = reserve(
                agent, run_id, step, provider_id, request.model, request.max_output_tokens
            )
        try:
            try:
                response = await provider.complete(request)
                if not isinstance(response, ProviderResponse):
                    raise ValueError("Expected normalized ProviderResponse")
            except ArogoError as exc:
                if attempt and exc.metered is not None:
                    self.billing.settle(
                        attempt,
                        exc.metered,
                        estimate,
                        round((time.monotonic() - started) * 1000),
                        prompt,
                    )
                raise
            except Exception as exc:
                raise ArogoError(
                    "provider_failed",
                    "Provider failed; check adapter, availability and credentials.",
                    502,
                ) from exc
            duration = round((time.monotonic() - started) * 1000)
            if attempt:
                self.billing.settle(attempt, response, estimate, duration, prompt)
            else:
                self.store.record_usage(
                    run_id, provider_id, request.model, response, estimate, duration, prompt
                )
            return response
        finally:
            if attempt:
                self.billing.uncertain(attempt)
