"""Own-agent, provenance-bearing knowledge. FTS is deterministic and never a grant."""

import re

from pydantic import Field

from .errors import reject
from .models import Model
from .tools import Result, Tool


class PutKnowledge(Model):
    key: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=16_384)
    source: str = Field(min_length=1, max_length=512)
    expected_revision: int = Field(ge=0)


class GetKnowledge(Model):
    key: str = Field(min_length=1, max_length=120)
    offset: int = Field(default=0, ge=0, le=16_384)
    limit: int = Field(default=1500, ge=1, le=4000)


class SearchKnowledge(Model):
    query: str = Field(min_length=1, max_length=120)
    offset: int = Field(default=0, ge=0, le=10_000)
    limit: int = Field(default=5, ge=1, le=10)


class KnowledgeStored(Model):
    key: str = Field(max_length=120)
    revision: int = Field(ge=1)
    stored: bool


class KnowledgeSource(Model):
    key: str = Field(max_length=120)
    source: str = Field(max_length=512)
    revision: int = Field(ge=1)
    run_id: str


class KnowledgeRead(KnowledgeSource):
    text: str = Field(max_length=4000)
    updated_at: str
    next_offset: int | None


class KnowledgeMatch(KnowledgeSource):
    excerpt: str = Field(max_length=180)


class KnowledgeMatches(Model):
    entries: list[KnowledgeMatch] = Field(max_length=10)
    next_offset: int | None


async def put(args, context):
    if context.store.isolated(context.run_id):
        # A note has no provider: a later conversation could send it to another one.
        reject(
            "memory_isolated",
            "This task is kept out of later conversations, so it cannot save memory notes. "
            "Put anything worth keeping in your reply.",
            recoverable=True,
        )
    with context.store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT revision FROM knowledge WHERE agent_id=? AND key=?",
            (context.agent_id, args.key),
        ).fetchone()
        actual = old[0] if old else 0
        if actual != args.expected_revision:
            reject("memory_conflict", "Knowledge changed; read its revision before replacing it.")
        db.execute(
            "INSERT INTO knowledge(agent_id,key,content,source,run_id) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(agent_id,key) DO UPDATE SET "
            "content=excluded.content,source=excluded.source,"
            "run_id=excluded.run_id,revision=knowledge.revision+1,"
            "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",
            (context.agent_id, args.key, args.content, args.source, context.run_id),
        )
    return Result(data={"key": args.key, "revision": actual + 1, "stored": True})


async def get(args, context):
    with context.store.connect() as db:
        row = db.execute(
            (
                "SELECT key,content,source,revision,run_id,updated_at FROM knowledge "
                "WHERE agent_id=? AND "
                "key=?"
            ),
            (context.agent_id, args.key),
        ).fetchone()
    if row is None:
        reject("memory_missing", "This agent has no knowledge with that key.")
    result = dict(row)
    value = result.pop("content")
    result["text"] = value[args.offset : args.offset + args.limit]
    result["next_offset"] = (
        args.offset + args.limit if args.offset + args.limit < len(value) else None
    )
    return Result(data=result)


async def search(args, context):
    terms = re.findall(r"\w+", args.query)[:8]
    if not terms:
        reject("memory_query", "Search using at least one word.")
    query = " AND ".join('"' + word.replace('"', '""') + '"' for word in terms)
    with context.store.connect() as db:
        rows = db.execute(
            "SELECT k.key,substr(k.content,1,180) AS excerpt,k.revision,k.source,k.run_id "
            "FROM knowledge_fts JOIN knowledge k ON k.id=knowledge_fts.rowid "
            "WHERE knowledge_fts MATCH ? AND k.agent_id=? ORDER BY k.id LIMIT ? OFFSET ?",
            (query, context.agent_id, args.limit + 1, args.offset),
        ).fetchall()
    return Result(
        data={
            "entries": [dict(r) for r in rows[: args.limit]],
            "next_offset": args.offset + args.limit if len(rows) > args.limit else None,
        }
    )


def memory_tools():
    return (
        Tool(
            "memory_put",
            "Store own knowledge with a source and expected_revision (0 creates).",
            "memory:write",
            PutKnowledge,
            Result[KnowledgeStored],
            put,
            risk="local_write",
            idempotent=False,
            resource_kind="memory",
            contextual=True,
        ),
        Tool(
            "memory_get",
            "Read own knowledge by key, with provenance and pagination.",
            "memory:read",
            GetKnowledge,
            Result[KnowledgeRead],
            get,
            resource_kind="memory",
            contextual=True,
        ),
        Tool(
            "memory_search",
            "Search own knowledge for literal words; no other agent's memory is visible.",
            "memory:read",
            SearchKnowledge,
            Result[KnowledgeMatches],
            search,
            resource_kind="memory",
            contextual=True,
        ),
    )
