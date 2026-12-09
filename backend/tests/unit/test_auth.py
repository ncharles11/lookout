"""Admin authentication: login, protected routes and the WebSocket handshake."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect

from app.api import auth
from app.api.auth import WS_SUBPROTOCOL, issue_token, token_is_valid, ws_token
from app.api.v1 import services as services_api
from app.api.v1 import ws as ws_api
from app.config import Settings, get_settings
from app.infrastructure.ws.hub import ConnectionManager

PASSWORD = "correct horse battery staple"


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "ADMIN_PASSWORD": SecretStr(PASSWORD),
        "JWT_SECRET": SecretStr("x" * 48),
        **overrides,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


class EmptyRepo:
    async def get_all(self) -> list[object]:
        return []


def _app(settings: Settings) -> FastAPI:
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(services_api.router)
    app.include_router(ws_api.router)
    manager = ConnectionManager()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[services_api.get_service_repository] = lambda: EmptyRepo()
    app.dependency_overrides[ws_api.get_connection_manager] = lambda: manager
    return app


@pytest.fixture(autouse=True)
def _reset_throttle() -> Iterator[None]:
    auth._attempts.clear()
    yield
    auth._attempts.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(_app(_settings()))


def _login(client: TestClient, password: str = PASSWORD) -> Any:
    return client.post("/api/v1/auth/login", json={"password": password})


def test_login_returns_a_valid_token(client: TestClient) -> None:
    r = _login(client)
    assert r.status_code == 200
    assert token_is_valid(r.json()["access_token"], _settings())


def test_wrong_password_is_rejected(client: TestClient) -> None:
    assert _login(client, "nope").status_code == 401


def test_login_is_throttled(client: TestClient) -> None:
    codes = [_login(client, "nope").status_code for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_routes_answer_503_when_auth_is_not_configured() -> None:
    c = TestClient(_app(_settings(ADMIN_PASSWORD=None)))
    assert _login(c).status_code == 503
    assert c.get("/api/v1/services/status").status_code == 503


def test_protected_routes_need_a_token(client: TestClient) -> None:
    assert client.get("/api/v1/services/status").status_code == 401
    bad = {"Authorization": "Bearer not-a-jwt"}
    assert client.get("/api/v1/services/status", headers=bad).status_code == 401
    assert (
        client.post("/api/v1/config/services", json={}, headers=bad).status_code == 401
    )
    assert (
        client.post("/api/v1/config/agents", json={"agent_id": "a"}).status_code == 401
    )


def test_status_with_token(client: TestClient) -> None:
    token = _login(client).json()["access_token"]
    r = client.get(
        "/api/v1/services/status", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 200 and r.json() == []


def test_expired_or_foreign_tokens_are_invalid() -> None:
    s = _settings(JWT_TTL_S=60)
    assert not token_is_valid(issue_token(s, now=0), s)  # expired in 1970
    other = _settings(JWT_SECRET=SecretStr("y" * 48))
    assert not token_is_valid(issue_token(other), s)


def test_ws_token_parsing() -> None:
    assert ws_token(f"{WS_SUBPROTOCOL}, abc.def.ghi") == "abc.def.ghi"
    assert ws_token("abc.def.ghi") is None
    assert ws_token(None) is None


def test_websocket_requires_a_token(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/ws/v1/dashboard"),
    ):
        pass


def test_websocket_with_token_gets_a_snapshot(client: TestClient) -> None:
    token = _login(client).json()["access_token"]
    with client.websocket_connect(
        "/ws/v1/dashboard", subprotocols=[WS_SUBPROTOCOL, token]
    ) as ws:
        assert ws.accepted_subprotocol == WS_SUBPROTOCOL
        assert ws.receive_json() == {"type": "snapshot", "services": []}
