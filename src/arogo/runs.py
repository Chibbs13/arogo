"""Application-owned active runs; HTTP is a client of the shared engine."""

import asyncio

from .errors import ArogoError


class RunManager:
    def __init__(self, engine):
        self.engine = engine
        self.active = {}
        self.stopping = set()

    async def send(self, agent_id, content):
        if agent_id in self.active:
            raise ArogoError("agent_busy", "This agent has a reply in progress.", 409)
        task = asyncio.create_task(self.engine.send(agent_id, content))
        self.active[agent_id] = task
        try:
            return await task
        except asyncio.CancelledError:
            task.cancel()
            if agent_id in self.stopping:
                raise ArogoError(
                    "cancelled", "Stopped by the operator; nothing was retried.", 409
                ) from None
            raise
        finally:
            self.active.pop(agent_id, None)
            self.stopping.discard(agent_id)

    def stop(self, agent_id):
        self.engine.store.agent(agent_id)
        task = self.active.get(agent_id)
        if task is None or task.done():
            raise ArogoError("no_active_run", "This agent has no reply in progress.", 409)
        if agent_id in self.stopping:
            return
        self.stopping.add(agent_id)
        task.cancel()

    async def close(self):
        tasks = list(self.active.values())
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
