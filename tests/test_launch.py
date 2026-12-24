import os
import shutil
import socket
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from arogo.instance import single_instance

LAUNCHER = Path(__file__).parents[1] / "scripts/start-windows.cmd"

# Stands in for Arogo: records each start and, on the first, updates the launcher that is
# still running, as a checkout of a newer version does.
STAND_IN = """
from pathlib import Path
starts = Path("starts.txt")
first = not starts.exists()
with starts.open("a") as file:
    file.write("start\\n")
if first:
    launcher = Path("scripts/start-windows.cmd")
    lines = launcher.read_bytes().split(b"\\n")
    added = b"rem " + b"x" * {added}
    launcher.write_bytes(b"\\n".join([lines[0], added, *lines[1:]]))
raise SystemExit({code})
"""


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
@pytest.mark.parametrize("added", [20, 60, 100, 140, 180, 240])
def test_an_updated_launcher_never_starts_a_second_server(tmp_path, added):
    for name in ("scripts", "arogo", "src/arogo/web", ".local/phase31"):
        (tmp_path / name).mkdir(parents=True)
    shutil.copy(LAUNCHER, tmp_path / "scripts")
    venv.create(tmp_path / ".local/windows-check", with_pip=False)
    model = tmp_path / ".local/phase31/vosk-model-small-en-us-0.15/am"
    model.mkdir(parents=True)
    (model / "final.mdl").touch()
    (tmp_path / "src/arogo/web/index.html").touch()
    (tmp_path / "vosk.py").touch()
    (tmp_path / "arogo/__main__.py").write_text(STAND_IN.format(added=added, code=7))
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("AROGO_", "PYTHON"))}
    result = subprocess.run(
        ["cmd", "/c", r"scripts\start-windows.cmd"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert (tmp_path / "starts.txt").read_text() == "start\n", result.stdout + result.stderr
    assert result.returncode == 7  # The server's own exit code still reaches the caller.


def start_check(port, database):
    """The real check in its own process: routine tests may not open connections here."""
    code = (
        "import sys; from pathlib import Path; from arogo.__main__ import refuse_second_server;"
        "refuse_second_server(int(sys.argv[1]), Path(sys.argv[2]))"
    )
    return subprocess.run(
        [sys.executable, "-c", code, str(port), str(database)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


def test_a_busy_port_is_refused_before_any_database_is_opened(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as busy:
        port = busy.getsockname()[1]
        result = start_check(port, tmp_path / "other.sqlite3")
    assert result.returncode == 1
    assert f"http://127.0.0.1:{port}" in result.stderr and "Traceback" not in result.stderr
    assert not list(tmp_path.iterdir())


def test_a_database_in_use_is_refused_with_a_plain_message(tmp_path):
    database = tmp_path / "state.sqlite3"
    port = free_port()
    with single_instance(database):
        result = start_check(port, database)
    assert result.returncode == 1
    assert "already running" in result.stderr and "Traceback" not in result.stderr
    assert start_check(port, database).returncode == 0  # Released: a normal start continues.
