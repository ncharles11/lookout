"""Multi-replica coordination through PostgreSQL (no extra broker).

Several backend replicas can run behind a load balancer:

* ``LeaderElector``: only the replica holding a session-level advisory lock
  runs the probe scheduler, so each service is probed once and each alert is
  sent once. The lock lives on a dedicated connection: if that replica dies or
  loses the database, PostgreSQL releases the lock and another replica takes
  over at its next attempt (``retry_s``).
* ``PgEventBus``: state changes and newly created services are published with
  ``NOTIFY``; every replica ``LISTEN``s and forwards them to its own WebSocket
  clients (and, on the leader, to the scheduler). A dashboard connected to any
  replica therefore sees every change.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any
from uuid import UUID

import asyncpg

from app.domain.alerting.events import AlertEvent
from app.domain.ports.event_publisher import EventPublisher
from app.infrastructure.ws.hub import ConnectionManager, WebSocketHub

logger = logging.getLogger("lookout.coordination")

# Arbitrary 64-bit key, unique to Lookout's probe scheduler.
SCHEDULER_LOCK_KEY = 0x4C4F4F4B4F5554  # "LOOKOUT"
EVENTS_CHANNEL = "lookout_events"
SERVICES_CHANNEL = "lookout_services"

Connect = Callable[[], Awaitable[asyncpg.Connection]]
Callback = Callable[[], Awaitable[None]]


class LeaderElector:
    """Runs ``on_elected`` while this replica holds the scheduler lock."""

    def __init__(
        self,
        connect: Connect,
        on_elected: Callback,
        on_demoted: Callback,
        retry_s: float = 5.0,
        lock_key: int = SCHEDULER_LOCK_KEY,
    ) -> None:
        self._connect = connect
        self._on_elected = on_elected
        self._on_demoted = on_demoted
        self._retry_s = retry_s
        self._lock_key = lock_key
        self._task: asyncio.Task[None] | None = None
        self.is_leader = False

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="leader-elector")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self._demote()

    async def _demote(self) -> None:
        if self.is_leader:
            self.is_leader = False
            logger.info("Leadership released: stopping the probe scheduler")
            await self._on_demoted()

    async def _run(self) -> None:
        while True:
            conn: asyncpg.Connection | None = None
            try:
                conn = await self._connect()
                while True:
                    if not self.is_leader:
                        got = await conn.fetchval("SELECT pg_try_advisory_lock($1)", self._lock_key)
                        if got:
                            self.is_leader = True
                            logger.info("Elected leader: starting the probe scheduler")
                            await self._on_elected()
                    else:
                        # Keep-alive: an error here means the session (and the
                        # lock with it) may be gone.
                        await conn.fetchval("SELECT 1")
                    await asyncio.sleep(self._retry_s)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Leader election connection lost; retrying")
                await self._demote()
                await asyncio.sleep(self._retry_s)
            finally:
                if conn is not None:
                    with contextlib.suppress(Exception):
                        await conn.close()


class PgEventBus(EventPublisher):
    """Publishes events with NOTIFY and relays every replica's events locally."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        connect: Connect,
        manager: ConnectionManager,
        on_service_added: Callable[[UUID], Coroutine[Any, Any, None]],
        retry_s: float = 5.0,
    ) -> None:
        self._pool = pool
        self._connect = connect
        self._manager = manager
        self._on_service_added = on_service_added
        self._retry_s = retry_s
        self._task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()

    # -- publishing -------------------------------------------------------
    async def publish_state_change(self, event: AlertEvent) -> None:
        payload = json.dumps(WebSocketHub._serialize(event), default=str)
        await self._pool.execute("SELECT pg_notify($1, $2)", EVENTS_CHANNEL, payload)

    async def notify_service_added(self, service_id: UUID) -> None:
        await self._pool.execute("SELECT pg_notify($1, $2)", SERVICES_CHANNEL, str(service_id))

    # -- listening --------------------------------------------------------
    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="event-bus")

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    async def wait_ready(self, timeout: float) -> None:
        await asyncio.wait_for(self._ready.wait(), timeout)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def _on_event(self, _conn: Any, _pid: int, _channel: str, payload: str) -> None:
        try:
            message = json.loads(payload)
        except ValueError:
            logger.warning("Ignoring malformed event payload")
            return
        asyncio.create_task(self._manager.broadcast(message))

    def _on_service(self, _conn: Any, _pid: int, _channel: str, payload: str) -> None:
        try:
            service_id = UUID(payload)
        except ValueError:
            logger.warning("Ignoring malformed service id %r", payload)
            return
        asyncio.create_task(self._on_service_added(service_id))

    async def _run(self) -> None:
        while True:
            conn: asyncpg.Connection | None = None
            try:
                conn = await self._connect()
                lost = asyncio.Event()
                conn.add_termination_listener(lambda _c, ev=lost: ev.set())
                await conn.add_listener(EVENTS_CHANNEL, self._on_event)
                await conn.add_listener(SERVICES_CHANNEL, self._on_service)
                self._ready.set()
                logger.info("Listening for cluster events")
                while not lost.is_set():
                    # A cheap round trip detects a dead connection that has
                    # not been reported yet.
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(lost.wait(), self._retry_s)
                    if not lost.is_set():
                        await conn.fetchval("SELECT 1")
                logger.warning("Event listener connection closed; reconnecting")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Event listener failed; reconnecting")
            finally:
                self._ready.clear()
                if conn is not None:
                    with contextlib.suppress(Exception):
                        await conn.close()
            await asyncio.sleep(self._retry_s)
