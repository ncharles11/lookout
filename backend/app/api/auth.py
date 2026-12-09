"""Admin authentication: one password, short-lived JWTs.

The dashboard, its WebSocket and the configuration API are reserved to the
operator. ``POST /api/v1/auth/login`` exchanges the admin password for a JWT
(HS256, ``JWT_TTL_S`` lifetime). REST routes take it as a Bearer token; the
WebSocket takes it as a subprotocol (browsers cannot set headers on a
WebSocket, and a query string would end up in access logs).
"""

from __future__ import annotations

import hmac
import time
from collections import defaultdict, deque
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.config import Settings, get_settings

WS_SUBPROTOCOL = "lookout.bearer"
_ALGORITHM = "HS256"
_SUBJECT = "admin"
_LOGIN_ATTEMPTS = 5
_LOGIN_WINDOW_S = 60.0

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
_bearer = HTTPBearer(auto_error=False)

# Per-client login attempts (in memory, per replica): slows down guessing.
_attempts: dict[str, deque[float]] = defaultdict(deque)


class LoginRequest(BaseModel):
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


def _configured(settings: Settings) -> tuple[str, str]:
    if settings.ADMIN_PASSWORD is None or settings.JWT_SECRET is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured (ADMIN_PASSWORD, JWT_SECRET)",
        )
    return (
        settings.ADMIN_PASSWORD.get_secret_value(),
        settings.JWT_SECRET.get_secret_value(),
    )


def issue_token(settings: Settings, now: float | None = None) -> str:
    _, secret = _configured(settings)
    issued = int(now if now is not None else time.time())
    claims = {"sub": _SUBJECT, "iat": issued, "exp": issued + settings.JWT_TTL_S}
    return jwt.encode(claims, secret, algorithm=_ALGORITHM)


def token_is_valid(token: str, settings: Settings) -> bool:
    if settings.JWT_SECRET is None:
        return False
    try:
        claims = jwt.decode(
            token,
            settings.JWT_SECRET.get_secret_value(),
            algorithms=[_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return False
    return claims.get("sub") == _SUBJECT


def _throttle(client: str) -> None:
    now = time.monotonic()
    window = _attempts[client]
    while window and now - window[0] > _LOGIN_WINDOW_S:
        window.popleft()
    if len(window) >= _LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts",
            headers={"Retry-After": str(int(_LOGIN_WINDOW_S))},
        )
    window.append(now)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> TokenResponse:
    password, _ = _configured(settings)
    _throttle(request.client.host if request.client else "unknown")
    if not hmac.compare_digest(body.password.encode(), password.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")
    return TokenResponse(access_token=issue_token(settings), expires_in=settings.JWT_TTL_S)


async def require_admin(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    _configured(settings)
    if credentials is None or not token_is_valid(credentials.credentials, settings):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )


def ws_token(subprotocol_header: str | None) -> str | None:
    """Extract the JWT from ``Sec-WebSocket-Protocol: lookout.bearer, <jwt>``."""
    if not subprotocol_header:
        return None
    parts = [p.strip() for p in subprotocol_header.split(",")]
    if len(parts) == 2 and parts[0] == WS_SUBPROTOCOL and parts[1]:
        return parts[1]
    return None
