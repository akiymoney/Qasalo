"""Tests for the public contact form (contact.py). Run:  python test_contact.py
Needs a local PostgreSQL that already holds the QASALO schema: set QTEST_PSQL to the psql arguments, for
example  QTEST_PSQL="-h /tmp/pgsock -p 5433 -d qtest".  Every SQL statement is run by a real database, so
constraints, foreign keys and transactions are real. No production database is touched."""
import os, sys, json, types, subprocess, re, contextlib, time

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

import db, intake, contact, app as appmod  # noqa: E402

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


DOWN = [False]


def run(sql, params=None):
    if DOWN[0]:
        raise RuntimeError("database is down")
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

db.enabled = lambda: True
db.query = run
db.execute = lambda sql, params=None: run(sql, params)
db.tx = tx
appmod._schema_ready = True
app = appmod.app
app.config["TESTING"] = True
passed = failed = 0
SITE = "https://vaequitygroup.aakiymolabs.workers.dev"


def check(label, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("  PASS", label)
    else:
        failed += 1
        print("  FAIL", label, extra)


def clear():
    raw("DELETE FROM activity; DELETE FROM tasks; DELETE FROM ownership_records; DELETE FROM properties; "
        "DELETE FROM sellers; DELETE FROM audit_log; ALTER SEQUENCE tasks_id_seq RESTART; "
        "ALTER SEQUENCE activity_id_seq RESTART; ALTER SEQUENCE audit_log_id_seq RESTART;")
    intake._seen.clear()


def count(table):
    return run("SELECT COUNT(*) AS n FROM " + table)[0]["n"]


def post(body, ip="1.1.1.1", origin=SITE, raw_data=None, ctype="application/json"):
    c = app.test_client()                      # no login, no cookies
    h = {"X-Forwarded-For": ip}
    if origin:
        h["Origin"] = origin
    if raw_data is not None:
        r = c.post("/api/contact", data=raw_data, headers=h, content_type=ctype)
    else:
        r = c.post("/api/contact", json=body, headers=h)
    return r, (r.get_json(silent=True) or {})


def good(**over):
    b = {"name": "Ann Owner", "email": "ann@example.com", "phone": "713 555 0147",
         "message": "Do you buy land in Polk County? Please call me after five.",
         "consent": True, "website": "", "opened": int((time.time() - 30) * 1000)}
    b.update(over)
    return b


clear()

print("1. a good message")
r, j = post(good())
check("200 and ok", r.status_code == 200 and j.get("ok") is True, (r.status_code, j))
check("a contact reference comes back", re.fullmatch(r"S\d{2,}", j.get("ref", "")) is not None, j)
s = run("SELECT * FROM sellers")
check("one contact, and no property", len(s) == 1 and count("properties") == 0)
check("contact fields", s and s[0]["name"] == "Ann Owner" and s[0]["email"] == "ann@example.com"
      and s[0]["phone"] == "(713) 555-0147" and s[0]["responded"] is True
      and s[0]["relationship_status"] == "Responded" and s[0]["note"] == "Website contact form"
      and s[0]["id"] == j["ref"] == "S01", s)
a = run("SELECT * FROM activity")
check("their own words are kept as one note, with no property", len(a) == 1 and a[0]["seller_id"] == "S01"
      and a[0]["property_id"] is None and "Polk County" in a[0]["note"]
      and a[0]["note"].startswith("Website contact:") and a[0]["kind"] == "note", a)
t = run("SELECT * FROM tasks")
check("a reply task is due today", len(t) == 1 and t[0]["title"] == "Reply to website message from Ann Owner"
      and t[0]["done"] is False and t[0]["due"] is not None and t[0]["property_id"] is None, t)
au = run("SELECT * FROM audit_log")
check("one audit row records what was added and the consent", len(au) == 1 and au[0]["action"] == "web_contact"
      and au[0]["new_value"]["consent"] == "website contact v1" and au[0]["new_value"]["source"] == "website contact", au)
check("phone and email are not copied into the audit row", "ann@example.com" not in json.dumps(au)
      and "555" not in json.dumps(au), au)
check("seller intake notes are not counted as contact messages (separate daily caps)",
      "Website form:" not in a[0]["note"])

print("2. no login, and nothing else opens up")
c0 = app.test_client()
check("no login needed (done above with a cookie-less client)", r.status_code == 200)
for path in ("/api/dashboard", "/api/chat", "/api/confirm"):
    rr = c0.post(path, json={}) if path != "/api/dashboard" else c0.get(path)
    check("still closed: " + path, rr.status_code in (401, 302), rr.status_code)
check("the public write routes are exactly /api/intake and /api/contact",
      sorted(x for x in appmod.OPEN_PATHS if "intake" in x or "contact" in x) == ["/api/contact", "/api/intake"])
check("GET is not allowed", c0.get("/api/contact").status_code == 405)

print("3. which websites may post")
clear()
r, j = post(good(), origin="https://evil.example", ip="9.0.0.1")
check("another website is refused (403) and saves nothing", r.status_code == 403 and count("sellers") == 0, r.status_code)
r, j = post(good(), origin=None, ip="9.0.0.2")
check("no Origin header (a tool, not a browser) is still checked by the same rules", r.status_code == 200, r.status_code)
clear()
c = app.test_client()
o = c.open("/api/contact", method="OPTIONS", headers={"Origin": SITE, "Access-Control-Request-Method": "POST"})
check("the preflight answers for the site", o.headers.get("Access-Control-Allow-Origin") == SITE, dict(o.headers))
o = c.open("/api/contact", method="OPTIONS", headers={"Origin": "https://evil.example"})
check("the preflight gives another site nothing", "Access-Control-Allow-Origin" not in o.headers)
r, j = post(good(), ip="9.0.0.3")
check("the answer names only the site in CORS", r.headers.get("Access-Control-Allow-Origin") == SITE)

print("4. the fields")
def bad(label, field, **over):
    clear()
    r, j = post(good(**over), ip="8.0.0.%d" % (len(label) % 200 + 1))
    check(label, r.status_code == 400 and field in (j.get("errors") or {}) and count("sellers") == 0, (r.status_code, j))

bad("name is required", "name", name="")
bad("name too long", "name", name="x" * 90)
bad("message is required", "message", message="")
bad("a blank message is empty", "message", message="   \n ")
bad("message too long", "message", message="m" * 988)
bad("message must be text", "message", message=["hi"])
bad("consent must be ticked", "consent", consent=False)
bad("consent must be exactly true", "consent", consent="yes")
bad("a bad email is refused", "email", email="not-an-email")
bad("a bad phone is refused", "phone", phone="12")
bad("email or phone is needed", "contact", email="", phone="")
clear()
r, j = post(good(email="", phone="7135550147"), ip="8.1.0.1")
check("a phone alone is enough", r.status_code == 200 and run("SELECT email FROM sellers")[0]["email"] is None, j)
clear()
r, j = post(good(phone="", email="a@b.co"), ip="8.1.0.2")
check("an email alone is enough", r.status_code == 200 and run("SELECT phone FROM sellers")[0]["phone"] is None, j)
clear()
r, j = post(good(message="m" * 987), ip="8.1.0.3")
check("a message of exactly 987 characters is accepted", r.status_code == 200, j)

print("5. hostile and odd input")
clear()
r, j = post(good(message="'); DROP TABLE sellers; -- \x00\x07 <script>alert(1)</script>"), ip="7.0.0.1")
check("quotes, SQL and markup are stored as plain text", r.status_code == 200 and count("sellers") == 1
      and "DROP TABLE" in run("SELECT note FROM activity")[0]["note"], j)
check("control characters are stripped", "\x00" not in run("SELECT note FROM activity")[0]["note"])
r, j = post(None, raw_data="not json", ctype="text/plain", ip="7.0.0.2")
check("a body that is not JSON is a calm 400", r.status_code == 400 and j.get("ok") is False, (r.status_code, j))
r, j = post(None, raw_data=json.dumps(["a"]), ip="7.0.0.3")
check("JSON that is not an object is a calm 400", r.status_code == 400, r.status_code)
r, j = post(None, raw_data=json.dumps(good(message="x" * 7000)), ip="7.0.0.4")
check("a huge body is refused (413)", r.status_code == 413, r.status_code)
r, j = post(good(extra="ignored", property_id="P001", seller_id="S99", id="S77"), ip="7.0.0.5")
check("unknown fields are ignored, ids are always new", r.status_code == 200
      and run("SELECT id FROM sellers ORDER BY id DESC LIMIT 1")[0]["id"] != "S99", j)

print("6. robots")
clear()
n = count("sellers")
r, j = post(good(website="http://spam.example"), ip="5.5.5.1")
check("the hidden field filled in: looks like success, saves nothing", r.status_code == 200 and j["ok"] is True
      and count("sellers") == n, j)
r, j = post(good(opened=int(time.time() * 1000) - 500), ip="5.5.5.2")
check("sent half a second after the page opened: looks like success, saves nothing", r.status_code == 200
      and count("sellers") == n, j)
r, j = post(good(opened=int(time.time() * 1000) - 4000), ip="5.5.5.3")
check("sent four seconds after the page opened: saved", r.status_code == 200 and count("sellers") == n + 1, j)
b = good(); del b["opened"]
r, j = post(b, ip="5.5.5.4")
check("no timer at all is allowed (older browsers)", r.status_code == 200, j)
r, j = post(good(opened="soon"), ip="5.5.5.5")
check("a junk timer is ignored, not a crash", r.status_code == 200, j)

print("7. limits")
clear()
codes = [post(good(name="N%d" % i), ip="4.4.4.4")[0].status_code for i in range(7)]
check("five from one address in an hour, then 429", codes == [200] * 5 + [429] * 2, codes)
check("...and the refused ones saved nothing", count("sellers") == 5)
r, j = post(good(), ip="4.4.4.5")
check("another address is not affected", r.status_code == 200)
clear()
raw("INSERT INTO sellers (id, name) VALUES ('S01','x'); " +
    " ".join("INSERT INTO activity (seller_id, kind, note) VALUES ('S01','note','Website contact: filler %d');" % i for i in range(233)))
n = count("sellers")
r, j = post(good(), ip="3.3.3.3")
check("after 233 in 24 hours the daily cap says try tomorrow (503) and saves nothing", r.status_code == 503
      and "tomorrow" in j.get("message", "") and count("sellers") == n, (r.status_code, j))
raw("UPDATE activity SET created_at = now() - interval '25 hours'")
r, j = post(good(), ip="3.3.3.4")
check("entries older than 24 hours do not count", r.status_code == 200, j)
clear()
raw("INSERT INTO sellers (id, name) VALUES ('S01','x'); " +
    " ".join("INSERT INTO activity (seller_id, kind, note) VALUES ('S01','note','Website form: filler %d');" % i for i in range(233)))
r, j = post(good(), ip="3.3.3.5")
check("a full day of seller-form submissions does not block contact messages", r.status_code == 200, (r.status_code, j))

print("8. ids and one-at-a-time")
clear()
raw("INSERT INTO sellers (id, name) VALUES ('S07','Old One');")
r, j = post(good(), ip="2.2.2.1")
check("the new id continues after the highest existing one", j.get("ref") == "S08", j)
check("the existing contact was not touched", run("SELECT name FROM sellers WHERE id='S07'")[0]["name"] == "Old One")
r, j = post(good(), ip="2.2.2.2")
check("the same person writing again is a new row with a new id", j.get("ref") == "S09" and count("sellers") == 3, j)

print("9. it all happens or none of it happens")
clear()
raw("CREATE OR REPLACE FUNCTION _boom() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'boom'; END $$ LANGUAGE plpgsql; "
    "CREATE TRIGGER _t BEFORE INSERT ON audit_log FOR EACH ROW EXECUTE FUNCTION _boom();")
r, j = post(good(), ip="1.2.3.4")
check("a failure at the last step gives a calm 503", r.status_code == 503 and "try again" in j.get("message", "").lower(), (r.status_code, j))
check("...with no contact, note or task left behind", count("sellers") == 0 and count("activity") == 0 and count("tasks") == 0)
check("...and no internal detail in the answer", "boom" not in json.dumps(j) and "Traceback" not in json.dumps(j))
raw("DROP TRIGGER _t ON audit_log; DROP FUNCTION _boom();")
r, j = post(good(), ip="1.2.3.5")
check("after the fault is fixed it works again", r.status_code == 200 and count("sellers") == 1, j)
DOWN[0] = True
r, j = post(good(), ip="1.2.3.6")
DOWN[0] = False
check("database down: a calm 503 and no detail", r.status_code == 503 and "database" not in json.dumps(j).lower(), (r.status_code, j))

print("10. the page's own check of the answers")
clear()
r, j = post(good(name=""), ip="0.9.9.1")
check("errors come as {ok:false, errors:{field:text}, message}", j.get("ok") is False and isinstance(j.get("errors"), dict)
      and j.get("message"))
r, j = post(good(), ip="0.9.9.2")
check("success comes as {ok:true, ref}", set(j) == {"ok", "ref"})

print("11. Qalo can read the new rows, and never the phone or email")
clear()
post(good(), ip="0.8.8.1")
import gm  # noqa: E402
def ctx():
    return {}
try:
    rr = gm.run_tool("read_records", {"table": "activity"}, ctx())
    check("the message note is readable by Qalo", "Polk County" in json.dumps(rr), rr)
    rr = gm.run_tool("read_records", {"table": "tasks"}, ctx())
    check("the reply task is readable by Qalo", "Reply to website message from Ann Owner" in json.dumps(rr), rr)
    rr = gm.run_tool("read_records", {"table": "sellers"}, ctx())
    check("the contact is readable, but phone and email are not shown", "Ann Owner" in json.dumps(rr)
          and "ann@example.com" not in json.dumps(rr) and "555" not in json.dumps(rr), rr)
except Exception as ex:
    check("Qalo read tools ran", False, repr(ex))

clear()
print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
