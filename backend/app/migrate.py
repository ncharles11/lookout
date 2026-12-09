"""Apply the Lookout schema (``app/db/schema.sql``) to ``DATABASE_URL``.

Usage: ``python -m app.migrate``. Run before the backend starts: a Kubernetes
PreSync Job, or the Docker Compose command. Safe to run concurrently (an
advisory lock serialises runs) and repeatedly (the schema is idempotent).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import asyncpg

from app.config import get_settings

SCHEMA = Path(__file__).parent / "db" / "schema.sql"
MIGRATION_LOCK_KEY = 0x4C4F4F4B4D4947  # distinct from the scheduler lock

logger = logging.getLogger("lookout.migrate")


async def migrate(dsn: str) -> None:
    conn = await asyncpg.connect(dsn=dsn)
    try:
        installed = await conn.fetchval("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
        if not installed:
            raise RuntimeError(
                "The timescaledb extension is missing: a superuser must run "
                "CREATE EXTENSION timescaledb in this database first."
            )
        await conn.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)
        try:
            await conn.execute(SCHEMA.read_text())
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)
    finally:
        await conn.close()


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(migrate(get_settings().DATABASE_URL))
    except Exception:
        logger.exception("Migration failed")
        return 1
    logger.info("Schema is up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
