"""Exercise a real loopback Uvicorn process and restart, using only the offline provider."""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

TEST_TOKEN = "test-only-local-operator-token-00000000"


@contextmanager
def server(db_path: Path, port: int, model: str | None = None):
    excluded = {
        "AROGO_OLLAMA_MODEL",
        "AROGO_CLOUD_MODELS_PATH",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_WORKSPACE_ID",
    }
    env = {key: value for key, value in os.environ.items() if key not in excluded}
    env["AROGO_DB_PATH"] = str(db_path)
    env["AROGO_OPERATOR_TOKEN"] = TEST_TOKEN
    env["AROGO_SUBSCRIPTIONS"] = ""
    if model is not None:
        env["AROGO_OLLAMA_MODEL"] = model
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "arogo.api:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            "1",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError(f"Server exited before readiness: {process.stderr.read()}")
            try:
                with urlopen(f"http://127.0.0.1:{port}/health", timeout=0.5) as result:
                    if result.status == 200:
                        break
            except (URLError, TimeoutError):
                time.sleep(0.1)
        else:
            raise RuntimeError("Server did not become ready within 10 seconds")
        yield
    finally:
        process.terminate()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=5)


def smoke():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def request(path, body=None, expected=200):
        payload = json.dumps(body).encode() if body is not None else None
        req = Request(
            f"http://127.0.0.1:{port}{path}",
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {TEST_TOKEN}"},
        )
        try:
            result = urlopen(req, timeout=5)
        except HTTPError as exc:
            result = exc
        with result:
            assert result.status == expected, (result.status, result.read())
            return json.load(result)

    with TemporaryDirectory(prefix="arogo-smoke-") as directory:
        path = Path(directory) / "state.sqlite3"
        with server(path, port):
            assert request("/health")["live_inference"] is False
            assert [a["id"] for a in request("/agents")] == ["arogo", "pip"]
            hello = request("/agents/pip/messages", {"content": "Hello"})
            assert hello["response"] == "Offline demo: Hello"
            addition = request("/agents/pip/messages", {"content": "/add 2 3"})
            assert addition["response"] == 'Result: {"sum":5}'
            run_id = addition["run_id"]
            run = request(f"/runs/{run_id}")
            assert run["tool_receipts"][0]["status"] == "succeeded"
            assert len(run["provider_calls"]) == 2
            before = request("/agents/pip/messages")
            assert len(before) == 6
            invalid = request("/agents/pip/messages", {"content": ""}, expected=422)
            assert "detail" in invalid
        with server(path, port):
            assert request("/agents/pip/messages") == before
            assert request(f"/runs/{run_id}")["status"] == "succeeded"
        print("PASS: loopback HTTP chat, permitted tool, usage, validation and process restart.")


if __name__ == "__main__":
    smoke()
