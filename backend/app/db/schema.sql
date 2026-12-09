-- Lookout schema, applied by `python -m app.migrate` as the application user.
-- Idempotent: every statement can run again on an existing database.
-- The timescaledb extension needs a superuser and is created beforehand
-- (docker/db/init.sql for Docker Compose, CloudNativePG postInitSQL on Kubernetes).

-- Services table
CREATE TABLE IF NOT EXISTS services (
    id                   UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    name                 TEXT        NOT NULL,
    type                 TEXT        NOT NULL,          -- 'http' or 'tcp'
    target               TEXT,
    interval_s           INT         NOT NULL DEFAULT 60,
    expected_status      INT,
    enabled              BOOLEAN     NOT NULL DEFAULT TRUE,
    current_state        TEXT        NOT NULL DEFAULT 'UNKNOWN',
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    agent_id             TEXT        UNIQUE,   -- null for blackbox services; set for push/agent services
    consecutive_failures  INT        NOT NULL DEFAULT 0,
    consecutive_successes INT        NOT NULL DEFAULT 0,
    failure_start        TIMESTAMPTZ
);

-- Metrics hypertable
CREATE TABLE IF NOT EXISTS metrics (
    time             TIMESTAMPTZ NOT NULL,
    service_id       UUID NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    metric           TEXT NOT NULL,
    value            DOUBLE PRECISION NOT NULL,
    labels           JSONB
);

SELECT create_hypertable('metrics', 'time', if_not_exists => TRUE);

-- Automatically drop raw metrics older than 7 days (prevents disk saturation)
SELECT add_retention_policy('metrics', INTERVAL '7 days', if_not_exists => TRUE);

-- Helpful indexes for time-series lookups by service
CREATE INDEX IF NOT EXISTS idx_metrics_service_time
    ON metrics (service_id, metric, time DESC);

-- Agent API keys (hashed for security)
CREATE TABLE IF NOT EXISTS agent_keys (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_id    TEXT        NOT NULL UNIQUE,
    key_hash    TEXT        NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    revoked_at  TIMESTAMPTZ
);

-- No agent key is seeded: create one with POST /api/v1/config/agents (admin).
