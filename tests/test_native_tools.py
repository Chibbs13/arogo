import asyncio
import hashlib
import json
import os
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from arogo.errors import ArogoError
from arogo.models import ProviderResponse, ToolCall, ToolGrant, Usage
from arogo.providers import DeterministicProvider
from arogo.resources import WorkspaceApproval, approve_workspace, revoke_resource
from arogo.store import Store


@pytest.fixture
def workspace(tmp_path, engine):
    directory = tmp_path / "work"
    directory.mkdir()
    resource = approve_workspace(
        engine.store,
        WorkspaceApproval(id="work", path=str(directory), read_only=False, approve=True),
    )
    return directory, resource


def grant(engine, name, resource=None, agent_id="pip"):
    tool = engine.tools.tools[name]
    agent = engine.store.agent(agent_id)
    item = ToolGrant(
        tool=name,
        digest=tool.digest(),
        resources={resource["id"]: resource["digest"]} if resource else {},
        justification="Explicit test operator approval",
    )
    revised = agent.model_copy(
        update={
            "allowed_tools": tuple(dict.fromkeys((*agent.allowed_tools, name))),
            "tool_grants": (*[g for g in agent.tool_grants if g.tool != name], item),
        }
    )
    engine.store.upgrade_agent(agent, revised)
    return revised


def invoke(engine, name, arguments, agent_id="pip", snapshot=None):
    run_id = engine.store.start(agent_id, "Explicit gateway test")
    call = ToolCall(id=str(uuid4()), name=name, arguments=arguments)
    try:
        result = asyncio.run(
            engine.tools.invoke(snapshot or engine.store.agent(agent_id), run_id, call, 16_384)
        )
    except BaseException:
        engine.store.finish(run_id, "failed")
        raise
    engine.store.finish(run_id, "succeeded")
    return json.loads(result)["data"], engine.store.run(run_id)


def test_create_read_edit_verify_and_conflict_detection(engine, workspace):
    directory, resource = workspace
    for name in ("file_create", "file_read", "file_edit"):
        grant(engine, name, resource)
    created, run = invoke(
        engine,
        "file_create",
        {"workspace": "work", "path": "lesson.txt", "content": "Two plus two equals five."},
    )
    assert created["verified"] and run["tool_receipts"][0]["version"] == "2"
    read, _ = invoke(engine, "file_read", {"workspace": "work", "path": "lesson.txt"})
    assert read["text"] == "Two plus two equals five."
    edited, _ = invoke(
        engine,
        "file_edit",
        {
            "workspace": "work",
            "path": "lesson.txt",
            "sha256": read["sha256"],
            "old": "five",
            "new": "four",
        },
    )
    final = directory.joinpath("lesson.txt").read_bytes()
    assert edited["verified"] and final == b"Two plus two equals four."
    assert edited["sha256"] == hashlib.sha256(final).hexdigest()
    with pytest.raises(ArogoError, match="changed"):
        invoke(
            engine,
            "file_edit",
            {
                "workspace": "work",
                "path": "lesson.txt",
                "sha256": read["sha256"],
                "old": "four",
                "new": "five",
            },
        )
    with pytest.raises(ArogoError, match="exists"):
        invoke(
            engine,
            "file_create",
            {"workspace": "work", "path": "lesson.txt", "content": "overwrite"},
        )
    assert not list(directory.glob(".arogo-*.tmp"))


@pytest.mark.parametrize(
    "path",
    [
        "../outside.txt",
        "/outside.txt",
        "a/../../outside.txt",
        "a\\outside.txt",
        "file:stream",
        "CON",
        "nul.txt",
        "trailing.",
        "trailing ",
        ".env",
        ".aws/credentials",
        ".git/config",
    ],
)
def test_unsafe_and_credential_paths_are_rejected(engine, workspace, path):
    _, resource = workspace
    grant(engine, "file_read", resource)
    with pytest.raises(ArogoError) as caught:
        invoke(engine, "file_read", {"workspace": "work", "path": path})
    assert caught.value.code == "path_denied"


def test_scopes_revocation_schema_changes_and_read_only_resources(engine, workspace):
    directory, resource = workspace
    directory.joinpath("a.txt").write_text("visible")
    snapshot = grant(engine, "file_read", resource)
    with pytest.raises(ArogoError) as caught:
        invoke(engine, "file_read", {"workspace": "other", "path": "a.txt"})
    assert caught.value.code == "resource_denied"
    old = engine.tools.tools["file_read"]
    schema = old.input_model.model_json_schema()
    schema["properties"]["path"]["maxLength"] = 1  # Prose alone no longer counts.
    engine.tools.tools["file_read"] = replace(old, input_schema=schema)
    with pytest.raises(ArogoError) as caught:
        invoke(engine, "file_read", {"workspace": "work", "path": "a.txt"})
    assert caught.value.code == "tool_grant_required"
    engine.tools.tools["file_read"] = old
    agent = engine.store.agent("pip")
    engine.store.upgrade_agent(
        agent, agent.model_copy(update={"allowed_tools": ("add",), "tool_grants": ()})
    )
    with pytest.raises(ArogoError) as caught:
        invoke(engine, "file_read", {"workspace": "work", "path": "a.txt"}, snapshot=snapshot)
    assert caught.value.code == "tool_denied"
    grant(engine, "file_read", resource)
    revoke_resource(engine.store, "work")
    with pytest.raises(ArogoError):
        invoke(engine, "file_read", {"workspace": "work", "path": "a.txt"})


def test_hardlinks_cannot_escape_workspace(engine, workspace, tmp_path):
    directory, resource = workspace
    outside = tmp_path / "private.txt"
    outside.write_text("SECRET OUTSIDE")
    os.link(outside, directory / "hardlink.txt")
    grant(engine, "file_read", resource)
    with pytest.raises(ArogoError, match="one link"):
        invoke(engine, "file_read", {"workspace": "work", "path": "hardlink.txt"})


def test_symlinks_cannot_escape_workspace(engine, workspace, tmp_path):
    directory, resource = workspace
    outside = tmp_path / "private.txt"
    outside.write_text("SECRET OUTSIDE")
    try:
        directory.joinpath("link.txt").symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"File symlinks unavailable on this host: {exc}")
    grant(engine, "file_read", resource)
    with pytest.raises(ArogoError):
        invoke(engine, "file_read", {"workspace": "work", "path": "link.txt"})


def test_search_and_complete_file_pagination(engine, workspace):
    directory, resource = workspace
    directory.joinpath("lesson.txt").write_text("Prime numbers: " + "x" * 5000)
    for name in ("file_search", "file_list", "file_read"):
        grant(engine, name, resource)
    matches, _ = invoke(engine, "file_search", {"workspace": "work", "path": ".", "query": "prime"})
    assert matches["matches"][0]["path"] == "lesson.txt"
    listing, _ = invoke(engine, "file_list", {"workspace": "work", "path": "."})
    assert listing["entries"][0]["name"] == "lesson.txt"
    content = ""
    offset = 0
    while offset is not None:
        result, _ = invoke(
            engine, "file_read", {"workspace": "work", "path": "lesson.txt", "offset": offset}
        )
        content += result["text"]
        following = result["next_offset"]
        assert following is None or following > offset  # Always onward, so this loop ends.
        offset = following
    assert content == directory.joinpath("lesson.txt").read_text()


def test_read_only_scope_and_write_uncertainty(engine, workspace):
    directory, resource = workspace
    readonly = approve_workspace(
        engine.store, WorkspaceApproval(id="readonly", path=str(directory), approve=True)
    )
    grant(engine, "file_create", readonly)
    with pytest.raises(ArogoError) as caught:
        invoke(
            engine,
            "file_create",
            {"workspace": "readonly", "path": "new.txt", "content": "not written"},
        )
    assert caught.value.code == "resource_denied"
    assert not directory.joinpath("new.txt").exists()
    resource_grant = grant(engine, "file_create", resource)
    run = engine.store.start("pip", "Interrupted write")
    engine.store.dispatch_tool(run, "inflight", engine.tools.tools["file_create"])
    engine.store.recover()
    assert engine.store.run(run)["tool_receipts"][0]["status"] == "uncertain"
    assert resource_grant.id == "pip"


def test_memory_isolation_provenance_search_and_restart(engine, config):
    engine.store.seed(config.model_copy(update={"id": "other"}))
    for agent_id in ("pip", "other"):
        for name in ("memory_put", "memory_get", "memory_search"):
            grant(engine, name, agent_id=agent_id)
    _, run = invoke(
        engine,
        "memory_put",
        {
            "key": "primes",
            "content": "A prime has two divisors.",
            "source": "lesson.txt",
            "expected_revision": 0,
        },
    )
    got, _ = invoke(engine, "memory_get", {"key": "primes"})
    assert got["source"] == "lesson.txt" and got["run_id"] == run["id"]
    found, _ = invoke(engine, "memory_search", {"query": "prime"})
    assert found["entries"][0]["key"] == "primes"
    isolated, _ = invoke(engine, "memory_search", {"query": "prime"}, agent_id="other")
    assert isolated["entries"] == []
    with pytest.raises(ArogoError, match="changed"):
        invoke(
            engine,
            "memory_put",
            {"key": "primes", "content": "overwrite", "source": "test", "expected_revision": 0},
        )
    engine.store = Store(engine.store.path)
    engine.tools.store = engine.store
    assert invoke(engine, "memory_get", {"key": "primes"})[0]["text"] == "A prime has two divisors."


def test_whole_batch_rejects_parent_escape_before_a_valid_write(engine, workspace):
    directory, resource = workspace
    grant(engine, "file_create", resource)
    grant(engine, "file_read", resource)

    class Provider(DeterministicProvider):
        async def complete(self, request):
            return ProviderResponse(
                request_id="batch",
                content="",
                tool_calls=(
                    ToolCall(
                        id="write",
                        name="file_create",
                        arguments={
                            "workspace": "work",
                            "path": "created.txt",
                            "content": "should not be written",
                        },
                    ),
                    ToolCall(
                        id="escape",
                        name="file_read",
                        arguments={"workspace": "work", "path": "../private.txt"},
                    ),
                ),
                finish_reason="tool_calls",
                usage=Usage(input_tokens=self.count_input_tokens(request), output_tokens=10),
            )

    engine.providers["deterministic"] = Provider()
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "Exercise the whole batch boundary"))
    assert caught.value.code == "path_denied" and not list(directory.iterdir())
    assert engine.store.run(caught.value.run_id)["tool_receipts"][0]["status"] == "denied"


def test_dispatch_is_durable_before_effect_with_exact_arguments(engine):
    original = engine.tools.tools["memory_put"]

    async def handler(args, context):
        receipt = context.store.run(context.run_id)["tool_receipts"][0]
        assert receipt["status"] == "running" and receipt["dispatched_at"]
        assert receipt["digest"] == original.digest() and receipt["effects"] == "local_write"
        assert json.loads(receipt["arguments"])["key"] == "trace"
        assert json.loads(receipt["resources"]) == {}
        return await original.handler(args, context)

    engine.tools.tools[original.name] = replace(original, handler=handler)
    grant(engine, original.name)
    _, run = invoke(
        engine,
        original.name,
        {
            "key": "trace",
            "content": "Synthetic knowledge",
            "source": "operator",
            "expected_revision": 0,
        },
    )
    assert run["tool_receipts"][0]["finished_at"]


def test_output_schema_validation_prevents_false_success(engine):
    from arogo.tools import Result

    original = engine.tools.tools["memory_get"]

    async def invalid(*args):
        return Result(data={"text": "missing required provenance"})

    engine.tools.tools[original.name] = replace(original, handler=invalid)
    grant(engine, original.name)
    with pytest.raises(ArogoError) as caught:
        invoke(engine, original.name, {"key": "x"})
    assert caught.value.code == "tool_failed"


def test_revocation_during_await_is_checked_before_effect(engine):
    async def check():
        started = asyncio.Event()
        proceed = asyncio.Event()
        original = engine.tools.tools["memory_put"]

        async def paused(args, context):
            started.set()
            await proceed.wait()
            context.check()
            return await original.handler(args, context)

        engine.tools.tools[original.name] = replace(original, handler=paused)
        snapshot = grant(engine, original.name)
        run = engine.store.start("pip", "Revocation check")
        task = asyncio.create_task(
            engine.tools.invoke(
                snapshot,
                run,
                ToolCall(
                    id="pending",
                    name=original.name,
                    arguments={
                        "key": "denied",
                        "content": "should never persist",
                        "source": "test",
                        "expected_revision": 0,
                    },
                ),
                4096,
            )
        )
        await started.wait()
        old = engine.store.agent("pip")
        engine.store.upgrade_agent(
            old, old.model_copy(update={"allowed_tools": ("add",), "tool_grants": ()})
        )
        proceed.set()
        with pytest.raises(ArogoError):
            await task
        with engine.store.connect() as db:
            assert db.execute("SELECT count(*) FROM knowledge").fetchone()[0] == 0

    asyncio.run(check())


def test_known_missing_file_reaches_the_same_bounded_engine_without_replay(engine, workspace):
    from test_engine import response, with_provider

    _, resource = workspace
    grant(engine, "file_read", resource)
    original = engine.tools.tools["file_read"]
    attempts = []

    async def missing(args, context):
        attempts.append(args.path)
        raise ArogoError(
            "file_missing", "Choose an existing file.", no_effect=True, recoverable=True
        )

    engine.tools.tools[original.name] = replace(original, handler=missing)

    def behavior(request):
        if request.messages[-1].role == "user":
            return response(
                request,
                calls=(
                    ToolCall(
                        id="missing",
                        name="file_read",
                        arguments={"workspace": "work", "path": "missing.txt"},
                    ),
                ),
            )
        assert json.loads(request.messages[-1].content)["error"]["code"] == "file_missing"
        return response(request, text="The file is missing. Choose another document.")

    provider = with_provider(engine, behavior)
    result = asyncio.run(engine.send("pip", "Read a missing file"))
    assert result["run"]["tool_receipts"][0]["status"] == "failed"
    assert len(provider.requests) == 2 and attempts == ["missing.txt"]


def test_uncertain_write_never_enters_the_recovery_loop(engine, workspace):
    from test_engine import response, with_provider

    _, resource = workspace
    grant(engine, "file_create", resource)
    original = engine.tools.tools["file_create"]

    async def uncertain(*args):
        raise ArogoError("unknown_write", "Inspect before retrying.", recoverable=True)

    engine.tools.tools[original.name] = replace(original, handler=uncertain)
    provider = with_provider(
        engine,
        lambda request: response(
            request,
            calls=(
                ToolCall(
                    id="write",
                    name="file_create",
                    arguments={"workspace": "work", "path": "a.txt", "content": "test"},
                ),
            ),
        ),
    )
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "Exercise uncertain write recovery"))
    assert len(provider.requests) == 1
    assert engine.store.run(caught.value.run_id)["tool_receipts"][0]["status"] == "uncertain"


def edit_in_memory(engine, workspace, monkeypatch, original, old, new):
    """Run file_edit over fixed bytes without requiring host handle privileges."""
    writes = []
    root = SimpleNamespace(read=lambda _: original, write=lambda *args: writes.append(args))
    monkeypatch.setattr("arogo.filesystem.Workspace", lambda _: root)
    _, resource = workspace
    grant(engine, "file_edit", resource)
    arguments = {
        "workspace": "work",
        "path": "example.txt",
        "sha256": hashlib.sha256(original).hexdigest(),
        "old": old,
        "new": new,
    }
    return writes, lambda: invoke(engine, "file_edit", arguments)


def test_lf_edit_of_a_crlf_file_keeps_its_line_endings(engine, workspace, monkeypatch):
    """The live Windows repair failure: the model echoed LF text for a CRLF file."""
    original = b"def add(a, b):\r\n    return a - b\r\n"
    writes, edit = edit_in_memory(
        engine,
        workspace,
        monkeypatch,
        original,
        "def add(a, b):\n    return a - b",
        "def add(a, b):\n    return a + b",
    )
    edit()
    assert writes == [("example.txt", b"def add(a, b):\r\n    return a + b\r\n", writes[0][2])]
    assert writes[0][2] == hashlib.sha256(original).hexdigest()


def test_mixed_line_endings_still_require_an_exact_match(engine, workspace, monkeypatch):
    writes, edit = edit_in_memory(
        engine, workspace, monkeypatch, b"first\r\nsecond\n", "first\nsecond", "changed"
    )
    with pytest.raises(ArogoError) as caught:
        edit()
    assert caught.value.code == "file_conflict" and caught.value.no_effect
    assert caught.value.recoverable and writes == []
    with engine.store.connect() as db:
        assert db.execute("SELECT status FROM tool_receipts").fetchone()[0] == "failed"


def test_a_conflicting_edit_returns_to_the_model_without_writing(engine, workspace):
    from test_engine import response, with_provider

    directory, resource = workspace
    for name in ("file_read", "file_edit"):
        grant(engine, name, resource)
    engine.store.upgrade_agent(
        engine.store.agent("pip"),
        engine.store.agent("pip").model_copy(
            update={"limits": engine.store.agent("pip").limits.model_copy(update={"max_steps": 6})}
        ),
    )
    directory.joinpath("note.txt").write_bytes(b"alpha beta")
    digest = hashlib.sha256(b"alpha beta").hexdigest()

    def behavior(request):
        last = request.messages[-1]
        if last.role == "user":
            arguments = {"workspace": "work", "path": "note.txt", "sha256": digest}
            return response(
                request,
                calls=(
                    ToolCall(
                        id="edit",
                        name="file_edit",
                        arguments=arguments | {"old": "gamma", "new": "x"},
                    ),
                ),
            )
        if last.tool_call_id == "edit":
            assert json.loads(last.content)["error"]["code"] == "file_conflict"
            return response(request, text="The text was not found; nothing changed.")
        raise AssertionError(last)

    provider = with_provider(engine, behavior)
    result = asyncio.run(engine.send("pip", "Edit the note"))
    assert result["run"]["status"] == "succeeded" and len(provider.requests) == 2
    assert [r["status"] for r in result["run"]["tool_receipts"]] == ["failed"]
    assert directory.joinpath("note.txt").read_bytes() == b"alpha beta"


def test_create_makes_missing_folders_but_never_passes_through_files_or_links(
    engine, workspace, tmp_path
):
    directory, resource = workspace
    grant(engine, "file_create", resource)
    invoke(engine, "file_create", {"workspace": "work", "path": "src/lib/a.js", "content": "a"})
    assert directory.joinpath("src/lib/a.js").read_text() == "a"
    directory.joinpath("plain.txt").write_text("x")
    with pytest.raises(ArogoError):
        invoke(
            engine, "file_create", {"workspace": "work", "path": "plain.txt/b.js", "content": "b"}
        )
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        directory.joinpath("linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating links requires privileges on this host")
    with pytest.raises(ArogoError):
        invoke(engine, "file_create", {"workspace": "work", "path": "linked/c.js", "content": "c"})
    assert not list(outside.iterdir())
