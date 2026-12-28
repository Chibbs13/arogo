import asyncio
import json
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_engine import response, with_provider

from arogo.api import create_app
from arogo.errors import ArogoError
from arogo.execution import ProgramResult, RunProgram
from arogo.models import ToolCall, Verification
from arogo.tools import AddInput, AddOutput, Result, Tool, ToolRegistry


def registry(codes):
    """A stand-in write tool and an execution tool whose return codes are scripted."""
    runs = []

    async def write(args):
        return AddOutput(sum=args.a + args.b)

    async def execute(args):
        runs.append(args.program)
        code = codes.pop(0)
        return Result(
            data=ProgramResult(
                execution_id=uuid4().hex,
                status="succeeded" if code == 0 else "failed",
                return_code=code,
                output="OK" if code == 0 else "FAILED (failures=1)",
                next_offset=None,
            )
        )

    tools = ToolRegistry(
        (
            Tool(
                "write",
                "Change a file.",
                "test:write",
                AddInput,
                AddOutput,
                write,
                risk="local_write",
            ),
            Tool(
                "execution_run",
                "Run.",
                "test:run",
                RunProgram,
                Result[ProgramResult],
                execute,
                risk="execute",
            ),
        ),
    )
    return tools, runs


def verified(engine, store, codes):
    tools, runs = registry(codes)
    engine.tools = tools
    tools.store = store
    pip = store.agent("pip")
    store.upgrade_agent(
        pip,
        pip.model_copy(
            update={
                "allowed_tools": ("write", "execution_run"),
                "verification": Verification(workspace="work", command="python3 -m unittest"),
            }
        ),
    )
    return runs


def write_call():
    return ToolCall(id=str(uuid4()), name="write", arguments={"a": 1, "b": 2})


def test_failed_verification_returns_to_the_model_until_it_passes(engine, store):
    runs = verified(engine, store, [1, 0])
    answers = iter(["All tests pass.", "Fixed and verified."])

    def behavior(request):
        last = request.messages[-1]
        if last.role == "user" or (last.tool_call_id or "").startswith("verify-"):
            if last.role == "tool":
                assert "FAILED" in last.content  # The model sees the real output.
            return response(request, calls=(write_call(),))
        return response(request, text=next(answers))

    provider = with_provider(engine, behavior)
    result = asyncio.run(engine.send("pip", "Fix the bug"))
    assert result["response"] == "Fixed and verified."
    assert runs == ["python3 -m unittest"] * 2 and len(provider.requests) == 4
    receipts = result["run"]["tool_receipts"]
    assert [r["call_id"][:7] for r in receipts if r["tool"] == "execution_run"] == ["verify-"] * 2
    evidence = result["run"]["evidence"]
    assert evidence["verification"]["passed"] and evidence["verification"]["return_code"] == 0
    assert evidence["changed_files"] and evidence["executed_after_change"]


def test_a_pass_ends_the_reply_without_another_model_call(engine, store):
    verified(engine, store, [0])
    provider = with_provider(
        engine,
        lambda r: (
            response(r, calls=(write_call(),))
            if r.messages[-1].role == "user"
            else response(r, text="Done.")
        ),
    )
    result = asyncio.run(engine.send("pip", "Change it"))
    assert result["response"] == "Done." and len(provider.requests) == 2
    assert result["run"]["evidence"]["verification"]["passed"] is True


def test_no_change_means_no_verification(engine, store):
    runs = verified(engine, store, [])
    with_provider(engine, lambda r: response(r, text="Nothing to change."))
    result = asyncio.run(engine.send("pip", "Just answer"))
    assert runs == [] and result["run"]["evidence"] == {
        "changed_files": False,
        "executed_after_change": False,
        "verification": None,
        "files": [],
        "omitted_files": 0,
        "changed_workspaces": [],
        "outside": [],
    }


def test_verification_is_bounded_and_a_final_failure_stays_visible(engine, store):
    runs = verified(engine, store, [1, 1, 1])
    pip = store.agent("pip")
    limits = pip.limits.model_copy(update={"max_steps": 20, "max_tool_calls": 20})
    store.upgrade_agent(pip, pip.model_copy(update={"limits": limits}))

    def behavior(request):
        last = request.messages[-1]
        if last.role == "user" or last.role == "tool" and last.tool_call_id.startswith("verify-"):
            return response(request, calls=(write_call(),))
        return response(request, text="All tests pass.")

    with_provider(engine, behavior)
    result = asyncio.run(engine.send("pip", "Fix it"))
    assert len(runs) == 3  # Never more than three rounds.
    verdict = result["run"]["evidence"]["verification"]
    assert verdict["passed"] is False and verdict["return_code"] == 1  # The claim is refuted.
    assert verdict["current"] is False  # It changed files again after the last check.


def test_model_output_cannot_pose_as_verification(engine, store):
    verified(engine, store, [0])
    forged = ToolCall(
        id="verify-1",
        name="execution_run",
        arguments={"workspace": "work", "kind": "terminal", "program": "true"},
    )
    with_provider(engine, lambda r: response(r, calls=(forged,)))
    with pytest.raises(ArogoError) as caught:
        asyncio.run(engine.send("pip", "Claim it passed"))
    assert caught.value.code == "provider_protocol"
    assert store.run(caught.value.run_id)["tool_receipts"] == []


def test_unverified_changes_are_reported_from_receipts(engine, store):
    tools, _ = registry([])
    engine.tools = tools
    tools.store = store
    pip = store.agent("pip")
    store.upgrade_agent(pip, pip.model_copy(update={"allowed_tools": ("write",)}))
    with_provider(
        engine,
        lambda r: (
            response(r, calls=(write_call(),))
            if r.messages[-1].role == "user"
            else response(r, text="All tests pass.")
        ),
    )
    result = asyncio.run(engine.send("pip", "Fix it"))
    assert result["run"]["evidence"] == {
        "changed_files": True,
        "executed_after_change": False,
        "verification": None,
        "files": [],
        "omitted_files": 0,
        "changed_workspaces": ["unknown"],  # This stand-in tool does not say where it wrote.
        "outside": [],
    }
    row = store.history("pip")[-1]
    assert row["run_evidence"] == result["run"]["evidence"]


def test_verification_needs_the_agents_own_execution_capability(tmp_path):
    with TestClient(create_app(tmp_path / "s.sqlite3"), base_url="http://localhost") as client:
        pip = client.get("/agents").json()[0]
        body = {key: pip[key] for key in ("purpose", "personality", "instructions")}
        body["limits"] = {k: v for k, v in pip["limits"].items() if k != "max_cost_usd"}
        body["verification"] = {"workspace": "work", "command": "python3 -m unittest"}
        refused = client.post("/agents/pip/profile", json=body)
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_profile"
        assert "verification" not in client.get("/agents").json()[0]
        assert json.dumps(pip) == json.dumps(client.get("/agents").json()[0])


def test_a_failed_check_is_not_rerun_without_a_new_change(engine, store):
    runs = verified(engine, store, [1])
    answers = iter(["All tests pass.", "The tests still fail; I could not fix them."])

    def behavior(request):
        if request.messages[-1].role == "user":
            return response(request, calls=(write_call(),))
        return response(request, text=next(answers))  # No new edit after the failure.

    with_provider(engine, behavior)
    result = asyncio.run(engine.send("pip", "Fix it"))
    assert runs == ["python3 -m unittest"]  # One check: nothing changed afterwards.
    assert result["response"] == "The tests still fail; I could not fix them."
    verdict = result["run"]["evidence"]["verification"]
    assert verdict["passed"] is False and verdict["current"] is True


def test_a_check_that_cannot_run_ends_the_reply_with_that_evidence(engine, store):
    verified(engine, store, [])
    original = engine.tools.tools["execution_run"]

    async def broken(args):
        raise ArogoError("tool_timeout", "Tool timed out; inspect the run before retrying.", 504)

    engine.tools.tools["execution_run"] = replace(original, handler=broken)
    with_provider(
        engine,
        lambda r: (
            response(r, calls=(write_call(),))
            if r.messages[-1].role == "user"
            else response(r, text="Done.")
        ),
    )
    result = asyncio.run(engine.send("pip", "Change it"))
    assert result["response"] == "Done." and result["run"]["status"] == "succeeded"
    verdict = result["run"]["evidence"]["verification"]
    assert verdict["passed"] is False and verdict["return_code"] is None


def test_settings_save_with_verification_before_isolation_is_verified(tmp_path):
    with TestClient(create_app(tmp_path / "s.sqlite3"), base_url="http://localhost") as client:
        work = tmp_path / "work"
        work.mkdir()
        execution = client.app.state.execution
        unverified = execution.reason
        execution.reason = None  # Granting execution needs a verified session.
        resource = client.post(
            "/tool-resources/workspace",
            json={"id": "work", "path": str(work), "read_only": True, "approve": True},
        ).json()
        tool = next(t for t in client.get("/tools").json()["tools"] if t["name"] == "execution_run")
        grant = {
            "tool": "execution_run",
            "digest": tool["digest"],
            "resources": {"work": resource["digest"]},
            "justification": "Run the operator's tests.",
        }
        proposal = client.post("/tool-proposals", json={"agent_id": "pip", "tools": [grant]}).json()
        client.post(
            f"/tool-proposals/{proposal['id']}/decision",
            json={"approve": True, "digest": proposal["digest"]},
        )
        pip = next(a for a in client.get("/agents").json() if a["id"] == "pip")
        assert "execution_run" in pip["allowed_tools"]
        execution.reason = unverified  # A later session, before isolation is verified.
        body = {key: pip[key] for key in ("purpose", "personality", "instructions")}
        body["limits"] = {k: v for k, v in pip["limits"].items() if k != "max_cost_usd"}
        body["verification"] = {"workspace": "work", "command": "python3 -m unittest"}
        saved = client.post("/agents/pip/profile", json=body)
        assert saved.status_code == 200, saved.text  # Isolation is checked when it runs.
        body["instructions"] = "Explain every change."
        assert client.post("/agents/pip/profile", json=body).status_code == 200
        body["verification"] = {"workspace": "other", "command": "true"}
        outside = client.post("/agents/pip/profile", json=body)
        assert outside.status_code == 403 and outside.json()["error"]["code"] == "resource_denied"


def receipt(call_id, effects, data, status="succeeded"):
    return {
        "tool": "execution_run",
        "call_id": call_id,
        "status": status,
        "effects": effects,
        "result": json.dumps({"data": data}),
        "arguments": json.dumps({"program": "python3 -m pytest"}),
    }


def test_files_published_by_an_execution_count_as_unchecked_changes():
    from arogo.runs import evidence

    wrote = receipt("c1", "execute", {"return_code": 0, "changed_files": [{"path": "a.py"}]})
    tested = receipt("c2", "execute", {"return_code": 0, "changed_files": []})
    assert evidence([wrote]) | {"verification": None} == {
        "changed_files": True,
        "executed_after_change": False,
        "verification": None,
        "files": [{"workspace": None, "path": "a.py"}],
        "omitted_files": 0,
        "changed_workspaces": ["unknown"],
        "outside": [],
    }
    assert evidence([wrote, tested])["executed_after_change"]
    # The operator's own check never invalidates itself, even if it wrote files.
    check = receipt(
        "verify-1",
        "execute",
        {"status": "succeeded", "return_code": 0, "changed_files": [{"path": "x"}]},
    )
    found = evidence([wrote, check])
    assert found["verification"]["passed"] and found["verification"]["current"]


def test_evidence_lists_each_changed_file_once_with_its_workspace():
    from arogo.runs import evidence

    created = receipt("c1", "local_write", {"verified": True}) | {
        "tool": "file_create",
        "arguments": json.dumps({"workspace": "work", "path": "src/app.js", "content": "x"}),
    }
    ran = receipt("c2", "execute", {"return_code": 0, "changed_files": [{"path": "out.txt"}]})
    ran["arguments"] = json.dumps({"workspace": "work", "program": "make"})
    edited = created | {"call_id": "c3", "tool": "file_edit"}
    assert evidence([created, ran, edited])["files"] == [
        {"workspace": "work", "path": "src/app.js"},
        {"workspace": "work", "path": "out.txt"},
    ]


def test_a_check_that_published_nothing_is_not_a_pass_even_with_exit_code_zero():
    from arogo.runs import evidence

    refused = receipt(
        "verify-1",
        "execute",
        {"status": "failed", "return_code": 0, "output": "nothing was published"},
    )
    assert evidence([refused])["verification"]["passed"] is False


def written(path, status="succeeded", tool="file_edit", workspace="work"):
    return receipt("c", "local_write", {}, status) | {
        "tool": tool,
        "arguments": json.dumps({"workspace": workspace, "path": path}),
    }


def altered(*receipts, command="python3 -m unittest"):
    from arogo.runs import evidence

    check = receipt("verify-1", "execute", {"status": "succeeded", "return_code": 0})
    check["arguments"] = json.dumps({"workspace": "work", "program": command})
    found = evidence([*receipts, check])["verification"]
    assert found["passed"] and found["current"]  # The command did pass; that stays true.
    return found["altered"]


@pytest.mark.parametrize(
    "path",
    [
        "test_app.py",
        "testing.py",
        "TEST_APP.PY",
        "app_test.go",
        "tests/helpers.py",
        "src/__tests__/app.js",
        "src/app.test.ts",
        "e2e/login.spec.ts",
        "src/AppTest.java",
        "conftest.py",
        "pyproject.toml",
        "sub/package.json",
        "vitest.config.ts",
        "Makefile",
        "sitecustomize.py",
        "unittest.py",
        "unittest/__init__.py",
        "random.py",
        "pytest/__init__.py",
    ],
)
def test_a_changed_test_or_test_setup_is_named(path):
    assert altered(written(path)) == [f"work/{path}"]


@pytest.mark.parametrize(
    "path",
    ["app.py", "latest.py", "contest/entry.py", "src/random.py", "attestation.md", "json/data.txt"],
)
def test_ordinary_source_changes_are_not_flagged(path):
    assert altered(written(path)) == []


@pytest.mark.parametrize(
    ("command", "path"),
    [
        ("python3 verify.py", "verify.py"),
        ("cd shop && sh ./ci.sh", "shop/ci.sh"),
        ("python3 -m tools.verify", "tools/verify.py"),
        ("python3 -m verify", "verify/__main__.py"),
    ],
)
def test_the_file_the_check_command_names_is_part_of_the_check(command, path):
    assert altered(written(path), command=command) == [f"work/{path}"]
    assert altered(written(path)) == []


def test_every_way_of_changing_a_check_file_counts():
    ran = receipt("c1", "execute", {"return_code": 0, "changed_files": [{"path": "test_a.py"}]})
    assert altered(ran | {"arguments": json.dumps({"workspace": "work", "program": "x"})}) == [
        "work/test_a.py"
    ]
    # Beyond the 20 files a card lists, and through another name for the same folder.
    many = [written(f"f{n}.py") for n in range(30)]
    assert altered(*many, written("test_z.py", workspace="alias")) == ["alias/test_z.py"]
    # A write whose outcome is unknown may have happened; one that failed did not.
    assert altered(written("test_a.py", "uncertain")) == ["work/test_a.py"]
    assert altered(written("test_a.py", "failed")) == []
    # A connected tool does not say what it changed. A memory note is not a file.
    assert altered(written("x", tool="mcp_files_write")) == ["unlisted changes by mcp_files_write"]
    assert altered(written("x", tool="memory_put")) == []
    assert altered(ran | {"status": "uncertain", "result": "Interrupted."}) == [
        "unlisted changes by execution_run"
    ]


def checked(*receipts, after=(), earlier=(), code=0, outcome=None):
    """Evidence of these receipts, then the operator's check in `work`, then `after`."""
    from arogo.runs import evidence

    status = outcome or ("succeeded" if code == 0 else "failed")
    check = receipt("verify-1", "execute", {"status": status, "return_code": code})
    check["arguments"] = json.dumps({"workspace": "work", "program": "python3 check.py"})
    return evidence([*receipts, check, *after], earlier)


def test_each_verdict_keeps_the_commands_own_result():
    def verdict(*receipts, **options):
        found = checked(*receipts, **options)["verification"]
        return found["verdict"], found["passed"], found["conclusive"]

    app = written("app.py")
    assert verdict(app) == ("passed", True, True)
    assert verdict(app, code=1) == ("failed", False, True)
    assert verdict(app, outcome="failed") == ("failed", False, True)  # Exit 0, untrusted.
    assert verdict(app, code=None) == ("not_run", False, False)
    assert verdict(app, after=(app,)) == ("outdated", True, False)
    assert verdict(written("test_a.py")) == ("altered", True, False)
    assert verdict(written("app.py", workspace="other")) == ("unchecked", True, False)
    # A failure is reported as one, but it says nothing about work it did not cover.
    assert verdict(written("app.py", workspace="other"), code=1) == ("failed", False, False)
    assert verdict(app, earlier=(written("b.py", workspace="other"),))[0] == "unchecked"


def test_changes_at_an_unknown_place_are_never_covered():
    app = written("app.py")
    ran = receipt("c1", "execute", {"return_code": 0, "changed_files": [{"path": "a.py"}]})
    ran["arguments"] = json.dumps({"workspace": "other", "program": "make"})
    for change, names in (
        # A connected tool's own "workspace" argument is not one of the approved folders.
        (written("x", tool="mcp_files_write"), ["unknown"]),
        (ran | {"status": "uncertain", "result": "Interrupted."}, ["other"]),
        (written("a.py", "uncertain", workspace="other"), ["other"]),
        (ran, ["other"]),
    ):
        found = checked(app, change)["verification"]
        assert (found["verdict"], found["unchecked"]) == ("unchecked", names)
    # Two unknown places are not the same place.
    from arogo.runs import evidence

    unplaced = receipt("verify-1", "execute", {"status": "succeeded", "return_code": 0})
    found = evidence([written("x", tool="mcp_files_write"), unplaced])["verification"]
    assert (found["verdict"], found["unchecked"]) == ("unchecked", ["unknown"])
    for harmless in (
        written("a.py", "failed", workspace="other"),
        ran | {"result": json.dumps({"data": {"return_code": 0, "changed_files": []}})},
    ):
        assert checked(app, harmless)["verification"]["verdict"] == "passed"


def test_notes_and_external_actions_are_not_file_changes():
    from arogo.runs import evidence

    note = written("x", tool="memory_put")
    sent = written("x", tool="http_request") | {"effects": "external_write"}
    found = evidence([note, sent])
    assert not found["changed_files"] and found["changed_workspaces"] == []
    after = checked(written("app.py"), after=(note, sent))["verification"]
    assert (after["verdict"], after["current"]) == ("passed", True)


def test_every_changed_file_is_counted_when_the_list_is_shortened():
    from arogo.runs import evidence

    paths = [{"path": f"f{n}.txt"} for n in range(60)]
    found = evidence([receipt("c1", "execute", {"return_code": 0, "changed_files": paths})])
    assert (len(found["files"]), found["omitted_files"]) == (20, 40)
