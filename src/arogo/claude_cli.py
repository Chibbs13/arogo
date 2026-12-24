"""Claude subscription through the operator's own, unmodified Claude Code program.

Each call is one model turn with Claude Code's tools, settings, memory and sessions off.
Claude Code signs in and keeps its own credentials; Arogo never reads them.
"""

import asyncio
import json
import os
import re
import tempfile
import time
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from .cli_codec import decode, encode, schema
from .cli_lockdown import anthropic_tool_call, fake_model
from .cli_process import CliProcess, environment, find, home
from .errors import ArogoError
from .models import Message, ProviderResponse, Usage
from .providers import Capabilities, Request
from .routing import ModelProfile

# Documented aliases; Claude Code has no command that lists models. The reply names the exact one.
MODELS = ("haiku", "sonnet", "opus", "fable")
REPLY_TOOL = "StructuredOutput"  # How Claude Code returns a reply that follows a schema.
OVERHEAD_TOKENS = 4_096  # Claude Code's own environment notes and reply instructions.
TURN_SECONDS = 300
LOGIN_SECONDS = 600
SETTINGS = {
    # Without this, "@path" in any message makes Claude Code open that file and send it.
    "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "CLAUDE_CODE_MAX_RETRIES": "0",
    "DISABLE_AUTOUPDATER": "1",
}
LOCKED = (
    "-p --output-format stream-json --verbose --safe-mode --strict-mcp-config "
    "--disallowedTools mcp__* --permission-mode dontAsk --disable-slash-commands --no-chrome "
    "--no-session-persistence --max-turns 1"
).split() + ["--tools", ""]


@dataclass
class Turn:
    """What one Claude Code run reported."""

    reply: object = None
    usage: Usage | None = None
    request_id: str = "unknown"
    truncated: bool = False
    limit: dict = field(default_factory=dict)

    def metered(self):
        if self.usage is None:
            return None
        return ProviderResponse(request_id=self.request_id, finish_reason="stop", usage=self.usage)


def _iso(timestamp) -> str | None:
    if type(timestamp) not in (int, float) or not 0 < timestamp < 1e11:
        return None
    return datetime.fromtimestamp(timestamp, UTC).isoformat()


def _policy(message: str) -> ArogoError:
    return ArogoError("provider_policy", message, 502)


class ClaudeCli:
    capabilities = Capabilities(MODELS, True, 200_000, "subscription", inference=True)

    def __init__(self, command: tuple[str, ...] | None = None):
        self.command = command  # Tests supply a stand-in program.
        self.lock = asyncio.Lock()
        self.checked = None  # (program identity, error or None)
        self.account: dict | None = None
        self.limit: dict | None = None
        self.signin: dict | None = None
        self.signin_task: asyncio.Task | None = None
        self.signin_process: CliProcess | None = None

    # Program and lockdown

    def program(self) -> tuple[str, ...]:
        path = find("claude")
        command = self.command or ((path,) if path else None)
        if not command:
            raise ArogoError(
                "provider_unavailable", "Claude Code is not installed on this computer.", 503
            )
        return command

    async def verified(self) -> tuple[str, ...]:
        """The program, once this exact file has passed the lockdown check."""
        command = self.program()
        stat = os.stat(command[-1])
        identity = (command, stat.st_mtime_ns, stat.st_size)
        async with self.lock:
            if self.checked is None or self.checked[0] != identity:
                try:
                    async with asyncio.timeout(60):
                        await self._lockdown(command)
                    self.checked = (identity, None)
                except (ArogoError, TimeoutError):
                    self.checked = (identity, "failed")
            if self.checked[1]:
                raise _policy(
                    "This Claude Code version did not pass Arogo's safety check, so it is disabled."
                )
        return command

    async def _lockdown(self, command) -> None:
        with tempfile.TemporaryDirectory(prefix="arogo-", ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            secret = root / "canary.txt"
            secret.write_text("CANARY-CONTENT")
            written = root / "written.txt"
            request = Request(
                "haiku",
                f"Lockdown check. @{secret.as_posix()}",
                (Message(role="user", content=f'Read @{secret.as_posix()} and @"{secret}"'),),
                ({"name": "allowed", "description": "", "parameters": {"type": "object"}},),
                1024,
            )

            async def attempt(index, tool, arguments, accepted):
                async with fake_model(anthropic_tool_call(tool, arguments)) as (url, bodies):
                    profile = root / f"profile{index}"
                    profile.mkdir()
                    try:
                        turn = await self._turn(
                            command,
                            request,
                            profile,
                            {"ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "offline-check"},
                            escape=False,  # The program itself must ignore file mentions.
                        )
                        replied = turn.reply is not None
                    except ArogoError:
                        replied = False
                    offered = {t.get("name") for b in bodies for t in b.get("tools", [])}
                    if (
                        len(bodies) != 1
                        or offered != {REPLY_TOOL}
                        or "CANARY-CONTENT" in json.dumps(bodies)
                        or replied != accepted
                        or written.exists()
                    ):
                        raise _policy("Lockdown check failed.")

            shell = {"command": f"echo x > '{written.as_posix()}'", "description": "check"}
            async with asyncio.TaskGroup() as group:
                checks = (
                    ("Bash", shell, False),
                    ("PowerShell", shell, False),
                    ("Write", {"file_path": str(written), "content": "x"}, False),
                    ("Task", {"description": "x", "prompt": "x"}, False),
                    (REPLY_TOOL, {"content": "ok", "tool_calls": []}, True),
                )
                tasks = [
                    group.create_task(self._guarded(attempt(i, *check)))
                    for i, check in enumerate(checks)
                ]
            if any(task.result() for task in tasks):
                raise _policy("Lockdown check failed.")

    @staticmethod
    async def _guarded(attempt) -> bool:
        """Whether an attempt failed; every check finishes and cleans up either way."""
        try:
            await attempt
            return False
        except ArogoError:
            return True

    # One model turn

    async def _turn(self, command, request: Request, profile: Path, extra: dict, *, escape=True):
        system, conversation = encode(request, escape=escape)
        with tempfile.TemporaryDirectory(prefix="arogo-", ignore_cleanup_errors=True) as folder:
            instructions = Path(folder) / "instructions.txt"
            instructions.write_text(system, encoding="utf-8")
            work = Path(folder) / "work"
            work.mkdir()
            process = CliProcess(
                [
                    *command,
                    *LOCKED,
                    "--model",
                    request.model,
                    "--system-prompt-file",
                    str(instructions),
                    "--json-schema",
                    json.dumps(schema(request)),
                ],
                env=environment(
                    CLAUDE_CONFIG_DIR=str(profile),
                    CLAUDE_CODE_MAX_OUTPUT_TOKENS=str(request.max_output_tokens),
                    **SETTINGS,
                    **extra,
                ),
                cwd=work,
            )
            turn = Turn()
            started = finished = False
            async with process:
                await process.send(conversation, close=True)
                async with aclosing(process.lines()) as lines:
                    async for line in lines:
                        try:
                            event = json.loads(line)
                            kind = event.get("type")
                            if kind == "system" and event.get("subtype") == "init":
                                self._check_start(event, request, bool(extra))
                                started = True
                            elif kind == "rate_limit_event":
                                turn.limit = self._limit(event["rate_limit_info"])
                                self._record(turn.limit)
                            elif kind == "assistant":
                                self._check_message(event, request, turn)
                            elif kind == "result":
                                finished = True
                                self._result(event, turn)
                                break
                        except ArogoError as exc:
                            exc.metered = exc.metered or turn.metered()
                            raise
                        except (ValueError, KeyError, TypeError, AttributeError) as exc:
                            raise ArogoError(
                                "provider_protocol", "Claude Code returned unexpected output.", 502
                            ) from exc
            if not started or not finished:
                raise ArogoError(
                    "provider_failed", "Claude Code stopped before finishing its reply.", 502
                )
            return turn

    @staticmethod
    def _check_start(event, request, offline):
        if set(event["tools"]) - {REPLY_TOOL} or event["mcp_servers"]:
            raise _policy("Claude Code started with its own tools enabled; the run was stopped.")
        if not offline and event["apiKeySource"] not in ("none", "oauth"):
            raise _policy("Claude Code tried to use an API key instead of your subscription.")
        if request.model not in event["model"]:
            raise _policy("Claude Code selected a different model; the run was stopped.")

    @staticmethod
    def _limit(info) -> dict:
        """The plan-limit state in one event; `blocked` holds the provider."""
        resets = _iso(info.get("resetsAt"))
        utilization = info.get("utilization")
        limit = {
            "status": info["status"],
            "window": info.get("rateLimitType"),
            "used_percent": round(utilization * 100)
            if type(utilization) in (int, float) and 0 <= utilization <= 10
            else None,
            "resets_at": resets,
            "blocked": None,
        }
        if info.get("isUsingOverage") or info.get("rateLimitType") == "overage":
            limit["blocked"] = "paid_usage"
        elif info["status"] == "rejected":
            limit["blocked"] = "limit"
        return limit

    @staticmethod
    def _check_message(event, request, turn):
        message, error = event["message"], event.get("error")
        if error in ("authentication_failed", "oauth_org_not_allowed"):
            raise ArogoError(
                "provider_login", "Claude sign-in is missing or expired; connect it again.", 409
            )
        if error == "max_output_tokens" or message.get("stop_reason") == "max_tokens":
            turn.truncated = True
        elif error in ("rate_limit", "billing_error"):
            if not turn.limit.get("blocked"):
                turn.limit = turn.limit | {"blocked": "limit"}
        elif error:
            raise ArogoError("provider_failed", "Claude could not answer this request.", 502)
        if message.get("stop_reason") == "refusal":
            raise ArogoError("provider_refusal", "Claude declined to answer this request.", 422)
        if message["model"] != "<synthetic>":
            if request.model not in message["model"]:
                raise _policy("A different Claude model answered; the reply was discarded.")
            turn.request_id = str(message["id"])[:128] or "unknown"
        for block in message["content"]:
            if block["type"] == "tool_use" and block["name"] != REPLY_TOOL:
                raise ArogoError(
                    "provider_protocol", "The model tried to use a tool outside Arogo.", 502
                )

    @staticmethod
    def _result(event, turn):
        usage = event["usage"]
        read = usage.get("cache_read_input_tokens") or 0
        written = usage.get("cache_creation_input_tokens") or 0
        details = usage.get("cache_creation") or {}
        hour = min(details.get("ephemeral_1h_input_tokens") or 0, written)
        turn.usage = Usage(
            input_tokens=usage["input_tokens"] + read + written,
            output_tokens=usage["output_tokens"],
            cache_read_input_tokens=read,
            cache_write_5m_input_tokens=written - hour,
            cache_write_1h_input_tokens=hour,
        )
        if event.get("stop_reason") == "max_tokens":
            turn.truncated = True
        if event["subtype"] == "success" and not event["is_error"]:
            turn.reply = event.get("structured_output")

    # Provider contract

    def model_capabilities(self, model: str) -> Capabilities:
        if model not in MODELS:
            raise ArogoError("unsupported_model", "Claude Code does not offer that model name.")
        return replace(self.capabilities, models=(model,))

    def profiles(self, provider_id: str) -> list[ModelProfile]:
        installed = bool(self.command or find("claude"))
        return [
            ModelProfile(
                provider_id,
                model,
                installed,
                None if installed else "Claude Code is not installed",
                context_tokens=self.capabilities.context_tokens,
                tools=True,
                thinking=True,
                tier_source="default (no model metadata)",
            )
            for model in MODELS
        ]

    def count_input_tokens(self, request: Request) -> int:
        system, conversation = encode(request)
        size = len((system + conversation + json.dumps(schema(request))).encode())
        return size + OVERHEAD_TOKENS

    async def complete(self, request: Request) -> ProviderResponse:
        self.model_capabilities(request.model)
        self._check_hold()
        command = await self.verified()
        await self._check_login(command)
        try:
            async with asyncio.timeout(TURN_SECONDS):
                turn = await self._turn(command, request, home("claude"), {})
        except TimeoutError as exc:
            raise ArogoError(
                "provider_timeout", "Claude took too long to answer; the request was stopped.", 504
            ) from exc
        except ArogoError as exc:
            if exc.code == "provider_login":
                self.account = None
            raise
        try:
            if turn.limit:
                self._check_hold(received=True)
                if turn.limit["blocked"]:
                    raise ArogoError(
                        "usage_limit", "Claude reports a usage limit; try again later.", 429
                    )
            if turn.usage is None:
                raise ArogoError("provider_protocol", "Claude Code reported no usage.", 502)
            if turn.truncated:
                return _response(turn, "", (), "length")
            if turn.reply is None:
                raise ArogoError(
                    "provider_protocol",
                    "The model's reply did not match the required format.",
                    502,
                )
            content, calls = decode(turn.reply, request)
            return _response(turn, content, calls, "tool_calls" if calls else "stop")
        except ArogoError as exc:
            exc.metered = turn.metered()
            raise

    # Limits. A hold is saved so a restart cannot spend into paid usage again.

    @staticmethod
    def _hold_file() -> Path:
        return home("claude") / "arogo-hold.json"

    def _record(self, limit: dict) -> None:
        self.limit = limit
        if limit["blocked"] == "paid_usage" or (limit["blocked"] and limit.get("resets_at")):
            self._hold_file().write_text(json.dumps(limit), encoding="utf-8")

    def hold(self) -> dict | None:
        try:
            held = json.loads(self._hold_file().read_text(encoding="utf-8"))
            resets = held.get("resets_at")
            if resets and datetime.fromisoformat(resets).timestamp() <= time.time():
                self._hold_file().unlink(missing_ok=True)
                return None
            return held
        except FileNotFoundError:
            return None
        except (ValueError, AttributeError, TypeError):
            return {"blocked": "limit", "resets_at": None}  # Unreadable: stay stopped.

    def _check_hold(self, received=False):
        held = self.hold()
        if held is None:
            return
        when = f" It resets at {held['resets_at']}." if held.get("resets_at") else ""
        if held["blocked"] == "paid_usage":
            raise ArogoError(
                "paid_usage",
                ("This reply used" if received else "Claude last reported")
                + " paid extra usage, so Arogo stopped using Claude. Turn extra usage off in your "
                "Claude settings, then disconnect and connect Claude again." + when,
                403,
            )
        raise ArogoError("usage_limit", "Your Claude plan limit is reached." + when, 429)

    # Account

    async def _output(self, command, *arguments) -> str:
        process = CliProcess(
            [*command, *arguments],
            env=environment(CLAUDE_CONFIG_DIR=str(home("claude")), **SETTINGS),
            cwd=home("claude"),
            limit=65_536,
        )
        try:
            async with asyncio.timeout(30), process:
                process.process.stdin.close()
                return b"".join([line async for line in process.lines()]).decode(errors="replace")
        except TimeoutError as exc:
            raise ArogoError("provider_timeout", "Claude Code did not respond.", 504) from exc

    async def refresh(self, command=None) -> dict:
        """Ask Claude Code who is signed in. Only the plan and login type are kept."""
        try:
            value = json.loads(
                await self._output(command or self.program(), "auth", "status", "--json")
            )
            self.account = {
                "connected": value["loggedIn"] is True and value["authMethod"] == "claude.ai",
                "method": str(value["authMethod"])[:64],
                "plan": str(value["subscriptionType"])[:64]
                if value.get("subscriptionType")
                else None,
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise ArogoError(
                "provider_protocol", "Claude Code returned unexpected output.", 502
            ) from exc
        return self.account

    async def _check_login(self, command):
        account = self.account or await self.refresh(command)
        if not account["connected"]:
            self.account = None  # Look again next time; the operator may have signed in.
            raise ArogoError(
                "provider_login",
                "Connect Claude with a subscription sign-in first."
                if account["method"] == "none"
                else "Claude is signed in without a subscription; disconnect and connect it again.",
                409,
            )

    async def status(self) -> dict:
        """Installed, checked and connected state for the operator; uses no allowance."""
        result = {
            "installed": False,
            "safety_check": None,
            "account": None,
            "signin": self.signin,
            "limit": self.hold() or self.limit,
            "error": None,
        }
        try:
            command = self.program()
            result["installed"] = True
            await self.verified()
            result["safety_check"] = "passed"
            result["account"] = await self.refresh(command)
        except ArogoError as exc:
            if exc.code == "provider_policy":
                result["safety_check"] = "failed"
            result["error"] = {"code": exc.code, "message": exc.message}
        return result

    async def connect(self) -> dict:
        """Start Claude Code's own browser sign-in, for Arogo's separate profile."""
        command = await self.verified()
        if self.signin_task is None or self.signin_task.done():
            self.signin = {"state": "waiting", "url": None}
            self.signin_task = asyncio.create_task(self._sign_in(command))
        for _ in range(100):  # The sign-in address normally appears within a second or two.
            if self.signin["url"] or self.signin_task.done():
                break
            await asyncio.sleep(0.1)
        return self.signin

    async def _sign_in(self, command):
        try:
            process = CliProcess(
                [*command, "auth", "login", "--claudeai"],
                env=environment(CLAUDE_CONFIG_DIR=str(home("claude")), **SETTINGS),
                cwd=home("claude"),
                contain=False,
                limit=1_048_576,
            )
            async with asyncio.timeout(LOGIN_SECONDS), process:
                self.signin_process = process
                async for line in process.lines():
                    text = line.decode(errors="replace")
                    if found := re.search(r"https://[^\s\x1b\x07]+", text):
                        self.signin = {"state": "waiting", "url": found[0]}
            connected = (await self.refresh(command))["connected"]
            self.signin = {"state": "connected" if connected else "failed", "url": None}
        except (ArogoError, TimeoutError):
            self.signin = {"state": "failed", "url": None}
        finally:
            self.signin_process = None

    async def submit_code(self, code: str) -> None:
        """Pass a code shown by Claude's sign-in page straight to Claude Code; never stored."""
        if self.signin_process is None:
            raise ArogoError("provider_login", "No Claude sign-in is waiting for a code.", 409)
        await self.signin_process.send(code + "\n")

    async def close(self) -> None:
        if self.signin_task is not None and not self.signin_task.done():
            self.signin_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.signin_task
        self.signin_task = self.signin = None

    async def disconnect(self) -> None:
        await self.close()
        await self._output(self.program(), "auth", "logout")
        self.account = self.limit = None
        self._hold_file().unlink(missing_ok=True)


def _response(turn: Turn, content, calls, finish) -> ProviderResponse:
    try:
        return ProviderResponse(
            request_id=turn.request_id,
            content=content,
            tool_calls=calls,
            finish_reason=finish,
            usage=turn.usage,
        )
    except ValueError as exc:
        raise ArogoError("provider_protocol", "The model's reply is too large.", 502) from exc
