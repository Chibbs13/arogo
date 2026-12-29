"""One verified Linux isolation backend, reachable natively or through Windows WSL.

Commands run in a systemd cgroup and bubblewrap namespaces over staged, credential-
filtered files. No user program executes on the host. There is no unsafe fallback.
"""

import asyncio
import base64
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .errors import ArogoError, reject
from .filesystem import MAX_FILE, Workspace, parts
from .models import Identifier, Model
from .runs import VERIFY
from .sandbox_runner import MAX_CHANGED, MAX_CHANGED_BYTES, RUNNER, SKIPPED_DIRECTORIES
from .tools import Result, Tool

OUTPUT_LIMIT = 65_536
FAILED = (
    "OS isolation verification failed; arbitrary execution stays disabled. "
    "Check bubblewrap, the systemd user manager and cgroup limits"
    + (" in your default WSL distribution" if os.name == "nt" else "")
    + ", then retry verification."
)
EXPORT_LIMIT = 4 * 1024 * 1024


class RunProgram(Model):
    workspace: Identifier
    kind: Literal["python", "terminal"]
    program: str = Field(min_length=1, max_length=8192)
    seconds: int = Field(default=10, ge=1, le=30)


class ExecutionId(Model):
    execution_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Output(ExecutionId):
    offset: int = Field(default=0, ge=0, le=OUTPUT_LIMIT)
    limit: int = Field(default=1500, ge=1, le=4000)


class ChangedFile(Model):
    path: str = Field(max_length=512)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ProgramResult(ExecutionId):
    status: Literal["succeeded", "failed"]
    return_code: int
    output: str = Field(max_length=1500)
    changed_files: list[ChangedFile] = Field(default_factory=list, max_length=MAX_CHANGED)
    not_published: list[str] = Field(default_factory=list, max_length=20)
    next_offset: int | None


class ProcessStatus(Model):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    status: Literal["running", "succeeded", "failed", "cancelled", "uncertain"]
    return_code: int | None
    created_at: str


class ProcessOutput(Model):
    status: Literal["running", "succeeded", "failed", "cancelled", "uncertain"]
    text: str = Field(max_length=4000)
    next_offset: int | None


class ExecutionBackend:
    def __init__(self, store):
        self.store = store
        self.reason = "OS isolation has not been verified yet; arbitrary execution is disabled."
        self.active = {}
        self.capacity = asyncio.Semaphore(2)
        self.checking = asyncio.Lock()

    async def startup_check(self):
        """Run at every application start; any failure leaves execution disabled."""
        try:
            await self.verify()
        except Exception:
            self.reason = FAILED  # Already set by verify; kept explicit for any other error.

    def unavailable(self):
        return self.reason

    async def diagnose(self) -> str:
        """Why programs cannot run yet, as one step the user can take. Changes nothing."""
        if not self.reason:
            return "ready"
        if os.name != "nt":
            return "blocked"
        probe = (
            "command -v bwrap python3 >/dev/null || { echo packages; exit; }; "
            "systemctl --user show-environment >/dev/null 2>&1 || { echo systemd; exit; }; "
            "echo complete"
        )
        try:
            code, output = await self.utility(["/bin/sh", "-c", probe])
        except (OSError, TimeoutError):
            return "wsl"
        found = output.strip()
        if code or found not in {"packages", "systemd", "complete"}:
            return "wsl"
        return "blocked" if found == "complete" else found

    @staticmethod
    def environment():
        if os.name != "nt":
            return {
                "PATH": "/usr/bin:/bin",
                "LANG": "C.UTF-8",
                "HOME": os.environ.get("HOME", ""),
                "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
                "DBUS_SESSION_BUS_ADDRESS": os.environ.get(
                    "DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{os.getuid()}/bus"
                ),
            }
        system = os.environ.get("SYSTEMROOT", r"C:\Windows")
        return {
            "SYSTEMROOT": system,
            "WINDIR": system,
            "PATH": str(Path(system) / "System32"),
            "TEMP": tempfile.gettempdir(),
            "TMP": tempfile.gettempdir(),
            "WSLENV": "",
        }

    async def launch(self, arguments):
        prefix = (
            [str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32/wsl.exe"), "--exec"]
            if os.name == "nt"
            else []
        )
        return await asyncio.create_subprocess_exec(
            *prefix,
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self.environment(),
            **({"creationflags": 0x08000000} if os.name == "nt" else {}),
        )

    async def utility(self, arguments):
        process = await self.launch(arguments)
        try:
            async with asyncio.timeout(8):
                output, _ = await process.communicate()
            return process.returncode, output[:8192].decode(errors="replace")
        except BaseException:
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise

    async def linux_path(self, path):
        if os.name != "nt":
            return str(path)
        code, output = await self.utility(["/usr/bin/wslpath", "-a", "-u", str(path)])
        if code or not output.strip().startswith("/"):
            raise ArogoError(
                "execution_unavailable", "WSL cannot map the isolated staging directory.", 503
            )
        return output.strip()

    @staticmethod
    def command(unit, directory, kind, program, seconds):
        verify_limits = (
            "import os,sys,pathlib; "
            "c=open('/proc/self/cgroup').read().split('::',1)[1].strip().lstrip('/'); "
            "p=pathlib.Path('/sys/fs/cgroup')/c; "
            "assert (p/'memory.max').read_text().strip()=='268435456'; "
            "assert (p/'memory.swap.max').read_text().strip()=='0'; "
            "assert (p/'pids.max').read_text().strip()=='64'; "
            "q,t=(p/'cpu.max').read_text().split(); assert int(q)<=int(t); "
            "os.execv(sys.argv[1],sys.argv[1:])"
        )
        command = [
            "/usr/bin/systemd-run",
            "--user",
            "--quiet",
            "--wait",
            "--collect",
            "--pipe",
            "--unit=" + unit,
            "--property=MemoryMax=268435456",
            "--property=MemorySwapMax=0",  # Otherwise the excess silently swaps.
            "--property=TasksMax=64",
            "--property=CPUQuota=100%",
            "--property=RuntimeMaxSec=" + str(seconds),
            "--property=TimeoutStopSec=1",
            "--property=KillMode=control-group",
            "--property=NoNewPrivileges=yes",
            "/usr/bin/python3",
            "-I",
            "-S",
            "-c",
            verify_limits,
            "/usr/bin/bwrap",
            "--unshare-all",
            "--unshare-user",
            "--disable-userns",
            "--assert-userns-disabled",
            "--die-with-parent",
            "--new-session",
            "--cap-drop",
            "ALL",
            "--ro-bind",
            "/usr/bin",
            "/usr/bin",
            "--ro-bind",
            "/usr/lib",
            "/usr/lib",
            "--ro-bind-try",
            "/usr/lib64",
            "/usr/lib64",
            "--ro-bind-try",
            "/usr/share/nodejs",
            "/usr/share/nodejs",
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--size",
            "16777216",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            directory,
            "/input",
            "--size",
            "16777216",
            "--tmpfs",
            "/work",
            "--chdir",
            "/work",
            "--clearenv",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--setenv",
            "HOME",
            "/nonexistent",
            "--",
        ]
        return command + [
            "/usr/bin/python3",
            "-I",
            "-S",
            "-c",
            RUNNER,
            kind,
            program,
            json.dumps(
                {
                    "skip": SKIPPED_DIRECTORIES,
                    "file": MAX_FILE,
                    "count": MAX_CHANGED,
                    "bytes": MAX_CHANGED_BYTES,
                }
            ),
        ]

    async def verify(self):
        if self.active:
            raise ArogoError(
                "execution_busy", "Stop active executions before verifying the backend again.", 409
            )
        async with self.checking:
            return await self._verify()

    async def _verify(self):
        # Fail closed while checking; anything but proven isolation ends as FAILED.
        self.reason = "OS isolation is being verified; arbitrary execution is disabled until then."
        unit = "arogo-probe-" + uuid4().hex
        verified = False
        try:
            with tempfile.TemporaryDirectory(prefix="arogo-probe-") as directory:
                mapped = await self.linux_path(Path(directory))
                program = (
                    "import os,socket; assert not os.path.exists('/home'); "
                    "assert not os.path.exists('/mnt'); assert not os.path.exists('/etc'); "
                    "s=open('/proc/self/status').read(); assert 'NoNewPrivs:\\t1' in s; "
                    "assert not os.environ.get('OPENAI_API_KEY'); "
                    "x=socket.socket(); x.settimeout(0.1)\n"
                    "try: x.connect(('1.1.1.1',443)); raise AssertionError('network escaped')\n"
                    "except OSError: pass\nprint('AROGO_ISOLATED')"
                )
                code, output = await self.utility(self.command(unit, mapped, "python", program, 5))
                if code or json.loads(output).get("output", "").strip() != "AROGO_ISOLATED":
                    return {"available": False, "reason": FAILED}
                verified = True
                return {
                    "available": True,
                    "backend": "systemd-cgroup+bubblewrap",
                    "network": "none",
                    "memory_bytes": 268435456,
                    "processes": 64,
                    "cpu_cores": 1,
                    "max_seconds": 30,
                }
        except (OSError, TimeoutError, ArogoError, ValueError):
            return {"available": False, "reason": FAILED}
        finally:
            self.reason = None if verified else FAILED
            await self.stop_unit(unit)

    async def stop_unit(self, unit):
        try:
            code, _ = await self.utility(["/usr/bin/systemctl", "--user", "stop", unit])
            return code in {0, 5}
        except (OSError, TimeoutError):
            return False

    def record(self, execution_id, status, output="", return_code=None):
        with self.store.connect() as db:
            db.execute(
                "UPDATE executions SET status=?,output=?,return_code=? WHERE id=?",
                (status, output[:OUTPUT_LIMIT], return_code, execution_id),
            )

    @staticmethod
    def stage(root, destination):
        pending = ["."]
        originals = {}
        total = 0
        scanned = 0
        while pending:
            directory = pending.pop()
            for name, is_directory, _ in root.entries(directory):
                scanned += 1
                if scanned > 500:
                    reject("execution_input_limit", "Stage at most 500 files/directories.")
                relative = str(Path(directory, name).as_posix())
                target = destination / relative
                if is_directory:
                    target.mkdir()
                    pending.append(relative)
                else:
                    data = root.read(relative)
                    total += len(data)
                    if total > 8 * 1024 * 1024 or len(originals) >= 500:
                        reject(
                            "execution_input_limit",
                            "Stage at most 500 files and 8 MiB; narrow the workspace.",
                        )
                    target.write_bytes(data)
                    originals[relative] = hashlib.sha256(data).hexdigest()
        return originals

    @staticmethod
    def changes(record):
        """Validate the untrusted export: bounded count and size, canonical relative paths.

        A path the runner cannot produce (absolute, parent, non-canonical, a skipped cache)
        means a tampered export: nothing is trusted. A real file whose name the workspace
        policy protects or Windows finds ambiguous (`data/`, `*.db`, `.env`, `a:b`) is
        returned separately, never written, and reported."""
        if len(record["changed"]) > MAX_CHANGED:
            raise ArogoError("execution_protocol", "Too many changed files; nothing was trusted.")
        changes, held, total = {}, [], 0
        for path, encoded in record["changed"].items():
            names = PurePosixPath(path).parts if isinstance(path, str) else ()
            if (
                not names
                or path.startswith("/")
                or "\x00" in path
                or PurePosixPath(path).as_posix() != path
                or ".." in names
                or set(names) & set(SKIPPED_DIRECTORIES)
                or not isinstance(encoded, str)
                or len(encoded) > 4 * ((MAX_FILE + 2) // 3)
            ):
                raise ArogoError("execution_protocol", "Invalid changed file; nothing was trusted.")
            data = base64.b64decode(encoded, validate=True)
            total += len(data)
            if len(data) > MAX_FILE or total > MAX_CHANGED_BYTES:
                raise ArogoError("execution_protocol", "Changed files exceed their limits.")
            try:
                parts(path)
            except ArogoError as exc:
                if exc.code != "path_denied":
                    raise
                held.append(f"{path[:150]}: protected or ambiguous name; not published")
                continue
            changes[path] = data
        return changes, held

    @staticmethod
    def plan(root, changes, originals):
        """Conflicts found before the first write: a file changed during the run, names
        that are one file on Windows, or a file or link where a folder is needed. Only a
        change made between this check and the writes can still stop them partway; the
        receipt is then uncertain and nothing is replayed."""

        def conflict(message):
            reject("file_conflict", message + " Nothing was published.")

        pending = {}
        for path, data in changes.items():
            digest = hashlib.sha256(data).hexdigest()
            if originals.get(path) == digest:
                continue
            # Each existing parent component must be a real folder: a file in the way is
            # found by its type (Windows can open a file as a folder), and a link by
            # opening the components without following links. A folder still missing is
            # created one checked component at a time when publishing.
            names = PurePosixPath(path).parts
            for depth in range(1, len(names)):
                try:
                    info = root.root.joinpath(*names[:depth]).lstat()
                except FileNotFoundError:
                    break
                except OSError:  # Unreadable or changing: refuse before any write.
                    conflict(f"{'/'.join(names[:depth])} could not be checked in the workspace.")
                if not stat.S_ISDIR(info.st_mode):
                    conflict(f"{'/'.join(names[:depth])} is not a folder in the workspace.")
            if len(names) > 1:
                try:
                    with root.parent(path):
                        pass
                except FileNotFoundError:
                    pass
                except ArogoError as exc:
                    if exc.code != "path_denied":
                        # A changed workspace or policy refusal keeps its own reason;
                        # nothing has been written yet.
                        exc.no_effect = True
                        raise
                    conflict(f"{'/'.join(names[:-1])} is not a folder in the workspace.")
                except Exception:  # noqa: BLE001 - a link (not followed) or anything else.
                    conflict(f"{'/'.join(names[:-1])} is not a folder in the workspace.")
            try:
                current = hashlib.sha256(root.read(path)).hexdigest()
            except ArogoError as exc:
                if exc.code != "file_missing":
                    conflict(f"{path} cannot be written in the workspace.")
                current = None
            except Exception:  # noqa: BLE001
                conflict(f"{path} cannot be written in the workspace.")
            if current != originals.get(path):
                conflict("A workspace file changed during execution.")
            pending[path] = (data, digest)
        folded = [path.casefold() for path in pending]
        if len(set(folded)) != len(folded):
            conflict("Some changed names differ only by letter case (one file on Windows).")
        return pending

    @staticmethod
    def publish(root, pending, originals):
        """Write a checked plan; each write is still digest-guarded itself."""
        published, created = [], False
        for path, (data, digest) in pending.items():
            try:
                created = root.makedirs(path) or created
                root.write(path, data, originals.get(path))
            except BaseException as exc:
                if published or created:  # Something exists now: uncertain, not "none".
                    exc.no_effect = False
                    exc.recoverable = False
                raise
            published.append({"path": path, "sha256": digest})
        return published

    async def run(self, args, context):
        execution_id = uuid4().hex
        state = {"launched": False}
        try:
            return await self._run(args, context, execution_id, state)
        except BaseException as exc:
            with self.store.connect() as db:
                changed = db.execute(
                    "UPDATE executions SET status=? WHERE id=? AND status='running'",
                    (
                        "uncertain"
                        if state["launched"]
                        else "cancelled"
                        if isinstance(exc, asyncio.CancelledError)
                        else "failed",
                        execution_id,
                    ),
                ).rowcount
            if not state["launched"] and isinstance(exc, asyncio.CancelledError):
                exc.no_effect = True
            if changed and isinstance(exc, Exception) and not state["launched"]:
                if isinstance(exc, ArogoError):
                    raise
                raise ArogoError(
                    "execution_input",
                    "Could not stage the approved inputs; no user program was launched.",
                    no_effect=True,
                ) from exc
            raise

    async def _run(self, args, context, execution_id, state):
        if self.reason:
            reject("execution_unavailable", self.reason)
        unit = "arogo-exec-" + execution_id
        output = ""
        exported = bytearray()
        process = None
        status = "failed"
        cancellation = None
        failure = None
        published = []
        return_code = None
        root = Workspace(context.resources[args.workspace])
        with self.store.connect() as db:
            db.execute(
                (
                    "INSERT INTO executions(id,agent_id,run_id,resource_id,status) "
                    "VALUES(?,?,?,?,'running')"
                ),
                (execution_id, context.agent_id, context.run_id, args.workspace),
            )
        async with self.capacity:
            with tempfile.TemporaryDirectory(prefix="arogo-execution-") as directory:
                staged = Path(directory)
                originals = self.stage(root, staged)
                mapped = await self.linux_path(staged)
                self.active[execution_id] = unit
                try:
                    context.check()
                    state["launched"] = True
                    launching = asyncio.create_task(
                        self.launch(
                            self.command(unit, mapped, args.kind, args.program, args.seconds)
                        )
                    )
                    try:
                        process = await asyncio.shield(launching)
                    except asyncio.CancelledError:
                        # Acquire the process handle before cleanup, even if Stop raced launch.
                        process = await launching
                        raise
                    async with asyncio.timeout(args.seconds + 5):
                        while chunk := await process.stdout.read(4096):
                            exported.extend(chunk)
                            if len(exported) > EXPORT_LIMIT:
                                raise ArogoError(
                                    "execution_output_limit",
                                    "Execution export exceeds its bounded protocol limit.",
                                )
                        await process.wait()
                    if process.returncode != 0:
                        return_code = process.returncode
                        status = "failed"
                        return Result(
                            data={
                                "execution_id": execution_id,
                                "status": status,
                                "return_code": process.returncode,
                                ("output"): (
                                    "Isolated execution stopped, exceeded a limit or "
                                    "failed to export. No files were published."
                                ),
                                "next_offset": None,
                            }
                        )
                    record = json.loads(exported)
                    if (
                        not isinstance(record, dict)
                        or type(record.get("return_code")) is not int
                        or not isinstance(record.get("output"), str)
                        or len(record["output"].encode()) > OUTPUT_LIMIT
                        or not isinstance(record.get("changed"), dict)
                        or not isinstance(record.get("skipped"), list)
                        or not all(isinstance(item, str) for item in record["skipped"])
                        or not isinstance(record.get("problem"), str | None)
                    ):
                        raise ArogoError(
                            "execution_protocol",
                            "Invalid isolated execution export; nothing was trusted.",
                        )
                    output = record["output"]
                    return_code = record["return_code"]
                    if record["return_code"] != 0:
                        status = "failed"
                        return Result(
                            data={
                                "execution_id": execution_id,
                                "status": status,
                                "return_code": record["return_code"],
                                "output": output[:1500],
                                "next_offset": 1500 if len(output) > 1500 else None,
                            }
                        )
                    changes, held = self.changes(record)
                    if record["problem"]:
                        status = "failed"
                        return Result(
                            data={
                                "execution_id": execution_id,
                                "status": status,
                                "return_code": 0,
                                "output": (
                                    "The program succeeded, but nothing was published: "
                                    + record["problem"][:300]
                                    + "."
                                ),
                                "next_offset": None,
                            }
                        )
                    context.check()
                    skipped = held + [item[:200] for item in record["skipped"]]
                    check = context.call_id.startswith(VERIFY)
                    if check:
                        # The operator's check is evidence, not work: it never writes.
                        written = len(changes) + len(held)
                        skipped = [f"{written} files written by the check; not published"] * (
                            written > 0
                        )
                        changes = {}
                    pending = self.plan(root, changes, originals)
                    data = {
                        "execution_id": execution_id,
                        "status": "succeeded",
                        "return_code": 0,
                        "output": output[:1500],
                        "changed_files": [
                            {"path": p, "sha256": d} for p, (_, d) in pending.items()
                        ],
                        "not_published": skipped[:20],
                        "next_offset": 1500 if len(output) > 1500 else None,
                    }
                    limit = context.output_limit

                    def oversized():
                        return limit is not None and (
                            len(Result(data=data).model_dump_json().encode()) > limit
                        )

                    if check:
                        # A check publishes nothing: shorten its output to fit the limit the
                        # gateway enforces, rather than failing a passing check.
                        note, full, offset = (
                            data["not_published"],
                            data["output"],
                            data["next_offset"],
                        )

                        def fit(kept):
                            data["not_published"], data["output"] = kept, full
                            data["next_offset"] = offset
                            while oversized() and data["output"]:
                                data["output"] = data["output"][: len(data["output"]) // 2]
                                data["next_offset"] = len(data["output"])

                        fit(note)
                        if note and (oversized() or (full and not data["output"])):
                            fit([])  # Keep the note unless it would cost all the output.
                        if oversized():
                            # Nothing was published, so refusing has no host effect.
                            reject(
                                "tool_output_limit",
                                "This agent's tool output limit is too small for any "
                                "execution result.",
                            )
                    if not check and oversized():
                        # Decided before writing: the gateway would reject this result after
                        # the files were already published.
                        status = "failed"
                        return Result(
                            data={
                                "execution_id": execution_id,
                                "status": status,
                                "return_code": 0,
                                "changed_files": [],
                                "output": (
                                    f"The program succeeded and changed {len(pending)} files, "
                                    "but listing them exceeds this agent's tool output limit; "
                                    "nothing was published. Change fewer files per run."
                                ),
                                "next_offset": None,
                            }
                        )
                    # Synchronous: no cancellation point between the first and last write.
                    published = self.publish(root, pending, originals)
                    data["changed_files"] = published
                    status = "succeeded"
                    return Result(data=data)
                except asyncio.CancelledError as exc:
                    cancellation = exc
                    status = "cancelled"
                    raise
                except BaseException as exc:
                    failure = exc
                    # A refusal before any write (a conflict, a limit) changed nothing.
                    status = "failed" if getattr(exc, "no_effect", False) else "uncertain"
                    raise
                finally:
                    stopped = await asyncio.shield(self.stop_unit(unit))
                    if process is not None and process.returncode is None:
                        if stopped:
                            try:
                                await asyncio.wait_for(process.wait(), 3)
                            except TimeoutError:
                                process.kill()
                                await process.wait()
                                status = "uncertain"
                        else:
                            process.kill()
                            await process.wait()
                            status = "uncertain"
                    stopped = await asyncio.shield(self.stop_unit(unit))
                    if not stopped:
                        status = "uncertain"
                    if (
                        cancellation is not None
                        and stopped
                        and status == "cancelled"
                        and not published
                    ):
                        cancellation.no_effect = True
                    self.active.pop(execution_id, None)
                    self.record(
                        execution_id,
                        status,
                        output,
                        return_code,
                    )
                    if status == "uncertain" and cancellation is None and failure is None:
                        raise ArogoError(
                            "execution_cleanup",
                            "Could not confirm process cleanup. "
                            "Inspect the execution before retrying.",
                        )

    def row(self, execution_id, agent_id):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM executions WHERE id=? AND agent_id=?", (execution_id, agent_id)
            ).fetchone()
        if row is None:
            reject("execution_missing", "This agent has no such execution.")
        return dict(row)

    async def inspect(self, args, context):
        row = self.row(args.execution_id, context.agent_id)
        return Result(data={key: row[key] for key in ("id", "status", "return_code", "created_at")})

    async def output(self, args, context):
        row = self.row(args.execution_id, context.agent_id)
        data = row["output"]
        return Result(
            data={
                "status": row["status"],
                "text": data[args.offset : args.offset + args.limit],
                "next_offset": args.offset + args.limit
                if len(data) > args.offset + args.limit
                else None,
            }
        )

    def tools(self):
        return (
            Tool(
                "execution_run",
                (
                    "Run Python or a shell command in the workspace, isolated and offline. "
                    "Files the program creates or changes are saved to the workspace when it "
                    "succeeds."
                ),
                "execution:run",
                RunProgram,
                Result[ProgramResult],
                self.run,
                risk="execute",
                idempotent=False,
                timeout_seconds=40,
                resource_kind="workspace",
                resource_field="workspace",
                contextual=True,
                availability=self.unavailable,
                guidance=(
                    "python3, pytest and node (node --test) are available; there is no "
                    "network and no package installation. Deleted files are not removed."
                ),
                cancellation="stop the entire systemd cgroup; no automatic replay",
            ),
            Tool(
                "execution_status",
                "Inspect an execution owned by this agent.",
                "execution:inspect",
                ExecutionId,
                Result[ProcessStatus],
                self.inspect,
                resource_kind="memory",
                contextual=True,
            ),
            Tool(
                "execution_output",
                "Retrieve bounded output from this agent's execution.",
                "execution:inspect",
                Output,
                Result[ProcessOutput],
                self.output,
                resource_kind="memory",
                contextual=True,
            ),
        )
