-- Warehouse schema for demo data platform.
-- Read-only investigator role is created with limited privileges.

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS marts;
CREATE SCHEMA IF NOT EXISTS ops;

CREATE TABLE IF NOT EXISTS raw.orders (
  order_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  status TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  currency TEXT NOT NULL DEFAULT 'USD',
  event_ts TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  source_file TEXT
);

CREATE TABLE IF NOT EXISTS raw.customers (
  customer_id TEXT PRIMARY KEY,
  email TEXT,
  segment TEXT,
  country TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  source_file TEXT
);

CREATE TABLE IF NOT EXISTS staging.stg_orders (
  order_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  status TEXT NOT NULL,
  amount_cents INTEGER NOT NULL,
  currency TEXT NOT NULL,
  event_ts TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS staging.stg_customers (
  customer_id TEXT PRIMARY KEY,
  email TEXT,
  segment TEXT,
  country TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS marts.mart_orders_daily (
  day DATE NOT NULL,
  order_count INTEGER NOT NULL,
  gross_amount_cents BIGINT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (day)
);

CREATE TABLE IF NOT EXISTS marts.mart_customer_ltv (
  customer_id TEXT PRIMARY KEY,
  order_count INTEGER NOT NULL,
  gross_amount_cents BIGINT NOT NULL,
  first_order_ts TIMESTAMPTZ,
  last_order_ts TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ops.pipeline_runs (
  run_id TEXT PRIMARY KEY,
  dag_id TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL,
  ended_at TIMESTAMPTZ,
  details JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- Read-only role for investigator access (used by warehouse-reader service)
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'investigator_ro') THEN
    CREATE ROLE investigator_ro LOGIN PASSWORD 'investigator_ro_local';
  END IF;
END$$;

GRANT CONNECT ON DATABASE warehouse TO investigator_ro;
GRANT USAGE ON SCHEMA raw, staging, marts, ops TO investigator_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA raw, staging, marts, ops TO investigator_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA raw GRANT SELECT ON TABLES TO investigator_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA staging GRANT SELECT ON TABLES TO investigator_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA marts GRANT SELECT ON TABLES TO investigator_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA ops GRANT SELECT ON TABLES TO investigator_ro;
