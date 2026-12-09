"""SSRF guard: probe targets must resolve to public addresses only."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.domain.models import Service, ServiceType
from app.infrastructure.prober import target_guard
from app.infrastructure.prober.http_tcp_prober import HttpTcpProber
from app.infrastructure.prober.target_guard import check_target, host_of


@pytest.mark.parametrize(
    ("target", "kind", "host"),
    [
        ("https://example.com/health", "http", "example.com"),
        ("http://[2001:db8::1]:8080/", "http", "2001:db8::1"),
        ("db.example.com:5432", "tcp", "db.example.com"),
        ("[2001:db8::1]:443", "tcp", "2001:db8::1"),
        ("no-port", "tcp", None),
    ],
)
def test_host_of(target: str, kind: str, host: str | None) -> None:
    assert host_of(target, kind) == host


@pytest.mark.parametrize(
    "target",
    [
        "http://169.254.169.254/opc/v2/instance/",  # cloud metadata service
        "http://127.0.0.1:8000/",
        "http://localhost/",
        "http://10.43.0.1/",  # Kubernetes service network
        "http://192.168.1.10/",
        "http://100.64.0.1/",  # CGNAT range (Tailscale)
        "http://[::1]/",
        "http://[fe80::1]/",
    ],
)
async def test_non_public_targets_are_refused(target: str) -> None:
    assert await check_target(target, "http") is not None


async def test_public_ip_is_allowed() -> None:
    assert await check_target("1.1.1.1:443", "tcp") is None


async def test_any_private_address_in_the_answer_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_getaddrinfo(*_a: object, **_k: object) -> list[tuple[object, ...]]:
        return [(0, 0, 0, "", ("1.1.1.1", 0)), (0, 0, 0, "", ("10.0.0.5", 0))]

    class Loop:
        getaddrinfo = staticmethod(fake_getaddrinfo)

    monkeypatch.setattr(target_guard.asyncio, "get_running_loop", lambda: Loop())
    assert "10.0.0.5" in (await check_target("https://rebind.example/", "http") or "")


def _service(target: str, kind: ServiceType = ServiceType.HTTP) -> Service:
    return Service(
        id=uuid4(),
        name="t",
        type=kind,
        target=target,
        created_at=datetime.now(UTC),
    )


async def test_prober_refuses_private_target_without_connecting() -> None:
    obs = await HttpTcpProber().probe(_service("http://169.254.169.254/"))
    assert not obs.is_up
    assert obs.error is not None and obs.error.startswith("Probe refused")


async def test_prober_allows_private_target_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []

    async def fake_http(self: HttpTcpProber, service: Service) -> object:
        called.append(service.target or "")
        return "probed"

    monkeypatch.setattr(HttpTcpProber, "_probe_http", fake_http)
    result = await HttpTcpProber(allow_private_targets=True).probe(
        _service("http://10.0.0.5/")
    )
    assert result == "probed" and called == ["http://10.0.0.5/"]
