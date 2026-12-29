"""What both subscription programs share: safety check, limits, model turn and reply rules."""

import asyncio
import json
import os
import time
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from .cli_codec import PROTOCOL, conversation, listed
from .cli_process import find, home
from .errors import ArogoError
from .models import ProviderResponse, Usage
from .providers import Capabilities, Request
from .routing import ModelProfile

TURN_SECONDS = 300
LOGIN_SECONDS = 600


@dataclass
class Turn:
    """What one program run reported."""

    texts: list[str] = field(default_factory=list)
    calls: list = field(default_factory=list)
    replies: int = 0  # Model requests made within this step (Codex can make several).
    streaming: bool = False  # The reply asking for those calls is still arriving.
    complete: bool = False
    usage: Usage | None = None
    request_id: str = "unknown"
    truncated: bool = False  # The program itself says it reached the output limit.
    cutoff: int | None = None  # The bytes at which Arogo stopped reading, if it did.
    received: int = 0  # Reply bytes seen so far.
    limit: dict = field(default_factory=dict)

    def response(self, content="", calls=(), finish="stop") -> ProviderResponse:
        try:
            return ProviderResponse(
                request_id=self.request_id,
                content=content,
                tool_calls=calls,
                finish_reason=finish,
                usage=self.usage,
            )
        except ValueError as exc:
            raise ArogoError("provider_protocol", "The model's reply is too large.", 502) from exc

    def metered(self) -> ProviderResponse | None:
        return self.response() if self.usage else None


def iso(timestamp) -> str | None:
    if type(timestamp) not in (int, float) or not 0 < timestamp < 1e11:
        return None
    return datetime.fromtimestamp(timestamp, UTC).isoformat()


def policy(message: str) -> ArogoError:
    return ArogoError("provider_policy", message, 502)


def unexpected(name: str) -> ArogoError:
    return ArogoError("provider_protocol", f"{name} returned unexpected output.", 502)


class SubscriptionCli:
    """A `Provider` backed by the operator's own, unmodified CLI program and subscription."""

    id: str
    name: str  # The program.
    service: str  # The account the operator knows.
    escape: str  # Characters the program would otherwise act on inside a message.
    overhead_tokens: int  # The program's own instructions and environment notes.
    context_tokens: int

    def __init__(self, command: tuple[str, ...] | None = None):
        self.command = command  # Tests supply a stand-in program.
        self.lock = asyncio.Lock()
        self.checked: dict[str, tuple] = {}  # model -> (program identity, passed)
        self.account: dict | None = None
        self.limit: dict | None = None
        self.signin: dict | None = None
        self.signin_task: asyncio.Task | None = None

    # Each program supplies these.

    def models(self) -> tuple[str, ...]:
        raise NotImplementedError

    async def _lockdown(self, command, model: str) -> None:
        raise NotImplementedError

    async def _run(self, command, request: Request) -> Turn:
        raise NotImplementedError

    async def refresh(self, command) -> dict:
        raise NotImplementedError

    async def _sign_in(self, command) -> None:
        raise NotImplementedError

    async def _sign_out(self, command) -> None:
        raise NotImplementedError

    # Program and safety check

    def program(self) -> tuple[str, ...]:
        path = find(self.id)
        command = self.command or ((path,) if path else None)
        if not command:
            raise ArogoError(
                "subscription_unavailable", f"{self.name} is not installed on this computer.", 503
            )
        return command

    async def verified(self, model: str) -> tuple[str, ...]:
        """The program, once this exact file has passed the safety check for this model."""
        command = self.program()
        stat = os.stat(command[-1])
        identity = (command, stat.st_mtime_ns, stat.st_size)
        async with self.lock:
            if self.checked.get(model, (None,))[0] != identity:
                try:
                    async with asyncio.timeout(60):
                        await self._lockdown(command, model)
                    self.checked[model] = (identity, True)
                except (ArogoError, TimeoutError):
                    self.checked[model] = (identity, False)
            if not self.checked[model][1]:
                raise policy(
                    f"{model} on this {self.name} version did not pass Arogo's safety check, so "
                    "it is disabled. Choose another model."
                )
        return command

    # Provider contract

    @property
    def capabilities(self) -> Capabilities:
        return Capabilities(
            self.models(), True, self.context_tokens, "subscription", inference=True
        )

    def model_capabilities(self, model: str) -> Capabilities:
        if model not in self.models():
            raise ArogoError("unsupported_model", f"{self.name} does not offer that model.")
        return replace(self.capabilities, models=(model,))

    def profiles(self, provider_id: str) -> list[ModelProfile]:
        installed = bool(self.command or find(self.id))
        return [
            ModelProfile(
                provider_id,
                model,
                installed,
                None if installed else f"{self.name} is not installed",
                context_tokens=self.context_tokens,
                tools=True,
                thinking=True,
                tier_source="default (no model metadata)",
            )
            for model in self.models()
        ]

    def count_input_tokens(self, request: Request) -> int:
        text = request.instructions + PROTOCOL + conversation(request, self.escape)
        return len((text + json.dumps(listed(request))).encode()) + self.overhead_tokens

    def _reply(self, turn: Turn) -> tuple[str, tuple]:
        if not turn.complete:
            raise ArogoError("provider_failed", f"{self.service} did not finish its reply.", 502)
        return "\n".join(turn.texts), tuple(turn.calls)

    async def complete(self, request: Request) -> ProviderResponse:
        self.model_capabilities(request.model)
        self._check_hold()
        command = await self.verified(request.model)
        try:
            async with asyncio.timeout(TURN_SECONDS):
                turn = await self._run(command, request)
        except TimeoutError as exc:
            raise ArogoError(
                "subscription_timeout",
                f"{self.service} took too long to answer; the request was stopped.",
                504,
            ) from exc
        except ArogoError as exc:
            if exc.code == "provider_login":
                self.account = None
            raise
        try:
            self._check_hold(received=True)
            if turn.limit.get("blocked"):
                raise ArogoError(
                    "usage_limit",
                    f"{self.service} reports a usage limit; try again later.",
                    429,
                )
            # Before the usage check: a reply stopped midway normally has none to report.
            if turn.cutoff:
                raise self._cut_off(turn, request)
            if turn.usage is None:
                raise ArogoError("provider_protocol", f"{self.name} reported no usage.", 502)
            if turn.truncated:
                return turn.response(finish="length")
            content, calls = self._reply(turn)
            return turn.response(content, calls, "tool_calls" if calls else "stop")
        except ArogoError as exc:
            exc.metered = turn.metered()
            raise

    def _cut_off(self, turn: Turn, request: Request) -> ArogoError:
        why = (
            f"Arogo stopped this reply after it passed {turn.cutoff:,} bytes, its safety cutoff "
            f"for the {request.max_output_tokens:,} output tokens this reply was allowed."
        )
        if turn.usage is None:
            why += f" {self.name} had not reported how many tokens it used."
        return ArogoError(
            "output_limit", f"{why} The incomplete reply was discarded and nothing was retried."
        )

    # Limits. A hold is saved so a restart cannot send requests into paid usage again.

    def _hold_file(self) -> Path:
        return home(self.id) / "arogo-hold.json"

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
                self.limit = None
                return None
            return held
        except FileNotFoundError:
            return None
        except (ValueError, AttributeError, TypeError):
            return {"blocked": "limit", "resets_at": None}  # Unreadable: stay stopped.

    def _check_hold(self, received=False) -> None:
        held = self.hold()
        if held is None:
            return
        when = f" It resets at {held['resets_at']}." if held.get("resets_at") else ""
        if held["blocked"] == "paid_usage":
            raise ArogoError(
                "paid_usage",
                ("This reply used" if received else f"{self.service} last reported")
                + f" paid extra usage, so Arogo stopped using {self.service}. Turn extra usage "
                f"off in your {self.service} settings, then disconnect and connect it again."
                + when,
                403,
            )
        raise ArogoError("usage_limit", f"Your {self.service} plan limit is reached." + when, 429)

    # Account

    def _require_login(self, account: dict) -> None:
        if account["connected"]:
            return
        self.account = None  # Look again next time; the operator may have signed in.
        raise ArogoError(
            "provider_login",
            f"Connect {self.service} with a subscription sign-in first."
            if account["method"] == "none"
            else f"{self.service} is signed in without a subscription; disconnect and connect "
            "it again.",
            409,
        )

    async def status(self) -> dict:
        """Installed, checked and connected state for the operator; uses no allowance."""
        result = {"installed": False, "safety_check": None, "account": None, "error": None}
        try:
            command = self.program()
            result["installed"] = True
            result["account"] = await self.refresh(command)
            await self.verified(self.models()[0])
            result["safety_check"] = "passed"
        except ArogoError as exc:
            if exc.code == "provider_policy":
                result["safety_check"] = "failed"
            result["error"] = {"code": exc.code, "message": exc.message}
        return result | {"signin": self.signin, "limit": self.hold() or self.limit}

    async def connect(self) -> dict:
        """Start the program's own browser sign-in, for Arogo's separate profile."""
        command = self.program()
        if self.signin_task is None or self.signin_task.done():
            self.signin = {"state": "waiting", "url": None}
            self.signin_task = asyncio.create_task(self._connect(command))
        for _ in range(100):  # The sign-in address normally appears within a second or two.
            if self.signin["url"] or self.signin_task.done():
                break
            await asyncio.sleep(0.1)
        return self.signin

    async def _connect(self, command) -> None:
        try:
            async with asyncio.timeout(LOGIN_SECONDS):
                await self._sign_in(command)
            connected = (await self.refresh(command))["connected"]
            self.signin = {"state": "connected" if connected else "failed", "url": None}
        except (ArogoError, TimeoutError):
            self.signin = {"state": "failed", "url": None}

    async def submit_code(self, code: str) -> None:
        raise ArogoError("provider_login", "This sign-in does not use a code.", 409)

    async def close(self) -> None:
        if self.signin_task is not None and not self.signin_task.done():
            self.signin_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.signin_task
        self.signin_task = self.signin = None

    async def disconnect(self) -> None:
        await self.close()
        await self._sign_out(self.program())
        self.account = self.limit = None
        self._hold_file().unlink(missing_ok=True)
