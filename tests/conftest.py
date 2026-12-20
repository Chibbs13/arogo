import socket
from importlib.resources import files

import pytest

from arogo.engine import Engine
from arogo.models import AgentConfig
from arogo.providers import DeterministicProvider
from arogo.store import Store
from arogo.tools import default_registry


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("Automated tests must not open network connections")

    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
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
