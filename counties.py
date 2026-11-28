from psycopg import Error as DbError
from psycopg.errors import UniqueViolation
from flask import Blueprint, jsonify, request

import db

bp = Blueprint("counties", __name__)
VERIFICATIONS = ("not verified", "operator report", "sourced")
_ready = False


def _err(message, status):
    resp = jsonify({"error": message})
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _number(value, whole):
    if value is None or value is False:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        try:
            number = float(value)
        except ValueError:
            raise ValueError
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    else:
        raise ValueError
    if number != number or number < 0 or number == float("inf"):
        raise ValueError
    if whole:
        if number != int(number):
            raise ValueError
        return int(number)
    return number


def ensure_columns():
    """Add the county columns on first use. Safe to repeat. No separate init step."""
    global _ready
    if _ready:
        return
    if not db.enabled():
        raise RuntimeError("Database not connected")
    for sql in (
        "ALTER TABLE counties ADD COLUMN IF NOT EXISTS origin_label TEXT",
        "ALTER TABLE counties ADD COLUMN IF NOT EXISTS radius_label TEXT",
        "ALTER TABLE counties ADD COLUMN IF NOT EXISTS verification TEXT",
    ):
        db.execute(sql)
    _ready = True


def save_candidate(origin, radius, name, state, distance_miles, acreage_min, acreage_max, notes, verification):
    """The only county write. The page and any later Qalo tool both call this."""
    ensure_columns()
    origin = _text(origin, 80)
    radius = _text(radius, 40)
    name = _text(name, 80)
    state = _text(state, 2).upper()
    notes = _text(notes, 2000) or None
    if not origin or not radius or not name or len(state) != 2 or not state.isalpha():
        raise ValueError("Origin, radius, county, and a two-letter state are required.")
    if verification not in VERIFICATIONS:
        raise ValueError("Verification must be 'not verified', 'operator report', or 'sourced'.")
    if verification == "sourced" and not notes:
        raise ValueError("A sourced county needs a note that names the source.")
    try:
        distance_miles = _number(distance_miles, True)
        acreage_min = _number(acreage_min, False)
        acreage_max = _number(acreage_max, False)
    except ValueError:
        raise ValueError("Distance and acreage, if given, must be numbers that are not negative.")
    if (acreage_min is None) != (acreage_max is None) or (
        acreage_min is not None and acreage_min > acreage_max
    ):
        raise ValueError("Enter both ends of the acreage band, with the smaller number first.")
    insert = """
        INSERT INTO counties (
            name, state, distance_miles, acreage_min, acreage_max,
            research_status, notes, origin_label, radius_label, verification
        ) VALUES (%s, %s, %s, %s, %s, 'Candidate', %s, %s, %s, %s)
        RETURNING id, name, state, distance_miles, acreage_min, acreage_max,
                  research_status, notes, origin_label, radius_label, verification
    """
    params = (name, state, distance_miles, acreage_min, acreage_max, notes, origin, radius, verification)
    try:
        with db.tx() as cur:
            cur.execute(
                "SELECT id FROM counties WHERE lower(name) = lower(%s) AND state = %s",
                (name, state),
            )
            if cur.fetchone():
                raise FileExistsError("That county is already recorded. It was not overwritten.")
            cur.execute(insert, params)
            return dict(cur.fetchone())
    except UniqueViolation:
        raise FileExistsError("That county is already recorded. It was not overwritten.") from None


def list_candidates():
    ensure_columns()
    return db.query("""
        SELECT id, name, state, distance_miles, acreage_min, acreage_max,
               research_status, notes, origin_label, radius_label, verification, created_at
          FROM counties
         ORDER BY created_at DESC, id DESC
    """)


@bp.get("/api/counties")
def api_list():
    try:
        return jsonify({"counties": list_candidates()})
    except RuntimeError as exc:
        return _err(str(exc), 503)
    except DbError:
        return _err("Could not read the county sheet.", 503)


@bp.post("/api/counties")
def api_save():
    data = request.get_json(silent=True) or {}
    try:
        row = save_candidate(
            data.get("origin"), data.get("radius"), data.get("name"), data.get("state"),
            data.get("distance_miles"), data.get("acreage_min"), data.get("acreage_max"),
            data.get("notes"), data.get("verification"),
        )
    except ValueError as exc:
        return _err(str(exc), 400)
    except FileExistsError as exc:
        return _err(str(exc), 409)
    except RuntimeError as exc:
        return _err(str(exc), 503)
    except DbError:
        return _err("Could not save the county.", 503)
    return jsonify({"county": row}), 201
