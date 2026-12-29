import socket
from contextvars import ContextVar
from importlib.resources import files

import pytest
from fastapi.testclient import TestClient

from arogo.engine import Engine
from arogo.execution import ExecutionBackend
from arogo.models import AgentConfig
from arogo.providers import DeterministicProvider
from arogo.store import Store
from arogo.tools import default_registry

TEST_TOKEN = "test-only-local-operator-token-00000000"


@pytest.fixture(autouse=True)
def operator_client(monkeypatch):
    """Existing API behavior tests run as an authorized operator, never via a bypass.

    Auth tests pass explicit constructor headers={} to exercise unauthenticated access.
    """
    monkeypatch.setenv("AROGO_OPERATOR_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("AROGO_SUBSCRIPTIONS", "")  # Never the developer's own programs.
    original = TestClient.__init__

    def init(self, *args, headers=None, **kwargs):
        return original(
            self,
            *args,
            headers=headers if headers is not None else {"Authorization": f"Bearer {TEST_TOKEN}"},
            **kwargs,
        )

    monkeypatch.setattr(TestClient, "__init__", init)


@pytest.fixture(autouse=True)
def no_isolation_probe(monkeypatch):
    """Routine tests never launch WSL or systemd at startup; execution stays disabled
    exactly as when verification fails. Startup tests opt back in explicitly."""

    async def skipped(self):
        return None

    monkeypatch.setattr(ExecutionBackend, "startup_check", skipped)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    original_connect = socket.socket.connect
    original_socketpair = socket.socketpair
    creating_pair = ContextVar("creating_socketpair", default=False)

    def denied(*args, **kwargs):
        raise AssertionError("Automated tests must not open network connections")

    def connect(sock, address):
        if (
            creating_pair.get()
            and isinstance(address, tuple)
            and address[0] in ("127.0.0.1", "::1")
        ):
            return original_connect(sock, address)
        return denied()

    def socketpair(*args, **kwargs):
        token = creating_pair.set(True)
        try:
            return original_socketpair(*args, **kwargs)
        finally:
            creating_pair.reset(token)

    monkeypatch.setattr(socket, "socketpair", socketpair)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)


@pytest.fixture
def config():
    return AgentConfig.model_validate_json(files("arogo").joinpath("demo.json").read_text())


@pytest.fixture
def store(tmp_path, config):
    store = Store(tmp_path / "test.sqlite3")
    store.seed(config)
    return store


@pytest.fixture
def engine(store):
    return Engine(store, {"deterministic": DeterministicProvider()}, default_registry())


class Vault:
    """Windows Credential Manager's interface over a dictionary, so no test touches the real one."""

    CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE = 1, 2

    class error(Exception):
        def __init__(self, winerror):
            self.winerror = winerror

    def __init__(self):
        self.saved = {}

    def CredRead(self, target, kind):
        if target not in self.saved:
            raise self.error(1168)
        return {"CredentialBlob": self.saved[target].encode("utf-16-le")}

    def CredWrite(self, credential):
        self.saved[credential["TargetName"]] = credential["CredentialBlob"]

    def CredDelete(self, target, kind):
        if self.saved.pop(target, None) is None:
            raise self.error(1168)


@pytest.fixture(autouse=True)
def vault(monkeypatch):
    fake = Vault()
    monkeypatch.setattr("arogo.credentials._store", lambda: (fake, fake.error))
    return fake
