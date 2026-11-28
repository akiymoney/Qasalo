import os
import datetime
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.environ.get("DATABASE_URL", "")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sellers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT,
    email TEXT,
    mailing_address TEXT,
    responded BOOLEAN NOT NULL DEFAULT FALSE,
    last_response DATE,
    note TEXT
);

ALTER TABLE sellers ADD COLUMN IF NOT EXISTS added DATE;

CREATE TABLE IF NOT EXISTS properties (
    id TEXT PRIMARY KEY,
    apn TEXT,
    county TEXT,
    state TEXT,
    acres DOUBLE PRECISION,
    status TEXT,
    owner_id TEXT REFERENCES sellers(id),
    asking INTEGER,
    updated DATE
);

CREATE TABLE IF NOT EXISTS activity (
    id SERIAL PRIMARY KEY,
    seller_id TEXT REFERENCES sellers(id),
    property_id TEXT REFERENCES properties(id),
    kind TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tasks (
    id SERIAL PRIMARY KEY,
    seller_id TEXT REFERENCES sellers(id),
    property_id TEXT REFERENCES properties(id),
    title TEXT NOT NULL,
    due DATE,
    done BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    batch TEXT,
    action TEXT NOT NULL,
    target_table TEXT,
    target_id TEXT,
    old_value JSONB,
    new_value JSONB,
    summary TEXT
);

CREATE TABLE IF NOT EXISTS pending_actions (
    id TEXT PRIMARY KEY,
    actions JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- =====================================================================
-- BLUEPRINT v0.2 DATA FOUNDATION (additive; nothing above is changed)
-- "sellers" doubles as the OWNERS table, "properties" as the PARCELS table.
-- =====================================================================

-- Level 1: counties (market research status, separate from parcel stage)
CREATE TABLE IF NOT EXISTS counties (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    state TEXT NOT NULL,
    distance_miles INTEGER,
    acreage_min DOUBLE PRECISION,
    acreage_max DOUBLE PRECISION,
    research_status TEXT NOT NULL DEFAULT 'Candidate',
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (name, state)
);

ALTER TABLE counties ADD COLUMN IF NOT EXISTS origin_label TEXT;
ALTER TABLE counties ADD COLUMN IF NOT EXISTS radius_label TEXT;
ALTER TABLE counties ADD COLUMN IF NOT EXISTS verification TEXT;

-- Owner-level fields: relationship status and Do Not Contact live here only
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS entity_type TEXT;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS relationship_status TEXT;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS dnc BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE sellers ADD COLUMN IF NOT EXISTS dnc_date DATE;
UPDATE sellers SET entity_type = 'individual' WHERE entity_type IS NULL;
UPDATE sellers
   SET relationship_status = CASE WHEN responded THEN 'Responded' ELSE 'Listed' END
 WHERE relationship_status IS NULL;
ALTER TABLE sellers ALTER COLUMN entity_type SET DEFAULT 'individual';
ALTER TABLE sellers ALTER COLUMN relationship_status SET DEFAULT 'Listed';

-- Parcel-level fields: qualification and exits (transaction stage stays in "status")
ALTER TABLE properties ADD COLUMN IF NOT EXISTS county_id INTEGER REFERENCES counties(id);
ALTER TABLE properties ADD COLUMN IF NOT EXISTS qualification_status TEXT;
ALTER TABLE properties ADD COLUMN IF NOT EXISTS exit_reason TEXT;
ALTER TABLE properties ADD COLUMN IF NOT EXISTS exit_date DATE;
ALTER TABLE properties ADD COLUMN IF NOT EXISTS source TEXT;
UPDATE properties SET qualification_status = 'Qualified' WHERE qualification_status IS NULL;
ALTER TABLE properties ALTER COLUMN qualification_status SET DEFAULT 'Imported';
CREATE INDEX IF NOT EXISTS idx_properties_apn ON properties (apn, county, state);

-- Many-to-many ownership with history: owner <-> parcel, share, effective dates
CREATE TABLE IF NOT EXISTS ownership_records (
    id SERIAL PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES sellers(id),
    parcel_id TEXT NOT NULL REFERENCES properties(id),
    share_pct NUMERIC(5,2),
    start_date DATE,
    end_date DATE,
    source TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ownership_current
    ON ownership_records (owner_id, parcel_id) WHERE end_date IS NULL;
CREATE INDEX IF NOT EXISTS idx_ownership_parcel ON ownership_records (parcel_id);
CREATE INDEX IF NOT EXISTS idx_ownership_owner ON ownership_records (owner_id);

-- One-time copy of the old single-owner link (never re-inserts an ended record)
INSERT INTO ownership_records (owner_id, parcel_id, share_pct, start_date, source)
SELECT p.owner_id, p.id, 100, COALESCE(p.updated, CURRENT_DATE), 'legacy_migration'
  FROM properties p
 WHERE p.owner_id IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM ownership_records o
                    WHERE o.parcel_id = p.id AND o.owner_id = p.owner_id);

-- Level 2: campaigns and per-campaign history (never overwritten)
CREATE TABLE IF NOT EXISTS campaigns (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    county_id INTEGER REFERENCES counties(id),
    mail_date DATE,
    response_window_days INTEGER NOT NULL DEFAULT 45,
    status TEXT NOT NULL DEFAULT 'Draft',
    cost NUMERIC(12,2),
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS campaign_recipients (
    id SERIAL PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
    owner_id TEXT NOT NULL REFERENCES sellers(id),
    parcel_id TEXT NOT NULL REFERENCES properties(id),
    mailed_date DATE,
    response_outcome TEXT,
    response_date DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (campaign_id, owner_id, parcel_id)
);
CREATE INDEX IF NOT EXISTS idx_recipients_owner ON campaign_recipients (owner_id);

-- Level 3: acquisition opportunities (opened on a meaningful seller response)
CREATE TABLE IF NOT EXISTS opportunities (
    id SERIAL PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES sellers(id),
    parcel_id TEXT NOT NULL REFERENCES properties(id),
    campaign_id INTEGER REFERENCES campaigns(id),
    status TEXT NOT NULL DEFAULT 'Open',
    opened_at DATE NOT NULL DEFAULT CURRENT_DATE,
    closed_at DATE,
    asking_price INTEGER,
    initial_offer INTEGER,
    decline_reason TEXT,
    reactivatable BOOLEAN NOT NULL DEFAULT TRUE,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_opps_parcel ON opportunities (parcel_id);
CREATE INDEX IF NOT EXISTS idx_opps_owner ON opportunities (owner_id);

-- =====================================================================
-- PHASE A: File Manager (additive; nothing above is changed)
-- =====================================================================

CREATE TABLE IF NOT EXISTS folders (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    parent_id       INTEGER REFERENCES folders(id) ON DELETE RESTRICT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    archived_at     TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS files (
    id                  SERIAL PRIMARY KEY,
    folder_id           INTEGER REFERENCES folders(id) ON DELETE RESTRICT,
    name                TEXT NOT NULL,
    content_type        TEXT,
    size_bytes          BIGINT,
    current_version_id  INTEGER,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    archived_at         TIMESTAMPTZ
);

-- Active names are unique, including root rows where the parent id is NULL.
-- Create the index when missing. Replace an older index once if it lacks
-- NULLS NOT DISTINCT. Leave a correct index untouched on later startups.
DO \[ DECLARE
    folder_ok boolean;
    file_ok boolean;
BEGIN
    SELECT EXISTS (
        SELECT 1
        FROM pg_index ix
        JOIN pg_class i ON i.oid = ix.indexrelid
        JOIN pg_class t ON t.oid = ix.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'folders'
          AND i.relname = 'uq_active_folder_name'
          AND ix.indisunique
          AND ix.indnullsnotdistinct
    ) INTO folder_ok;

    IF NOT folder_ok THEN
        DROP INDEX IF EXISTS uq_active_folder_name;
        CREATE UNIQUE INDEX uq_active_folder_name
            ON folders (parent_id, name) NULLS NOT DISTINCT
            WHERE archived_at IS NULL;
    END IF;

    SELECT EXISTS (
        SELECT 1
        FROM pg_index ix
        JOIN pg_class i ON i.oid = ix.indexrelid
        JOIN pg_class t ON t.oid = ix.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'files'
          AND i.relname = 'uq_active_file_name'
          AND ix.indisunique
          AND ix.indnullsnotdistinct
    ) INTO file_ok;

    IF NOT file_ok THEN
        DROP INDEX IF EXISTS uq_active_file_name;
        CREATE UNIQUE INDEX uq_active_file_name
            ON files (folder_id, name) NULLS NOT DISTINCT
            WHERE archived_at IS NULL;
    END IF;
END \];

CREATE TABLE IF NOT EXISTS file_versions (
    id              SERIAL PRIMARY KEY,
    file_id         INTEGER NOT NULL REFERENCES files(id) ON DELETE RESTRICT,
    storage_key     TEXT NOT NULL UNIQUE,
    size_bytes      BIGINT NOT NULL,
    content_type    TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by      TEXT,
    note            TEXT
);

CREATE OR REPLACE FUNCTION prevent_version_mutation()
RETURNS TRIGGER AS \[ BEGIN
    RAISE EXCEPTION 'file_versions records are immutable';
END; \] LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_file_versions_immutable ON file_versions;
CREATE TRIGGER trg_file_versions_immutable
    BEFORE UPDATE OR DELETE ON file_versions
    FOR EACH ROW EXECUTE FUNCTION prevent_version_mutation();

DO \[ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_name = 'fk_files_current_version'
    ) THEN
        ALTER TABLE files
            ADD CONSTRAINT fk_files_current_version
            FOREIGN KEY (current_version_id) REFERENCES file_versions(id);
    END IF;
END \];

CREATE OR REPLACE FUNCTION check_current_version_belongs()
RETURNS TRIGGER AS \[ BEGIN
    IF NEW.current_version_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM file_versions
            WHERE id = NEW.current_version_id AND file_id = NEW.id
        ) THEN
            RAISE EXCEPTION 'current_version_id must reference a version of this file';
        END IF;
    END IF;
    RETURN NEW;
END; \] LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_files_current_version ON files;
CREATE TRIGGER trg_files_current_version
    BEFORE INSERT OR UPDATE OF current_version_id ON files
    FOR EACH ROW EXECUTE FUNCTION check_current_version_belongs();

CREATE TABLE IF NOT EXISTS file_operations (
    id              SERIAL PRIMARY KEY,
    at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor           TEXT NOT NULL DEFAULT 'owner',
    op              TEXT NOT NULL,
    folder_id       INTEGER,
    file_id         INTEGER,
    version_id      INTEGER,
    details         JSONB,
    summary         TEXT NOT NULL
);
"""

# One query, one connection: every home-screen count comes from here.
# (Unchanged on purpose: the tiles must show the same counts as before.)
DASHBOARD_SQL = """
SELECT
    (SELECT COUNT(*) FROM properties) AS properties_total,
    (SELECT COUNT(*) FROM properties WHERE status = 'Researched') AS researched,
    (SELECT COUNT(*) FROM sellers) AS sellers_total,
    (SELECT COUNT(*) FROM sellers
        WHERE responded AND last_response >= CURRENT_DATE - 7) AS recent_responses,
    (SELECT COUNT(*) FROM tasks WHERE NOT done) AS open_tasks,
    (SELECT COUNT(*) FROM tasks
        WHERE NOT done AND due IS NOT NULL AND due < CURRENT_DATE) AS overdue_tasks,
    (SELECT COUNT(*) FROM properties WHERE status = 'Under Contract') AS under_contract,
    (SELECT COUNT(*) FROM pending_actions
        WHERE status = 'pending'
          AND created_at > now() - interval '30 minutes') AS awaiting_confirmation,
    (SELECT COALESCE(json_object_agg(status, n), '{}'::json)
        FROM (SELECT status, COUNT(*) AS n FROM properties
              WHERE status IS NOT NULL GROUP BY status) st) AS by_stage
"""


def enabled():
    return bool(DATABASE_URL)


def _conn():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=15)


def _clean(row):
    out = {}
    for k, v in row.items():
        if isinstance(v, (datetime.date, datetime.datetime)):
            v = v.isoformat()
        out[k] = v
    return out


def query(sql, params=None):
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            if cur.description is None:
                return []
            return [_clean(r) for r in cur.fetchall()]


def execute(sql, params=None):
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())


@contextmanager
def tx():
    """One transaction: commits if the block finishes, rolls back if it raises."""
    with _conn() as conn:
        with conn.cursor() as cur:
            yield cur


def init_db():
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA)


def dashboard_summary():
    """All home-screen counts in a single round trip (read-only)."""
    return query(DASHBOARD_SQL)[0]
