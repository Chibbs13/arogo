import asyncio
from types import SimpleNamespace

import pytest

from arogo.errors import ArogoError
from arogo.runs import RunManager


def test_repeated_stop_and_shutdown_do_not_interrupt_cleanup():
    async def check():
        cleanup = asyncio.Event()
        entered = asyncio.Event()
        finished = []

        async def send(*args):
            try:
                entered.set()
                await asyncio.Event().wait()
            finally:
                await cleanup.wait()
                finished.append(True)

        manager = RunManager(
            SimpleNamespace(send=send, store=SimpleNamespace(agent=lambda _: None))
        )
        caller = asyncio.create_task(manager.send("one", "hello"))
        await entered.wait()
        manager.stop("one")
        await asyncio.sleep(0)
        manager.stop("one")
        closing = asyncio.create_task(manager.close())
        await asyncio.sleep(0)
        assert manager.active["one"].cancelling() == 1
        cleanup.set()
        await closing
        with pytest.raises(ArogoError, match="Stopped"):
            await caller
        assert finished == [True] and not manager.active

    asyncio.run(check())
