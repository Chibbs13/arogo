import asyncio
import base64
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from test_native_tools import grant, invoke

from arogo.errors import ArogoError
from arogo.execution import ExecutionBackend, RunProgram
from arogo.providers import DeterministicProvider
from arogo.resources import WorkspaceApproval, approve_workspace
from arogo.tools import ToolContext


async def wait_for_isolated_child(execution, unit):
    """Observe a real descendant, rather than merely a pending launch request."""
    probe = (
        "from pathlib import Path; import sys\n"
        "group=Path('/sys/fs/cgroup')/sys.argv[1].lstrip('/')\n"
        "for pid in group.joinpath('cgroup.procs').read_text().split()[:16]:\n"
        " try:\n"
        "  args=Path('/proc',pid,'cmdline').read_bytes().split(b'\\0')\n"
        "  if args[:2]==[b'/usr/bin/sleep',b'60']: print('ready'); break\n"
        " except OSError: pass\n"
    )
    deadline = time.monotonic() + 4
    observed = ""
    while time.monotonic() < deadline:
        code, output = await execution.utility(
            ["/usr/bin/systemctl", "--user", "show", unit, "--property=ControlGroup", "--value"]
        )
        if code == 0 and output.strip().startswith("/"):
            code, output = await execution.utility(
                ["/usr/bin/python3", "-I", "-S", "-c", probe, output.strip()]
            )
            if code == 0 and output.strip() == "ready":
                return
        observed = output[-1000:]
        await asyncio.sleep(0.05)
    pytest.fail("The isolated child was not observed before the readiness deadline: " + observed)


@pytest.fixture
def execution(engine):
    backend = ExecutionBackend(engine.store)
    engine.tools.tools.update({t.name: t for t in backend.tools()})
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
    result = asyncio.run(execution.verify())
    assert not result["available"]
    assert execution.unavailable()
    assert "bubblewrap" in result["reason"] and "systemd" in result["reason"]
    if os.name == "nt":
        assert "WSL" in result["reason"]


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
        "--property=MemorySwapMax=0",
        "--property=TasksMax=64",
        "--property=KillMode=control-group",
        "--property=RuntimeMaxSec=3",
    ):
        assert required in command
    assert "--bind" not in command and "--ro-bind" in command
    shared = command.index("/usr/share/nodejs")  # Node's own read-only runtime files only.
    assert command[shared - 1] == "--ro-bind-try" and "/usr/share" not in command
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


def export(changed=None, **extra):
    return {
        "return_code": 0,
        "output": "",
        "changed": changed or {},
        "skipped": [],
        "problem": None,
    } | extra


@pytest.mark.parametrize(
    "record",
    [
        export({"../escape.txt": "c2VjcmV0"}),
        export({"./result.txt": "c2VjcmV0"}),
        export({"__pycache__/x.pyc": "c2VjcmV0"}),
        export({"result.txt": "!invalid!"}),
        export({"result.txt": base64.b64encode(b"x" * 262_145).decode()}),
        export({f"f{i}.txt": "eA==" for i in range(101)}),
        export(output="x" * 65537),
        export(return_code="0"),
        export(skipped="not a list"),
        {"return_code": 0, "output": "", "artifacts": {}},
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
            execution.run(RunProgram(workspace="work", kind="python", program="print(1)"), context)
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


def test_unconfirmed_cleanup_cannot_return_success(engine, execution, tmp_path, monkeypatch):
    _, _, context = staged_context(engine, tmp_path)
    execution.reason = None
    monkeypatch.setattr(execution, "stage", lambda *args: {})

    async def mapped(*args):
        return "/stage"

    async def stop(*args):
        return False

    async def launch(*args):
        return fake_process(export(output="done"))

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

    def missing(path):
        raise ArogoError("file_missing", "missing", recoverable=True)

    root = SimpleNamespace(
        read=missing, makedirs=lambda path: None, write=lambda *args: published.append(args)
    )
    monkeypatch.setattr("arogo.execution.Workspace", lambda _: root)
    monkeypatch.setattr(execution, "stage", lambda *args: {})

    async def mapped(*args):
        return "/stage"

    async def stop(*args):
        return True

    async def launch(*args):
        return fake_process(
            export({"result.txt": base64.b64encode(b"artifact").decode()}, output="done")
        )

    def failed_record(*args):
        raise OSError("Simulated final receipt failure")

    monkeypatch.setattr(execution, "linux_path", mapped)
    monkeypatch.setattr(execution, "launch", launch)
    monkeypatch.setattr(execution, "stop_unit", stop)
    monkeypatch.setattr(execution, "record", failed_record)
    with pytest.raises(OSError):
        asyncio.run(
            execution.run(RunProgram(workspace="work", kind="python", program="pass"), context)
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
def test_real_os_isolation_limits_publication_and_cleanup(engine, execution, tmp_path):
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
            RunProgram(workspace="work", kind="python", program=program), context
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
        try:
            await wait_for_isolated_child(execution, unit)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not execution.active
        code, output = await execution.utility(
            ["/usr/bin/systemctl", "--user", "show", unit, "--property=ActiveState", "--value"]
        )
        assert output.strip() in {"inactive", "failed", ""} and code in {0, 1, 4}
        # A cancelled execution publishes nothing; only the successful run's file remains.
        assert list(directory.iterdir()) == [directory / "result.txt"]

    asyncio.run(check())


@pytest.mark.skipif(
    os.environ.get("AROGO_TEST_ISOLATION") != "1",
    reason="Requires explicitly opted-in OS isolation",
)
def test_real_gateway_denial_and_filesystem_network_credential_isolation(
    engine, execution, tmp_path, monkeypatch
):
    from arogo.models import ToolCall

    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-isolation-canary")

    async def check():
        assert (await execution.verify())["available"], execution.reason
        directory, resource, context = staged_context(engine, tmp_path)
        directory.joinpath("lesson.txt").write_text("approved input", encoding="utf-8")
        directory.joinpath(".env").write_text("synthetic credential", encoding="utf-8")
        outside = tmp_path / "private.txt"
        outside.write_text("outside scope", encoding="utf-8")
        mapped = await execution.linux_path(outside)
        program = (
            "import os,socket; "
            "assert open('/input/lesson.txt').read() == 'approved input'; "
            "assert not os.path.exists('/input/.env'); "
            f"assert not os.path.exists({mapped!r}); "
            "assert not os.path.exists('/mnt'); assert not os.path.exists('/home'); "
            "assert not os.environ.get('OPENAI_API_KEY'); "
            "assert not os.environ.get('AROGO_OPERATOR_TOKEN')\n"
            "try: open('/input/lesson.txt','w'); raise AssertionError('input writable')\n"
            "except OSError: pass\n"
            "s=socket.socket(); s.settimeout(0.1)\n"
            "try: s.connect(('1.1.1.1',443)); raise AssertionError('network escaped')\n"
            "except OSError: pass\nprint('isolated')"
        )
        call = ToolCall(
            id="denied",
            name="execution_run",
            arguments={"workspace": "work", "kind": "python", "program": program},
        )
        with pytest.raises(ArogoError) as caught:
            await engine.tools.invoke(engine.store.agent("pip"), context.run_id, call, 4096)
        assert caught.value.code == "tool_denied"
        with engine.store.connect() as db:
            assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 0
        agent = grant(engine, "execution_run", resource)
        result = json.loads(
            await engine.tools.invoke(
                agent, context.run_id, call.model_copy(update={"id": "approved"}), 4096
            )
        )
        assert result["data"]["status"] == "succeeded"
        assert result["data"]["output"].strip() == "isolated"
        assert directory.joinpath("lesson.txt").read_text() == "approved input"
        assert outside.read_text() == "outside scope"
        assert [r["status"] for r in engine.store.run(context.run_id)["tool_receipts"]] == [
            "denied",
            "succeeded",
        ]

    asyncio.run(check())


@pytest.mark.skipif(
    os.environ.get("AROGO_TEST_ISOLATION") != "1",
    reason="Requires explicitly opted-in OS isolation and a real process restart",
)
def test_real_process_interruption_and_restart_preserve_uncertain_effects(
    engine, execution, tmp_path
):
    from arogo.store import Store

    driver = """
import asyncio,sys
from pathlib import Path
from arogo.engine import Engine
from arogo.execution import ExecutionBackend
from arogo.models import ToolCall
from arogo.providers import DeterministicProvider
from arogo.store import Store
from arogo.tools import default_registry

async def run():
    store = Store(Path(sys.argv[1]))
    backend = ExecutionBackend(store)
    assert (await backend.verify())['available'], backend.reason
    registry = default_registry()
    registry.tools.update({tool.name: tool for tool in backend.tools()})
    engine = Engine(store, {'deterministic': DeterministicProvider()}, registry)
    run_id = store.start('pip', 'Interrupted isolated workload')
    await registry.invoke(store.agent('pip'), run_id, ToolCall(
        id='interrupted', name='execution_run', arguments={
            'workspace': 'work', 'kind': 'python', 'seconds': 6,
            'program': (
                "import subprocess,time; subprocess.Popen(['/usr/bin/sleep','60']); "
                "time.sleep(60)"
            )
        }), 4096)

if sys.argv[2:] == ['--recover']:
    Store(Path(sys.argv[1])).recover()
else:
    asyncio.run(run())
"""

    async def check():
        assert (await execution.verify())["available"], execution.reason
        _, resource, context = staged_context(engine, tmp_path)
        engine.store.finish(context.run_id, "succeeded")
        grant(engine, "execution_run", resource)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("AROGO_", "OPENAI_", "ANTHROPIC_"))
        }
        driver_temp = tmp_path / "driver-temp"
        driver_temp.mkdir()
        env.update({name: str(driver_temp) for name in ("TMPDIR", "TEMP", "TMP")})
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            driver,
            str(engine.store.path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        unit = None
        try:
            deadline = time.monotonic() + 10
            row = None
            while time.monotonic() < deadline and process.returncode is None:
                with engine.store.connect() as db:
                    row = db.execute("SELECT * FROM executions WHERE status='running'").fetchone()
                if row:
                    break
                await asyncio.sleep(0.05)
            assert row is not None, "The isolated driver did not dispatch an execution"
            unit = "arogo-exec-" + row["id"]
            await wait_for_isolated_child(execution, unit)
            process.kill()  # Simulate an ungraceful application stop, not normal cancellation.
            await asyncio.wait_for(process.wait(), 3)
            recovery = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                driver,
                str(engine.store.path),
                "--recover",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            try:
                recovered, _ = await asyncio.wait_for(recovery.communicate(), 5)
                assert recovery.returncode == 0, recovered.decode(errors="replace")
            finally:
                if recovery.returncode is None:
                    recovery.kill()
                    await recovery.communicate()
            restarted = Store(engine.store.path)
            run = restarted.run(row["run_id"])
            assert run["status"] == "failed" and run["error_code"] == "interrupted"
            assert run["tool_receipts"][0]["status"] == "uncertain"
            with restarted.connect() as db:
                assert db.execute("SELECT status FROM executions").fetchone()[0] == "uncertain"
                count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
            # No cleanup command is issued here: the kernel deadline must survive the driver.
            deadline = time.monotonic() + 9
            while time.monotonic() < deadline:
                code, output = await execution.utility(
                    [
                        "/usr/bin/systemctl",
                        "--user",
                        "show",
                        unit,
                        "--property=ActiveState",
                        "--value",
                    ]
                )
                if code in {0, 1, 4} and output.strip() in {"inactive", "failed", ""}:
                    break
                await asyncio.sleep(0.1)
            else:
                pytest.fail("The kernel execution deadline did not clean up after interruption")
            restarted.recover()
            with restarted.connect() as db:
                assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == count
                assert db.execute("SELECT count(*) FROM executions").fetchone()[0] == 1
                assert db.execute("SELECT status FROM tool_receipts").fetchone()[0] == "uncertain"
        finally:
            if process.returncode is None:
                process.kill()
            await asyncio.wait_for(process.communicate(), 3)
            if unit:
                await execution.stop_unit(unit)

    asyncio.run(check())


@pytest.mark.skipif(
    os.environ.get("AROGO_TEST_ISOLATION") != "1",
    reason="Requires explicitly opted-in OS isolation",
)
@pytest.mark.parametrize(
    "program",
    [
        "open('/work/huge','wb').write(b'x'*(32*1024*1024))",
        "x=b'x'*(512*1024*1024)",  # Touches every page, unlike a lazy bytearray.
        "print('x'*100000)",
        "while True: pass",
        "import subprocess; [subprocess.Popen(['/usr/bin/sleep','20']) for _ in range(100)]",
        "open('/work/big','wb').write(b'x'*300000)",
        "[open('/work/f%d'%i,'w').write('x') for i in range(101)]",
    ],
)
def test_real_isolation_stops_resource_abuse_and_publishes_nothing(
    engine, execution, tmp_path, program
):
    async def check():
        assert (await execution.verify())["available"]
        directory, _, context = staged_context(engine, tmp_path)
        result = await execution.run(
            RunProgram(workspace="work", kind="python", program=program, seconds=2), context
        )
        assert result.data["status"] == "failed" and not list(directory.iterdir())
        assert not execution.active

    asyncio.run(check())


REAL_STARTUP_CHECK = ExecutionBackend.startup_check  # Captured before conftest stubs it.


def isolation_probe(monkeypatch, outcome):
    """Fake only the subprocess boundary; the real verification logic runs."""
    monkeypatch.setattr(ExecutionBackend, "startup_check", REAL_STARTUP_CHECK)
    calls = []

    async def utility(self, arguments):
        calls.append(arguments)
        if "wslpath" in arguments[0]:
            return 0, "/mnt/c/probe\n"
        if "systemctl" in arguments[0]:
            return 0, ""
        if outcome == "error":
            raise RuntimeError("unexpected probe failure")
        if outcome == "slow":
            await asyncio.sleep(60)
        output = "AROGO_ISOLATED\n" if outcome == "isolated" else "network escaped"
        return 0, json.dumps({"output": output})

    monkeypatch.setattr(ExecutionBackend, "utility", utility)
    return calls


def settle(api, app):
    async def wait(task):
        await task

    api.portal.call(wait, app.state.isolation_check)


def started(tmp_path):
    from fastapi.testclient import TestClient

    from arogo.api import create_app

    app = create_app(tmp_path / "startup.db", providers={"deterministic": DeterministicProvider()})
    return app, TestClient(app, base_url="http://127.0.0.1")


def test_startup_verifies_isolation_without_an_operator_click(tmp_path, monkeypatch):
    calls = isolation_probe(monkeypatch, "isolated")
    app, client = started(tmp_path)
    with client as api:
        settle(api, app)
        assert app.state.execution.unavailable() is None
        tools = {t["name"]: t for t in api.get("/tools").json()["tools"]}
        assert tools["execution_run"]["assignable"]
    assert any("systemctl" in c[0] for c in calls)  # The probe unit was stopped.


@pytest.mark.parametrize("outcome", ["escaped", "error"])
def test_failed_startup_verification_keeps_execution_disabled(tmp_path, monkeypatch, outcome):
    isolation_probe(monkeypatch, outcome)
    app, client = started(tmp_path)
    with client as api:
        settle(api, app)
        assert "bubblewrap" in app.state.execution.unavailable()
        tools = {t["name"]: t for t in api.get("/tools").json()["tools"]}
        assert not tools["execution_run"]["assignable"]


def test_shutdown_during_startup_verification_fails_closed(tmp_path, monkeypatch):
    isolation_probe(monkeypatch, "slow")
    app, client = started(tmp_path)
    with client:
        assert app.state.execution.unavailable()
    assert app.state.isolation_check.cancelled() or app.state.isolation_check.done()
    assert app.state.execution.unavailable()


def test_execution_stays_disabled_while_isolation_is_being_checked(tmp_path, monkeypatch):
    isolation_probe(monkeypatch, "slow")
    app, client = started(tmp_path)
    with client as api:

        async def pause():
            await asyncio.sleep(0.05)

        api.portal.call(pause)
        assert "being verified" in app.state.execution.unavailable()
        tools = {t["name"]: t for t in api.get("/tools").json()["tools"]}
        assert not tools["execution_run"]["assignable"]


def fake_backend(execution, monkeypatch, record, before_export=None):
    execution.reason = None

    async def launch(*args):
        if before_export:
            before_export()
        return fake_process(record)

    async def stop(*args):
        return True

    async def mapped(*args):
        return "/stage"

    monkeypatch.setattr(execution, "launch", launch)
    monkeypatch.setattr(execution, "stop_unit", stop)
    monkeypatch.setattr(execution, "linux_path", mapped)


def encoded(text):
    return base64.b64encode(text.encode()).decode()


def run_program(execution, context, program="pass"):
    return asyncio.run(
        execution.run(RunProgram(workspace="work", kind="terminal", program=program), context)
    ).data


def test_changed_and_new_files_are_published_into_new_folders(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    directory.joinpath("app.py").write_text("old")
    record = export(
        {"app.py": encoded("new"), "src/lib/util.js": encoded("export {}")},
        skipped=["old.txt: deleted in isolation; kept in the workspace"],
    )
    fake_backend(execution, monkeypatch, record)
    data = run_program(execution, context)
    assert data["status"] == "succeeded"
    assert directory.joinpath("app.py").read_text() == "new"
    assert directory.joinpath("src/lib/util.js").read_text() == "export {}"
    assert sorted(f["path"] for f in data["changed_files"]) == ["app.py", "src/lib/util.js"]
    assert data["not_published"] == ["old.txt: deleted in isolation; kept in the workspace"]


def test_unchanged_files_are_not_rewritten(engine, execution, tmp_path, monkeypatch):
    directory, _, context = staged_context(engine, tmp_path)
    directory.joinpath("same.txt").write_text("same")
    fake_backend(execution, monkeypatch, export({"same.txt": encoded("same")}))
    assert run_program(execution, context)["changed_files"] == []


def test_a_workspace_edit_during_execution_blocks_every_write(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    directory.joinpath("a.txt").write_text("staged")
    record = export({"b.txt": encoded("new"), "a.txt": encoded("from isolation")})
    fake_backend(
        execution, monkeypatch, record, lambda: directory.joinpath("a.txt").write_text("operator")
    )
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert caught.value.code == "file_conflict"
    assert directory.joinpath("a.txt").read_text() == "operator"
    assert not directory.joinpath("b.txt").exists()


@pytest.mark.parametrize("existing", [False, True], ids=["new-files", "changed-files"])
def test_a_conflict_after_the_first_published_file_is_not_reported_as_no_effect(
    engine, execution, tmp_path, monkeypatch, existing
):
    from arogo.filesystem import Workspace

    directory, _, context = staged_context(engine, tmp_path)
    if existing:
        directory.joinpath("a.txt").write_text("old")
        directory.joinpath("b.txt").write_text("old")
    fake_backend(execution, monkeypatch, export({"a.txt": encoded("1"), "b.txt": encoded("2")}))
    original = Workspace.makedirs
    calls = []

    def racing(self, path):
        calls.append(path)
        if len(calls) == 2:  # After the pre-check and the first write: a rival file appears.
            directory.joinpath(path).write_text("operator")
        return original(self, path)

    monkeypatch.setattr(Workspace, "makedirs", racing)
    with pytest.raises(Exception) as caught:
        run_program(execution, context)
    written = [p.name for p in directory.iterdir() if p.read_text() in {"1", "2"}]
    assert len(written) == 1
    # Something was published, so the receipt must not claim the run had no effect.
    assert getattr(caught.value, "no_effect", False) is False


def test_reported_limit_problem_publishes_nothing(engine, execution, tmp_path, monkeypatch):
    directory, _, context = staged_context(engine, tmp_path)
    record = export({"a.txt": encoded("x")}, problem="big.bin exceeds 256 KiB")
    fake_backend(execution, monkeypatch, record)
    data = run_program(execution, context)
    assert data["status"] == "failed" and "nothing was published" in data["output"]
    assert not list(directory.iterdir())


@pytest.mark.skipif(
    os.environ.get("AROGO_TEST_ISOLATION") != "1",
    reason="Requires explicitly opted-in OS isolation",
)
def test_real_workspace_persists_across_separate_runs(engine, execution, tmp_path):
    async def check():
        assert (await execution.verify())["available"], execution.reason
        directory, _, context = staged_context(engine, tmp_path)
        directory.joinpath("old.txt").write_text("keep")

        async def run(program, seconds=20):
            result = await execution.run(
                RunProgram(workspace="work", kind="terminal", program=program, seconds=seconds),
                context,
            )
            return result.data

        first = await run(
            "mkdir -p src && printf 'exports.sum=(a,b)=>a+b;\\n' > src/sum.js && "
            "printf \"const t=require('node:test'),a=require('node:assert');"
            "t('sum',()=>a.equal(require('./src/sum.js').sum(2,3),5));\\n\" > sum.test.js && "
            "printf 'def test_one():\\n    assert 1 == 1\\n' > test_one.py && "
            "ln -s /etc/passwd link && rm old.txt"
        )
        assert first["status"] == "succeeded", first
        assert {f["path"] for f in first["changed_files"]} == {
            "src/sum.js",
            "sum.test.js",
            "test_one.py",
        }
        assert "link: not a regular file" in first["not_published"]
        assert any(item.startswith("old.txt: deleted") for item in first["not_published"])
        assert directory.joinpath("old.txt").read_text() == "keep"
        assert not directory.joinpath("link").exists()
        # A separate run sees the files the first one published, and runs their tests.
        second = await run("node --test && python3 -m pytest -q test_one.py")
        assert second["status"] == "succeeded", second
        assert "pass 1" in second["output"] and "1 passed" in second["output"]
        assert second["changed_files"] == []  # Test caches are not project files.
        assert not directory.joinpath(".pytest_cache").exists()

    asyncio.run(check())


def test_protected_and_windows_ambiguous_names_are_reported_never_written(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    names = [".ssh/id_rsa", "data/results.csv", "app.db", ".env", "notes:v1.txt", "nul.txt"]
    record = export({"app.py": encoded("print(1)")} | {n: encoded("x") for n in names})
    fake_backend(execution, monkeypatch, record)
    data = run_program(execution, context)
    # The run's ordinary files are kept; protected or ambiguous names are never written.
    assert data["status"] == "succeeded"
    assert [f["path"] for f in data["changed_files"]] == ["app.py"]
    assert sorted(p.name for p in directory.iterdir()) == ["app.py"]
    assert sorted(item.split(": ")[0] for item in data["not_published"]) == sorted(names)
    assert all("protected or ambiguous name" in item for item in data["not_published"])


def test_the_operators_verification_check_never_publishes(engine, execution, tmp_path, monkeypatch):
    directory, resource, context = staged_context(engine, tmp_path)
    check = ToolContext(
        "pip", context.run_id, "verify-1", engine.store, {"work": resource}, lambda: None
    )
    fake_backend(execution, monkeypatch, export({"report.xml": encoded("<testsuite/>")}))
    data = run_program(execution, check)
    assert data["status"] == "succeeded" and data["changed_files"] == []
    assert data["not_published"] == ["1 files written by the check; not published"]
    assert not list(directory.iterdir())


def test_names_that_differ_only_by_case_publish_nothing(engine, execution, tmp_path, monkeypatch):
    directory, _, context = staged_context(engine, tmp_path)
    record = export({"a.txt": encoded("1"), "README.md": encoded("2"), "readme.md": encoded("3")})
    fake_backend(execution, monkeypatch, record)
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    # Checked before the first write: one name on Windows, so nothing is half-published.
    assert caught.value.code == "file_conflict" and caught.value.no_effect
    assert not list(directory.iterdir())


def test_a_file_where_a_published_folder_is_needed_publishes_nothing(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    directory.joinpath("out").write_text("a file")
    record = export({"a.txt": encoded("1"), "out/b.txt": encoded("2")})
    fake_backend(execution, monkeypatch, record)
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert caught.value.code == "file_conflict" and caught.value.no_effect
    assert sorted(p.name for p in directory.iterdir()) == ["out"]
    assert recorded_statuses(engine) == ["failed"]


def test_a_result_too_large_for_the_output_limit_publishes_nothing(
    engine, execution, tmp_path, monkeypatch
):
    directory, resource, context = staged_context(engine, tmp_path)
    limited = ToolContext(
        "pip",
        context.run_id,
        "exec",
        engine.store,
        {"work": resource},
        lambda: None,
        output_limit=2_000,
    )
    record = export({f"src/components/part{i:02}/view.js": encoded("x") for i in range(40)})
    fake_backend(execution, monkeypatch, record)
    data = run_program(execution, limited)
    # Decided before any write: an oversized result would fail after publishing.
    assert data["status"] == "failed" and data["changed_files"] == []
    assert "nothing was published" in data["output"]
    assert not list(directory.iterdir())


def test_an_over_long_path_is_reported_never_written(engine, execution, tmp_path, monkeypatch):
    directory, _, context = staged_context(engine, tmp_path)
    long = "/".join(["d" * 100] * 5) + "/" + "f" * 100 + ".txt"  # 605 characters.
    fake_backend(execution, monkeypatch, export({long: encoded("x"), "ok.txt": encoded("y")}))
    data = run_program(execution, context)
    assert [f["path"] for f in data["changed_files"]] == ["ok.txt"]
    assert data["not_published"][0].endswith("protected or ambiguous name; not published")
    assert sorted(p.name for p in directory.iterdir()) == ["ok.txt"]


def test_cancellation_after_publication_is_never_reported_as_no_effect(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    fake_backend(execution, monkeypatch, export({"a.txt": encoded("1")}))
    import arogo.execution as module

    built = []

    class CancelAfterPublishing(module.Result):
        def __init__(self, **data):
            super().__init__(**data)
            built.append(self)
            # No output limit in this context, so the first result built is the success
            # result, after the files were written.
            if len(built) == 1:
                raise asyncio.CancelledError

    monkeypatch.setattr(module, "Result", CancelAfterPublishing)
    with pytest.raises(asyncio.CancelledError) as caught:
        run_program(execution, context)
    assert directory.joinpath("a.txt").read_text() == "1"
    assert not getattr(caught.value, "no_effect", False)


def test_a_maximum_length_path_in_a_new_folder_is_published(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    path = ("d" * 100 + "/") * 5 + "x" * 5 + "/y"  # 512 characters, the policy limit.
    assert len(path) == 512
    fake_backend(execution, monkeypatch, export({path: encoded("1")}))
    try:
        data = run_program(execution, context)
    except OSError:  # Some hosts cannot hold a path this long under the test directory.
        pytest.skip("Host path length limit")
    assert [f["path"] for f in data["changed_files"]] == [path]


def test_a_passing_check_with_many_written_files_stays_a_pass(
    engine, execution, tmp_path, monkeypatch
):
    directory, resource, context = staged_context(engine, tmp_path)
    check = ToolContext(
        "pip",
        context.run_id,
        "verify-1",
        engine.store,
        {"work": resource},
        lambda: None,
        output_limit=1_000,
    )
    files = {f".coverage-cache/part{i:02}.json": encoded("{}") for i in range(60)}
    fake_backend(execution, monkeypatch, export(files, output="3 passed\n" * 100))
    data = run_program(execution, check)
    # Nothing is published by a check: its output is shortened to fit the limit the
    # gateway enforces (the same encoded size), and it stays a pass.
    from arogo.execution import Result

    assert len(Result(data=data).model_dump_json().encode()) <= 1_000
    assert data["output"].startswith("3 passed") and data["next_offset"]
    assert data["status"] == "succeeded" and data["return_code"] == 0
    assert data["not_published"] == ["60 files written by the check; not published"]
    assert not list(directory.iterdir())


def test_a_file_created_during_the_run_where_a_folder_is_needed_publishes_nothing(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    record = export({"a.txt": encoded("1"), "out/b.txt": encoded("2")})
    fake_backend(
        execution,
        monkeypatch,
        record,
        before_export=lambda: directory.joinpath("out").write_text("made meanwhile"),
    )
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert caught.value.code == "file_conflict" and caught.value.no_effect
    assert sorted(p.name for p in directory.iterdir()) == ["out"]


def test_a_link_where_a_folder_is_needed_publishes_nothing(
    engine, execution, tmp_path, monkeypatch
):
    directory, _, context = staged_context(engine, tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        directory.joinpath("vendor").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(directory / "vendor"), str(elsewhere)],
            check=True,
            capture_output=True,
        )
    fake_backend(
        execution, monkeypatch, export({"a.txt": encoded("1"), "vendor/x.js": encoded("2")})
    )
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert caught.value.code == "file_conflict" and caught.value.no_effect
    assert not directory.joinpath("a.txt").exists() and not list(elsewhere.iterdir())


def test_a_passing_check_fits_even_a_tiny_output_limit(engine, execution, tmp_path, monkeypatch):
    from arogo.execution import Result

    directory, resource, context = staged_context(engine, tmp_path)
    check = ToolContext(
        "pip",
        context.run_id,
        "verify-1",
        engine.store,
        {"work": resource},
        lambda: None,
        output_limit=190,  # Below the size with the not-published line (208).
    )
    fake_backend(execution, monkeypatch, export({"x.txt": encoded("1")}, output="3 passed\n" * 50))
    data = run_program(execution, check)
    assert len(Result(data=data).model_dump_json().encode()) <= 190
    assert data["status"] == "succeeded" and data["return_code"] == 0
    assert data["output"].startswith("3 passed")  # Output is kept before the note.
    assert data["not_published"] == []


def test_a_limit_too_small_for_any_check_result_is_refused_without_effect(
    engine, execution, tmp_path, monkeypatch
):
    directory, resource, context = staged_context(engine, tmp_path)
    check = ToolContext(
        "pip",
        context.run_id,
        "verify-1",
        engine.store,
        {"work": resource},
        lambda: None,
        output_limit=100,
    )
    fake_backend(execution, monkeypatch, export({}, output="ok"))
    with pytest.raises(ArogoError) as caught:
        run_program(execution, check)
    assert caught.value.code == "tool_output_limit" and caught.value.no_effect
    assert recorded_statuses(engine) == ["failed"]  # Never "uncertain": nothing was written.


def recorded_statuses(engine):
    with engine.store.connect() as db:
        return [row[0] for row in db.execute("SELECT status FROM executions")]


@pytest.mark.parametrize(
    "error, code",
    [
        (
            ArogoError("resource_changed", "Workspace identity changed; review it again."),
            "resource_changed",
        ),
        (PermissionError("denied"), "file_conflict"),
        (RuntimeError("symlink loop"), "file_conflict"),
    ],
)
def test_a_parent_check_failure_publishes_nothing_and_keeps_its_reason(
    engine, execution, tmp_path, monkeypatch, error, code
):
    import contextlib

    from arogo.filesystem import Workspace

    directory, _, context = staged_context(engine, tmp_path)
    (directory / "out").mkdir()
    fake_backend(execution, monkeypatch, export({"a.txt": encoded("1"), "out/b.txt": encoded("2")}))
    original = Workspace.parent

    @contextlib.contextmanager
    def failing(self, path):
        if path == "out/b.txt":
            raise error
        with original(self, path) as opened:
            yield opened

    monkeypatch.setattr(Workspace, "parent", failing)
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert caught.value.code == code and caught.value.no_effect
    assert sorted(p.name for p in directory.iterdir()) == ["out"]


@pytest.mark.parametrize("output", ["", "ok"])
def test_a_check_drops_its_note_to_fit_and_keeps_an_exact_offset(
    engine, execution, tmp_path, monkeypatch, output
):
    from arogo.execution import Result

    directory, resource, context = staged_context(engine, tmp_path)
    check = ToolContext(
        "pip",
        context.run_id,
        "verify-1",
        engine.store,
        {"work": resource},
        lambda: None,
        output_limit=170,  # Fits the result without the note (163 + output), not with it.
    )
    files = {f"cache/p{i:02}.json": encoded("{}") for i in range(60)}
    fake_backend(execution, monkeypatch, export(files, output=output))
    data = run_program(execution, check)
    assert len(Result(data=data).model_dump_json().encode()) <= 170
    assert data["status"] == "succeeded" and data["not_published"] == []
    assert data["output"] == output and data["next_offset"] is None


def test_a_conflict_after_folders_were_created_is_uncertain(
    engine, execution, tmp_path, monkeypatch
):
    from arogo.filesystem import Workspace

    directory, _, context = staged_context(engine, tmp_path)
    fake_backend(execution, monkeypatch, export({"new/dir/a.txt": encoded("1")}))

    def conflicting(self, path, data, expected=None):
        raise ArogoError("file_conflict", "changed", no_effect=True)

    monkeypatch.setattr(Workspace, "write", conflicting)
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert directory.joinpath("new", "dir").is_dir()  # The folders were made.
    assert not caught.value.no_effect
    assert recorded_statuses(engine) == ["uncertain"]


def test_a_conflict_on_the_first_top_level_write_stays_without_effect(
    engine, execution, tmp_path, monkeypatch
):
    from arogo.filesystem import Workspace

    directory, _, context = staged_context(engine, tmp_path)
    fake_backend(execution, monkeypatch, export({"a.txt": encoded("1")}))

    def conflicting(self, path, data, expected=None):
        raise ArogoError("file_conflict", "changed", no_effect=True, recoverable=True)

    monkeypatch.setattr(Workspace, "write", conflicting)
    with pytest.raises(ArogoError) as caught:
        run_program(execution, context)
    assert caught.value.no_effect and caught.value.recoverable
    assert recorded_statuses(engine) == ["failed"]
