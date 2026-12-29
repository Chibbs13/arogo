"""One confirmation that gives one agent one folder. Underneath it stays two decisions with
their own checks and records: the workspace approval, then the exact capability proposal."""

import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from .errors import ArogoError
from .models import ApprovalTrue, Model, ToolGrant
from .resources import WorkspaceApproval, approve_workspace, revoke_resource
from .tool_proposals import GrantDecision, GrantRequest

Access = Literal["read", "write", "run"]


class FolderApproval(Model):
    # The exact folder and access the operator saw.
    path: str = Field(min_length=1, max_length=1024)
    access: tuple[Access, ...] = Field(min_length=1, max_length=3, strict=False)
    create: bool = False
    approve: ApprovalTrue


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "folder"


def suggested(agent) -> Path:
    """A new folder beside the user's own, never one that already holds their files."""
    base = Path.home() / "Arogo Files"
    name = slug(agent.name)
    number = 1
    while (path := base / (name if number == 1 else f"{name}-{number}")).exists():
        number += 1
    return path


def level(tool) -> Access | None:
    if tool.resource_kind == "workspace":
        return {"none": "read", "local_write": "write", "execute": "run"}.get(tool.effects)
    return "run" if tool.permission == "execution:inspect" else None


def share(engine, grants, agent_id: str, value: FolderApproval) -> dict:
    store = engine.store
    agent = store.agent(agent_id)
    path = Path(value.path.strip().strip('"'))
    if value.create and path != suggested(agent):
        raise ArogoError("folder_changed", "Review the new folder's name again.", 409)
    levels = {"read", *value.access}
    tools = [tool for tool in engine.tools.tools.values() if level(tool) in levels]
    assignable = grants.assignable()
    if any(tool.name not in assignable for tool in tools):
        raise ArogoError("execution_unavailable", "Agents cannot run programs here yet.", 503)
    if value.create:
        path.mkdir(parents=True)
    try:
        return _share(store, grants, agent, path, tools, levels)
    except Exception:
        if value.create:
            path.rmdir()  # Still empty: nothing could use it yet.
        raise


def _share(store, grants, agent, path: Path, tools, levels) -> dict:
    read_only = levels == {"read"}
    active = {r["id"]: r for r in store.resources() if r["active"]}
    resource = next(
        (
            r
            for r in active.values()
            if r["kind"] == "workspace"
            and Path(r["config"]["path"]) == path.resolve()
            and r["config"].get("read_only", True) == read_only
        ),
        None,
    )
    created = resource is None
    if created:
        taken = {r["id"] for r in store.resources()}
        name = base = slug(path.name)
        number = 2
        while name in taken:
            name, number = f"{base}-{number}", number + 1
        resource = approve_workspace(
            store,
            WorkspaceApproval(id=name, path=str(path), read_only=read_only, approve=True),
        )
    try:
        current = {g.tool: g for g in agent.tool_grants}
        wanted = []
        for tool in tools:
            old = current.get(tool.name)
            # A proposal replaces a tool's grant, so its other current folders are kept.
            kept = (
                {
                    key: digest
                    for key, digest in old.resources.items()
                    if key in active and active[key]["digest"] == digest
                }
                if old and old.digest == tool.digest()
                else {}
            )
            if tool.resource_kind == "workspace":
                kept[resource["id"]] = resource["digest"]
            wanted.append(
                ToolGrant(
                    tool=tool.name,
                    digest=tool.digest(),
                    resources=kept,
                    justification=f"The operator shared the folder {path.name} with this agent.",
                )
            )
        proposal = grants.propose(GrantRequest(agent_id=agent.id, tools=wanted), "operator")
        grants.decide(proposal["id"], GrantDecision(approve=True, digest=proposal["digest"]))
    except Exception:
        if created:
            revoke_resource(store, resource["id"])
        raise
    return {"workspace": resource["id"], "path": resource["config"]["path"]}
