# QASALO: CRM writes. Qalo only PREPARES changes. The owner confirms, then the
# server validates and writes them to Neon with an audit trail.
import re
import json
import secrets
import datetime

from flask import Blueprint, jsonify, request
from psycopg.types.json import Jsonb

import db
import records

bp = Blueprint("crm", __name__)

STAGES = ["Web lead", "Researched", "Contacted", "Negotiating", "Under Contract", "Listed", "Sold"]
KINDS = ["call", "email", "visit", "note"]
SELLER_FIELDS = {"phone", "email", "mailing_address", "note"}
PROPERTY_FIELDS = {"status", "asking"}

# ---- Owner-only reset of the temporary CRM records (destructive) ----
# Fixed list, children before parents, so every foreign key is satisfied. Never built from
# input. audit_log, the schema, sequences and every File Manager table are NOT in this list.
RESET_TABLES = (
    "campaign_recipients", "opportunities", "campaigns", "ownership_records",
    "activity", "tasks", "pending_actions", "properties", "sellers", "counties",
)
OPERATIONAL_DATA_TABLES = tuple(t for t in RESET_TABLES if t != "pending_actions")
RESET_PHRASE = "DELETE ALL CRM DATA"  # checked on the server; the model never supplies it
_RESET_COUNT_SQL = " UNION ALL ".join(
    "SELECT '%s' AS t, COUNT(*) AS n FROM %s" % (t, t) for t in RESET_TABLES)
_FILE_MANAGER_TABLES = ("folders", "files", "file_versions", "file_operations")
_FILE_MANAGER_COUNT_SQL = " UNION ALL ".join(
    "SELECT '%s' AS t, COUNT(*) AS n FROM %s" % (t, t) for t in _FILE_MANAGER_TABLES)
_LATEST_RESET_AUDIT_SQL = (
    "SELECT id, at, batch, action, target_table, target_id, summary "
    "FROM audit_log WHERE action = 'reset_crm' ORDER BY at DESC, id DESC LIMIT 1"
)
COUNTY_STATUSES = ["Candidate", "Researching", "Approved", "Rejected"]
COUNTY_FIELDS = {"research_status", "distance_miles", "acreage_min", "acreage_max", "notes"}
records.ENUMS.update({("properties", "status"): STAGES, ("counties", "research_status"): COUNTY_STATUSES,
                      ("activity", "kind"): KINDS})

PHONE_RE = re.compile(r"^[0-9+().\-\s]{7,25}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------- helpers ----------

def _text(v, limit, label, required=False):
    v = (v or "").strip()
    if required and not v:
        raise ValueError(label + " is required.")
    if len(v) > limit:
        raise ValueError(label + " is too long.")
    return v or None


def _phone(v):
    v = _text(v, 25, "Phone")
    if v and not PHONE_RE.match(v):
        raise ValueError("That phone number looks invalid.")
    return v


def _email(v):
    v = _text(v, 120, "Email")
    if v and not EMAIL_RE.match(v):
        raise ValueError("That email looks invalid.")
    return v


def resolve_seller(seller_id=None, seller_name=None):
    if seller_id:
        rows = db.query("SELECT id, name FROM sellers WHERE id = %s", (str(seller_id).upper(),))
    elif seller_name:
        rows = db.query("SELECT id, name FROM sellers WHERE name ILIKE %s",
                        ("%" + seller_name.strip() + "%",))
    else:
        return None, "Specify a seller by id or name."
    if len(rows) == 1:
        return rows[0], None
    if not rows:
        return None, "No matching seller found."
    return None, "More than one seller matches: " + ", ".join(
        "%s %s" % (r["id"], r["name"]) for r in rows[:5])


def resolve_property(property_id):
    # owner_id is the primary CURRENT owner from ownership_records (largest
    # share, then oldest record). Falls back to the legacy properties.owner_id.
    rows = db.query(
        "SELECT p.id, p.status, p.asking, "
        "COALESCE((SELECT o.owner_id FROM ownership_records o "
        "          WHERE o.parcel_id = p.id AND o.end_date IS NULL "
        "          ORDER BY o.share_pct DESC NULLS LAST, o.id LIMIT 1), "
        "         p.owner_id) AS owner_id "
        "FROM properties p WHERE p.id = %s",
        (str(property_id).upper(),))
    return rows[0] if rows else None


def _state(v):
    v = (v or "").strip().upper()
    if not re.match(r"^[A-Z]{2}$", v):
        raise ValueError("State must be a two-letter code, like AZ.")
    return v


def _county_name(v):
    v = _text(v, 80, "County name", True)
    v = re.sub(r"\s+county$", "", v, flags=re.I).strip()
    if not v:
        raise ValueError("County name is required.")
    return v


def _num(v, label, lo, hi):
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ValueError(label + " must be a number.")
    if n < lo or n > hi:
        raise ValueError(label + " is out of range.")
    return n


def _county_status(v):
    match = [s for s in COUNTY_STATUSES if s.lower() == str(v).strip().lower()]
    if not match:
        raise ValueError("County status must be one of: " + ", ".join(COUNTY_STATUSES))
    return match[0]


def resolve_county(county_id=None, name=None, state=None):
    cols = ("SELECT id, name, state, research_status, distance_miles, "
            "acreage_min, acreage_max, notes FROM counties ")
    if county_id:
        try:
            rows = db.query(cols + "WHERE id = %s", (int(county_id),))
        except (TypeError, ValueError):
            return None, "County id must be a number."
    elif name:
        where, params = "WHERE LOWER(name) = LOWER(%s)", [_county_name(name)]
        if state:
            where += " AND state = %s"
            params.append(_state(state))
        rows = db.query(cols + where, params)
    else:
        return None, "Specify a county by id or name."
    if len(rows) == 1:
        return rows[0], None
    if not rows:
        return None, "No matching county found."
    return None, "More than one county matches: " + ", ".join(
        "%s %s, %s" % (r["id"], r["name"], r["state"]) for r in rows[:5])


# ---------- builders: validate and describe a change (nothing is written) ----------

def b_add_seller(name=None, phone=None, email=None, mailing_address=None, note=None):
    name = _text(name, 120, "Name", True)
    dup = db.query("SELECT id FROM sellers WHERE LOWER(name) = LOWER(%s)", (name,))
    if dup:
        raise ValueError("%s already exists as %s. Update that seller instead." % (name, dup[0]["id"]))
    a = {"type": "add_seller", "name": name, "phone": _phone(phone), "email": _email(email),
         "mailing_address": _text(mailing_address, 200, "Address"), "note": _text(note, 500, "Note")}
    bits = [x for x in (a["phone"], a["email"], a["mailing_address"]) if x]
    return a, "Add new seller %s%s" % (name, (" (" + "; ".join(bits) + ")") if bits else "")


def b_update_seller(seller_id=None, seller_name=None, phone=None, email=None,
                    mailing_address=None, note=None):
    s, err = resolve_seller(seller_id, seller_name)
    if err:
        raise ValueError(err)
    fields = {}
    if phone is not None:
        fields["phone"] = _phone(phone)
    if email is not None:
        fields["email"] = _email(email)
    if mailing_address is not None:
        fields["mailing_address"] = _text(mailing_address, 200, "Address")
    if note is not None:
        fields["note"] = _text(note, 500, "Note")
    if not fields:
        raise ValueError("Nothing to update.")
    old = db.query("SELECT " + ", ".join(fields) + " FROM sellers WHERE id = %s", (s["id"],))[0]
    parts = ["%s: %s \u2192 %s" % (k, old[k] or "empty", v or "empty") for k, v in fields.items()]
    return ({"type": "update_seller", "seller_id": s["id"], "fields": fields},
            "Update %s (%s): %s" % (s["name"], s["id"], "; ".join(parts)))


def b_update_property(property_id=None, status=None, asking=None):
    p = resolve_property(property_id or "")
    if not p:
        raise ValueError("No such property.")
    fields = {}
    if status is not None:
        match = [s for s in STAGES if s.lower() == str(status).strip().lower()]
        if not match:
            raise ValueError("Status must be one of: " + ", ".join(STAGES))
        fields["status"] = match[0]
    if asking is not None:
        try:
            val = int(round(float(asking)))
        except (TypeError, ValueError):
            raise ValueError("Asking price must be a number.")
        if val < 0 or val > 100000000:
            raise ValueError("Asking price is out of range.")
        fields["asking"] = val
    if not fields:
        raise ValueError("Nothing to update.")
    parts = []
    if "status" in fields:
        parts.append("status %s \u2192 %s" % (p["status"], fields["status"]))
    if "asking" in fields:
        old = "${:,}".format(p["asking"]) if p["asking"] is not None else "empty"
        parts.append("asking %s \u2192 ${:,}".format(fields["asking"]) % old)
    return ({"type": "update_property", "property_id": p["id"], "fields": fields},
            "Update %s: %s" % (p["id"], "; ".join(parts)))


def b_add_county(name=None, state=None, distance_miles=None, acreage_min=None,
                 acreage_max=None, notes=None, research_status=None):
    name = _county_name(name)
    st = _state(state)
    dup = db.query("SELECT id FROM counties WHERE LOWER(name) = LOWER(%s) AND state = %s",
                   (name, st))
    if dup:
        raise ValueError("%s, %s already exists as county %s. Update that county instead."
                         % (name, st, dup[0]["id"]))
    dist = _num(distance_miles, "Distance", 0, 3000)
    lo = _num(acreage_min, "Minimum acreage", 0, 100000)
    hi = _num(acreage_max, "Maximum acreage", 0, 100000)
    if lo is not None and hi is not None and lo > hi:
        raise ValueError("Minimum acreage cannot be above maximum acreage.")
    status = _county_status(research_status) if research_status else "Candidate"
    a = {"type": "add_county", "name": name, "state": st,
         "distance_miles": int(round(dist)) if dist is not None else None,
         "acreage_min": lo, "acreage_max": hi, "research_status": status,
         "notes": _text(notes, 500, "Notes")}
    bits = [status]
    if a["distance_miles"] is not None:
        bits.append("%d miles from a major city" % a["distance_miles"])
    if lo is not None or hi is not None:
        bits.append("acreage %s to %s" % ("any" if lo is None else "%g" % lo,
                                          "any" if hi is None else "%g" % hi))
    return a, "Add county %s, %s (%s)" % (name, st, "; ".join(bits))


def b_update_county(county_id=None, name=None, state=None, research_status=None,
                    distance_miles=None, acreage_min=None, acreage_max=None, notes=None):
    c, err = resolve_county(county_id, name, state)
    if err:
        raise ValueError(err)
    fields = {}
    if research_status is not None:
        fields["research_status"] = _county_status(research_status)
    if distance_miles is not None:
        fields["distance_miles"] = int(round(_num(distance_miles, "Distance", 0, 3000)))
    if acreage_min is not None:
        fields["acreage_min"] = _num(acreage_min, "Minimum acreage", 0, 100000)
    if acreage_max is not None:
        fields["acreage_max"] = _num(acreage_max, "Maximum acreage", 0, 100000)
    if notes is not None:
        fields["notes"] = _text(notes, 500, "Notes")
    fields = {k: v for k, v in fields.items() if v != c[k]}
    if not fields:
        raise ValueError("Nothing to update.")
    lo = fields.get("acreage_min", c["acreage_min"])
    hi = fields.get("acreage_max", c["acreage_max"])
    if lo is not None and hi is not None and lo > hi:
        raise ValueError("Minimum acreage cannot be above maximum acreage.")
    parts = ["%s: %s \u2192 %s" % (k, "empty" if c[k] is None else c[k],
                                   "empty" if v is None else v) for k, v in fields.items()]
    return ({"type": "update_county", "county_id": c["id"], "fields": fields},
            "Update county %s, %s (%s): %s" % (c["name"], c["state"], c["id"], "; ".join(parts)))


def b_record_note(note=None, seller_id=None, seller_name=None, property_id=None, kind="note"):
    note = _text(note, 1000, "Note", True)
    kind = (kind or "note").lower()
    if kind not in KINDS:
        raise ValueError("Kind must be one of: " + ", ".join(KINDS))
    sid, who, pid = None, None, None
    if seller_id or seller_name:
        s, err = resolve_seller(seller_id, seller_name)
        if err:
            raise ValueError(err)
        sid, who = s["id"], s["name"]
    if property_id:
        p = resolve_property(property_id)
        if not p:
            raise ValueError("No such property.")
        pid = p["id"]
        if not sid and p["owner_id"]:
            s, _ = resolve_seller(p["owner_id"])
            if s:
                sid, who = s["id"], s["name"]
    if not sid and not pid:
        raise ValueError("Say which seller or property this note is about.")
    short = note if len(note) <= 90 else note[:87] + "..."
    return ({"type": "record_note", "seller_id": sid, "property_id": pid, "kind": kind, "note": note},
            "Record %s%s%s: \"%s\"" % (kind, (" with " + who) if who else "",
                                      (" re " + pid) if pid else "", short))


def b_create_task(title=None, due=None, seller_id=None, seller_name=None, property_id=None):
    title = _text(title, 200, "Title", True)
    due_d = None
    if due:
        try:
            due_d = datetime.date.fromisoformat(str(due)[:10])
        except ValueError:
            raise ValueError("Due date must be YYYY-MM-DD.")
        if due_d < datetime.date.today() - datetime.timedelta(days=1):
            raise ValueError("That due date is in the past.")
    sid, who, pid = None, None, None
    if seller_id or seller_name:
        s, err = resolve_seller(seller_id, seller_name)
        if err:
            raise ValueError(err)
        sid, who = s["id"], s["name"]
    if property_id:
        p = resolve_property(property_id)
        if not p:
            raise ValueError("No such property.")
        pid = p["id"]
    when = due_d.strftime("%a %Y-%m-%d") if due_d else "no due date"
    return ({"type": "create_task", "title": title, "due": due_d.isoformat() if due_d else None,
             "seller_id": sid, "property_id": pid},
            "Create task \"%s\", due %s%s" % (title, when, (" (" + who + ")") if who else ""))


def b_complete_task(task_id=None):
    try:
        tid = int(task_id)
    except (TypeError, ValueError):
        raise ValueError("Give the task id from the task list.")
    rows = db.query(
        "SELECT t.id, t.title, t.due, t.done, s.name AS seller_name "
        "FROM tasks t LEFT JOIN sellers s ON s.id = t.seller_id WHERE t.id = %s", (tid,))
    if not rows:
        raise ValueError("No such task.")
    t = rows[0]
    if t["done"]:
        raise ValueError("That task is already complete.")
    bits = ["due " + t["due"] if t["due"] else "no due date"]
    if t["seller_name"]:
        bits.append(t["seller_name"])
    return ({"type": "complete_task", "task_id": tid},
            "Mark task #%d \"%s\" complete (%s)" % (tid, t["title"], ", ".join(bits)))


BUILDERS = {
    "add_seller": b_add_seller,
    "update_seller": b_update_seller,
    "update_property": b_update_property,
    "add_county": b_add_county,
    "update_county": b_update_county,
    "record_note": b_record_note,
    "create_task": b_create_task,
    "complete_task": b_complete_task,
}


WRITE_KINDS = tuple(BUILDERS) + tuple(records.BUILDERS)


def prepare(ctx, kind, **kw):
    """Called by Qalo's tools. Validates and queues; never writes."""
    if not db.enabled():
        return {"error": "The database is not connected."}
    if any(p["action"].get("type") == "reset_crm" for p in ctx["pending"]):
        return {"error": "A CRM reset is waiting for the owner. Confirm or cancel it first."}
    try:
        if kind in records.BUILDERS:
            built = records.BUILDERS[kind](ctx, **kw)
        else:
            built = BUILDERS[kind](**kw)
    except ValueError as exc:
        return {"error": str(exc)}
    except TypeError:
        return {"error": "Invalid arguments for " + kind + "."}
    item = {"action": built[0], "summary": built[1]}
    if len(built) > 2:
        item["detail"] = built[2]
    ctx["pending"].append(item)
    return {"status": "awaiting_owner_confirmation", "will_do": item["summary"]}


def _is_reset(action):
    return isinstance(action, dict) and action.get("type") == "reset_crm"


def _is_delete(action):
    return isinstance(action, dict) and action.get("type") == "delete_records"


def prepare_reset(ctx):
    """Dedicated tool for the owner-only CRM reset. It only prepares a confirmation card."""
    if not db.enabled():
        return {"error": "The database is not connected."}
    if any(not _is_reset(p["action"]) for p in ctx["pending"]):
        return {"error": "Finish or cancel the other pending change first. A reset is confirmed on its own."}
    try:
        counts = {r["t"]: int(r["n"]) for r in db.query(_RESET_COUNT_SQL)}
    except Exception:
        return {"error": "Could not read the current record counts, so no reset was prepared."}
    data_total = sum(counts.get(t, 0) for t in OPERATIONAL_DATA_TABLES)
    pending_rows = counts.get("pending_actions", 0)
    table_lines = ["%s: %d" % (t, counts.get(t, 0)) for t in RESET_TABLES]
    preserved = (
        "Preserved: database schema, sequences, audit_log, File Manager tables "
        "(folders, files, file_versions, file_operations), and stored documents."
    )
    summary = (
        "RESET: permanently delete ALL %d operational records across 9 data tables "
        "(plus %d existing pending_actions rows; preparing this card does not alter the operational count)."
        % (data_total, pending_rows)
    )
    detail = table_lines + [preserved]
    ctx["pending"] = [{"action": {"type": "reset_crm", "counts": counts},
                       "summary": summary, "detail": detail}]
    return {
        "status": "awaiting_owner_confirmation",
        "will_do": summary,
        "counts_by_table": counts,
        "operational_data_total": data_total,
        "preserved": preserved,
    }


def store_pending(pending):
    token = secrets.token_urlsafe(9)
    db.execute("INSERT INTO pending_actions (id, actions) VALUES (%s, %s)",
               (token, Jsonb(pending)))
    card = {"type": "confirm", "id": token, "lines": [p["summary"] for p in pending]}
    detail = [d for p in pending for d in p.get("detail", [])]
    if detail:
        card["detail"] = detail
    if any(_is_reset(p["action"]) for p in pending):
        card["destructive"] = True
        card["phrase"] = RESET_PHRASE  # shown so the owner can type it; the server holds the real check
    elif any(_is_delete(p["action"]) for p in pending):
        card["destructive"] = True
        card["title"] = "Please confirm delete"
        card["phrase"] = records.DELETE_PHRASE
    return card


def cancel_pending_batch(batch_id):
    """Cancel a single pending batch by exact ID using the existing status and 30-minute checks."""
    token = str(batch_id or "").strip()
    if not token:
        return {"error": "Batch ID is required."}
    rows = db.query(
        "UPDATE pending_actions SET status = 'cancelled' "
        "WHERE id = %s AND status = 'pending' AND created_at > now() - interval '30 minutes' "
        "RETURNING id, status",
        (token,),
    )
    if not rows:
        return {
            "batch_id": token,
            "status": "unchanged",
            "error": "That pending batch already ran, was cancelled, does not exist, or expired.",
        }
    return {"batch_id": rows[0]["id"], "status": rows[0]["status"]}


def inspect_pending_batches(limit=25):
    """Read-only inspection of pending_actions without modifying or deleting rows."""
    lim = max(1, min(int(limit or 25), 50))
    rows = db.query(
        "SELECT id, status, created_at, actions, "
        "(created_at > now() - interval '30 minutes') AS within_window "
        "FROM pending_actions ORDER BY created_at DESC LIMIT %s",
        (lim,),
    )
    active_batches = []
    reset_batches = []
    expired_pending_batches = []
    other_status_batches = []

    for r in rows:
        raw_actions = r.get("actions")
        if isinstance(raw_actions, str):
            try:
                raw_actions = json.loads(raw_actions)
            except ValueError:
                raw_actions = []
        if not isinstance(raw_actions, list):
            raw_actions = []

        items = []
        action_types = []
        for idx, entry in enumerate(raw_actions):
            if not isinstance(entry, dict):
                continue
            act = entry.get("action") if isinstance(entry.get("action"), dict) else {}
            atype = str(act.get("type") or "unknown")
            action_types.append(atype)
            items.append({
                "index": idx,
                "action_type": atype,
                "summary": records.mask(str(entry.get("summary") or "")),
            })

        raw_status = str(r.get("status") or "")
        within = bool(r.get("within_window"))
        if raw_status == "pending":
            effective_status = "pending" if within else "expired"
        else:
            effective_status = raw_status or "unknown"

        created = r.get("created_at")
        created_iso = created.isoformat() if hasattr(created, "isoformat") else str(created)
        has_reset = any(_is_reset(entry.get("action")) for entry in raw_actions if isinstance(entry, dict))

        batch_info = {
            "batch_id": r["id"],
            "status": effective_status,
            "stored_status": raw_status,
            "created_at": created_iso,
            "action_types": action_types,
            "action_count": len(items),
            "actions": items,
            "is_reset": has_reset,
        }
        if effective_status == "pending":
            active_batches.append(batch_info)
            if has_reset:
                reset_batches.append(batch_info)
        elif effective_status == "expired":
            expired_pending_batches.append(batch_info)
        else:
            other_status_batches.append(batch_info)

    return {
        "active_pending_count": len(active_batches),
        "active_reset_count": len(reset_batches),
        "expired_pending_count": len(expired_pending_batches),
        "active_batches": active_batches,
        "active_reset_batches": reset_batches,
        "expired_pending_batches": expired_pending_batches,
        "other_batches": other_status_batches,
        "note": (
            "Each batch_id is the authoritative confirmation/cancellation target for a card. "
            "Expired rows remain untouched in pending_actions and are excluded from active counts."
        ),
    }


def _extract_exact_counts(rows, expected_tables, label):
    if not isinstance(rows, list):
        raise ValueError("Invalid count result for %s." % label)
    seen = {}
    for r in rows:
        t = r.get("t")
        if t in seen:
            raise ValueError("Duplicate count row for %s.%s." % (label, t))
        if r.get("n") is None:
            raise ValueError("Missing count value for %s.%s." % (label, t))
        seen[t] = int(r["n"])
    missing = [t for t in expected_tables if t not in seen]
    if missing:
        raise ValueError("Missing %s counts for: %s." % (label, ", ".join(missing)))
    extra = [t for t in seen if t not in expected_tables]
    if extra:
        raise ValueError("Unexpected %s counts for: %s." % (label, ", ".join(extra)))
    return {t: seen[t] for t in expected_tables}


def inspect_reset_and_file_state():
    """Read-only counts for RESET_TABLES and File Manager tables plus latest reset audit row."""
    try:
        reset_counts = _extract_exact_counts(
            db.query(_RESET_COUNT_SQL), RESET_TABLES, "RESET_TABLES"
        )
        file_counts = _extract_exact_counts(
            db.query(_FILE_MANAGER_COUNT_SQL), _FILE_MANAGER_TABLES, "File Manager tables"
        )
        audit_rows = db.query(_LATEST_RESET_AUDIT_SQL)
    except Exception as exc:
        return {"error": str(exc)[:200]}

    latest_reset_audit = None
    if audit_rows:
        row = audit_rows[0]
        latest_reset_audit = {
            "id": row.get("id"),
            "at": row.get("at"),
            "batch": row.get("batch"),
            "action": row.get("action"),
            "target_table": row.get("target_table"),
            "target_id": row.get("target_id"),
            "summary": row.get("summary"),
        }

    return {
        "reset_tables": reset_counts,
        "operational_data_total": sum(reset_counts[t] for t in OPERATIONAL_DATA_TABLES),
        "file_manager_tables": file_counts,
        "latest_reset_audit": latest_reset_audit,
        "read_only": True,
    }


# ---------- execution (after the owner confirms) ----------

def _j(v):
    return None if v is None else Jsonb(v, dumps=lambda o: json.dumps(o, default=str))


def _audit(cur, batch, action, table, target, old, new, summary):
    cur.execute(
        "INSERT INTO audit_log (batch, action, target_table, target_id, old_value, new_value, summary) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (batch, action, table, str(target), _j(old), _j(new), summary))


def _execute(cur, batch, a, summary):
    t = a["type"]
    if t == "add_seller":
        cur.execute("SELECT COALESCE(MAX(SUBSTRING(id FROM 2)::int), 0) + 1 AS n "
                    "FROM sellers WHERE id ~ '^S[0-9]+$'")
        sid = "S%02d" % cur.fetchone()["n"]
        cur.execute(
            "INSERT INTO sellers (id, name, phone, email, mailing_address, responded, note, added) "
            "VALUES (%s,%s,%s,%s,%s,FALSE,%s,CURRENT_DATE)",
            (sid, a["name"], a["phone"], a["email"], a["mailing_address"], a["note"]))
        _audit(cur, batch, t, "sellers", sid, None, a, summary)

    elif t == "update_seller":
        cols = a["fields"]
        if not set(cols) <= SELLER_FIELDS:
            raise ValueError("Blocked field.")
        cur.execute("SELECT " + ", ".join(cols) + " FROM sellers WHERE id = %s", (a["seller_id"],))
        old = cur.fetchone()
        if not old:
            raise ValueError("Seller no longer exists.")
        sets = ", ".join("%s = %%s" % c for c in cols)
        cur.execute("UPDATE sellers SET " + sets + " WHERE id = %s",
                    list(cols.values()) + [a["seller_id"]])
        _audit(cur, batch, t, "sellers", a["seller_id"], dict(old), cols, summary)

    elif t == "update_property":
        cols = a["fields"]
        if not set(cols) <= PROPERTY_FIELDS:
            raise ValueError("Blocked field.")
        cur.execute("SELECT " + ", ".join(cols) + ", updated FROM properties WHERE id = %s",
                    (a["property_id"],))
        old = cur.fetchone()
        if not old:
            raise ValueError("Property no longer exists.")
        sets = ", ".join("%s = %%s" % c for c in cols)
        cur.execute("UPDATE properties SET " + sets + ", updated = CURRENT_DATE WHERE id = %s",
                    list(cols.values()) + [a["property_id"]])
        _audit(cur, batch, t, "properties", a["property_id"], dict(old), cols, summary)

    elif t == "add_county":
        cur.execute(
            "INSERT INTO counties (name, state, distance_miles, acreage_min, acreage_max, "
            "research_status, notes) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (a["name"], a["state"], a["distance_miles"], a["acreage_min"],
             a["acreage_max"], a["research_status"], a["notes"]))
        cid = cur.fetchone()["id"]
        # Link existing parcels of that county. Links only: no parcel stage changes.
        cur.execute("UPDATE properties SET county_id = %s WHERE county_id IS NULL "
                    "AND LOWER(county) = LOWER(%s) AND UPPER(state) = %s",
                    (cid, a["name"], a["state"]))
        _audit(cur, batch, t, "counties", cid, None, a, summary)

    elif t == "update_county":
        cols = a["fields"]
        if not set(cols) <= COUNTY_FIELDS:
            raise ValueError("Blocked field.")
        cur.execute("SELECT " + ", ".join(cols) + " FROM counties WHERE id = %s FOR UPDATE",
                    (a["county_id"],))
        old = cur.fetchone()
        if not old:
            raise ValueError("County no longer exists.")
        sets = ", ".join("%s = %%s" % k for k in cols)
        cur.execute("UPDATE counties SET " + sets + " WHERE id = %s",
                    list(cols.values()) + [a["county_id"]])
        _audit(cur, batch, t, "counties", a["county_id"], dict(old), cols, summary)

    elif t == "reset_crm":
        cur.execute(_RESET_COUNT_SQL)
        before = {r["t"]: int(r["n"]) for r in cur.fetchall()}
        for tbl in RESET_TABLES:  # DELETE, not TRUNCATE: sequences and the schema stay untouched
            cur.execute("DELETE FROM " + tbl)
        cur.execute(_RESET_COUNT_SQL)
        after = {r["t"]: int(r["n"]) for r in cur.fetchall()}
        if any(after.values()):
            raise ValueError("Some records remained after the reset, so nothing was changed.")
        _audit(cur, batch, t, "crm_operational_tables", "all", before,
               {"after": after, "shown_to_owner": a.get("counts")}, summary)

    elif t == "record_note":
        cur.execute("INSERT INTO activity (seller_id, property_id, kind, note) "
                    "VALUES (%s,%s,%s,%s) RETURNING id",
                    (a["seller_id"], a["property_id"], a["kind"], a["note"]))
        _audit(cur, batch, t, "activity", cur.fetchone()["id"], None, a, summary)

    elif t == "create_task":
        cur.execute("INSERT INTO tasks (seller_id, property_id, title, due) "
                    "VALUES (%s,%s,%s,%s) RETURNING id",
                    (a["seller_id"], a["property_id"], a["title"], a["due"]))
        _audit(cur, batch, t, "tasks", cur.fetchone()["id"], None, a, summary)

    elif t == "complete_task":
        cur.execute("SELECT id, title, due, done FROM tasks WHERE id = %s FOR UPDATE",
                    (a["task_id"],))
        old = cur.fetchone()
        if not old or old["done"]:
            raise ValueError("That task is already complete or no longer exists.")
        cur.execute("UPDATE tasks SET done = TRUE WHERE id = %s", (a["task_id"],))
        _audit(cur, batch, t, "tasks", a["task_id"], dict(old), {"done": True}, summary)

    elif not records.execute(cur, batch, a, summary, _audit):
        raise ValueError("Unknown action.")


@bp.route("/api/confirm", methods=["POST"])
def confirm():
    data = request.get_json(silent=True) or {}
    token = str(data.get("id") or "")
    decision = data.get("decision")
    if decision not in ("confirm", "cancel"):
        return jsonify({"message": "Invalid request."}), 400
    if decision == "cancel":
        res = cancel_pending_batch(token)
        if res.get("error"):
            return jsonify({"message": "That request already ran, was cancelled, or expired."}), 409
        return jsonify({"message": "Cancelled. Nothing was changed."})
    pre = db.query(
        "SELECT actions FROM pending_actions WHERE id = %s AND status = 'pending' "
        "AND created_at > now() - interval '30 minutes'", (token,))
    if pre and any(_is_reset(i.get("action")) for i in pre[0]["actions"]):
        if len(pre[0]["actions"]) != 1:
            return jsonify({"message": "A reset must be confirmed on its own. Nothing was changed."}), 400
        if str(data.get("typed") or "").strip() != RESET_PHRASE:
            return jsonify({"message": "Type the confirmation phrase exactly to confirm the reset. "
                                       "Nothing was changed."}), 400
    if pre and any(_is_delete(i.get("action")) for i in pre[0]["actions"]):
        if not all(_is_delete(i.get("action")) for i in pre[0]["actions"]):
            return jsonify({"message": "A delete must be confirmed on its own. Nothing was changed."}), 400
        if str(data.get("typed") or "").strip() != records.DELETE_PHRASE:
            return jsonify({"message": "Type the confirmation phrase exactly to confirm the delete. "
                                       "Nothing was changed."}), 400
    rows = db.query(
        "UPDATE pending_actions SET status = 'confirmed' WHERE id = %s AND status = 'pending' "
        "AND created_at > now() - interval '30 minutes' RETURNING actions",
        (token,))
    if not rows:
        return jsonify({"message": "That request already ran, was cancelled, or expired."}), 409
    try:
        with db.tx() as cur:
            for item in rows[0]["actions"]:
                _execute(cur, token, item["action"], item["summary"])
    except Exception as exc:
        db.execute("UPDATE pending_actions SET status = 'failed' WHERE id = %s", (token,))
        return jsonify({"message": "Nothing was changed: " + str(exc)[:160]}), 500
    done = "; ".join(i["summary"] for i in rows[0]["actions"])
    return jsonify({"message": "Saved. " + done})
