-- Run once when the local test database container starts (docker-compose.yml).
-- The postgis/postgis image also installs topology and the TIGER geocoder;
-- Neon (and our migrations) use only postgis and pgcrypto. Remove the extras
-- so the local database matches Neon and `alembic check` stays clean.
DROP EXTENSION IF EXISTS postgis_tiger_geocoder CASCADE;
DROP EXTENSION IF EXISTS postgis_topology CASCADE;
DROP EXTENSION IF EXISTS fuzzystrmatch CASCADE;
DROP SCHEMA IF EXISTS tiger CASCADE;
DROP SCHEMA IF EXISTS tiger_data CASCADE;
DROP SCHEMA IF EXISTS topology CASCADE;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
