"""Application-owned active runs; HTTP is a client of the shared engine."""

import asyncio
import json
import re
import sys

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
NOT_FILES = PROPOSALS | {"memory_put"}


def decoded(receipt, column) -> dict:
    """A receipt's stored JSON object; empty when it was never recorded."""
    try:
        value = json.loads(dict(receipt).get(column) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def published_files(receipt) -> list[str]:
    try:
        files = json.loads(receipt["result"])["data"].get("changed_files") or []
        return [str(item["path"]) for item in files]
    except (TypeError, ValueError, KeyError, AttributeError):
        return []


# Files that set up a test run, whatever the project calls its tests.
CHECK_SETUP = {
    "conftest.py",
    "makefile",
    "noxfile.py",
    "package.json",
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "sitecustomize.py",
    "tox.ini",
    "usercustomize.py",
}
# A workspace module with one of these names is imported instead of the real one.
SHADOWED = {name.casefold() for name in sys.stdlib_module_names} | {"pytest", "_pytest", "pluggy"}


def decides_check(path: str, command: str) -> bool:
    """Whether a file is, by name, part of what the check runs rather than what it checks."""
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", path)  # AppTest.java names a test too.
    names = [set(re.findall(r"[a-z0-9]+", part.casefold())) for part in split.split("/")]
    path = path.casefold()
    folder, _, name = path.rpartition("/")
    if any(words & {"test", "tests", "spec", "specs", "fixtures", "testdata"} for words in names):
        return True
    if name in CHECK_SETUP or ".config." in name or re.fullmatch(r"test.*\.py", name):
        return True
    if (name.endswith(".py") and not folder and name[:-3] in SHADOWED) or (
        name == "__init__.py" and folder in SHADOWED
    ):
        return True
    command = command.casefold()
    named = {word.removeprefix("./") for word in re.findall(r"[\w./@+-]+", command)}
    for module in re.findall(r"-m\s+([\w.]+)", command):
        base = module.replace(".", "/")
        named |= {f"{base}.py", f"{base}/__main__.py", f"{base}/__init__.py"}
    return any(path == word or path.endswith("/" + word) for word in named)


def altered_checks(receipts, command: str) -> list[str]:
    """Changes that may decide the check's own result, so a pass is not independent. Every
    workspace counts, because two can name one folder, and so does a write whose outcome is
    unknown. Changes a tool does not list are reported as such."""
    found = {}
    for receipt in receipts:
        tool = receipt["tool"]
        if receipt["status"] not in {"succeeded", "uncertain"} or tool in NOT_FILES:
            continue
        if receipt["call_id"].startswith(VERIFY):
            continue  # The check publishes nothing.
        arguments = decoded(receipt, "arguments")
        paths = published_files(receipt) if receipt["effects"] == "execute" else []
        if tool in FILE_WRITERS and isinstance(arguments.get("path"), str):
            paths = [arguments["path"]]
        elif receipt["effects"] == "local_write" or (
            receipt["effects"] == "execute" and receipt["status"] == "uncertain"
        ):
            found[f"unlisted changes by {tool}"] = None
        for path in paths:
            if decides_check(path, command):
                found[f"{arguments.get('workspace') or 'unknown'}/{path}"] = None
    return list(found)[:20]


def folder(receipt):
    """The folder a file or program call used, by its approval digest at the time. The digest
    holds the folder's path, identity and access, so two names for one folder agree. Calls
    without a recorded approval match by name only."""
    name = decoded(receipt, "arguments").get("workspace")
    return decoded(receipt, "resources").get(name, name)


def touched(receipts) -> dict:
    """Folder -> name of every place whose files changed, or may have. None is a tool that
    does not say where it wrote, which no check covers."""
    found = {}
    for receipt in receipts:
        tool, effects = receipt["tool"], receipt["effects"]
        if receipt["status"] not in {"succeeded", "uncertain"} or tool in NOT_FILES:
            continue
        if receipt["call_id"].startswith(VERIFY) or effects not in {"local_write", "execute"}:
            continue
        if effects == "execute" and receipt["status"] == "succeeded":
            if not published_files(receipt):
                continue
        known = tool in FILE_WRITERS or effects == "execute"
        name = decoded(receipt, "arguments").get("workspace") if known else None
        found.setdefault(folder(receipt) if known else None, name or "unknown")
    return found


def verdict(check: dict, outside: list) -> str:
    """The one answer to whether the operator's check verifies the work; the first problem
    found, or "passed". It never says that the work itself is correct."""
    if check["return_code"] is None:
        return "not_run"
    if not check["passed"]:
        return "failed"
    if not check["current"]:
        return "outdated"
    if check["unchecked"]:
        return "unchecked"
    if outside:
        return "outside"  # Checked, but not the workspace the task named.
    return "altered" if check["altered"] else "passed"


def evidence(receipts, earlier=(), task=None) -> dict:
    """What a run actually did, from its receipts in order; never from the model's text.
    `earlier` holds the receipts of the attempts it revises: their changes remain.
    `task` is the approval digest of the workspace its task named, if any."""
    changed = executed = False
    verification = checked = None
    files = {}  # Changed workspace files, in order, for the operator to review.
    for receipt in receipts:
        if receipt["status"] != "succeeded" and not receipt["call_id"].startswith(VERIFY):
            continue
        if receipt["tool"] in NOT_FILES:
            continue
        arguments = decoded(receipt, "arguments")
        if receipt["tool"] in FILE_WRITERS and isinstance(arguments.get("path"), str):
            files[(arguments.get("workspace"), arguments["path"])] = None
        if receipt["effects"] == "local_write":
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
            checked = folder(receipt)
            verification = {
                "command": arguments.get("program"),
                "workspace": arguments.get("workspace"),
                # The execution's own outcome too: exit code 0 with nothing trusted or
                # published (a reported limit) is not a pass.
                "passed": receipt["status"] == "succeeded"
                and code == 0
                and data.get("status") == "succeeded",
                "current": True,
                "return_code": code,
                "output": str(data.get("output", receipt["result"] or ""))[:1_500],
            }
    places = touched([*earlier, *receipts])
    outside = [name for place, name in places.items() if task and place != task]
    if verification:
        verification["altered"] = altered_checks(
            [*earlier, *receipts], str(verification["command"] or "")
        )
        verification["unchecked"] = [
            name for place, name in places.items() if place is None or place != checked
        ]
        verification["verdict"] = verdict(verification, outside)
        # Whether its result, pass or fail, speaks for all of this work and nothing else.
        verification["conclusive"] = verdict(verification | {"passed": True}, outside) == "passed"
    return {
        "changed_files": changed,
        "executed_after_change": executed,
        "verification": verification,
        # A shortened list for display; everything above and below used every receipt.
        "files": [{"workspace": w, "path": p} for w, p in list(files)[:20]],
        "omitted_files": max(0, len(files) - 20),
        "changed_workspaces": list(places.values()),
        "outside": outside,
    }


def summary(receipts, request: str, skills: list[dict], limit: int) -> dict:
    """What a finished run did, for a lesson: its request, steps, errors, failed output and
    edit excerpts. Contents that were only read are left out. At most `limit` encoded bytes."""
    steps = []
    for receipt in receipts:
        check = receipt["call_id"].startswith(VERIFY)
        arguments = decoded(receipt, "arguments")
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
