import pytest
from fastapi.testclient import TestClient

from arogo.api import create_app

TOKEN = "test-only-local-operator-token-00000000"


def test_authentication_is_required_for_private_reads_and_writes(tmp_path):
    with TestClient(
        create_app(tmp_path / "auth.db"), base_url="http://127.0.0.1", headers={}
    ) as client:
        assert client.get("/health").json() == {"status": "locked"}
        for path in ("/agents", "/spending", "/models", "/openapi.json"):
            assert client.get(path).status_code == 401
        assert client.post("/agents/pip/messages", json={"content": "hello"}).status_code == 401
        assert client.get("/session").json() == {"authenticated": False, "csrf": None}


def test_login_cookie_csrf_origin_and_logout(tmp_path):
    with TestClient(
        create_app(tmp_path / "auth.db"), base_url="http://127.0.0.1", headers={}
    ) as client:
        assert client.post("/session", json={"token": "x" * 32}).status_code == 401
        response = client.post("/session", json={"token": TOKEN})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie
        assert TOKEN not in cookie
        csrf = response.json()["csrf"]
        assert client.get("/agents").status_code == 200
        assert client.post("/agents/pip/messages", json={"content": "hello"}).status_code == 403
        headers = {"X-Arogo-CSRF": csrf}
        assert (
            client.post(
                "/agents/pip/messages", json={"content": "hello"}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/agents/pip/messages",
                json={"content": "hello"},
                headers=headers | {"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/agents/pip/messages",
                json={"content": "hello"},
                headers=headers | {"Sec-Fetch-Site": "cross-site"},
            ).status_code
            == 403
        )
        assert TOKEN not in client.get("/health").text
        assert client.delete("/session", headers=headers).status_code == 200
        assert client.get("/agents").status_code == 401


def test_browser_session_is_invalid_after_restart(tmp_path):
    def app():
        return create_app(tmp_path / "auth.db")

    with TestClient(app(), base_url="http://127.0.0.1", headers={}) as client:
        assert client.post("/session", json={"token": TOKEN}).status_code == 200
        cookies = dict(client.cookies)
    with TestClient(app(), base_url="http://127.0.0.1", headers={}, cookies=cookies) as client:
        assert client.get("/agents").status_code == 401


def test_rate_limit_and_bearer_api_access(tmp_path):
    with TestClient(
        create_app(tmp_path / "auth.db"), base_url="http://127.0.0.1", headers={}
    ) as client:
        for _ in range(10):
            assert client.post("/session", json={"token": "x" * 32}).status_code == 401
        assert client.post("/session", json={"token": "x" * 32}).status_code == 429
        assert (
            client.get("/agents", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200
        )


@pytest.mark.parametrize("token", ["", "short", "x" * 257])
def test_invalid_operator_configuration_fails_closed(tmp_path, monkeypatch, token):
    monkeypatch.setenv("AROGO_OPERATOR_TOKEN", token)
    with pytest.raises(Exception, match="32–256"):
        with TestClient(create_app(tmp_path / "auth.db"), headers={}):
            pass
