"""Bounded child processes for the official provider CLIs. Nothing here runs agent tools."""

import asyncio
import os
import signal
from pathlib import Path

from .errors import ArogoError

OUTPUT_LIMIT = 8 * 1024 * 1024  # One reply's whole event stream.
# An allowlist: provider keys, tokens and base URLs in Arogo's environment never reach a CLI.
KEEP = (
    "PATH HOME USER LOGNAME LANG LC_ALL TMPDIR XDG_RUNTIME_DIR DISPLAY WAYLAND_DISPLAY "
    "DBUS_SESSION_BUS_ADDRESS SYSTEMROOT WINDIR SYSTEMDRIVE COMSPEC PATHEXT TEMP TMP USERNAME "
    "USERPROFILE HOMEDRIVE HOMEPATH APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES"
).split()


def environment(**extra: str) -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() in KEEP} | extra


def _registered_path() -> list[str]:
    """Folders added to PATH since Arogo started, so a new installation needs no restart."""
    if os.name != "nt":
        return []
    import winreg

    machine = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    folders = []
    for root, key in (
        (winreg.HKEY_LOCAL_MACHINE, machine),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(root, key) as opened:
                value = winreg.QueryValueEx(opened, "Path")[0]
        except OSError:
            continue
        folders += winreg.ExpandEnvironmentStrings(value).split(os.pathsep)
    return folders


def find(name: str) -> str | None:
    """The operator's installed program. `AROGO_<NAME>_PATH` overrides it; empty disables it."""
    override = os.environ.get(f"AROGO_{name.upper()}_PATH")
    if override is not None:
        return override if override and Path(override).is_file() else None
    # Not shutil.which: on Windows it also searches the current directory.
    filename = f"{name}.exe" if os.name == "nt" else name
    for folder in (*os.environ.get("PATH", "").split(os.pathsep), *_registered_path()):
        path = Path(folder.strip('"')) / filename
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def home(provider: str) -> Path:
    """The CLI profile Arogo uses, separate from the operator's own CLI login and settings."""
    base = os.environ.get("AROGO_PROVIDER_HOME")
    if base is None:
        base = (
            Path(os.environ["LOCALAPPDATA"]) / "Arogo"
            if os.name == "nt"
            else Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "arogo"
        ) / "providers"
    path = Path(base).resolve() / provider
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _contain(pid: int):
    """A Windows job that ends every process in it when Arogo closes it or exits."""
    import win32api
    import win32con
    import win32job

    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, kind)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, kind, limits)
    process = win32api.OpenProcess(
        win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid
    )
    win32job.AssignProcessToJobObject(job, process)
    return job


class CliProcess:
    """One child process. Leaving the context ends it, and its descendants when `contain`.

    Only sign-in turns `contain` off: the browser it opens must outlive it.
    """

    def __init__(self, command, *, env: dict, cwd: Path, contain=True, limit=OUTPUT_LIMIT):
        self.command, self.env, self.cwd = command, env, cwd
        self.contain, self.limit = contain, limit
        self.job = None

    async def __aenter__(self):
        try:
            self.process = await asyncio.create_subprocess_exec(
                *self.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL if self.contain else asyncio.subprocess.STDOUT,
                env=self.env,
                cwd=self.cwd,
                limit=self.limit,
                **(
                    {"creationflags": 0x08000000}  # No console window.
                    if os.name == "nt"
                    else {"start_new_session": True}
                ),
            )
        except OSError as exc:
            raise ArogoError(
                "subscription_unavailable", "The provider program could not be started.", 503
            ) from exc
        if self.contain and os.name == "nt":
            try:
                self.job = _contain(self.process.pid)
            except Exception as exc:
                if self.process.returncode is None:
                    await self._end()
                    raise ArogoError(
                        "subscription_unavailable",
                        "The provider program could not be contained.",
                        503,
                    ) from exc
        return self

    async def __aexit__(self, *_):
        await self._end()

    async def _end(self):
        if self.job is not None:
            self.job.Close()  # Ends the process and everything it started.
            self.job = None
        elif self.contain and os.name != "nt":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self.process.returncode is None:
            try:
                self.process.kill()
            except ProcessLookupError:
                pass
        await self.process.wait()

    async def send(self, text: str, *, close=False):
        try:
            self.process.stdin.write(text.encode())
            await self.process.stdin.drain()
            if close:
                self.process.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass  # The program already ended; its output says why.

    async def lines(self):
        remaining = self.limit
        while True:
            try:
                line = await self.process.stdout.readline()
            except ValueError:
                line = b" " * (remaining + 1)
            if not line:
                return
            remaining -= len(line)
            if remaining < 0:
                raise ArogoError(
                    "provider_protocol", "The provider program exceeded its output limit.", 502
                )
            yield line
