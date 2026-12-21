import asyncio
import time
from dataclasses import replace

from .errors import ArogoError
from .models import AgentConfig, Message, ProviderResponse, SendMessage, Skill
from .providers import Provider, Request
from .routing import assess, escalate, select
from .skills import active, split_ref
from .store import Store
from .tools import ToolRegistry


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
        self.skills = dict(skills or {})

    async def send(self, agent_id: str, content: str) -> dict:
        content = SendMessage(content=content).content
        agent = self.store.agent(agent_id)
        run_id = self.store.start(agent_id, content)
        try:
            async with asyncio.timeout(agent.limits.timeout_seconds):
                text = await self._loop(agent, run_id, content)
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
                    "execution_timeout", "Run timed out; inspect it before retrying.", 504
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

    def provider(self, agent: AgentConfig) -> Provider:
        provider = self.providers.get(agent.provider)
        if provider is None:
            raise ArogoError(
                "provider_unavailable",
                "Configured provider is not enabled; install an approved adapter.",
                503,
            )
        return provider

    def validate_agent(
        self, agent: AgentConfig, model: str | None = None
    ) -> tuple[Provider, tuple[dict, ...]]:
        """Shared capability validation for execution and profile proposals."""
        provider = self.provider(agent)
        capabilities = provider.model_capabilities(model or agent.model)
        if capabilities.cost != "free":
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

    async def _loop(self, agent: AgentConfig, run_id: str, content: str) -> str:
        provider = self.provider(agent)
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
            model=agent.model,
            instructions=instructions,
            messages=self.store.context(agent.id, run_id, limits.max_context_bytes),
            tools=schemas,
            max_output_tokens=limits.max_output_tokens,
        )
        # Deterministic selection once per run, from the registry discovered at startup.
        profiles = provider.profiles(agent.provider)
        budget = getattr(provider, "memory_budget", None)
        reserve = min(limits.max_output_tokens, 1_024)
        assessment = assess(
            agent,
            content,
            schemas,
            provider.count_input_tokens(first),
            max((p.context_tokens for p in profiles if p.available), default=0),
        )
        selection = select(
            agent, self.store.model_preference(agent.id), assessment, profiles, reserve, budget
        )
        self.store.record_selection(run_id, selection.record())
        provider, schemas = self.validate_agent(agent, selection.model)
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
            self.store.record_selection(run_id, selection.record())
            capabilities = provider.model_capabilities(target)
            return True

        used_tokens = 0
        tool_calls = 0
        seen_call_ids: set[str] = set()
        for step in range(limits.max_steps):
            request = replace(first, model=selection.model)
            if step:
                messages = self.store.context(agent.id, run_id, limits.max_context_bytes)
                request = replace(request, messages=messages)
            if len(request.context_bytes()) > limits.max_context_bytes:
                raise ArogoError(
                    "context_limit",
                    "Conversation is full; start a new conversation for this agent.",
                )
            input_tokens = provider.count_input_tokens(request)
            if type(input_tokens) is not int or input_tokens < 0:
                raise ArogoError(
                    "provider_protocol", "Provider returned invalid input token accounting.", 502
                )
            remaining = min(
                limits.max_total_tokens - used_tokens - input_tokens,
                capabilities.context_tokens - input_tokens,
                limits.max_output_tokens,
            )
            if remaining <= 0:
                if capabilities.context_tokens - input_tokens <= 0 and escalated("", True):
                    continue
                raise ArogoError("token_limit", "Token budget exhausted; shorten the conversation.")
            request = replace(request, max_output_tokens=remaining)
            try:
                # Model request and output validation only: no tool has run in this block.
                started = time.monotonic()
                try:
                    response = await provider.complete(request)
                    if not isinstance(response, ProviderResponse):
                        raise ValueError("Expected normalized ProviderResponse")
                except ArogoError:
                    raise
                except Exception as exc:
                    raise ArogoError(
                        "provider_failed",
                        "Provider failed; check adapter, availability and credentials.",
                        502,
                    ) from exc
                self.store.record_usage(
                    run_id,
                    agent.provider,
                    request.model,
                    response,
                    input_tokens,
                    round((time.monotonic() - started) * 1000),
                )
                used_tokens += response.usage.input_tokens + response.usage.output_tokens
                if (
                    response.usage.input_tokens > input_tokens
                    or response.usage.output_tokens > remaining
                    or used_tokens > limits.max_total_tokens
                ):
                    raise ArogoError(
                        "token_limit", "Provider exceeded its declared token bound; run stopped."
                    )
                if response.finish_reason == "length":
                    raise ArogoError(
                        "output_limit", "Provider reached its output limit; no complete answer."
                    )
                if (
                    len(response.content.encode())
                    + len((response.thinking or "").encode())
                    + sum(len(c.model_dump_json().encode()) for c in response.tool_calls)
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
                    seen_call_ids.add(call.id)
                    try:
                        tool, args = self.tools.validate(agent, call)
                    except ArogoError as exc:
                        self.store.receipt(run_id, call.id, call.name, "denied", exc.message)
                        raise
                    validated.append((call, tool, args))
            except ArogoError as exc:
                if escalated(exc.code):
                    continue
                raise
            if response.finish_reason == "stop":
                self.store.append(
                    agent.id,
                    run_id,
                    Message(role="assistant", content=response.content, thinking=response.thinking),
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
                ),
            )
            for call, tool, args in validated:
                # No await between authorization and execution; operator grants are immutable.
                self.tools.authorized(agent, call.name)
                tool_calls += 1
                self.store.receipt(run_id, call.id, call.name, "running")
                try:
                    result = await self.tools.execute(tool, args, limits.max_tool_output_bytes)
                except BaseException:
                    self.store.receipt(
                        run_id, call.id, call.name, "failed", "Tool did not complete."
                    )
                    raise
                self.store.receipt(run_id, call.id, call.name, "succeeded", result)
                self.store.append(
                    agent.id, run_id, Message(role="tool", content=result, tool_call_id=call.id)
                )
        raise ArogoError(
            "step_limit", "Maximum provider steps reached; run stopped without a final answer."
        )
