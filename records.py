# QASALO: Qalo reads every data table and prepares writes to every table the owner can change.
# Reads never return a phone number or an email. Writes only PREPARE: the owner confirms on a card,
# then crm._execute calls execute() below inside one transaction with an audit row.
# Every table and column name below comes from TABLES, never from model input.
import re
import datetime

import db
from psycopg.types.json import Jsonb

DELETE_PHRASE = "DELETE RECORDS"
ENUMS = {}  # (table, column) -> allowed values; crm fills it so the lists live in one place

T, I, N, B, D, TS, J = "text", "int", "num", "bool", "date", "ts", "json"


def _c(kind, w=False):
    return (kind, w)


# cols: name -> (kind, writable). A column that is not listed cannot be read, filtered or written.
# Left out on purpose: sellers.phone and sellers.email (never shown to the model), file_versions.storage_key,
# csv_run_records.files. ins/upd/dele say which writes exist. nn = columns that cannot be empty.
TABLES = {
    "sellers": dict(pk="id", pkk=T, ins=False, upd=True, dele=True, req=(), nn=("name", "responded", "dnc"),
                    label="name", cols={
        "id": _c(T), "name": _c(T, 1), "mailing_address": _c(T, 1), "responded": _c(B, 1),
        "last_response": _c(D, 1), "note": _c(T, 1), "added": _c(D, 1), "entity_type": _c(T, 1),
        "relationship_status": _c(T, 1), "dnc": _c(B, 1), "dnc_date": _c(D, 1)}),
    "properties": dict(pk="id", pkk=T, ins=True, upd=True, dele=True, req=("county", "state", "status"), nn=(),
                       label="apn", cols={
        "id": _c(T), "apn": _c(T, 1), "county": _c(T, 1), "state": _c(T, 1), "acres": _c(N, 1),
        "status": _c(T, 1), "owner_id": _c(T, 1), "asking": _c(I, 1), "updated": _c(D),
        "county_id": _c(I, 1), "qualification_status": _c(T, 1), "exit_reason": _c(T, 1),
        "exit_date": _c(D, 1), "source": _c(T, 1)}),
    "counties": dict(pk="id", pkk=I, ins=False, upd=True, dele=True, req=(), nn=("name", "state", "research_status"),
                     label="name", cols={
        "id": _c(I), "name": _c(T, 1), "state": _c(T, 1), "distance_miles": _c(I, 1),
        "acreage_min": _c(N, 1), "acreage_max": _c(N, 1), "research_status": _c(T, 1),
        "notes": _c(T, 1), "created_at": _c(TS)}),
    "tasks": dict(pk="id", pkk=I, ins=False, upd=True, dele=True, req=(), nn=("title", "done"),
                  label="title", cols={
        "id": _c(I), "seller_id": _c(T, 1), "property_id": _c(T, 1), "title": _c(T, 1),
        "due": _c(D, 1), "done": _c(B, 1), "created_at": _c(TS)}),
    "activity": dict(pk="id", pkk=I, ins=False, upd=True, dele=True, req=(), nn=("kind", "note"),
                     label="note", cols={
        "id": _c(I), "seller_id": _c(T, 1), "property_id": _c(T, 1), "kind": _c(T, 1),
        "note": _c(T, 1), "created_at": _c(TS)}),
    "ownership_records": dict(pk="id", pkk=I, ins=True, upd=True, dele=True, req=("owner_id", "parcel_id"),
                              nn=("owner_id", "parcel_id"), label="parcel_id", cols={
        "id": _c(I), "owner_id": _c(T, 1), "parcel_id": _c(T, 1), "share_pct": _c(N, 1),
        "start_date": _c(D, 1), "end_date": _c(D, 1), "source": _c(T, 1), "created_at": _c(TS)}),
    "campaigns": dict(pk="id", pkk=I, ins=True, upd=True, dele=True, req=("name",),
                      nn=("name", "status", "response_window_days"), label="name", cols={
        "id": _c(I), "name": _c(T, 1), "county_id": _c(I, 1), "mail_date": _c(D, 1),
        "response_window_days": _c(I, 1), "status": _c(T, 1), "cost": _c(N, 1),
        "notes": _c(T, 1), "created_at": _c(TS)}),
    "campaign_recipients": dict(pk="id", pkk=I, ins=True, upd=True, dele=True,
                                req=("campaign_id", "owner_id", "parcel_id"),
                                nn=("campaign_id", "owner_id", "parcel_id"), label="owner_id", cols={
        "id": _c(I), "campaign_id": _c(I, 1), "owner_id": _c(T, 1), "parcel_id": _c(T, 1),
        "mailed_date": _c(D, 1), "response_outcome": _c(T, 1), "response_date": _c(D, 1),
        "created_at": _c(TS)}),
    "opportunities": dict(pk="id", pkk=I, ins=True, upd=True, dele=True, req=("owner_id", "parcel_id"),
                          nn=("owner_id", "parcel_id", "status", "opened_at", "reactivatable"),
                          label="parcel_id", cols={
        "id": _c(I), "owner_id": _c(T, 1), "parcel_id": _c(T, 1), "campaign_id": _c(I, 1),
        "status": _c(T, 1), "opened_at": _c(D, 1), "closed_at": _c(D, 1), "asking_price": _c(I, 1),
        "initial_offer": _c(I, 1), "decline_reason": _c(T, 1), "reactivatable": _c(B, 1),
        "note": _c(T, 1), "created_at": _c(TS)}),
    # File Manager: folders and files change only through file_action (archive and restore, never delete).
    "folders": dict(pk="id", pkk=I, ins=False, upd=False, dele=False, label="name", cols={
        "id": _c(I), "name": _c(T), "parent_id": _c(I), "created_at": _c(TS), "archived_at": _c(TS)}),
    "files": dict(pk="id", pkk=I, ins=False, upd=False, dele=False, label="name", cols={
        "id": _c(I), "folder_id": _c(I), "name": _c(T), "content_type": _c(T), "size_bytes": _c(I),
        "current_version_id": _c(I), "created_at": _c(TS), "archived_at": _c(TS)}),
    # Ledgers: written only by the system. Read-only here so the trail cannot be edited.
    "file_versions": dict(pk="id", pkk=I, ins=False, upd=False, dele=False, label="id", cols={
        "id": _c(I), "file_id": _c(I), "size_bytes": _c(I), "content_type": _c(T),
        "created_at": _c(TS), "created_by": _c(T), "note": _c(T)}),
    "file_operations": dict(pk="id", pkk=I, ins=False, upd=False, dele=False, label="summary", cols={
        "id": _c(I), "at": _c(TS), "actor": _c(T), "op": _c(T), "folder_id": _c(I), "file_id": _c(I),
        "version_id": _c(I), "details": _c(J), "summary": _c(T)}),
    "audit_log": dict(pk="id", pkk=I, ins=False, upd=False, dele=False, label="summary", cols={
        "id": _c(I), "at": _c(TS), "batch": _c(T), "action": _c(T), "target_table": _c(T),
        "target_id": _c(T), "old_value": _c(J), "new_value": _c(J), "summary": _c(T)}),
    "csv_run_records": dict(pk="id", pkk=I, ins=False, upd=False, dele=False, label="run_id", cols={
        "id": _c(I), "upload_id": _c(T), "run_id": _c(T), "rules_version": _c(T),
        "cleaning_status": _c(T), "storage_status": _c(T), "original_filename": _c(T),
        "counts": _c(J), "mapping": _c(J), "dnc": _c(J), "created_at": _c(TS), "updated_at": _c(TS)}),
}
NEWEST_FIRST = ("activity", "audit_log", "file_operations", "csv_run_records")
READ_TABLES = list(TABLES)
INSERT_TABLES = [t for t, s in TABLES.items() if s["ins"]]
UPDATE_TABLES = [t for t, s in TABLES.items() if s["upd"]]
DELETE_TABLES = [t for t, s in TABLES.items() if s["dele"]]

# (table, column) -> table it points to. Checked when a change is prepared, so a typo fails early.
FK = {
    ("properties", "owner_id"): "sellers", ("properties", "county_id"): "counties",
    ("activity", "seller_id"): "sellers", ("activity", "property_id"): "properties",
    ("tasks", "seller_id"): "sellers", ("tasks", "property_id"): "properties",
    ("ownership_records", "owner_id"): "sellers", ("ownership_records", "parcel_id"): "properties",
    ("campaigns", "county_id"): "counties",
    ("campaign_recipients", "campaign_id"): "campaigns", ("campaign_recipients", "owner_id"): "sellers",
    ("campaign_recipients", "parcel_id"): "properties",
    ("opportunities", "owner_id"): "sellers", ("opportunities", "parcel_id"): "properties",
    ("opportunities", "campaign_id"): "campaigns",
}
# Who points at a table. Nothing cascades: a parent goes only after its children.
DEPENDENTS = {}
for (_t, _col), _parent in FK.items():
    DEPENDENTS.setdefault(_parent, []).append((_t, _col))

_HIDDEN_FOLDERS = ("(WITH RECURSIVE h AS (SELECT id FROM folders WHERE archived_at IS NOT NULL "
                   "UNION SELECT f.id FROM folders f JOIN h ON f.parent_id = h.id) SELECT id FROM h)")

# ---------- hiding phone numbers and emails ----------

_EMAIL = re.compile(r"[^\s@;,()<>]+@[^\s@;,()<>]+\.[^\s@;,()<>]+")
_PHONE = re.compile(r"\+?\d[\d().\-\s]{5,}\d")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def mask(text):
    """Hide emails and phone-like numbers in free text. Dates and short numbers stay."""
    if not isinstance(text, str):
        return text

    def phone(m):
        s = m.group(0)
        if sum(ch.isdigit() for ch in s) < 7 or _ISO_DATE.match(s.strip()):
            return s
        return "[phone hidden]"
    return _PHONE.sub(phone, _EMAIL.sub("[email hidden]", text))


def _scrub(v):
    """Drop phone and email keys from a stored JSON value, at any depth."""
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items() if k not in ("phone", "email")}
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    return v


# ---------- value checks ----------

def _spec(table, need=None):
    s = TABLES.get(table)
    if not s:
        raise ValueError("Unknown table. Tables: " + ", ".join(READ_TABLES))
    if need and not s[need]:
        raise ValueError("%s cannot be changed that way." % table)
    return s


def _val(table, col, kind, v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if kind == T:
        s = str(v).strip()
        if len(s) > 500:
            raise ValueError(col + " is too long.")
        enum = ENUMS.get((table, col))
        if enum:
            hit = [e for e in enum if e.lower() == s.lower()]
            if not hit:
                raise ValueError("%s must be one of: %s." % (col, ", ".join(enum)))
            return hit[0]
        return s
    if kind == B:
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ("true", "yes", "1"):
            return True
        if s in ("false", "no", "0"):
            return False
        raise ValueError(col + " must be true or false.")
    try:
        if kind == I:
            n = int(round(float(v)))
        elif kind == N:
            n = float(v)
        elif kind == D:
            return datetime.date.fromisoformat(str(v).strip()[:10]).isoformat()
        else:
            raise ValueError(col + " cannot be set.")
    except (TypeError, ValueError):
        raise ValueError("%s is not a valid %s." % (col, {I: "whole number", N: "number", D: "date (YYYY-MM-DD)"}[kind]))
    if abs(n) > 2000000000:
        raise ValueError(col + " is out of range.")
    return n


def _clean_values(table, values, insert):
    s = TABLES[table]
    if not isinstance(values, dict) or not values:
        raise ValueError("Give the values to %s." % ("add" if insert else "change"))
    out = {}
    for col, v in values.items():
        spec = s["cols"].get(col)
        if not spec:
            raise ValueError("%s has no column %s." % (table, col))
        if not spec[1]:
            raise ValueError("%s.%s cannot be set." % (table, col))
        out[col] = _val(table, col, spec[0], v)
        if out[col] is None and col in s.get("nn", ()):
            raise ValueError("%s cannot be empty." % col)
    if insert:
        missing = [c for c in s["req"] if out.get(c) is None]
        if missing:
            raise ValueError("Missing: " + ", ".join(missing) + ".")
    for col, v in out.items():
        parent = FK.get((table, col))
        if parent and v is not None:
            pk = TABLES[parent]["pk"]
            if not db.query("SELECT 1 AS x FROM %s WHERE %s = %%s" % (parent, pk),
                            (str(v).upper() if TABLES[parent]["pkk"] == T else v,)):
                raise ValueError("%s %s does not exist in %s." % (col, v, parent))
            if TABLES[parent]["pkk"] == T:
                out[col] = str(v).upper()
    return out


def _pk_value(table, rid):
    s = TABLES[table]
    if s["pkk"] == T:
        return str(rid).strip().upper()
    try:
        return int(rid)
    except (TypeError, ValueError):
        raise ValueError("The id must be a number.")


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return float(a) == float(b)
    return str(a) == str(b)


def _show(v):
    return "empty" if v is None else (str(v) if not isinstance(v, str) else v)


# ---------- reading ----------

_OPS = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def _where(table, where, include_archived):
    s = TABLES[table]
    clauses, params = [], []
    for w in (where or []):
        col, op, val = w.get("column"), (w.get("op") or "eq"), w.get("value")
        spec = s["cols"].get(col)
        if not spec or spec[0] == J:
            raise ValueError("Cannot filter %s by %s." % (table, col))
        if op == "is_null":
            clauses.append("%s IS %sNULL" % (col, "" if val in (None, True, "true") else "NOT "))
        elif op == "like":
            clauses.append(col + " ILIKE %s")
            params.append("%" + str(val) + "%")
        elif op in _OPS:
            v = _val(table, col, spec[0], val) if spec[0] not in (TS,) else str(val)
            if spec[0] == T and s["pkk"] == T and col == s["pk"]:
                v = str(v).upper()
            clauses.append("%s %s %%s" % (col, _OPS[op]))
            params.append(v)
        else:
            raise ValueError("op must be one of: eq, ne, gt, gte, lt, lte, like, is_null.")
    if table == "folders" and not include_archived:
        clauses.append("archived_at IS NULL AND id NOT IN " + _HIDDEN_FOLDERS)
    if table == "files" and not include_archived:
        clauses.append("archived_at IS NULL AND (folder_id IS NULL OR folder_id NOT IN " + _HIDDEN_FOLDERS + ")")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def read_records(ctx, table=None, where=None, columns=None, order_by=None, descending=None,
                 limit=None, group_by=None, include_archived=False):
    s = _spec(table)
    cols = s["cols"]
    clause, params = _where(table, where, include_archived)
    if group_by:
        if group_by not in cols or cols[group_by][0] == J:
            raise ValueError("Cannot group %s by %s." % (table, group_by))
        rows = db.query("SELECT %s AS value, COUNT(*) AS n FROM %s%s GROUP BY %s ORDER BY n DESC LIMIT 50"
                        % (group_by, table, clause, group_by), params)
        return {"table": table, "grouped_by": group_by, "groups": rows}
    pick = list(columns) if columns else list(cols)
    for c in pick:
        if c not in cols:
            raise ValueError("%s has no readable column %s." % (table, c))
    if order_by and order_by not in cols:
        raise ValueError("Cannot sort %s by %s." % (table, order_by))
    order = order_by or s["pk"]
    desc = bool(descending) if descending is not None else (table in NEWEST_FIRST and not order_by)
    try:
        lim = max(1, min(int(limit or 25), 50))
    except (TypeError, ValueError):
        lim = 25
    total = db.query("SELECT COUNT(*) AS n FROM %s%s" % (table, clause), params)[0]["n"]
    rows = db.query("SELECT %s FROM %s%s ORDER BY %s %s NULLS LAST, %s LIMIT %d"
                    % (", ".join(pick), table, clause, order, "DESC" if desc else "ASC", s["pk"], lim), params)
    for r in rows:
        for k in ("old_value", "new_value"):
            if k in r:
                r[k] = _scrub(r[k])
        if "summary" in r:
            r["summary"] = mask(r["summary"])
        if table == "file_operations" and "details" in r:
            r["details"] = _scrub(r["details"])
    return {"table": table, "total_matches": total, "showing": len(rows), "rows": rows,
            "archived_hidden": table in ("folders", "files") and not include_archived}


def schema_text():
    """One line per table for the tool description, so the model knows what exists."""
    lines = []
    for t, s in TABLES.items():
        how = [x for x, on in (("add", s["ins"]), ("change", s["upd"]), ("delete", s["dele"])) if on]
        lines.append("%s(%s) [%s]" % (t, ", ".join(s["cols"]), ", ".join(how) if how else "read only"))
    return "; ".join(lines)


# ---------- preparing writes (nothing is written here) ----------

def _pending_deleted(ctx):
    gone = {}
    for p in ctx["pending"]:
        a = p["action"]
        if a.get("type") == "delete_records":
            gone.setdefault(a["table"], set()).update(str(i) for i in a["ids"])
    return gone


def _mixing_error(ctx, is_delete):
    has_delete = any(p["action"].get("type") == "delete_records" for p in ctx["pending"])
    if is_delete and any(p["action"].get("type") != "delete_records" for p in ctx["pending"]):
        return "Finish or cancel the other pending change first. A delete is confirmed on its own."
    if not is_delete and has_delete:
        return "A delete is waiting for the owner. Confirm or cancel it first."
    return None


def b_insert_record(ctx, table=None, values=None):
    _spec(table, "ins")
    err = _mixing_error(ctx, False)
    if err:
        raise ValueError(err)
    vals = _clean_values(table, values, True)
    bits = ["%s=%s" % (k, _show(v)) for k, v in vals.items() if v is not None]
    return ({"type": "insert_record", "table": table, "values": vals},
            "Add %s record: %s" % (table, "; ".join(bits)))


def b_update_record(ctx, table=None, id=None, values=None):
    s = _spec(table, "upd")
    err = _mixing_error(ctx, False)
    if err:
        raise ValueError(err)
    rid = _pk_value(table, id)
    vals = _clean_values(table, values, False)
    old = db.query("SELECT %s FROM %s WHERE %s = %%s" % (", ".join(vals), table, s["pk"]), (rid,))
    if not old:
        raise ValueError("No %s record %s." % (table, rid))
    old = old[0]
    changed = {k: v for k, v in vals.items() if not _same(old.get(k), v)}
    if not changed:
        raise ValueError("Nothing to update: those values are already stored.")
    parts = ["%s: %s \u2192 %s" % (k, _show(old.get(k)), _show(v)) for k, v in changed.items()]
    return ({"type": "update_record", "table": table, "id": rid, "values": changed},
            "Update %s %s: %s" % (table, rid, "; ".join(parts)))


def b_delete_records(ctx, table=None, ids=None):
    s = _spec(table, "dele")
    err = _mixing_error(ctx, True)
    if err:
        raise ValueError(err)
    if not isinstance(ids, list) or not ids:
        raise ValueError("Give the ids to delete.")
    ids = list(dict.fromkeys(_pk_value(table, i) for i in ids))
    if len(ids) > 100:
        raise ValueError("Delete at most 100 records at a time.")
    rows = db.query("SELECT %s AS id, %s AS label FROM %s WHERE %s = ANY(%%s) ORDER BY %s"
                    % (s["pk"], s["label"], table, s["pk"], s["pk"]), (ids,))
    found = {str(r["id"]) for r in rows}
    missing = [str(i) for i in ids if str(i) not in found]
    if missing:
        raise ValueError("No %s record: %s." % (table, ", ".join(missing[:10])))
    gone = _pending_deleted(ctx)
    for child, col in DEPENDENTS.get(table, []):
        held = db.query("SELECT %s AS id FROM %s WHERE %s = ANY(%%s)" % (TABLES[child]["pk"], child, col), (ids,))
        left = [r for r in held if str(r["id"]) not in gone.get(child, set())]
        if left:
            raise ValueError(
                "Cannot delete %s: %d %s record(s) still point to it. Delete those first (they can go in "
                "the same confirmation, children first) or change them." % (table, len(left), child))
    detail = ["%s  %s" % (r["id"], mask(_show(r["label"]))) for r in rows[:10]]
    if len(rows) > 10:
        detail.append("and %d more" % (len(rows) - 10))
    summary = "DELETE %d %s record(s) permanently" % (len(rows), table)
    return ({"type": "delete_records", "table": table, "ids": ids}, summary, detail)


FILE_OPS = ("create_folder", "rename_folder", "move_folder", "archive_folder", "restore_folder",
            "rename_file", "move_file", "archive_file", "restore_file")


def _name(v):
    v = (v or "").strip()
    if not v or len(v) > 200 or "/" in v:
        raise ValueError("Give a name of 1 to 200 characters with no slash.")
    return v


def _folder(fid):
    try:
        fid = int(fid)
    except (TypeError, ValueError):
        raise ValueError("Give the folder id.")
    rows = db.query("SELECT id, name, parent_id, archived_at FROM folders WHERE id = %s", (fid,))
    if not rows:
        raise ValueError("No folder %s." % fid)
    return rows[0]


def _file(fid):
    try:
        fid = int(fid)
    except (TypeError, ValueError):
        raise ValueError("Give the file id.")
    rows = db.query("SELECT id, name, folder_id, archived_at FROM files WHERE id = %s", (fid,))
    if not rows:
        raise ValueError("No file %s." % fid)
    return rows[0]


def _taken(table, parent_col, parent, name, skip_id=None):
    q = "SELECT id FROM %s WHERE name = %%s AND archived_at IS NULL AND %s IS NOT DISTINCT FROM %%s" % (table, parent_col)
    hit = [r for r in db.query(q, (name, parent)) if r["id"] != skip_id]
    return bool(hit)


def b_file_action(ctx, op=None, id=None, name=None, parent_id=None, folder_id=None):
    err = _mixing_error(ctx, False)
    if err:
        raise ValueError(err)
    if op not in FILE_OPS:
        raise ValueError("op must be one of: " + ", ".join(FILE_OPS) + ".")
    a = {"type": "file_action", "op": op}
    verb, kind = op.split("_")
    if op == "create_folder":
        nm = _name(name)
        parent = _folder(parent_id)["id"] if parent_id not in (None, "") else None
        if parent is not None and _folder(parent)["archived_at"]:
            raise ValueError("That parent folder is archived.")
        if _taken("folders", "parent_id", parent, nm):
            raise ValueError("A folder named %s already exists there." % nm)
        a.update(name=nm, parent_id=parent)
        return a, "Create folder \"%s\"%s" % (nm, (" inside folder %s" % parent) if parent else " at the top level")
    row = _folder(id) if kind == "folder" else _file(id)
    a["id"] = row["id"]
    table, pcol = ("folders", "parent_id") if kind == "folder" else ("files", "folder_id")
    label = "%s %s \"%s\"" % (kind, row["id"], row["name"])
    if verb == "rename":
        nm = _name(name)
        if not row["archived_at"] and _taken(table, pcol, row[pcol], nm, row["id"]):
            raise ValueError("Another active %s named %s is already in that place." % (kind, nm))
        a["name"] = nm
        return a, "Rename %s to \"%s\"" % (label, nm)
    if verb == "move":
        if row["archived_at"]:
            raise ValueError("Restore it before moving it.")
        if kind == "folder":
            target = _folder(parent_id)["id"] if parent_id not in (None, "") else None
            walk = target
            while walk is not None:  # a folder cannot go inside itself or its own subfolders
                if walk == row["id"]:
                    raise ValueError("A folder cannot be moved into itself or one of its subfolders.")
                walk = _folder(walk)["parent_id"]
        else:
            target = _folder(folder_id)["id"] if folder_id not in (None, "") else None
        if target is not None and _folder(target)["archived_at"]:
            raise ValueError("The destination folder is archived.")
        if _taken(table, pcol, target, row["name"], row["id"]):
            raise ValueError("An active %s with that name is already in the destination." % kind)
        a["to"] = target
        return a, "Move %s %s" % (label, ("into folder %s" % target) if target else "to the top level")
    if verb == "archive":
        if row["archived_at"]:
            raise ValueError("That %s is already archived." % kind)
        return a, "Archive %s (hidden, never deleted%s)" % (label, "; everything inside it is hidden too" if kind == "folder" else "")
    if verb == "restore":
        if not row["archived_at"]:
            raise ValueError("That %s is not archived." % kind)
        if _taken(table, pcol, row[pcol], row["name"]):
            raise ValueError("An active %s with that name is already there. Rename it first, then restore." % kind)
        return a, "Restore %s" % label
    raise ValueError("Unknown operation.")


BUILDERS = {
    "insert_record": b_insert_record,
    "update_record": b_update_record,
    "delete_records": b_delete_records,
    "file_action": b_file_action,
}


# ---------- executing (called by crm._execute after the owner confirms) ----------

def execute(cur, batch, a, summary, audit):
    """Runs one confirmed action. Returns False if the action type is not ours."""
    t = a["type"]
    if t == "insert_record":
        table = a["table"]
        s = _spec(table, "ins")
        vals = dict(a["values"])
        if not set(vals) <= {c for c, (_, w) in s["cols"].items() if w}:
            raise ValueError("Blocked field.")
        if table == "properties":
            cur.execute("SELECT COALESCE(MAX(SUBSTRING(id FROM 2)::int), 0) + 1 AS n "
                        "FROM properties WHERE id ~ '^P[0-9]+$'")
            vals["id"] = "P%03d" % cur.fetchone()["n"]
        names = list(vals)
        extra = ", updated" if table == "properties" else ""
        extra_v = ", CURRENT_DATE" if table == "properties" else ""
        cur.execute("INSERT INTO %s (%s%s) VALUES (%s%s) RETURNING %s"
                    % (table, ", ".join(names), extra, ", ".join(["%s"] * len(names)), extra_v, s["pk"]),
                    [vals[n] for n in names])
        new_id = cur.fetchone()[s["pk"]]
        audit(cur, batch, t, table, new_id, None, vals, summary)
    elif t == "update_record":
        table = a["table"]
        s = _spec(table, "upd")
        vals = a["values"]
        if not set(vals) <= {c for c, (_, w) in s["cols"].items() if w}:
            raise ValueError("Blocked field.")
        cur.execute("SELECT %s FROM %s WHERE %s = %%s FOR UPDATE" % (", ".join(vals), table, s["pk"]), (a["id"],))
        old = cur.fetchone()
        if not old:
            raise ValueError("That record no longer exists.")
        sets = ", ".join("%s = %%s" % c for c in vals) + (", updated = CURRENT_DATE" if table == "properties" else "")
        cur.execute("UPDATE %s SET %s WHERE %s = %%s" % (table, sets, s["pk"]), list(vals.values()) + [a["id"]])
        audit(cur, batch, t, table, a["id"], dict(old), vals, summary)
    elif t == "delete_records":
        table = a["table"]
        s = _spec(table, "dele")
        for rid in a["ids"]:
            cur.execute("SELECT to_jsonb(x) AS j FROM %s x WHERE %s = %%s FOR UPDATE" % (table, s["pk"]), (rid,))
            row = cur.fetchone()
            if not row:
                raise ValueError("A record was already removed, so nothing was changed.")
            cur.execute("DELETE FROM %s WHERE %s = %%s" % (table, s["pk"]), (rid,))
            audit(cur, batch, "delete_record", table, rid, row["j"], None, summary)
    elif t == "file_action":
        _execute_file(cur, batch, a, summary, audit)
    else:
        return False
    return True


def _file_log(cur, op, folder_id, file_id, details, summary):
    cur.execute("INSERT INTO file_operations (actor, op, folder_id, file_id, details, summary) "
                "VALUES ('qalo', %s, %s, %s, %s, %s)",
                (op, folder_id, file_id, Jsonb(details), summary))


def _execute_file(cur, batch, a, summary, audit):
    op = a["op"]
    if op == "create_folder":
        cur.execute("INSERT INTO folders (name, parent_id) VALUES (%s, %s) RETURNING id", (a["name"], a["parent_id"]))
        fid = cur.fetchone()["id"]
        _file_log(cur, op, fid, None, {"name": a["name"], "parent_id": a["parent_id"]}, summary)
        audit(cur, batch, op, "folders", fid, None, {"name": a["name"], "parent_id": a["parent_id"]}, summary)
        return
    verb, kind = op.split("_")
    table, pcol = ("folders", "parent_id") if kind == "folder" else ("files", "folder_id")
    cur.execute("SELECT id, name, %s, archived_at FROM %s WHERE id = %%s FOR UPDATE" % (pcol, table), (a["id"],))
    old = cur.fetchone()
    if not old:
        raise ValueError("That %s no longer exists." % kind)
    if verb == "rename":
        cur.execute("UPDATE %s SET name = %%s WHERE id = %%s" % table, (a["name"], a["id"]))
        new = {"name": a["name"]}
    elif verb == "move":
        cur.execute("UPDATE %s SET %s = %%s WHERE id = %%s" % (table, pcol), (a["to"], a["id"]))
        new = {pcol: a["to"]}
    elif verb == "archive":
        if old["archived_at"]:
            raise ValueError("That %s is already archived." % kind)
        cur.execute("UPDATE %s SET archived_at = now() WHERE id = %%s" % table, (a["id"],))
        new = {"archived": True}
    else:
        if not old["archived_at"]:
            raise ValueError("That %s is not archived." % kind)
        cur.execute("UPDATE %s SET archived_at = NULL WHERE id = %%s" % table, (a["id"],))
        new = {"archived": False}
    _file_log(cur, op, a["id"] if kind == "folder" else None, a["id"] if kind == "file" else None, new, summary)
    audit(cur, batch, op, table, a["id"], {"name": old["name"], pcol: old[pcol], "archived": bool(old["archived_at"])}, new, summary)
