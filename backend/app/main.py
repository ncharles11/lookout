from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import asyncpg
from fastapi import FastAPI, Response
from typing_extensions import TypedDict

from app.api import auth as auth_api
from app.api.v1 import metrics as metrics_api
from app.api.v1 import services as services_api
from app.api.v1 import ws as ws_api
from app.config import get_settings
from app.domain.alerting.sliding_window import WindowConfig
from app.infrastructure.db.coordination import LeaderElector, PgEventBus
from app.infrastructure.db.repositories.pg_metric_repository import PgMetricRepository
from app.infrastructure.db.repositories.pg_service_repository import PgServiceRepository
from app.infrastructure.db.session import close_pool, get_pool, init_pool
from app.infrastructure.notifiers.noop_notifier import NoOpNotifier
from app.infrastructure.notifiers.webhook_discord import DiscordWebhookNotifier
from app.infrastructure.prober.http_tcp_prober import HttpTcpProber
from app.infrastructure.prober.scheduler import ProbeScheduler
from app.infrastructure.ws.hub import ConnectionManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("lookout")


class HealthResponse(TypedDict):
    status: str


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()

    await init_pool()
    pool = get_pool()

    metric_repo = PgMetricRepository(pool)
    service_repo = PgServiceRepository(pool)
    prober = HttpTcpProber(allow_private_targets=settings.ALLOW_PRIVATE_TARGETS)

    notifier = (
        DiscordWebhookNotifier(settings.DISCORD_WEBHOOK_URL)
        if settings.DISCORD_WEBHOOK_URL
        else NoOpNotifier()
    )
    window_cfg = WindowConfig(
        consecutive_failures_to_alert=settings.ALERT_CONSECUTIVE_FAILURES,
        failure_duration_s=settings.ALERT_FAILURE_DURATION_S,
        consecutive_successes_to_resolve=settings.ALERT_CONSECUTIVE_SUCCESSES,
    )

    # WebSocket clients of this replica; events reach them through the
    # PostgreSQL event bus, whichever replica produced them.
    ws_manager = ConnectionManager()

    async def connect() -> asyncpg.Connection:
        return await asyncpg.connect(dsn=settings.DATABASE_URL)

    scheduler_ref: list[ProbeScheduler] = []

    async def on_service_added(service_id: UUID) -> None:
        await scheduler_ref[0].add_service_by_id(service_id)

    publisher = PgEventBus(pool, connect, ws_manager, on_service_added)

    scheduler = ProbeScheduler(
        service_repo=service_repo,
        metric_repo=metric_repo,
        prober=prober,
        concurrency=settings.PROBE_CONCURRENCY,
        notifier=notifier,
        window_cfg=window_cfg,
        publisher=publisher,
    )
    scheduler_ref.append(scheduler)
    elector = LeaderElector(connect, on_elected=scheduler.start, on_demoted=scheduler.stop)

    app.dependency_overrides[services_api.get_service_repository] = lambda: service_repo
    app.dependency_overrides[services_api.get_event_bus] = lambda: publisher
    app.dependency_overrides[metrics_api.get_metric_repository] = lambda: metric_repo
    app.dependency_overrides[metrics_api.get_notifier] = lambda: notifier
    app.dependency_overrides[metrics_api.get_window_config] = lambda: window_cfg
    app.dependency_overrides[metrics_api.get_publisher] = lambda: publisher
    app.dependency_overrides[ws_api.get_connection_manager] = lambda: ws_manager

    publisher.start()
    await publisher.wait_ready(timeout=30)
    elector.start()
    app.state.elector = elector
    app.state.event_bus = publisher
    logger.info("Lookout backend started — event bus ready, leader election running")

    try:
        yield
    finally:
        await elector.stop()
        await publisher.stop()
        await close_pool()
        logger.info("Lookout backend stopped")


def create_app() -> FastAPI:
    app = FastAPI(title="Lookout", version="0.1.0", lifespan=lifespan)
    app.include_router(auth_api.router)
    app.include_router(services_api.router)
    app.include_router(metrics_api.router)
    app.include_router(ws_api.router)

    @app.get("/health")
    @app.get("/healthz")
    async def health() -> HealthResponse:
        """Liveness: the process answers. Never checks the database."""
        return {"status": "ok"}

    @app.get("/readyz")
    async def ready(response: Response) -> HealthResponse:
        """Readiness: the database answers and the event bus is listening."""
        try:
            await asyncio.wait_for(get_pool().fetchval("SELECT 1"), timeout=2)
            bus = getattr(app.state, "event_bus", None)
            if bus is None or not bus.ready:
                raise RuntimeError("event bus not listening")
        except Exception:
            response.status_code = 503
            return {"status": "unavailable"}
        return {"status": "ok"}

    return app


app = create_app()
