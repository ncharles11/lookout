"""Kubernetes probes: /healthz never touches the database, /readyz does."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main


class Pool:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    async def fetchval(self, _query: str) -> int:
        if not self.ok:
            raise ConnectionError("db down")
        return 1


class Bus:
    def __init__(self, ready: bool) -> None:
        self.ready = ready


def _client(monkeypatch: pytest.MonkeyPatch, db_ok: bool, bus: Any) -> TestClient:
    monkeypatch.setattr(main, "get_pool", lambda: Pool(db_ok))
    app = main.create_app()  # no lifespan: TestClient is not used as a context manager
    app.state.event_bus = bus
    return TestClient(app)


def test_healthz_is_up_even_without_database(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _client(monkeypatch, db_ok=False, bus=None)
    assert c.get("/healthz").status_code == 200
    assert c.get("/health").status_code == 200


@pytest.mark.parametrize(
    ("db_ok", "bus", "code"),
    [(True, Bus(True), 200), (False, Bus(True), 503), (True, Bus(False), 503), (True, None, 503)],
)
def test_readyz(monkeypatch: pytest.MonkeyPatch, db_ok: bool, bus: Any, code: int) -> None:
    assert _client(monkeypatch, db_ok, bus).get("/readyz").status_code == code
