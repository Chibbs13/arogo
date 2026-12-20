import socket
from contextvars import ContextVar
from importlib.resources import files

import pytest

from arogo.engine import Engine
from arogo.models import AgentConfig
from arogo.providers import DeterministicProvider
from arogo.store import Store
from arogo.tools import default_registry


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
