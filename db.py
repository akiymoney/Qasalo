import os
import datetime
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


def init_db():
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA)
