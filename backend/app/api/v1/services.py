from __future__ import annotations

import hashlib
import secrets
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.auth import require_admin
from app.api.deps import _get_pool
from app.config import Settings, get_settings
from app.domain.models import Service, ServiceCreate, ServiceType
from app.domain.ports.service_repository import ServiceRepository
from app.infrastructure.db.coordination import PgEventBus
from app.infrastructure.prober.target_guard import check_target


def get_service_repository() -> ServiceRepository:
    """Dependency provider for the service repository.

    This is overridden at application startup via ``app.dependency_overrides``
    once the concrete, pool-backed repository is available.
    """
    raise NotImplementedError(
        "ServiceRepository dependency is not wired. "
        "Override get_service_repository at startup."
    )


def get_event_bus() -> PgEventBus:
    """Overridden at startup with the PostgreSQL event bus."""
    raise NotImplementedError("PgEventBus dependency not wired.")


router = APIRouter(
    prefix="/api/v1", tags=["services"], dependencies=[Depends(require_admin)]
)


@router.post(
    "/config/services",
    response_model=Service,
    status_code=status.HTTP_201_CREATED,
)
async def create_service(
    data: ServiceCreate,
    repo: Annotated[ServiceRepository, Depends(get_service_repository)],
    event_bus: Annotated[PgEventBus, Depends(get_event_bus)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Service:
    """Register a new service; the leader replica starts probing it."""
    if not settings.ALLOW_PRIVATE_TARGETS and data.type in (
        ServiceType.HTTP,
        ServiceType.TCP,
    ):
        refused = await check_target(data.target, data.type.value)
        if refused is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=refused
            )
    service = await repo.create(data)
    # The leader (possibly another replica) starts probing it.
    await event_bus.notify_service_added(service.id)
    return service


@router.get(
    "/services/status",
    response_model=list[Service],
    status_code=status.HTTP_200_OK,
)
async def get_services_status(
    repo: Annotated[ServiceRepository, Depends(get_service_repository)],
) -> list[Service]:
    """Return all services with their current health state."""
    return await repo.get_all()


class AgentKeyCreate(BaseModel):
    agent_id: str = Field(min_length=1, max_length=100)


class AgentKeyCreated(BaseModel):
    agent_id: str
    api_key: str  # shown once; only its SHA-256 is stored


@router.post(
    "/config/agents",
    response_model=AgentKeyCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_agent_key(
    data: AgentKeyCreate,
    pool: Annotated[asyncpg.Pool, Depends(_get_pool)],
) -> AgentKeyCreated:
    """Create an API key for a push agent. The plaintext key is returned once."""
    api_key = secrets.token_urlsafe(32)
    key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    async with pool.acquire() as conn:
        inserted = await conn.fetchval(
            "INSERT INTO agent_keys (agent_id, key_hash) VALUES ($1, $2) "
            "ON CONFLICT (agent_id) DO NOTHING RETURNING agent_id",
            data.agent_id,
            key_hash,
        )
    if inserted is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="agent_id already exists"
        )
    return AgentKeyCreated(agent_id=data.agent_id, api_key=api_key)
