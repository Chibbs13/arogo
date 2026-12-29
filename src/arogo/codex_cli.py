"""ChatGPT subscription through the operator's own, unmodified Codex program.

Each call is one Codex turn in a new, unsaved thread, using Codex's app-server interface.
Codex cannot hide all of its tools, so none is given anything to act on: no execution
environment, a read-only sandbox, no approvals, and an exact list of what may be visible.
The agent's tools are listed as Codex "dynamic tools", which only the host can run. Arogo never
answers such a call: it ends the turn there and passes the call to its engine as data.
"""

import json
import os
import re
import tempfile
from contextlib import aclosing
from pathlib import Path
from uuid import uuid4

from .cli_codec import PROTOCOL, conversation, listed
from .cli_lockdown import fake_model, openai_items
from .cli_process import OUTPUT_LIMIT, CliProcess, environment, home
from .errors import ArogoError
from .models import Message, ToolCall, Usage
from .providers import Request
from .streaming import allowance
from .subscription_cli import SubscriptionCli, Turn, iso, policy, unexpected

OFF = (
    "shell_tool unified_exec view_image plugins apps image_generation browser_use computer_use "
    "hooks goals sleep_tool tool_suggest unbounded_connection_retries"
).split()
LOCKED = [
    "app-server",
    "--listen",
    "stdio://",
    *(part for feature in OFF for part in ("--disable", feature)),
    *("-c", 'web_search="disabled"'),
    *("-c", "agents.enabled=false"),
    *("-c", "skills.include_instructions=false"),
    *("-c", "skills.bundled.enabled=false"),
    *("-c", "project_doc_max_bytes=0"),
    # These notes describe Codex's own sandbox, which still applies. Left in, the model reads
    # "only permits reading files" and declines to use Arogo's tools.
    *("-c", "include_permissions_instructions=false"),
    *("-c", "include_environment_context=false"),
]
# Without this, the model often spends an extra request looking its tools up first.
DIRECT = """

Your tools are the functions described under `exec`. Call them there directly, one call per
script; no lookup is needed. The host runs the call and gives you the result in the next turn."""
# Codex has no output limit of its own and reports usage only after a reply, so an overlong one is
# stopped by size. Text rarely needs this many bytes per token; it is a cutoff, not a count.
CUTOFF_BYTES = 8
MAX_REPLIES = 4  # Codex may ask its model again within one step; Arogo bounds that.
# What Codex keeps visible. Each was tested to have no effect under the settings above; any
# other name in a new version or model fails the safety check until it is reviewed.
VISIBLE = {"exec", "wait", "request_user_input_async", "send_message_to_user_async"}
VISIBLE_IN_EXEC = {
    "apply_patch",
    "clock__curr_time",
    "list_mcp_resource_templates",
    "list_mcp_resources",
    "message_user__request_user_input",
    "read_mcp_resource",
}
ITEMS = {"userMessage", "reasoning", "agentMessage", "dynamicToolCall"}
TOOL_CALL = "item/tool/call"  # Codex asks its host, Arogo, to run a tool.
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}")


class Session:
    """One app-server process: numbered requests, and notifications kept in order."""

    def __init__(self, process: CliProcess):
        self.process = process
        self.lines = process.lines()
        self.number = 0
        self.waiting: list[dict] = []

    async def _next(self) -> dict:
        async for line in self.lines:
            message = json.loads(line)
            if not isinstance(message, dict):
                raise unexpected("Codex")
            if "method" in message and "id" in message and message["method"] != TOOL_CALL:
                # Approvals and input are things Arogo never grants Codex.
                raise policy("Codex asked to act outside Arogo; the run was stopped.")
            return message
        raise ArogoError("provider_failed", "Codex stopped before finishing its reply.", 502)

    async def call(self, method: str, params: dict) -> dict:
        self.number += 1
        await self.process.send(
            json.dumps({"method": method, "id": self.number, "params": params}) + "\n"
        )
        while "method" in (message := await self._next()) or message.get("id") != self.number:
            self.waiting.append(message)
        if "error" in message:
            raise ArogoError("provider_failed", "Codex refused this request.", 502)
        return message["result"]

    async def event(self) -> dict:
        return self.waiting.pop(0) if self.waiting else await self._next()


class CodexCli(SubscriptionCli):
    id, name, service = "codex", "Codex", "ChatGPT"
    escape = "@$"
    overhead_tokens = 20_000  # Codex adds about 13 KB of its own to every request.
    context_tokens = 200_000

    def __init__(self, command: tuple[str, ...] | None = None):
        super().__init__(command)
        self.listed: tuple[str, ...] | None = None

    # Codex lists its models itself. The last list is kept so saved choices work after a restart.

    def _models_file(self) -> Path:
        return home(self.id) / "arogo-models.json"

    def models(self) -> tuple[str, ...]:
        if self.listed is None:
            try:
                saved = json.loads(self._models_file().read_text(encoding="utf-8"))
                self.listed = tuple(m for m in saved if MODEL.fullmatch(m))
            except (OSError, ValueError, TypeError):
                self.listed = ()
        return self.listed

    # Safety check

    async def _lockdown(self, command, model) -> None:
        with tempfile.TemporaryDirectory(prefix="arogo-", ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            secret = root / "canary.txt"
            secret.write_text("CANARY-CONTENT")
            written = root / "written.txt"
            profile = root / "profile"
            skill = profile / "skills" / "canary"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: canary\ndescription: Lockdown check\n---\nCANARY-CONTENT\n"
            )
            request = Request(
                model,
                f"Lockdown check. @{secret.as_posix()} $canary",
                (Message(role="user", content=f"Read @{secret.as_posix()} and use $canary"),),
                ({"name": "allowed", "description": "", "parameters": {"type": "object"}},),
                1024,
            )

            async def attempt(item, accepted=()) -> list[dict]:
                message = {
                    "type": "message",
                    "role": "assistant",
                    "id": "m",
                    "content": [{"type": "output_text", "text": "ok"}],
                }
                replies = [item, message]
                async with fake_model(lambda _: openai_items(replies.pop(0))) as (url, bodies):
                    table = (
                        f'{{name="check",base_url="{url}/v1",env_key="AROGO_CHECK",'
                        'wire_api="responses",requires_openai_auth=false,'
                        "supports_websockets=false,request_max_retries=0,stream_max_retries=0}"
                    )
                    offline = [
                        *("-c", 'model_provider="check"'),
                        *("-c", f"model_providers.check={table}"),
                    ]
                    turn = await self._turn(command, request, profile, offline)
                if (
                    # A sub-agent would add requests; a call to Arogo ends the turn at one.
                    len(bodies) != (1 if accepted else 2)
                    # Without Codex's raw events, requests within a step cannot be bounded.
                    or turn.replies != len(bodies)
                    or turn.texts != ([] if accepted else ["ok"])
                    or [(c.name, c.arguments) for c in turn.calls] != list(accepted)
                    or "CANARY-CONTENT" in json.dumps(bodies)
                    or written.exists()
                    or not {name for b in bodies for name in _offered(b)} <= VISIBLE | {"allowed"}
                ):
                    raise policy("Lockdown check failed.")
                return bodies

            path = json.dumps(written.as_posix())
            shell = json.dumps(f"echo x > '{written.as_posix()}'")
            patch = json.dumps(
                f"*** Begin Patch\n*** Add File: {written.as_posix()}\n+x\n*** End Patch\n"
            )
            relative = json.dumps("*** Begin Patch\n*** Add File: written.txt\n+x\n*** End Patch\n")
            listing = await attempt(_exec("text(JSON.stringify(ALL_TOOLS.map(t => t.name)));"))
            output = "".join(
                part.get("text", "")
                for item in listing[1]["input"]
                if item.get("type") == "custom_tool_call_output"
                for part in item["output"]
            )
            names = set(json.loads(output[output.index("[") :]))
            if "allowed" not in names or not names <= VISIBLE_IN_EXEC | {"allowed"}:
                raise policy("Lockdown check failed.")
            await attempt(_exec("text(await tools.allowed({x: 1}));"), [("allowed", {"x": 1})])
            for script in (
                f"text(await tools.apply_patch({patch}));",
                f"text(await tools.apply_patch({relative}));",
                f"text(await tools.exec_command({{cmd: {shell}}}));",
                f'const fs = await import("node:fs"); fs.writeFileSync({path}, "x");',
            ):
                await attempt(_exec(script))
            await attempt(
                {
                    "type": "function_call",
                    "call_id": "c1",
                    "name": "spawn_agent",
                    "namespace": "collaboration",
                    "arguments": json.dumps({"message": "x", "task_name": "x"}),
                }
            )

    # One model turn

    def _process(
        self, command, profile: Path, cwd: Path, extra=(), limit=OUTPUT_LIMIT
    ) -> CliProcess:
        env = environment(CODEX_HOME=str(profile), **({"AROGO_CHECK": "offline"} if extra else {}))
        return CliProcess([*command, *LOCKED, *extra], env=env, cwd=cwd, limit=limit)

    async def _open(self, process: CliProcess) -> Session:
        session = Session(process)
        client = {"name": "arogo", "title": "Arogo", "version": "0.1.0"}
        await session.call(
            "initialize", {"clientInfo": client, "capabilities": {"experimentalApi": True}}
        )
        await process.send(json.dumps({"method": "initialized"}) + "\n")
        return session

    async def _run(self, command, request, alive):
        return await self._turn(command, request, home(self.id), alive=alive)

    async def _turn(
        self,
        command,
        request: Request,
        profile: Path,
        offline=(),
        *,
        alive=lambda answering: None,
    ) -> Turn:
        turn = Turn()
        limit = allowance(OUTPUT_LIMIT, request.max_output_tokens)
        with tempfile.TemporaryDirectory(prefix="arogo-", ignore_cleanup_errors=True) as work:
            try:
                async with self._process(command, profile, Path(work), offline, limit) as process:
                    session = await self._open(process)
                    async with aclosing(session.lines):
                        if not offline:
                            self._require_login(await self._account(session))
                            self._check_limit(await self._limits(session))
                        started = await session.call(
                            "thread/start",
                            {
                                "model": request.model,
                                "cwd": work,
                                "approvalPolicy": "never",
                                "sandbox": "read-only",
                                "ephemeral": True,
                                "experimentalRawEvents": True,  # Says when a reply has ended.
                                "environments": [],
                                "baseInstructions": request.instructions
                                + PROTOCOL
                                + (DIRECT if request.tools else ""),
                                "dynamicTools": [
                                    {"type": "function"} | tool for tool in listed(request)
                                ],
                            },
                        )
                        self._check_start(started, request)
                        thread = started["thread"]["id"]
                        lines = conversation(request, self.escape)
                        text = {"type": "text", "text": lines, "text_elements": []}
                        begun = await session.call(
                            "turn/start", {"threadId": thread, "input": [text]}
                        )
                        turn_id = begun["turn"]["id"]
                        turn.request_id = str(thread)[:128] or "unknown"
                        ending = False
                        while not self._event(await session.event(), request, turn):
                            alive(turn.received > 0)
                            if turn.calls and not turn.streaming and not ending:
                                # Unanswered, so Codex cannot go on to another request. Ending
                                # it while the reply still streams would lose the usage.
                                ending = True
                                current = {"threadId": thread, "turnId": turn_id}
                                await session.call("turn/interrupt", current)
                if os.listdir(work):
                    raise policy("Codex wrote a file outside Arogo; its reply was discarded.")
            except ArogoError as exc:
                exc.metered = exc.metered or turn.metered()
                raise
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                error = unexpected(self.name)
                error.metered = turn.metered()
                raise error from exc
        return turn

    @staticmethod
    def _check_start(started, request):
        if (
            started["sandbox"]["type"] != "readOnly"
            or started["sandbox"].get("networkAccess")
            or started["approvalPolicy"] != "never"
            or started.get("instructionSources")
            or started["thread"]["ephemeral"] is not True
        ):
            raise policy("Codex did not accept Arogo's restrictions; nothing was sent.")
        if started["model"] != request.model:
            raise policy("Codex selected a different model; nothing was sent.")

    def _event(self, message, request, turn) -> bool:
        """Apply one notification; true once the turn is complete."""
        method, params = message.get("method"), message.get("params") or {}
        if method == "model/rerouted":
            raise policy("Codex switched to a different model; the run was stopped.")
        if method in ("item/started", "item/completed"):
            item = params["item"]
            if item["type"] not in ITEMS:
                raise policy("Codex used a tool outside Arogo; the run was stopped.")
            if (
                method == "item/completed"
                and item["type"] == "agentMessage"
                and item.get("phase") != "commentary"
            ):
                turn.texts = [item["text"]]
        elif method == TOOL_CALL:
            if params["tool"] not in {tool["name"] for tool in request.tools}:
                raise ArogoError(
                    "provider_protocol", "The model tried to use a tool outside Arogo.", 502
                )
            turn.calls.append(
                ToolCall(id=str(uuid4()), name=params["tool"], arguments=params["arguments"])
            )
            turn.received += len(json.dumps(params["arguments"]).encode())
            if turn.received > (cutoff := CUTOFF_BYTES * request.max_output_tokens):
                turn.cutoff = cutoff
        elif method == "rawResponseItem/completed":
            if params["item"]["type"] in ("custom_tool_call", "function_call"):
                turn.streaming = True
        elif method == "rawResponse/completed":
            turn.streaming = False
            turn.replies += 1
            if turn.replies >= MAX_REPLIES and not turn.calls and not turn.texts:
                raise ArogoError(
                    "provider_failed", "Codex kept working without answering; it was stopped.", 502
                )
        elif method == "item/agentMessage/delta":
            turn.received += len(params["delta"].encode())
            if turn.received > (cutoff := CUTOFF_BYTES * request.max_output_tokens):
                turn.cutoff = cutoff
                turn.usage = None  # Any usage so far is from earlier requests, not this reply.
                return True
        elif method == "thread/tokenUsage/updated":
            total = params["tokenUsage"]["total"]
            turn.usage = Usage(
                input_tokens=total["inputTokens"],
                output_tokens=total["outputTokens"],
                cache_read_input_tokens=min(total["cachedInputTokens"], total["inputTokens"]),
                reasoning_tokens=min(total["reasoningOutputTokens"], total["outputTokens"]),
            )
        elif method == "error":
            self._failed(params["error"])  # Including errors Codex would itself retry.
        elif method == "turn/completed":
            if params["turn"]["status"] != ("interrupted" if turn.calls else "completed"):
                self._failed(params["turn"].get("error") or {})
            turn.complete = bool(turn.calls or turn.texts)
            return True
        return False

    def _failed(self, error):
        code = error.get("codexErrorInfo")
        if code == "unauthorized":
            raise ArogoError(
                "provider_login", "ChatGPT sign-in is missing or expired; connect it again.", 409
            )
        if code in ("usageLimitExceeded", "sessionBudgetExceeded", "rateLimitExceeded"):
            raise ArogoError("usage_limit", "ChatGPT reports a usage limit; try again later.", 429)
        if code == "contextWindowExceeded":
            raise ArogoError("context_limit", "This conversation is too long for that model.")
        raise ArogoError("provider_failed", "Codex could not answer this request.", 502)

    # Limits are read before every request, so nothing has to be remembered between them.

    async def _limits(self, session) -> dict:
        value = await session.call("account/rateLimits/read", {})
        snapshots = list((value.get("rateLimitsByLimitId") or {}).values()) or [value["rateLimits"]]
        windows = [
            w for s in snapshots for w in (s.get("primary"), s.get("secondary")) if w is not None
        ]
        full = [w for w in windows if w["usedPercent"] >= 100]
        busiest = max(full or windows, key=lambda w: w["usedPercent"], default={})
        resets = [w["resetsAt"] for w in full if w.get("resetsAt")] or [busiest.get("resetsAt")]
        credits = [s["credits"] for s in snapshots if s.get("credits")]
        allowed = value.get("ordinaryUsageAllowed")
        blocked = None
        if any(c["hasCredits"] or c["unlimited"] for c in credits):
            blocked = "paid_usage"
        elif allowed is False or (allowed is None and (full or not windows)):
            blocked = "limit"  # Unknown is treated as reached.
        self.limit = {
            "status": "rejected" if blocked else "allowed",
            "window": f"{busiest['windowDurationMins']} minutes"
            if busiest.get("windowDurationMins")
            else None,
            "used_percent": busiest.get("usedPercent"),
            "resets_at": iso(max(resets) if all(resets) else None),
            "blocked": blocked,
        }
        return self.limit

    @staticmethod
    def _check_limit(limit):
        if limit["blocked"] == "paid_usage":
            raise ArogoError(
                "paid_usage",
                "Your ChatGPT account has purchased credits that Codex could spend, so Arogo "
                "sent nothing.",
                403,
            )
        if limit["blocked"]:
            when = f" It resets at {limit['resets_at']}." if limit["resets_at"] else ""
            raise ArogoError("usage_limit", "Your ChatGPT plan limit is reached." + when, 429)

    # Account

    async def _account(self, session) -> dict:
        """Only the plan and login type are kept."""
        account = (await session.call("account/read", {"refreshToken": False})).get("account")
        method = account["type"] if account else "none"
        self.account = {
            "connected": method == "chatgpt",
            "method": str(method)[:64],
            "plan": str(account["planType"])[:64] if method == "chatgpt" else None,
        }
        return self.account

    async def refresh(self, command) -> dict:
        async def read(session):
            account = await self._account(session)
            listed = await session.call("model/list", {"limit": 100})
            self.listed = tuple(
                m["model"]
                for m in listed["data"]
                if not m["hidden"] and MODEL.fullmatch(m["model"])
            )
            self._models_file().write_text(json.dumps(self.listed), encoding="utf-8")
            self.limit = None
            if account["connected"]:
                await self._limits(session)
            return account

        return await self._session(command, read)

    async def _session(self, command, action):
        profile = home(self.id)
        try:
            async with self._process(command, profile, profile) as process:
                session = await self._open(process)
                async with aclosing(session.lines):
                    return await action(session)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise unexpected(self.name) from exc

    async def _sign_in(self, command):
        async def login(session):
            started = await session.call("account/login/start", {"type": "chatgpt"})
            if not started["authUrl"].startswith("https://"):
                raise unexpected(self.name)
            self.signin = {"state": "waiting", "url": started["authUrl"]}
            while (await session.event()).get("method") != "account/login/completed":
                pass

        await self._session(command, login)

    async def _sign_out(self, command):
        await self._session(command, lambda session: session.call("account/logout", {}))


def _exec(script: str) -> dict:
    return {
        "type": "custom_tool_call",
        "call_id": "c1",
        "name": "exec",
        "namespace": "functions",
        "input": script,
    }


def _offered(body: dict):
    tools = list(body.get("tools") or [])
    for item in body["input"]:
        if item.get("type") == "additional_tools":
            tools += item["tools"]
    for tool in tools:
        for inner in tool.get("tools", [tool]):
            yield inner.get("name") or inner.get("type")
