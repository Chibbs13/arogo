"""Reading a model's reply as it arrives, the same way for every provider.

How long a reply takes says nothing about whether it is stuck, so only silence ends one. The
agent's own time limit still ends the whole run, and the operator can stop it at any time.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx2 as httpx

from .errors import ArogoError

# Until the first words: loading a local model, reading a long conversation, or thinking.
START_SECONDS = 600
SILENCE_SECONDS = 300  # Between later pieces. A tool call can arrive in one piece at its end.
# Connecting and sending stay bounded; `watch` bounds the reading.
STREAMED = httpx.Timeout(120, read=None)
EVENT_BYTES = 512  # The largest wrapping observed around one streamed token, with headroom.


@asynccontextmanager
async def watch(
    name: str, note: str = "", *, patience: float = 0
) -> AsyncIterator[Callable[[bool], None]]:
    """Yields `alive(answering)`, to call whenever something arrives from the provider.

    `patience` is a longer allowance, in seconds, for a provider that can be busy but silent."""
    loop = asyncio.get_running_loop()
    allowed = max(START_SECONDS, patience)
    deadline = asyncio.timeout(allowed)

    def alive(answering: bool) -> None:
        nonlocal allowed
        allowed = max(SILENCE_SECONDS if answering else START_SECONDS, patience)
        if not deadline.expired():
            deadline.reschedule(loop.time() + allowed)

    try:
        async with deadline:
            yield alive
    except TimeoutError as exc:
        if not deadline.expired():
            raise
        raise ArogoError(
            "provider_stalled",
            f"{name} stopped responding: nothing arrived for {round(allowed / 60, 1):g} minutes. "
            f"The request was stopped and nothing was retried.{note}",
            504,
        ) from exc


@asynccontextmanager
async def queued(provider, deadline: asyncio.Timeout):
    """Wait for a provider that answers one request at a time, without using up the run's time."""
    queue = getattr(provider, "queue", None)
    if queue is None or deadline.expired():
        yield
        return
    loop = asyncio.get_running_loop()
    left = deadline.when() - loop.time()
    deadline.reschedule(None)
    async with queue:
        deadline.reschedule(loop.time() + left)
        yield


def allowance(base: int, max_output_tokens: int) -> int:
    """Bytes accepted for one streamed reply, so that a broken provider cannot fill memory."""
    return base + EVENT_BYTES * max_output_tokens


async def lines(response: httpx.Response, limit: int, too_large: ArogoError):
    """Complete non-empty lines, wherever the network happened to cut them."""
    rest = b""
    async for chunk in response.aiter_bytes():
        limit -= len(chunk)
        if limit < 0:
            raise too_large
        *complete, rest = (rest + chunk).split(b"\n")
        for line in complete:
            if line.strip():
                yield line
    if rest.strip():
        yield rest
