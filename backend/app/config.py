from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: str = "postgresql://lookout:lookout@localhost:5432/lookout"
    PROBE_CONCURRENCY: int = 10

    # Alerting — Discord webhook (optional)
    DISCORD_WEBHOOK_URL: str | None = None

    # Admin authentication (dashboard, WebSocket, configuration API).
    # Both must be set, otherwise every protected route answers 503.
    ADMIN_PASSWORD: SecretStr | None = None
    JWT_SECRET: SecretStr | None = None
    JWT_TTL_S: int = 12 * 3600

    # Probe targets that resolve to non-public addresses (private, loopback,
    # link-local such as the cloud metadata service, CGNAT, ...) are refused
    # unless this is true. Keep false when Lookout is reachable from the
    # Internet; set true for a LAN-only install that monitors local services.
    ALLOW_PRIVATE_TARGETS: bool = False

    # Anti-flapping window defaults
    ALERT_CONSECUTIVE_FAILURES: int = 3
    ALERT_FAILURE_DURATION_S: float = 60.0
    ALERT_CONSECUTIVE_SUCCESSES: int = 2


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached singleton Settings instance."""
    return Settings()
