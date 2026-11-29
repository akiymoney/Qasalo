import os
import db
from sample_data import PROPERTIES, SELLERS

# Fictional contact details (555-01xx numbers and example.com emails are reserved for fiction)
CONTACTS = {
    "S01": ("555-0101", "contact@alderridge.example.com", "14 Quarry Lane, Tucson, AZ 85701"),
    "S02": ("555-0102", "dana.whitfield@example.com", "88 Mesa Court, Flagstaff, AZ 86001"),
    "S03": ("555-0103", "m.oyelaran@example.com", "301 Harbor Street, Tampa, FL 33602"),
    "S04": ("555-0104", "lena.castellano@example.com", "9 Olive Grove Road, Austin, TX 78701"),
    "S05": ("555-0105", "tom.brightwater@example.com", "52 Canyon View Drive, Santa Fe, NM 87501"),
    "S06": ("555-0106", "priya.n@example.com", "710 Lakeshore Avenue, Orlando, FL 32801"),
    "S07": ("555-0107", "eli.hartmann@example.com", "26 Prairie Wind Way, Amarillo, TX 79101"),
    "S08": ("555-0108", "rosa.dp@example.com", "403 Desert Rose Blvd, Las Cruces, NM 88001"),
    "S09": ("555-0109", "gus.lindqvist@example.com", "17 Birch Hollow, Albuquerque, NM 87101"),
    "S10": ("555-0110", "mei.okafor@example.com", "65 Sunrise Terrace, Phoenix, AZ 85001"),
}

# Fictional dates each seller was added to the system
ADDED = {
    "S01": "2026-10-02", "S02": "2026-10-09", "S03": "2026-11-18",
    "S04": "2026-10-21", "S05": "2026-10-14", "S06": "2026-11-19",
    "S07": "2026-10-28", "S08": "2026-10-05", "S09": "2026-11-21",
    "S10": "2026-11-22",
}

# Blueprint v0.2 foundation backfill. Safe to run any number of times:
# every statement only fills gaps and never overwrites or re-inserts.
BACKFILL_SQL = """
INSERT INTO counties (name, state, research_status)
SELECT DISTINCT county, state, 'Candidate'
  FROM properties
 WHERE county IS NOT NULL AND state IS NOT NULL
ON CONFLICT (name, state) DO NOTHING;

UPDATE properties p
   SET county_id = c.id
  FROM counties c
 WHERE p.county_id IS NULL AND c.name = p.county AND c.state = p.state;

INSERT INTO ownership_records (owner_id, parcel_id, share_pct, start_date, source)
SELECT p.owner_id, p.id, 100, COALESCE(p.updated, CURRENT_DATE), 'legacy_migration'
  FROM properties p
 WHERE p.owner_id IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM ownership_records o
                    WHERE o.parcel_id = p.id AND o.owner_id = p.owner_id);
"""

_done = False


def demo_seeding_enabled():
    """Explicit developer opt-in required to seed fictional sample records."""
    return os.environ.get("QASALO_SEED_DEMO", "").strip().lower() in ("1", "true", "yes", "on")


def ensure_seeded():
    """Optionally load fictional records if explicitly enabled via QASALO_SEED_DEMO=1."""
    global _done
    if _done or not db.enabled() or not demo_seeding_enabled():
        return
    db.init_db()
    rows = db.query("SELECT COUNT(*) AS n FROM sellers")
    if rows and rows[0]["n"] == 0:
        for s in SELLERS:
            phone, email, addr = CONTACTS[s["id"]]
            db.execute(
                "INSERT INTO sellers (id, name, phone, email, mailing_address, "
                "responded, last_response, note, added, entity_type, relationship_status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
                (s["id"], s["name"], phone, email, addr,
                 s["responded"], s["last_response"], s["note"], ADDED[s["id"]],
                 "llc" if "Holdings" in s["name"] else "individual",
                 "Responded" if s["responded"] else "Listed"),
            )
        for p in PROPERTIES:
            db.execute(
                "INSERT INTO properties (id, apn, county, state, acres, status, "
                "owner_id, asking, updated, qualification_status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (id) DO NOTHING",
                (p["id"], p["apn"], p["county"], p["state"], p["acres"],
                 p["status"], p["owner"], p["asking"], p["updated"], "Qualified"),
            )
    for sid, d in ADDED.items():
        db.execute("UPDATE sellers SET added = %s WHERE id = %s AND added IS NULL", (d, sid))
    db.execute(BACKFILL_SQL)
    _done = True
