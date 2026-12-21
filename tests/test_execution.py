import asyncio
import base64
import json
import os
from types import SimpleNamespace

import pytest
from test_native_tools import grant, invoke

from arogo.errors import ArogoError
from arogo.execution import ExecutionBackend, RunProgram
from arogo.resources import WorkspaceApproval, approve_workspace
from arogo.tools import ToolContext


@pytest.fixture
def execution(engine):
    backend = ExecutionBackend(engine.store)
    engine.tools.tools.update({t.name: t for t in backend.tools()})
    engine.tools.operator_grants |= {"execution:run", "execution:inspect"}
    return backend


def test_execution_defaults_disabled_and_does_not_fall_back_to_host(engine, execution):
    assert execution.unavailable()
    with pytest.raises(ArogoError):
        invoke(
            engine, "execution_run", {"workspace": "work", "kind": "python", "program": "print(1)"}
        )
    with engine.store.connect() as db:
        assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 0


def test_missing_isolation_leaves_backend_disabled(execution, monkeypatch):
    async def fail(*args):
        raise OSError("not installed")

    monkeypatch.setattr(execution, "utility", fail)
    assert not asyncio.run(execution.verify())["available"]
    assert execution.unavailable()


def test_isolation_command_has_kernel_limits_and_no_writable_host_bind():
    command = ExecutionBackend.command(
        "arogo-exec-test", "/isolated-stage", "python", "print(1)", 3
    )
    for required in (
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--assert-userns-disabled",
        "--die-with-parent",
        "--clearenv",
        "--property=MemoryMax=268435456",
        "--property=TasksMax=16",
        "--property=KillMode=control-group",
        "--property=RuntimeMaxSec=3",
    ):
        assert required in command
    assert "--bind" not in command and "--ro-bind" in command
    assert command.count("--size") == 2
    assert "memory.max" in command[command.index("-c") + 1]
    environment = ExecutionBackend.environment()
    assert "OPENAI_API_KEY" not in environment and "AROGO_OPERATOR_TOKEN" not in environment


def fake_process(record, returncode=0):
    stream = asyncio.StreamReader()
    stream.feed_data(json.dumps(record).encode())
    stream.feed_eof()

    async def wait():
        return returncode

    return SimpleNamespace(stdout=stream, returncode=returncode, wait=wait)


@pytest.mark.parametrize(
    "record",
    [
        {"return_code": 0, "output": "", "artifacts": {"unplanned.txt": "c2VjcmV0"}},
        {"return_code": 0, "output": "x" * 65537, "artifacts": {}},
        {"return_code": "0", "output": "", "artifacts": {}},
        {"return_code": 0, "output": "", "artifacts": {"result.txt": "!invalid!"}},
    ],
)
def test_forged_exports_never_publish(engine, execution, tmp_path, monkeypatch, record):
    directory, resource, context = staged_context(engine, tmp_path)
    execution.reason = None

    async def launch(*args):
        return fake_process(record)

    async def stop(*args):
        return True

    monkeypatch.setattr(execution, "launch", launch)
    monkeypatch.setattr(execution, "stop_unit", stop)
    monkeypatch.setattr(execution, "stage", lambda *args: {})

    async def mapped(*args):
        return "/stage"

    monkeypatch.setattr(execution, "linux_path", mapped)
    with pytest.raises((ArogoError, ValueError)):
        asyncio.run(
            execution.run(
                RunProgram(
                    workspace="work", kind="python", program="print(1)", artifacts=("result.txt",)
                ),
                context,
            )
        )
    assert not list(directory.iterdir()) and not execution.active
    with engine.store.connect() as db:
        assert db.execute("SELECT status FROM executions").fetchone()[0] == "uncertain"


def staged_context(engine, tmp_path):
    directory = tmp_path / "work"
    directory.mkdir()
    resource = approve_workspace(
        engine.store,
        WorkspaceApproval(id="work", path=str(directory), read_only=False, approve=True),
    )
    run = engine.store.start("pip", "Execution check")
    return (
        directory,
        resource,
        ToolContext("pip", run, "exec", engine.store, {"work": resource}, lambda: None),
    )


def test_staging_failure_never_leaves_a_running_execution(engine, execution, tmp_path, monkeypatch):
    _, _, context = staged_context(engine, tmp_path)
    execution.reason = None

    def fail(*args):
        raise OSError("locked input")

    monkeypatch.setattr(execution, "stage", fail)
    with pytest.raises(ArogoError) as caught:
        asyncio.run(
            execution.run(RunProgram(workspace="work", kind="python", program="print(1)"), context)
        )
    assert caught.value.no_effect
    with engine.store.connect() as db:
        assert db.execute("SELECT status FROM executions").fetchone()[0] == "failed"


def test_artifact_aliases_are_normalized_and_duplicates_rejected():
    value = RunProgram(workspace="work", kind="python", program="pass", artifacts=("./result.txt",))
    assert value.artifacts == ("result.txt",)
    with pytest.raises(ArogoError):
        RunProgram(
            workspace="work",
            kind="python",
            program="pass",
            artifacts=("./result.txt", "result.txt"),
        )


def test_unconfirmed_cleanup_cannot_return_success(engine, execution, tmp_path, monkeypatch):
    _, _, context = staged_context(engine, tmp_path)
    execution.reason = None
    monkeypatch.setattr(execution, "stage", lambda *args: {})

    async def mapped(*args):
        return "/stage"

    async def stop(*args):
        return False

    async def launch(*args):
        return fake_process({"return_code": 0, "output": "done", "artifacts": {}})

    monkeypatch.setattr(execution, "linux_path", mapped)
    monkeypatch.setattr(execution, "launch", launch)
    monkeypatch.setattr(execution, "stop_unit", stop)
    with pytest.raises(ArogoError) as caught:
        asyncio.run(
            execution.run(RunProgram(workspace="work", kind="python", program="pass"), context)
        )
    assert caught.value.code == "execution_cleanup"
    with engine.store.connect() as db:
        assert db.execute("SELECT status FROM executions").fetchone()[0] == "uncertain"


def test_failed_receipt_write_cannot_erase_published_side_effects(
    engine, execution, tmp_path, monkeypatch
):
    _, _, context = staged_context(engine, tmp_path)
    execution.reason = None
    published = []
    root = SimpleNamespace(write=lambda *args: published.append(args))
    monkeypatch.setattr("arogo.execution.Workspace", lambda _: root)
    monkeypatch.setattr(execution, "stage", lambda *args: {})

    async def mapped(*args):
        return "/stage"

    async def stop(*args):
        return True

    async def launch(*args):
        return fake_process(
            {
                "return_code": 0,
                "output": "done",
                "artifacts": {"result.txt": base64.b64encode(b"artifact").decode()},
            }
        )

    def failed_record(*args):
        raise OSError("Simulated final receipt failure")

    monkeypatch.setattr(execution, "linux_path", mapped)
    monkeypatch.setattr(execution, "launch", launch)
    monkeypatch.setattr(execution, "stop_unit", stop)
    monkeypatch.setattr(execution, "record", failed_record)
    with pytest.raises(OSError):
        asyncio.run(
            execution.run(
                RunProgram(
                    workspace="work", kind="python", program="pass", artifacts=("result.txt",)
                ),
                context,
            )
        )
    assert published and not execution.active
    with engine.store.connect() as db:
        assert db.execute("SELECT status FROM executions").fetchone()[0] == "uncertain"


def test_execution_output_is_agent_isolated_and_crash_recovery_is_uncertain(
    engine, execution, config, tmp_path
):
    engine.store.seed(config.model_copy(update={"id": "other"}))
    _, _, context = staged_context(engine, tmp_path)
    run = context.run_id
    with engine.store.connect() as db:
        db.execute(
            (
                "INSERT INTO executions(id,agent_id,run_id,resource_id,status,output) "
                "VALUES(?,?,?,?,?,?)"
            ),
            ("a" * 32, "pip", run, "work", "running", "PRIVATE"),
        )
    engine.store.recover()
    assert execution.row("a" * 32, "pip")["status"] == "uncertain"
    grant(engine, "execution_output", agent_id="other")
    with pytest.raises(ArogoError, match="no such execution"):
        invoke(engine, "execution_output", {"execution_id": "a" * 32}, "other")


@pytest.mark.skipif(
    os.environ.get("AROGO_TEST_ISOLATION") != "1",
    reason="Explicit opt-in requires installed kernel isolation; never runs arbitrary host code",
)
def test_real_os_isolation_limits_artifacts_and_cleanup(engine, execution, tmp_path):
    async def check():
        assert (await execution.verify())["available"], execution.reason
        directory, _, context = staged_context(engine, tmp_path)
        program = (
            "import os,socket; assert not os.path.exists('/home'); assert not "
            "os.path.exists('/mnt'); assert not os.environ.get('OPENAI_API_KEY'); "
            "open('result.txt','w').write(str(sum(range(101)))); "
            "print('done')"
        )
        result = await execution.run(
            RunProgram(workspace="work", kind="python", program=program, artifacts=("result.txt",)),
            context,
        )
        assert (
            result.data["status"] == "succeeded"
            and directory.joinpath("result.txt").read_text() == "5050"
        )
        # A forked sleeper is owned by the same cgroup; cancellation cleans descendants.
        task = asyncio.create_task(
            execution.run(
                RunProgram(
                    workspace="work",
                    kind="python",
                    program=(
                        "import subprocess,time; "
                        "subprocess.Popen(['/usr/bin/sleep','60']); "
                        "print('ready',flush=True); "
                        "time.sleep(60)"
                    ),
                    seconds=5,
                ),
                context,
            )
        )
        for _ in range(100):
            if execution.active:
                break
            await asyncio.sleep(0.02)
        assert execution.active
        unit = next(iter(execution.active.values()))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not execution.active
        code, output = await execution.utility(
            ["/usr/bin/systemctl", "--user", "show", unit, "--property=ActiveState", "--value"]
        )
        assert output.strip() in {"inactive", "failed", ""} and code in {0, 1, 4}
        # Host changes are published only from declared artifacts after successful execution.
        assert list(directory.iterdir()) == [directory / "result.txt"]

    asyncio.run(check())


@pytest.mark.skipif(
    os.environ.get("AROGO_TEST_ISOLATION") != "1",
    reason="Requires explicitly opted-in OS isolation",
)
@pytest.mark.parametrize(
    "program",
    [
        "open('/work/huge','wb').write(b'x'*(32*1024*1024))",
        "x=bytearray(512*1024*1024)",
        "print('x'*100000)",
        "while True: pass",
        "import os; os.symlink('/usr/bin/python3','escape')",
        "import subprocess; [subprocess.Popen(['/usr/bin/sleep','20']) for _ in range(32)]",
    ],
)
def test_real_isolation_stops_resource_abuse_and_artifact_escape(
    engine, execution, tmp_path, program
):
    async def check():
        assert (await execution.verify())["available"]
        directory, _, context = staged_context(engine, tmp_path)
        result = await execution.run(
            RunProgram(
                workspace="work", kind="python", program=program, seconds=2, artifacts=("escape",)
            ),
            context,
        )
        assert result.data["status"] == "failed" and not list(directory.iterdir())
        assert not execution.active

    asyncio.run(check())
