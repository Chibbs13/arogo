"""Install and use the Windows zip like someone with nothing installed: no Python, no Node,
no Ollama, no model and no provider. Everything stays in a temporary Windows profile.

    python scripts/check_portable.py dist/Arogo-0.1.0-windows.zip
"""

import json
import os
import re
import socket
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main(archive: Path) -> None:
    with TemporaryDirectory(prefix="arogo-", ignore_cleanup_errors=True) as temporary:
        profile = Path(temporary) / "Zoë (test) & co"  # Names that break careless scripts.
        extracted, local = profile / "Downloads", profile / "Local"
        roaming, opened = profile / "Roaming", profile / "opened.txt"
        for folder in (extracted, local, roaming):
            folder.mkdir(parents=True)
        with zipfile.ZipFile(archive) as file:
            file.extractall(extracted)
        windows = Path(os.environ["SYSTEMROOT"])
        # Only what a new Windows account has, plus a stand-in for the browser.
        recorder = Path(temporary) / "browser.py"
        recorder.write_text(
            "import sys; open(sys.argv[1], 'a', encoding='utf-8').write(sys.argv[2])"
        )
        python = Path(sys.executable).as_posix()
        env = {
            name: os.environ[name]
            for name in ("SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT")
            if name in os.environ
        } | {
            "PATH": f"{windows / 'System32'};{windows}",
            "USERPROFILE": str(profile),
            "LOCALAPPDATA": str(local),
            "APPDATA": str(roaming),
            "TEMP": temporary,
            "TMP": temporary,
            "AROGO_OLLAMA_URL": "http://127.0.0.1:9",
            "AROGO_CODEX_PATH": "",  # Never a real program on the computer running this.
            "BROWSER": f'"{python}" "{recorder.as_posix()}" "{opened.as_posix()}" "%s"',
        }
        installed = local / "Programs/Arogo"
        data = local / "Arogo"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        def run(script: Path, *args, code=0) -> str:
            result = subprocess.run(
                [script, *args],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=120,
            )
            output = result.stdout.decode(errors="replace")
            assert result.returncode == code, (result.returncode, output)
            return output

        def request(path, code_, body=None):
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {code_}"}
            payload = json.dumps(body).encode() if body is not None else None
            url = f"http://127.0.0.1:{port}{path}"
            try:
                with urlopen(Request(url, payload, headers), timeout=30) as response:
                    return response.status, response.read()
            except HTTPError as error:
                return error.code, error.read()

        @contextmanager
        def arogo():
            """Start it the way the Start menu does and read the operator code it prints."""
            log = Path(temporary) / "window.txt"
            with log.open("wb") as window:
                process = subprocess.Popen(
                    [installed / "Start Arogo.cmd", "--port", str(port)],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=window,
                    stderr=subprocess.STDOUT,
                )
            try:
                for _ in range(240):
                    text = log.read_text(errors="replace")
                    found = re.search(r"Local operator code: (\S+)", text)
                    if found and "Uvicorn running" in text:
                        break
                    assert process.poll() is None, text
                    time.sleep(0.25)
                else:
                    raise AssertionError(text)
                yield found[1]
            finally:
                kill = ["taskkill", "/PID", str(process.pid), "/T", "/F"]
                subprocess.run(kill, capture_output=True, check=False)
                process.wait(30)

        setup = extracted / "Arogo/Install Arogo.cmd"
        assert "Arogo is installed." in run(setup, "--no-start")
        assert (roaming / "Microsoft/Windows/Start Menu/Programs/Arogo.lnk").is_file()
        print("PASS: installs with only a new Windows account")

        with arogo() as code:
            assert request("/", code)[0] == 200
            agents = [agent["id"] for agent in json.loads(request("/agents", code)[1])]
            health = json.loads(request("/health", code)[1])
            assert agents == ["arogo", "pip"], agents
            assert health["providers"] == ["deterministic", "codex"], health  # Offered only.
            assert health["provider_error"]["code"] == "provider_not_chosen"
            status, body = request("/agents/arogo/messages", code, {"content": "Hello"})
            assert status == 503 and b"provider_not_chosen" in body, body
            assert request("/agents/pip/messages", code, {"content": "Hello"})[0] == 200
            # Setup works with nothing installed: keys can be kept, and Ollama is only looked for.
            assert json.loads(request("/cloud-keys", code)[1])["storage"] is True
            assert json.loads(request("/local-setup", code)[1])["running"] is False
            plan = json.loads(request("/subscriptions/codex", code)[1])
            assert plan["installed"] is False, plan
            history = request("/agents/pip/messages", code)
            for _ in range(80):
                if opened.exists():
                    break
                time.sleep(0.25)
            assert opened.read_text(encoding="utf-8") == f"http://127.0.0.1:{port}"
            assert "Arogo is running." in run(setup, "--no-start", code=1)
        print("PASS: opens with no Ollama, model or provider; refuses an update while open")

        assert "Arogo is updated." in run(setup, "--no-start")
        with arogo() as code:
            assert request("/agents/pip/messages", code) == history
        listed = run(installed / "Start Arogo.cmd", "--restore")
        daily = re.search(r"arogo-daily-\S+", listed)
        assert daily and "Start Arogo.cmd" in listed, listed
        assert "Restored" in run(installed / "Start Arogo.cmd", "--restore", daily[0])
        assert (data / "arogo.sqlite3").is_file()
        assert not (installed / "data").exists()
        print("PASS: an update keeps the data, and a backup restores")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
