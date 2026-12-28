"""Application-owned active runs; HTTP is a client of the shared engine."""

import asyncio
import json

from .errors import ArogoError

VERIFY = "verify-"  # Call ID prefix of engine-run verification, never a model's call.


FILE_WRITERS = {"file_create", "file_edit"}
# Arogo's proposals write a row for the operator to decide, never a workspace file.
PROPOSALS = {
    "create_agent",
    "propose_tools",
    "propose_skill",
    "propose_skill_assignment",
    "propose_handoff",
}


def published_files(receipt) -> list[str]:
    try:
        files = json.loads(receipt["result"])["data"].get("changed_files") or []
        return [str(item["path"]) for item in files]
    except (TypeError, ValueError, KeyError, AttributeError):
        return []


def evidence(receipts) -> dict:
    """What a run actually did, from its receipts in order; never from the model's text."""
    changed = executed = False
    verification = None
    files = {}  # Changed workspace files, in order, for the operator to review.
    for receipt in receipts:
        if receipt["status"] != "succeeded" and not receipt["call_id"].startswith(VERIFY):
            continue
        if receipt["tool"] in PROPOSALS:
            continue
        try:
            arguments = json.loads(receipt["arguments"] or "{}")
        except (TypeError, ValueError):
            arguments = {}
        if receipt["tool"] in FILE_WRITERS and isinstance(arguments.get("path"), str):
            files[(arguments.get("workspace"), arguments["path"])] = None
        if receipt["effects"] in {"local_write", "external_write"}:
            changed, executed = True, False
            if verification:
                verification["current"] = False  # Files changed after the last check.
        elif receipt["effects"] == "execute" and receipt["status"] == "succeeded":
            executed = True
            published = [] if receipt["call_id"].startswith(VERIFY) else published_files(receipt)
            files.update(dict.fromkeys((arguments.get("workspace"), p) for p in published))
            if published:  # The program wrote files; nothing has run against them since.
                changed, executed = True, False
                if verification:
                    verification["current"] = False
        if receipt["call_id"].startswith(VERIFY):
            try:
                data = json.loads(receipt["result"])["data"]
                code = data["return_code"]
            except (TypeError, ValueError, KeyError):
                data, code = {}, None
            verification = {
                "command": arguments.get("program"),
                # The execution's own outcome too: exit code 0 with nothing trusted or
                # published (a reported limit) is not a pass.
                "passed": receipt["status"] == "succeeded"
                and code == 0
                and data.get("status") == "succeeded",
                "current": True,
                "return_code": code,
                "output": str(data.get("output", receipt["result"] or ""))[:1_500],
            }
    return {
        "changed_files": changed,
        "executed_after_change": executed,
        "verification": verification,
        "files": [{"workspace": w, "path": p} for w, p in list(files)[:20]],
    }


def summary(receipts, request: str, skills: list[dict], limit: int) -> dict:
    """What a finished run did, for a lesson: its request, steps, errors, failed output and
    edit excerpts. Contents that were only read are left out. At most `limit` encoded bytes."""
    steps = []
    for receipt in receipts:
        check = receipt["call_id"].startswith(VERIFY)
        try:
            arguments = json.loads(receipt["arguments"] or "{}")
        except (TypeError, ValueError):
            arguments = {}
        step = {"tool": "operator check" if check else receipt["tool"], "status": receipt["status"]}
        if target := arguments.get("path") or arguments.get("program"):
            step["target"] = str(target)
        if receipt["tool"] in FILE_WRITERS:
            step["edit"] = json.dumps(
                {k: v for k, v in arguments.items() if k not in ("workspace", "path", "sha256")},
                ensure_ascii=False,
            )
        if receipt["status"] != "succeeded":
            step["error"] = receipt["result"] or ""
        elif receipt["effects"] == "execute":
            try:
                data = json.loads(receipt["result"])["data"]
            except (TypeError, ValueError, KeyError):
                data = {}
            step["status"] = str(data.get("status"))
            if step["status"] != "succeeded":
                step["output"] = str(data.get("output", ""))
        steps.append(step)

    def cut(value, size):
        return value if len(value) <= size else value[:size] + " [cut]"

    def build(size):
        return {
            "untrusted": True,
            "request": cut(request, 2 * size),
            "steps": [{k: cut(v, size) for k, v in step.items()} for step in steps],
            "approved_skills": [{k: cut(v, 2 * size) for k, v in s.items()} for s in skills],
        }

    def fits(data):
        return len(json.dumps(data, ensure_ascii=False).encode()) <= limit

    for size in (700, 400, 200, 100):
        if fits(data := build(size)):
            return data
    data["omitted_steps"] = 0
    while len(data["steps"]) > 2 and not fits(data):  # The request's start and its final check.
        data["steps"].pop(1)
        data["omitted_steps"] += 1
    while data["approved_skills"] and not fits(data):
        data["approved_skills"].pop()
    return data


class RunManager:
    def __init__(self, engine):
        self.engine = engine
        self.active = {}
        self.stopping = set()

    async def send(self, agent_id, content, learned_from=None, **link):
        if agent_id in self.active:
            raise ArogoError("agent_busy", "This agent has a reply in progress.", 409)
        task = asyncio.create_task(self.engine.send(agent_id, content, learned_from, **link))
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
