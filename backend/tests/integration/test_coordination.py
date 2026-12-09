"""Multi-replica coordination against a real PostgreSQL.

Run with a database, e.g. the docker-compose one:
    export LOOKOUT_TEST_DATABASE_URL=postgresql://lookout:...@localhost:5432/lookout
    pytest tests/integration
Skipped when the variable is not set.
"""

from __future__ import annotations

import asyncio
import os
import random
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from app.infrastructure.db.coordination import LeaderElector, PgEventBus
from app.infrastructure.ws.hub import ConnectionManager

DSN = os.environ.get("LOOKOUT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="LOOKOUT_TEST_DATABASE_URL not set")
FAST = 0.2  # retry period for the tests


async def connect() -> asyncpg.Connection:
    return await asyncpg.connect(dsn=DSN)


async def eventually(check: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not check():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.05)


class Replica:
    """One backend replica's elector, with a counter instead of a scheduler."""

    def __init__(self, key: int, name: str) -> None:
        self.name = name
        self.active = 0
        self.elector = LeaderElector(
            connect, self._elected, self._demoted, retry_s=FAST, lock_key=key
        )

    async def _elected(self) -> None:
        self.active += 1

    async def _demoted(self) -> None:
        self.active -= 1


@pytest.fixture
def lock_key() -> int:
    return random.randint(1, 2**62)  # isolated from a running Lookout


async def test_exactly_one_leader(lock_key: int) -> None:
    replicas = [Replica(lock_key, f"r{i}") for i in range(3)]
    for r in replicas:
        r.elector.start()
    try:
        await eventually(lambda: sum(r.elector.is_leader for r in replicas) == 1)
        await asyncio.sleep(FAST * 5)  # stays stable
        assert sum(r.elector.is_leader for r in replicas) == 1
        assert sum(r.active for r in replicas) == 1
    finally:
        for r in replicas:
            await r.elector.stop()


async def test_leadership_moves_when_the_leader_stops(lock_key: int) -> None:
    a, b = Replica(lock_key, "a"), Replica(lock_key, "b")
    a.elector.start()
    await eventually(lambda: a.elector.is_leader)
    b.elector.start()
    await asyncio.sleep(FAST * 3)
    assert not b.elector.is_leader
    await a.elector.stop()
    assert a.active == 0
    try:
        await eventually(lambda: b.elector.is_leader)
    finally:
        await b.elector.stop()


async def test_leadership_moves_when_the_leader_loses_its_connection(
    lock_key: int,
) -> None:
    a, b = Replica(lock_key, "a"), Replica(lock_key, "b")
    a.elector.start()
    await eventually(lambda: a.elector.is_leader)
    b.elector.start()
    admin = await connect()
    try:
        # Kill the session holding the lock, as a crash or a DB failover would.
        killed = await admin.fetchval(
            "SELECT count(pg_terminate_backend(pid)) FROM pg_locks "
            "WHERE locktype = 'advisory' AND granted "
            "AND ((classid::bigint << 32) | objid::bigint) = $1",
            lock_key,
        )
        assert killed == 1
        await eventually(lambda: b.elector.is_leader)
        await eventually(lambda: not a.elector.is_leader and a.active == 0)
        await asyncio.sleep(FAST * 5)
        assert sum(r.elector.is_leader for r in (a, b)) == 1
    finally:
        await admin.close()
        await a.elector.stop()
        await b.elector.stop()


class RecordingManager(ConnectionManager):
    def __init__(self) -> None:
        super().__init__()
        self.received: list[dict[str, Any]] = []

    async def broadcast(self, payload: dict[str, Any]) -> None:
        self.received.append(payload)


@pytest.fixture
async def pool() -> AsyncIterator[asyncpg.Pool]:
    p = await asyncpg.create_pool(dsn=DSN, min_size=1, max_size=2)
    yield p
    await p.close()


def _bus(pool: asyncpg.Pool, manager: ConnectionManager, added: list[UUID]) -> PgEventBus:
    async def on_added(service_id: UUID) -> None:
        added.append(service_id)

    callback: Callable[[UUID], Coroutine[Any, Any, None]] = on_added
    return PgEventBus(pool, connect, manager, callback, retry_s=FAST)


async def test_events_reach_the_clients_of_every_replica(pool: asyncpg.Pool) -> None:
    from datetime import UTC, datetime

    from app.domain.alerting.events import StateChanged
    from app.domain.models import ServiceState

    m1, m2, added = RecordingManager(), RecordingManager(), []
    b1, b2 = _bus(pool, m1, added), _bus(pool, m2, added)
    for b in (b1, b2):
        b.start()
        await b.wait_ready(5)
    try:
        sid = uuid4()
        event = StateChanged(
            service_id=sid,
            service_name="api",
            previous_state=ServiceState.UP,
            new_state=ServiceState.WARNING,
            changed_at=datetime.now(UTC),
        )
        await b1.publish_state_change(event)  # produced on replica 1
        await eventually(lambda: len(m1.received) == 1 and len(m2.received) == 1)
        assert m2.received[0]["service_id"] == str(sid)
        assert m2.received[0]["new_state"] == "WARNING"

        await b2.notify_service_added(sid)  # created on replica 2
        await eventually(lambda: added.count(sid) == 2)  # both replicas told
    finally:
        await b1.stop()
        await b2.stop()


async def test_event_bus_reconnects_after_losing_its_connection(
    pool: asyncpg.Pool,
) -> None:
    m, added = RecordingManager(), []
    bus = _bus(pool, m, added)
    bus.start()
    await bus.wait_ready(5)
    admin = await connect()
    try:
        await admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE query LIKE 'LISTEN%' AND pid <> pg_backend_pid()"
        )
        await asyncio.sleep(FAST)
        await bus.wait_ready(5)
        sid = uuid4()
        await bus.notify_service_added(sid)
        await eventually(lambda: sid in added)
    finally:
        await admin.close()
        await bus.stop()
