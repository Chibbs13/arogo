"""Exact, durable, operator-approved capability changes for existing agents."""

import hashlib
import json
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .errors import ArogoError
from .models import AgentConfig, Identifier, Model, ToolGrant


class GrantRequest(Model):
    agent_id: Identifier
    tools: tuple[ToolGrant, ...] = Field(min_length=1, max_length=16, strict=False)


class GrantDecision(Model):
    approve: bool
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class GrantResult(Model):
    proposal_id: str
    agent_id: Identifier
    status: Literal["pending", "approved", "rejected"]


def public(row):
    result = dict(row)
    result.pop("previous_config")
    result["config"] = AgentConfig.model_validate_json(row["config"]).model_dump(mode="json")
    return result


class ToolProposals:
    def __init__(self, engine, assignable):
        self.engine = engine
        self.assignable = assignable

    def validate(self, candidate, previous):
        allowed = self.assignable()
        changed = set(candidate.allowed_tools) - set(previous.allowed_tools)
        if any(name not in allowed for name in changed) or any(
            g.tool not in allowed for g in candidate.tool_grants
        ):
            raise ArogoError(
                "assignment_denied", "Management or unavailable tools cannot be assigned.", 403
            )
        self.engine.tools.schemas(candidate)

    def propose(self, value, created_by="arogo"):
        store = self.engine.store
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = store.agent(value.agent_id)
            grants = {g.tool: g for g in old.tool_grants}
            grants.update({g.tool: g for g in value.tools})
            candidate = old.model_copy(
                update={
                    "allowed_tools": tuple(
                        dict.fromkeys((*old.allowed_tools, *(g.tool for g in value.tools)))
                    ),
                    "tool_grants": tuple(grants.values()),
                }
            )
            candidate = AgentConfig.model_validate_json(candidate.model_dump_json())
            self.validate(candidate, old)
            if candidate == old:
                raise ArogoError(
                    "already_granted", "These exact capabilities are already assigned.", 409
                )
            encoded = candidate.model_dump_json()
            previous = old.model_dump_json()
            digest = hashlib.sha256((previous + "\n" + encoded).encode()).hexdigest()
            row = db.execute(
                (
                    "SELECT * FROM tool_grant_proposals WHERE agent_id=? AND digest=? "
                    "AND "
                    "status='pending'"
                ),
                (old.id, digest),
            ).fetchone()
            if row is not None:
                return public(row)
            proposal_id = str(uuid4())
            db.execute(
                (
                    "INSERT INTO "
                    "tool_grant_proposals(id,agent_id,config,previous_config,digest,cr"
                    "eated_by) "
                    "VALUES(?,?,?,?,?,?)"
                ),
                (proposal_id, old.id, encoded, previous, digest, created_by),
            )
            return public(
                db.execute(
                    "SELECT * FROM tool_grant_proposals WHERE id=?", (proposal_id,)
                ).fetchone()
            )

    def list(self):
        with self.engine.store.connect() as db:
            return [
                public(row)
                for row in db.execute(
                    "SELECT * FROM tool_grant_proposals ORDER BY rowid DESC LIMIT 100"
                )
            ]

    def decide(self, proposal_id, decision):
        store = self.engine.store
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM tool_grant_proposals WHERE id=?", (proposal_id,)
            ).fetchone()
            if row is None:
                raise ArogoError("proposal_not_found", "Tool proposal does not exist.", 404)
            if row["digest"] != decision.digest:
                raise ArogoError(
                    "proposal_changed", "Proposal differs from what was reviewed.", 409
                )
            target = "approved" if decision.approve else "rejected"
            if row["status"] == target:
                return public(row)
            if row["status"] != "pending":
                raise ArogoError("proposal_decided", "Proposal already has another decision.", 409)
            if decision.approve:
                previous = AgentConfig.model_validate_json(row["previous_config"])
                candidate = AgentConfig.model_validate_json(row["config"])
                if store.agent(row["agent_id"]) != previous:
                    raise ArogoError(
                        "profile_changed", "Agent changed; request a fresh proposal.", 409
                    )
                if db.execute(
                    "SELECT 1 FROM runs WHERE agent_id=? AND status='running'", (previous.id,)
                ).fetchone():
                    raise ArogoError(
                        "agent_busy", "Stop the active run before approving new capabilities.", 409
                    )
                self.validate(candidate, previous)
                db.execute(
                    "UPDATE agents SET config=? WHERE id=?",
                    (candidate.model_dump_json(), previous.id),
                )
            db.execute(
                (
                    "UPDATE tool_grant_proposals SET "
                    "status=?,decided_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE "
                    "id=?"
                ),
                (target, proposal_id),
            )
            return public(
                db.execute(
                    "SELECT * FROM tool_grant_proposals WHERE id=?", (proposal_id,)
                ).fetchone()
            )

    def revoke(self, agent_id, tool):
        store = self.engine.store
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            agent = store.agent(agent_id)
            candidate = agent.model_copy(
                update={
                    "allowed_tools": tuple(t for t in agent.allowed_tools if t != tool),
                    "tool_grants": tuple(g for g in agent.tool_grants if g.tool != tool),
                }
            )
            db.execute(
                "UPDATE agents SET config=? WHERE id=?", (candidate.model_dump_json(), agent_id)
            )
            db.execute(
                (
                    "INSERT INTO spending_decisions(kind,agent_id,decision) "
                    "VALUES('tool_revocation',?,?)"
                ),
                (agent_id, json.dumps({"tool": tool})),
            )
            return candidate
