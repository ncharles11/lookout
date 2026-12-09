"""``python -m app.migrate`` against a real TimescaleDB (needs the extension)."""

from __future__ import annotations

import asyncio
import os

import asyncpg
import pytest

from app.migrate import migrate

DSN = os.environ.get("LOOKOUT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="LOOKOUT_TEST_DATABASE_URL not set")


async def test_migrate_is_idempotent_and_concurrent_safe() -> None:
    assert DSN is not None
    await asyncio.gather(migrate(DSN), migrate(DSN), migrate(DSN))
    conn = await asyncpg.connect(dsn=DSN)
    try:
        tables = {r["tablename"] for r in await conn.fetch("SELECT tablename FROM pg_tables")}
        assert {"services", "metrics", "agent_keys"} <= tables
        hypertables = await conn.fetchval(
            "SELECT count(*) FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'metrics'"
        )
        assert hypertables == 1
        assert (
            await conn.fetchval("SELECT count(*) FROM agent_keys WHERE agent_id = 'dev-agent-01'")
            == 0
        )
    finally:
        await conn.close()
