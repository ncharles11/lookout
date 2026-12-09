-- Docker Compose only: runs once, as the superuser, when the volume is empty.
-- The schema itself is applied by the backend (`python -m app.migrate`).
CREATE EXTENSION IF NOT EXISTS timescaledb;
