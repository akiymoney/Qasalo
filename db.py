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
"""

# One query, one connection: every home-screen count comes from here.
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
