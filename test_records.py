"""Tests for Qalo's read-everything and write-everything tools. Run:  python test_records.py
Needs a local PostgreSQL that already holds the QASALO schema: set QTEST_PSQL to the psql arguments, for
example  QTEST_PSQL="-h /tmp/pgsock -p 5433 -d qtest".  Every SQL statement the app runs is executed by a real
database, so constraints, foreign keys and triggers are real. No production database is touched."""
import os, sys, json, types, subprocess, re, contextlib

for name in ("psycopg", "psycopg.rows", "psycopg.types", "psycopg.types.json"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["psycopg.rows"].dict_row = None
sys.modules["psycopg.types.json"].Jsonb = lambda v, **k: v
sd = types.ModuleType("sample_data")
sd.PROPERTIES, sd.SELLERS = [], []
sys.modules["sample_data"] = sd
seed_stub = types.ModuleType("seed")
seed_stub.ensure_seeded = lambda: None
sys.modules["seed"] = seed_stub
os.environ.update(QASALO_PASSCODE="test-pass", SECRET_KEY="test-secret",
                  DATABASE_URL="postgresql://placeholder", OPENAI_API_KEY="test-key")

PSQL = os.environ.get("QTEST_PSQL")
if not PSQL:
    sys.exit("Set QTEST_PSQL (see the top of this file).")

import db, crm, records, gm, app as appmod  # noqa: E402


# ---------- a psql-backed stand-in for db.query / db.tx ----------

class Session:
    def __init__(self):
        self.p = subprocess.Popen(["psql", "-X", "-q", "-A", "-t"] + PSQL.split(), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def run(self, sql):
        self.p.stdin.write(sql + "\n\\echo __END__\n")
        self.p.stdin.flush()
        out = []
        while True:
            line = self.p.stdout.readline()
            if line.strip() == "__END__" or not line:
                break
            out.append(line.rstrip("\n"))
        err = [l for l in out if l.startswith(("ERROR:", "psql:"))]
        if err:
            raise RuntimeError(err[0][:300])
        return [l for l in out if not l.startswith(("NOTICE", "DETAIL", "HINT", "CONTEXT", "LINE", "  "))]


SESSION = Session()


def lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (dict,)):
        return "'%s'::jsonb" % json.dumps(v, default=str).replace("'", "''")
    if isinstance(v, (list, tuple)):
        if v and isinstance(v[0], dict):
            return "'%s'::jsonb" % json.dumps(v, default=str).replace("'", "''")
        return "ARRAY[%s]" % ", ".join(lit(x) for x in v)
    return "'%s'" % str(v).replace("'", "''")


def fill(sql, params):
    params = list(params or [])
    parts = sql.split("%s")
    assert len(parts) - 1 == len(params), (sql, params)
    out = parts[0]
    for prm, rest in zip(params, parts[1:]):
        out += lit(prm) + rest
    return out


def wrap(sql):
    s = sql.strip().rstrip(";")
    head = s.split(None, 1)[0].upper()
    if head == "SELECT" or head == "WITH":
        return "SELECT COALESCE(jsonb_agg(_t), '[]'::jsonb) FROM (%s) _t;" % s
    if "RETURNING" not in s.upper():
        s += " RETURNING 1 AS x"
    return "WITH _q AS (%s) SELECT COALESCE(jsonb_agg(_q), '[]'::jsonb) FROM _q;" % s


def run(sql, params=None):
    lines = SESSION.run(wrap(fill(sql, params)))
    return json.loads(lines[0]) if lines else []


def raw(sql):
    SESSION.run(sql if sql.rstrip().endswith(";") else sql.rstrip() + ";")


class Cur:
    def __init__(self):
        self.rows = []

    def execute(self, sql, params=None):
        self.rows = run(sql, params)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


@contextlib.contextmanager
def tx():
    raw("BEGIN")
    try:
        yield Cur()
    except Exception:
        raw("ROLLBACK")
        raise
    raw("COMMIT")


db.enabled = lambda: True
db.query = run
db.execute = lambda sql, params=None: run(sql, params)
db.tx = tx
appmod._schema_ready = True

app = appmod.app
app.config["TESTING"] = True
passed = failed = 0


def check(label, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("  PASS", label)
    else:
        failed += 1
        print("  FAIL", label, extra)


def client():
    c = app.test_client()
    with c.session_transaction() as s:
        s["ok"] = True
    return c


C = client()


def fresh_ctx():
    return {"cards": [], "pending": []}


def count(table):
    return run("SELECT COUNT(*) AS n FROM " + table)[0]["n"]


def prepare(tool, **args):
    """Qalo calls a tool; returns (result, ctx)."""
    ctx = fresh_ctx()
    return gm.run_tool(tool, args, ctx), ctx


def confirm(ctx, typed=None):
    card = crm.store_pending(ctx["pending"])
    body = {"id": card["id"], "decision": "confirm"}
    if typed is not None:
        body["typed"] = typed
    r = C.post("/api/confirm", json=body)
    return card, r.status_code, r.get_json()


def apply(tool, typed=None, **args):
    res, ctx = prepare(tool, **args)
    assert res.get("status") == "awaiting_owner_confirmation", res
    return confirm(ctx, typed)


def clear():
    raw("DELETE FROM campaign_recipients; DELETE FROM opportunities; DELETE FROM campaigns; "
        "DELETE FROM ownership_records; DELETE FROM activity; DELETE FROM tasks; DELETE FROM properties; "
        "DELETE FROM sellers; DELETE FROM counties; DELETE FROM pending_actions; DELETE FROM audit_log; "
        "DELETE FROM file_operations; UPDATE files SET current_version_id = NULL; DELETE FROM files; "
        "DELETE FROM folders; " + " ".join(
            "ALTER SEQUENCE %s_id_seq RESTART;" % t for t in (
                "counties", "tasks", "activity", "ownership_records", "campaigns", "campaign_recipients",
                "opportunities", "folders", "files", "audit_log", "file_operations")))


clear()

print("1. setup: rows made through Qalo's own tools")
card, code, body = apply("add_seller", name="Ann Owner", phone="555-123-4567", email="ann@example.com",
                         mailing_address="12 Oak St, Austin TX", note="first")
check("add_seller confirmed", code == 200, body)
card, code, body = apply("add_seller", name="Bob Seller")
check("second seller", code == 200 and count("sellers") == 2)
card, code, body = apply("add_county", name="Walker", state="TX")
check("county added", code == 200 and count("counties") == 1)

print("2. insert_record: properties get their own id and a date")
res, ctx = prepare("insert_record", table="properties",
                   values={"county": "Walker", "state": "tx", "status": "researched", "apn": "A-1",
                           "acres": "5.5", "asking": 12000, "owner_id": "s01", "county_id": 1})
check("prepared, nothing written yet", res.get("status") == "awaiting_owner_confirmation" and count("properties") == 0, res)
card, code, body = confirm(ctx)
check("confirmed", code == 200, body)
p = run("SELECT * FROM properties")[0]
check("id P001, status canonical, owner upper-cased, updated set",
      p["id"] == "P001" and p["status"] == "Researched" and p["owner_id"] == "S01" and p["updated"] is not None, p)
a = run("SELECT * FROM audit_log WHERE action = 'insert_record'")
check("audit row written", len(a) == 1 and a[0]["target_table"] == "properties" and a[0]["target_id"] == "P001")
card, code, body = apply("insert_record", table="properties", values={"county": "Walker", "state": "TX", "status": "Listed"})
check("second property gets P002", run("SELECT id FROM properties ORDER BY id")[1]["id"] == "P002")

print("3. insert_record refuses bad input and things it does not own")
for label, args in [
    ("sellers has its own tool", dict(table="sellers", values={"name": "X"})),
    ("unknown column", dict(table="properties", values={"county": "a", "state": "TX", "status": "Listed", "bogus": 1})),
    ("missing required status", dict(table="properties", values={"county": "a", "state": "TX"})),
    ("bad status", dict(table="properties", values={"county": "a", "state": "TX", "status": "Gone"})),
    ("phone cannot be written here", dict(table="sellers", values={"phone": "1"})),
    ("unknown owner", dict(table="properties", values={"county": "a", "state": "TX", "status": "Listed", "owner_id": "S99"})),
    ("bad date", dict(table="opportunities", values={"owner_id": "S01", "parcel_id": "P001", "opened_at": "soon"})),
    ("audit_log is read only", dict(table="audit_log", values={"summary": "x"})),
    ("folders go through file_action", dict(table="folders", values={"name": "x"})),
]:
    res, ctx = prepare("insert_record", **args)
    check("refused: " + label, "error" in res and not ctx["pending"], res)

print("4. update_record: diff shown, audit holds old and new, property date touched")
raw("UPDATE properties SET updated = '2020-01-01' WHERE id = 'P001'")
res, ctx = prepare("update_record", table="properties", id="p001", values={"acres": 7, "exit_reason": "too far"})
check("will_do shows old to new", "acres: 5.5" in res["will_do"] and "7.0" in res["will_do"], res)
card, code, body = confirm(ctx)
p = run("SELECT * FROM properties WHERE id='P001'")[0]
check("values changed, updated moved", code == 200 and p["acres"] == 7 and p["exit_reason"] == "too far" and p["updated"] != "2020-01-01", p)
a = run("SELECT * FROM audit_log WHERE action = 'update_record'")[0]
check("audit old and new", a["old_value"]["acres"] == 5.5 and a["new_value"]["acres"] == 7.0, a)
res, ctx = prepare("update_record", table="properties", id="P001", values={"acres": 7})
check("no-op refused", "error" in res and "already stored" in res["error"], res)
res, ctx = prepare("update_record", table="properties", id="P404", values={"acres": 7})
check("missing row refused", "error" in res)
res, ctx = prepare("update_record", table="sellers", id="S01", values={"phone": "555"})
check("phone not writable through update_record", "error" in res)
res, ctx = prepare("update_record", table="sellers", id="S01", values={"name": ""})
check("required name cannot be emptied", "error" in res)
card, code, body = apply("update_record", table="sellers", id="S02", values={"dnc": "yes", "dnc_date": "2027-01-02", "entity_type": "llc"})
s = run("SELECT * FROM sellers WHERE id='S02'")[0]
check("seller DNC fields written", code == 200 and s["dnc"] is True and s["dnc_date"] == "2027-01-02" and s["entity_type"] == "llc", s)

print("5. other tables: ownership, campaign, recipient, opportunity, task, note")
card, code, body = apply("insert_record", table="ownership_records", values={"owner_id": "S01", "parcel_id": "P001", "share_pct": 100, "start_date": "2026-01-01"})
check("ownership added", code == 200 and count("ownership_records") == 1, body)
res, ctx = prepare("insert_record", table="ownership_records", values={"owner_id": "S01", "parcel_id": "P001"})
card, code, body = confirm(ctx)
check("duplicate current owner refused by the database, nothing changed", code == 500 and count("ownership_records") == 1, body)
card, code, body = apply("insert_record", table="campaigns", values={"name": "Walker Jan", "county_id": 1, "mail_date": "2027-02-01", "cost": 250.5})
check("campaign added", code == 200 and run("SELECT status, response_window_days FROM campaigns")[0] == {"status": "Draft", "response_window_days": 45}, body)
card, code, body = apply("insert_record", table="campaign_recipients", values={"campaign_id": 1, "owner_id": "S01", "parcel_id": "P001"})
card, code, body = apply("insert_record", table="opportunities", values={"owner_id": "S01", "parcel_id": "P001", "campaign_id": 1, "asking_price": 20000, "reactivatable": "no"})
o = run("SELECT * FROM opportunities")[0]
check("recipient and opportunity added", code == 200 and count("campaign_recipients") == 1 and o["status"] == "Open" and o["reactivatable"] is False, o)
card, code, body = apply("create_task", title="Call Ann", due="2027-03-01", seller_id="S01")
card, code, body = apply("update_record", table="tasks", id=1, values={"title": "Call Ann back", "due": "2027-03-05"})
check("task edited", code == 200 and run("SELECT title, due FROM tasks")[0] == {"title": "Call Ann back", "due": "2027-03-05"}, body)
card, code, body = apply("record_note", seller_id="S01", note="Says call after 5pm", kind="call")
card, code, body = apply("update_record", table="activity", id=1, values={"kind": "visit"})
check("note kind edited and checked", code == 200 and run("SELECT kind FROM activity")[0]["kind"] == "visit")
res, ctx = prepare("update_record", table="activity", id=1, values={"kind": "carrier pigeon"})
check("note kind enum enforced", "error" in res)

print("6. read_records: every table, filters, sorting, grouping")
r = gm.run_tool("read_records", {"table": "properties"}, fresh_ctx())
check("properties read", r["total_matches"] == 2 and len(r["rows"]) == 2 and "status" in r["rows"][0], r)
r = gm.run_tool("read_records", {"table": "properties", "where": [{"column": "status", "op": "eq", "value": "listed"}]}, fresh_ctx())
check("filter with case-insensitive status", r["total_matches"] == 1 and r["rows"][0]["id"] == "P002", r)
r = gm.run_tool("read_records", {"table": "properties", "where": [{"column": "acres", "op": "gte", "value": 6}], "columns": ["id", "acres"]}, fresh_ctx())
check("numeric filter and column pick", [x["id"] for x in r["rows"]] == ["P001"] and set(r["rows"][0]) == {"id", "acres"}, r)
r = gm.run_tool("read_records", {"table": "properties", "where": [{"column": "owner_id", "op": "is_null"}]}, fresh_ctx())
check("is_null", r["total_matches"] == 1 and r["rows"][0]["id"] == "P002", r)
r = gm.run_tool("read_records", {"table": "properties", "group_by": "status"}, fresh_ctx())
check("group_by counts", {g["value"]: g["n"] for g in r["groups"]} == {"Researched": 1, "Listed": 1}, r)
r = gm.run_tool("read_records", {"table": "properties", "order_by": "acres", "descending": True, "limit": 1}, fresh_ctx())
check("sort and limit", r["showing"] == 1 and r["rows"][0]["id"] == "P001" and r["total_matches"] == 2, r)
for t, n in [("sellers", 2), ("counties", 1), ("tasks", 1), ("activity", 1), ("ownership_records", 1), ("campaigns", 1),
             ("campaign_recipients", 1), ("opportunities", 1)]:
    r = gm.run_tool("read_records", {"table": t}, fresh_ctx())
    check("reads " + t, r.get("total_matches") == n, r)
for t in records.READ_TABLES:
    r = gm.run_tool("read_records", {"table": t, "limit": 1}, fresh_ctx())
    check("table readable: " + t, "error" not in r, r)
r = gm.run_tool("read_records", {"table": "sellers", "where": [{"column": "name", "op": "like", "value": "ann"}]}, fresh_ctx())
check("like search; mailing address readable", r["total_matches"] == 1 and r["rows"][0]["mailing_address"].startswith("12 Oak"), r)

print("7. phone and email never reach the model")
check("sellers columns hold no phone or email", "phone" not in records.TABLES["sellers"]["cols"] and "email" not in records.TABLES["sellers"]["cols"])
for args in [{"table": "sellers", "columns": ["phone"]},
             {"table": "sellers", "where": [{"column": "email", "op": "like", "value": "ann"}]},
             {"table": "sellers", "order_by": "phone"}, {"table": "sellers", "group_by": "email"}]:
    check("refused: " + json.dumps(args), "error" in gm.run_tool("read_records", args, fresh_ctx()))
alltext = json.dumps([gm.run_tool("read_records", {"table": t, "limit": 50}, fresh_ctx()) for t in records.READ_TABLES], default=str)
check("no phone or email anywhere in a full read of every table",
      "555-123-4567" not in alltext and "ann@example.com" not in alltext, re.findall(r".{30}555-123.{10}", alltext))
raw_audit = json.dumps(run("SELECT old_value, new_value, summary FROM audit_log"), default=str)
check("(control) the raw audit log does hold them, so the mask is what hides them", "555-123-4567" in raw_audit and "ann@example.com" in raw_audit)
pend = json.dumps(gm.run_tool("list_pending_confirmations", {}, fresh_ctx()), default=str)
check("pending-confirmation summaries are masked too", "555-123-4567" not in pend and "ann@example.com" not in pend)
check("mask keeps dates, money and ids", records.mask("due 2027-01-02, asking $1,250,000, P001") == "due 2027-01-02, asking $1,250,000, P001")
check("mask hides formats", "[phone hidden]" in records.mask("call (713) 555-0100 or +1 713.555.0100") and "[email hidden]" in records.mask("a.b+c@x.co"))
r = gm.run_tool("read_records", {"table": "audit_log", "where": [{"column": "action", "op": "eq", "value": "add_seller"}]}, fresh_ctx())
check("audit add_seller rows masked", r["total_matches"] == 2 and all("phone" not in x["new_value"] and "email" not in x["new_value"] for x in r["rows"]), r)

print("8. delete_records: alone, typed phrase, no cascade, children first, audit keeps the row")
res, ctx = prepare("delete_records", table="sellers", ids=["S01"])
check("seller with links cannot be deleted", "error" in res and "still point" in res["error"], res)
res, ctx = prepare("delete_records", table="properties", ids=["P404"])
check("missing row refused", "error" in res)
res, ctx = prepare("delete_records", table="file_versions", ids=[1])
check("ledgers cannot be deleted", "error" in res)
res, ctx = prepare("delete_records", table="folders", ids=[1])
check("folders cannot be deleted", "error" in res)
res, ctx = prepare("delete_records", table="tasks", ids=[1])
check("delete prepared", res.get("status") == "awaiting_owner_confirmation" and count("tasks") == 1, res)
res2 = gm.run_tool("update_record", {"table": "tasks", "id": 1, "values": {"done": True}}, ctx)
check("another change cannot join a delete", "error" in res2, res2)
card = crm.store_pending(ctx["pending"])
check("card is destructive with the delete phrase", card["destructive"] and card["phrase"] == "DELETE RECORDS" and card["title"] == "Please confirm delete", card)
check("card lists what goes", any("Call Ann back" in d for d in card.get("detail", [])), card)
r = C.post("/api/confirm", json={"id": card["id"], "decision": "confirm"})
check("no phrase: refused, nothing deleted", r.status_code == 400 and count("tasks") == 1)
r = C.post("/api/confirm", json={"id": card["id"], "decision": "confirm", "typed": "delete records"})
check("wrong-case phrase refused", r.status_code == 400 and count("tasks") == 1)
r = C.post("/api/confirm", json={"id": card["id"], "decision": "confirm", "typed": "DELETE RECORDS"})
check("right phrase deletes", r.status_code == 200 and count("tasks") == 0, r.get_json())
a = run("SELECT * FROM audit_log WHERE action = 'delete_record' AND target_table = 'tasks'")
check("audit keeps the deleted row", len(a) == 1 and a[0]["old_value"]["title"] == "Call Ann back" and a[0]["new_value"] is None, a)
r = C.post("/api/confirm", json={"id": card["id"], "decision": "confirm", "typed": "DELETE RECORDS"})
check("a used card cannot run twice", r.status_code == 409)

print("9. deleting a whole chain in one confirmation, children first")
ctx = fresh_ctx()
for tool, args in [("delete_records", dict(table="campaign_recipients", ids=[1])),
                   ("delete_records", dict(table="opportunities", ids=[1])),
                   ("delete_records", dict(table="campaigns", ids=[1])),
                   ("delete_records", dict(table="ownership_records", ids=[1])),
                   ("delete_records", dict(table="activity", ids=[1])),
                   ("delete_records", dict(table="properties", ids=["P001", "P002"])),
                   ("delete_records", dict(table="sellers", ids=["S01", "S02"]))]:
    r = gm.run_tool(tool, args, ctx)
    check("prepared " + args["table"], r.get("status") == "awaiting_owner_confirmation", r)
check("parent first is refused when children are not pending", "error" in gm.run_tool("delete_records", dict(table="counties", ids=[1]), fresh_ctx()) and True)
card, code, body = confirm(ctx, "DELETE RECORDS")
check("one confirmation removed the lot", code == 200 and all(count(t) == 0 for t in ("campaign_recipients", "opportunities", "campaigns", "ownership_records", "activity", "properties", "sellers")), body)
check("county with nothing pointing to it now deletes", gm.run_tool("delete_records", dict(table="counties", ids=[1]), fresh_ctx()).get("status") == "awaiting_owner_confirmation")
check("audit_log was not touched by the deletes", count("audit_log") > 10)

print("10. a failing batch rolls back completely")
card, code, body = apply("add_seller", name="Cara One")
card, code, body = apply("add_seller", name="Dan Two")
ctx = fresh_ctx()
gm.run_tool("update_record", {"table": "sellers", "id": "S01", "values": {"note": "changed"}}, ctx)
gm.run_tool("insert_record", {"table": "properties", "values": {"county": "x", "state": "TX", "status": "Listed"}}, ctx)
ctx["pending"][1]["action"]["values"]["owner_id"] = "S99"  # simulate a row that vanished before confirm
card, code, body = confirm(ctx)
check("error reported, first change rolled back too", code == 500 and run("SELECT note FROM sellers WHERE id='S01'")[0]["note"] is None, body)

print("11. safety rails")
ctx = fresh_ctx()
ctx["pending"].append({"action": {"type": "reset_crm", "counts": {}}, "summary": "RESET"})
check("nothing new while a reset waits", "error" in gm.run_tool("insert_record", {"table": "campaigns", "values": {"name": "x"}}, ctx))
ctx = fresh_ctx()
gm.run_tool("insert_record", {"table": "campaigns", "values": {"name": "x"}}, ctx)
r = gm.run_tool("delete_records", {"table": "counties", "ids": [1]}, ctx)
check("a delete cannot join an ordinary change", "confirmed on its own" in r.get("error", ""), r)
check("reset still works on its own", gm.run_tool("prepare_crm_reset", {}, fresh_ctx()).get("status") == "awaiting_owner_confirmation")
forged = {"action": {"type": "update_record", "table": "sellers", "id": "S01", "values": {"phone": "1"}}, "summary": "forged"}
ctx = fresh_ctx(); ctx["pending"].append(forged)
card, code, body = confirm(ctx)
check("a forged pending action with a blocked column is rejected at confirm", code == 500 and "Blocked" in body["message"], body)
forged = {"action": {"type": "delete_records", "table": "audit_log", "ids": [1]}, "summary": "forged"}
ctx = fresh_ctx(); ctx["pending"].append(forged)
card, code, body = confirm(ctx, "DELETE RECORDS")
check("a forged delete on a ledger is rejected at confirm", code == 500 and count("audit_log") > 0, body)
check("every table and column name in SQL comes from TABLES", all(re.fullmatch(r"[a-z_]+", c) for s in records.TABLES.values() for c in s["cols"]))

print("12. File Manager: folders and files, archive never delete")
def fa(**k):
    return apply("file_action", **k)
card, code, body = fa(op="create_folder", name="Lists")
card, code, body = fa(op="create_folder", name="2027", parent_id=1)
check("folders created, operation logged as qalo", code == 200 and count("folders") == 2 and run("SELECT actor FROM file_operations")[0]["actor"] == "qalo", body)
res, ctx = prepare("file_action", op="create_folder", name="Lists")
check("duplicate active folder name refused", "error" in res)
res, ctx = prepare("file_action", op="move_folder", id=1, parent_id=2)
check("cannot move a folder into its own subfolder", "error" in res and "subfolder" in res["error"], res)
res, ctx = prepare("file_action", op="move_folder", id=1, parent_id=1)
check("cannot move a folder into itself", "error" in res)
raw("INSERT INTO files (folder_id, name, content_type) VALUES (2, 'walker.csv', 'text/csv')")
card, code, body = fa(op="rename_file", id=1, name="walker-clean.csv")
check("file renamed", code == 200 and run("SELECT name FROM files")[0]["name"] == "walker-clean.csv", body)
r = gm.run_tool("read_records", {"table": "files"}, fresh_ctx())
check("file visible", r["total_matches"] == 1 and "storage_key" not in json.dumps(r))
card, code, body = fa(op="archive_folder", id=1)
r = gm.run_tool("read_records", {"table": "files"}, fresh_ctx())
check("archiving a folder hides its whole subtree (the file inside a subfolder)", r["total_matches"] == 0, r)
r = gm.run_tool("read_records", {"table": "folders"}, fresh_ctx())
check("archived folders hidden by default", r["total_matches"] == 0)
r = gm.run_tool("read_records", {"table": "folders", "include_archived": True}, fresh_ctx())
check("and shown when asked", r["total_matches"] == 2)
check("the descendant was not itself archived", run("SELECT archived_at FROM folders WHERE id = 2")[0]["archived_at"] is None)
res, ctx = prepare("file_action", op="archive_folder", id=1)
check("double archive refused", "error" in res)
raw("INSERT INTO folders (name) VALUES ('Lists')")
res, ctx = prepare("file_action", op="restore_folder", id=1)
check("restore into a taken name refused until renamed", "error" in res and "Rename" in res["error"], res)
card, code, body = fa(op="rename_folder", id=1, name="Old lists")
card, code, body = fa(op="restore_folder", id=1)
r = gm.run_tool("read_records", {"table": "files"}, fresh_ctx())
check("rename then restore brings the subtree back", code == 200 and r["total_matches"] == 1, body)
card, code, body = fa(op="move_file", id=1, folder_id=1)
check("file moved", code == 200 and run("SELECT folder_id FROM files")[0]["folder_id"] == 1, body)
card, code, body = fa(op="archive_file", id=1)
card, code, body = fa(op="restore_file", id=1)
check("file archive and restore", code == 200 and run("SELECT archived_at FROM files")[0]["archived_at"] is None)
check("nothing was ever deleted from files", count("files") == 1)
res, ctx = prepare("file_action", op="delete_file", id=1)
check("no delete operation exists", "error" in res)
ops = run("SELECT op FROM file_operations ORDER BY id")
check("every file change is in file_operations", [o["op"] for o in ops] == ["create_folder", "create_folder", "rename_file", "archive_folder", "rename_folder", "restore_folder", "move_file", "archive_file", "restore_file"], ops)
r = gm.run_tool("read_records", {"table": "file_operations"}, fresh_ctx())
check("file_operations readable", r["total_matches"] == 9)

print("13. tool definitions the model receives")
names = [t["function"]["name"] for t in gm.TOOLS]
check("five new tools registered", all(n in names for n in ("read_records", "insert_record", "update_record", "delete_records", "file_action")))
check("every tool has a handler", all(n in gm.TOOL_FUNCS for n in names), [n for n in names if n not in gm.TOOL_FUNCS])
check("no duplicate tool names", len(names) == len(set(names)))
d = next(t for t in gm.TOOLS if t["function"]["name"] == "read_records")["function"]["description"]
check("read tool describes every table", all(t in d for t in records.READ_TABLES))
check("read tool never lists phone or email as a column", "phone" not in d.split("(phone and email")[1].replace("are never available)", "") and "email" not in d.split("(phone and email")[1].replace("are never available)", ""))
check("instructions name the new tools", all(n in gm.INSTRUCTIONS for n in ("read_records", "insert_record", "delete_records", "file_action")))
check("instructions no longer say campaigns cannot be seen", "cannot see" not in gm.INSTRUCTIONS)
for t in gm.TOOLS:  # schemas must be valid for the provider: arrays need items
    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "array" or (isinstance(x.get("type"), list) and "array" in x["type"]):
                assert "items" in x, t["function"]["name"]
            for v in x.values():
                walk(v)
    walk(t["function"]["parameters"])
check("array parameters all declare items", True)

print("14. the full chat loop with a scripted model (no real OpenAI call)")
def scripted(*steps):
    queue = list(steps)
    def fake_post(url, headers=None, json=None, timeout=None):
        step = queue.pop(0)
        msg = {"role": "assistant", "content": step.get("text", ""), "tool_calls": [
            {"id": "c%d" % i, "type": "function", "function": {"name": n, "arguments": __import__("json").dumps(a)}}
            for i, (n, a) in enumerate(step.get("calls", []))] or None}
        return types.SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": msg}]})
    return fake_post
raw("INSERT INTO sellers (id, name, phone, email) VALUES ('S50', 'Eve Test', '713-555-0199', 'eve@example.com');")
raw("INSERT INTO campaigns (name) VALUES ('Loop campaign');")
cid = run("SELECT id FROM campaigns WHERE name = 'Loop campaign'")[0]["id"]
gm.requests.post = scripted(
    {"calls": [("read_records", {"table": "campaigns", "where": [{"column": "name", "op": "like", "value": "loop"}]})]},
    {"calls": [("delete_records", {"table": "campaigns", "ids": [cid]})]})
text, cards = gm.answer([{"role": "user", "content": "delete the loop campaign"}])
card = next(c for c in cards if c["type"] == "confirm")
check("chat returns a delete card with the phrase, nothing deleted yet",
      card["destructive"] and card["phrase"] == "DELETE RECORDS" and count("campaigns") == 1 and "awaiting" in text.lower(), (text, card))
r = C.post("/api/confirm", json={"id": card["id"], "decision": "confirm", "typed": "DELETE RECORDS"})
check("owner types the phrase and it is gone", r.status_code == 200 and count("campaigns") == 0)
gm.requests.post = scripted({"calls": [("read_records", {"table": "sellers", "where": [{"column": "name", "op": "like", "value": "eve"}]})]},
                            {"text": "Eve Test is S50."})
seen = []
orig_run = gm.run_tool
def spy(name, args, ctx):
    res = orig_run(name, args, ctx)
    seen.append(json.dumps(res, default=str))
    return res
gm.run_tool = spy
text, cards = gm.answer([{"role": "user", "content": "find Eve"}])
gm.run_tool = orig_run
check("a read goes through the loop and the model never receives her phone or email",
      text == "Eve Test is S50." and seen and "713-555-0199" not in seen[0] and "eve@example.com" not in seen[0], seen)

print("15. tables added since this was first built stay out of Qalo's reach")
schema_tables = {r["table_name"] for r in run("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
NEVER = {"pending_actions", "owner_keys"}  # confirmation tokens and the owner's passkeys
check("every table in the database is either covered by records.py or deliberately left out",
      schema_tables - set(records.TABLES) - NEVER == set(), sorted(schema_tables - set(records.TABLES) - NEVER))
check("the passkey and confirmation tables are not readable", not (NEVER & set(records.TABLES)))
for t in sorted(NEVER):
    check("reading " + t + " is refused", "error" in gm.run_tool("read_records", {"table": t}, fresh_ctx()))
run("INSERT INTO sellers (id, name, responded, dnc) VALUES ('S77','Web Test',TRUE,FALSE)")
run("INSERT INTO properties (id, county, state, status, owner_id, source, qualification_status) "
    "VALUES ('P77','Walker','TX','Web lead','S77','website','Web lead')")
res = gm.run_tool("read_records", {"table": "properties", "where": [{"column": "status", "op": "eq", "value": "Web lead"}]}, fresh_ctx())
check("Qalo can read a Web lead by its stage", "error" not in res and "P77" in json.dumps(res, default=str), res)
res = apply("update_record", table="properties", id="P77", values={"status": "Researched"})
check("Qalo can move a Web lead on to Researched after a confirm", run("SELECT status FROM properties WHERE id='P77'")[0]["status"] == "Researched", res)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
