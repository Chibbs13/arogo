import socket

import pytest


@pytest.fixture(scope="module", autouse=True, params=("platform", "fallback"))
def socketpair_backend(request):
    """Exercise the Windows loopback fallback on other platforms too."""
    with pytest.MonkeyPatch.context() as patch:
        if request.param == "fallback":
            patch.setattr(socket, "socketpair", socket._fallback_socketpair)
        yield


def test_socketpair_communicates_in_both_directions():
    left, right = socket.socketpair()
    with left, right:
        left.settimeout(1)
        right.settimeout(1)
        left.sendall(b"a")
        assert right.recv(1) == b"a"
        right.sendall(b"b")
        assert left.recv(1) == b"b"


@pytest.mark.parametrize("address", [("127.0.0.1", 9), ("::1", 9), ("192.0.2.1", 443)])
@pytest.mark.parametrize("method", ["connect", "connect_ex"])
def test_direct_connections_remain_blocked_after_socketpair(address, method):
    left, right = socket.socketpair()
    with left, right:
        pass
    with socket.socket() as sock:
        sock.settimeout(1)
        with pytest.raises(
            AssertionError, match="Automated tests must not open network connections"
        ):
            getattr(sock, method)(address)


@pytest.mark.parametrize("address", [("127.0.0.1", 9), ("::1", 9), ("192.0.2.1", 443)])
def test_create_connection_remains_blocked(address):
    with pytest.raises(AssertionError, match="Automated tests must not open network connections"):
        socket.create_connection(address, timeout=1)


def test_socketpair_failure_does_not_allow_direct_connections():
    with pytest.raises((ValueError, OSError)):
        socket.socketpair(family=-1)
    with socket.socket() as sock:
        sock.settimeout(1)
        with pytest.raises(
            AssertionError, match="Automated tests must not open network connections"
        ):
            sock.connect(("127.0.0.1", 9))
