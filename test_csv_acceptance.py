"""Acceptance tests for CSV upload and cleaning. Run:  python test_csv_acceptance.py
They import the real app.py. Neon is replaced by a fake so no database is touched."""
import os, sys, io, json, time, types, hashlib, tempfile

# --- stubs so app.py imports without psycopg / sample data / API keys ---
for name in ("psycopg", "psycopg.rows", "psycopg.types", "psycopg.types.json"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["psycopg.rows"].dict_row = None
sys.modules["psycopg.types.json"].Jsonb = lambda v, **k: v
sys.modules["psycopg"].connect = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no db in tests"))
sd = types.ModuleType("sample_data")
sd.PROPERTIES, sd.SELLERS = [], []
sys.modules["sample_data"] = sd
seed_stub = types.ModuleType("seed")
seed_stub.ensure_seeded = lambda: None
sys.modules["seed"] = seed_stub

os.environ["QASALO_PASSCODE"] = "test-pass"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["DATABASE_URL"] = "postgresql://placeholder"

import db, csvtools, app as appmod  # noqa: E402

DNC_ROWS = [{"name": "John Smith", "mailing_address": "12 Oak St, Austin, TX 78701"},
            {"name": "Mary Jones", "mailing_address": None}]
db_state = {"mode": "ok"}


def fake_query(sql, params=None):
    assert sql.strip().upper().startswith("SELECT"), "DNC lookup must be read-only"
    if db_state["mode"] == "down":
        raise RuntimeError("down")
    return list(DNC_ROWS)


db.enabled = lambda: db_state["mode"] != "off"
db.query = fake_query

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


def client(logged_in=True):
    c = app.test_client()
    if logged_in:
        with c.session_transaction() as s:
            s["ok"] = True
    return c


def upload(c, text, name="list.csv", raw=None):
    data = {"file": (io.BytesIO(raw if raw is not None else text.encode("utf-8")), name)}
    return c.post("/api/csv/upload", data=data, content_type="multipart/form-data")


def clean(c, up, mapping=None, county="", dnc=True):
    m = {r: v["index"] for r, v in up["mapping"].items()} if mapping is None else mapping
    return c.post("/api/csv/clean", json={"id": up["id"], "mapping": m, "county": county, "dnc_neon": dnc})


def rows_of(path):
    import csv
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.reader(fh))


def out_path(rep, kind):
    return os.path.join(csvtools.UPLOAD_DIR, "%s_%s_%s.csv" % (rep["id"], rep["run"], kind))


HEAD = "Owner Name,Mailing Address,City,State,Zip,APN,County,Acres,Site Address,Notes\n"
BASE = HEAD + "\n".join([
    "Ann Lee,1 Main St,Tulsa,OK,74101,111-1,Pawnee,5,9 Farm Rd,keep me",          # r2 first 111-1/Pawnee
    "Ann  LEE ,1 Main St,Tulsa,OK,74101,111-1,PAWNEE,5,9 Farm Rd,dup",             # r3 exact dup (case/space)
    "Bob Roe,2 Oak Ave,Tulsa,OK,74101,111-1,Creek,3,8 Farm Rd,diff county",        # r4 same APN other county: keep
    "Cy Diaz,,Tulsa,OK,74101,222-2,Pawnee,2,7 Farm Rd,no address",                 # r5 missing address
    "John Smith,12 Oak St,Austin,TX,78701,333-3,Pawnee,1,6 Farm Rd,dnc exact",     # r6 DNC match
    "Mary Jones,77 Elm St,Austin,TX,78701,444-4,Pawnee,1,5 Farm Rd,dnc name only", # r7 possible DNC
    "Dee Fox,5 Pine St,Tulsa,OK,74101,555-5,Pawnee,4,4 Farm Rd,first",             # r8
    "Dee Fox,5 Pine St,Tulsa,OK,74101,555 5,Pawnee,4,4 Farm Rd,similar apn",       # r9 loose APN match only
    '=HYPERLINK("http://x"),6 Pine St,Tulsa,OK,74101,666-6,Pawnee,4,3 Farm Rd,+1 (555) 123-4567',  # r10 formula
    "Eve Ray,8 Pine St,Tulsa,OK,74101,,Pawnee,4,2 Farm Rd,blank apn",              # r11
    "",                                                                            # blank line
    "Fay Gu,9 Pine St,Tulsa,OK",                                                   # r13 ragged
]) + "\n"

print("1. Login protection")
r = client(False).post("/api/csv/upload", data={}, content_type="multipart/form-data")
check("upload requires login (401)", r.status_code == 401)
check("clean requires login", client(False).post("/api/csv/clean", json={}).status_code == 401)
check("download requires login", client(False).get("/api/csv/download/aaaaaaaaaaaaaaaa/aaaaaaaa/clean").status_code in (302, 401))

print("2. Upload and mapping")
c = client()
res = upload(c, BASE)
up = res.get_json()
check("upload ok", res.status_code == 200, res.get_data(as_text=True))
check("9 data rows counted, blank skipped", up["rows"] == 11 and up["blank"] == 1, (up["rows"], up["blank"]))
m = {r: (up["headers"][v["index"]] if v["index"] is not None else None) for r, v in up["mapping"].items()}
check("owner->Owner Name", m["owner"] == "Owner Name")
check("address->Mailing Address (not Site Address)", m["address"] == "Mailing Address", m)
check("apn/county/state/zip/city mapped", (m["apn"], m["county"], m["state"], m["zip"], m["city"]) == ("APN", "County", "State", "Zip", "City"))
check("Notes and Site Address unmapped", "Notes" not in m.values() and "Site Address" not in m.values())
orig = open(os.path.join(csvtools.UPLOAD_DIR, up["id"] + ".csv"), "rb").read()
sample = c.get("/api/csv/sample?id=" + up["id"]).get_json()
check("sample returns 3 rows only on request", len(sample["rows"]) == 3)

print("3. Cleaning rules and reconciliation")
rep = clean(c, up).get_json()
ex, rt = rep["excluded"], rep["retained"]
check("exact duplicate removed (case/space ignored)", ex["duplicates"] == 1, ex)
check("missing address excluded", ex["missing_address"] == 1, ex)
check("exact + name-only DNC both excluded from cleaned", ex["dnc_neon"] == 2, ex)
check("DNC screened status", rep["dnc"]["status"] == "screened", rep["dnc"])
check("counts reconcile", rep["reconciles"] and rep["total_rows"] == ex["total"] + rt["total"], rep)
check("total rows = 11", rep["total_rows"] == 11, rep["total_rows"])
review = rows_of(out_path(rep, "review"))
reasons = {r[0]: r[1] for r in review[1:]}
check("confirmed DNC in review (row 6)", "Confirmed Do Not Contact" in reasons.get("6", ""), reasons)
check("name-only DNC in review only (row 7)", "name only" in reasons.get("7", "").lower(), reasons)
check("name-only DNC not in cleaned file", not any(r[0] == "Mary Jones" for r in rows_of(out_path(rep, "clean"))[1:]))
check("loose APN match flagged as similar, not removed (row 9)", "Similar to row 8" in reasons.get("9", ""), reasons)
check("ragged row flagged (row 13)", "Wrong number of columns" in reasons.get("13", ""), reasons)
cleaned = rows_of(out_path(rep, "clean"))
check("flagged (non-DNC) rows stay in the cleaned file", len(cleaned) - 1 == rt["total"], (len(cleaned) - 1, rt))
check("first occurrence kept, duplicate gone", sum(1 for r in cleaned[1:] if r[5] == "111-1" and r[6].lower() == "pawnee") == 1)
check("unrecognised columns preserved", cleaned[0][-1] == "Notes" and cleaned[0][-2] == "Site Address")
check("formula neutralised", any(r[0].startswith("'=HYPERLINK") for r in cleaned[1:]))
check("plain phone number untouched", any(r[-1] == "+1 (555) 123-4567" for r in cleaned[1:]))
check("same APN in a different county kept", any(r[0] == "Bob Roe" for r in cleaned[1:]))
check("blank-APN row kept", any(r[0] == "Eve Ray" for r in cleaned[1:]))
check("original file never modified", open(os.path.join(csvtools.UPLOAD_DIR, up["id"] + ".csv"), "rb").read() == orig)
dl = c.get("/api/csv/download/%s/%s/clean" % (rep["id"], rep["run"]))
check("download works, normal filename", dl.status_code == 200 and "DNC-NOT-SCREENED" not in dl.headers["Content-Disposition"], dl.headers.get("Content-Disposition"))
rep2 = clean(c, up).get_json()
check("every clean run writes new output", rep2["run"] != rep["run"] and os.path.isfile(out_path(rep, "clean")))

print("4. APN without county")
no_county = "Owner,Address,APN\nAl One,1 A St,900\nAl One,1 A St,900\nBo Two,2 B St,901\n"
u2 = upload(c, no_county).get_json()
r2 = clean(c, u2).get_json()
check("APN with no county is flagged, not de-duplicated", r2["excluded"]["duplicates"] == 0 and r2["retained"]["flagged"] == 3, r2["retained"])
r3 = clean(c, u2, county="Pawnee").get_json()
check("declaring the file's county enables de-duplication", r3["excluded"]["duplicates"] == 1, r3["excluded"])
check("reconciles both times", r2["reconciles"] and r3["reconciles"])

print("5. Owner + address duplicates when there is no APN column")
oa = "Owner,Address,City\nAl One,1 A St,X\nAl One,1 A St,X\nAl  one,1 A St,X\nAl One,1 A Street,X\n"
u3 = upload(c, oa).get_json()
r4 = clean(c, u3).get_json()
check("exact owner+address duplicates removed (2)", r4["excluded"]["duplicates"] == 2, r4["excluded"])
check("different address kept", r4["retained"]["total"] == 2, r4["retained"])

print("6. DNC fails safely")
db_state["mode"] = "down"
r5 = clean(c, up).get_json()
check("Neon down: screening reported as NOT completed", r5["dnc"]["status"] == "not_completed", r5["dnc"])
check("no DNC removals when unscreened", r5["excluded"]["dnc_neon"] == 0)
dl = c.get("/api/csv/download/%s/%s/clean" % (r5["id"], r5["run"]))
check("unscreened download is labelled DNC-NOT-SCREENED", "DNC-NOT-SCREENED" in dl.headers["Content-Disposition"], dl.headers.get("Content-Disposition"))
db_state["mode"] = "off"
r6 = clean(c, up).get_json()
check("database not connected: not completed", r6["dnc"]["status"] == "not_completed")
db_state["mode"] = "ok"
r7 = clean(c, up, dnc=False).get_json()
check("screening turned off is reported as off, not cleared", r7["dnc"]["status"] == "off")
no_owner = clean(c, up, mapping={"address": 1}).get_json()
check("no owner column: DNC not completed", no_owner["dnc"]["status"] == "not_completed")
check("unmapped rules are listed, not silently skipped", any("Duplicate check" in s for s in no_owner["rules_not_run"]))

print("6b. Every Do Not Contact row is excluded from the cleaned file AND recorded in the review file")
DNCCSV = "Owner Name,Mailing Address,City,State,Zip,APN,County,DNC\n" + "\n".join([
    "Ann Lee,1 Main St,Tulsa,OK,74101,1-1,Pawnee,",            # r2 clean, kept
    "Bo Kay,2 Oak St,Tulsa,OK,74101,2-2,Pawnee,Y",              # r3 uploaded DNC flag
    "John Smith,12 Oak St,Austin,TX,78701,3-3,Pawnee,",         # r4 Neon confirmed (name+address)
    "John Smith,,Austin,TX,78701,4-4,Pawnee,",                  # r5 Neon name only AND no address
    "Mary Jones,9 Elm St,Austin,TX,78701,5-5,Pawnee,",          # r6 Neon name only
    "Cy Dee,5 Pine St,Tulsa,OK,74101,6-6,Pawnee,",              # r7 clean, kept
    "John Smith,12 Oak St,Austin,TX,78701,3-3,Pawnee,",         # r8 Neon confirmed AND duplicate of r4
]) + "\n"
ud = upload(c, DNCCSV, "dnc.csv").get_json()
rd = clean(c, ud).get_json()
rev = rows_of(out_path(rd, "review"))
rev_by_row = {r[0]: r[1] for r in rev[1:]}
cl = rows_of(out_path(rd, "clean"))
names_clean = [r[0] for r in cl[1:]]
check("uploaded DNC flag: removed from cleaned file", "Bo Kay" not in names_clean, names_clean)
check("uploaded DNC flag: recorded in review file as uploaded_dnc", "uploaded_dnc" in rev_by_row.get("3", "").lower().replace(" ", "_") or "uploaded" in rev_by_row.get("3", "").lower(), rev_by_row)
check("uploaded DNC flag counted once, as a file DNC (not a Neon match)", rd["excluded"]["dnc_file"] == 1, rd["excluded"])
check("confirmed Neon DNC: in review, not in cleaned", "Confirmed Do Not Contact" in rev_by_row.get("4", "") and "John Smith" not in names_clean, rev_by_row)
check("Neon DNC + missing address: recorded in review (does not vanish)", "5" in rev_by_row, rev_by_row)
check("Neon DNC + duplicate: recorded in review (does not vanish)", "8" in rev_by_row, rev_by_row)
check("name-only Neon DNC: in review, not in cleaned", "name only" in rev_by_row.get("6", "").lower() and "Mary Jones" not in names_clean, rev_by_row)
check("each DNC row counted exactly once", rd["excluded"]["dnc_file"] + rd["excluded"]["dnc_neon"] == 5 and rd["excluded"]["missing_address"] == 0 and rd["excluded"]["duplicates"] == 0, rd["excluded"])
check("DNC counts reconcile", rd["reconciles"] and rd["total_rows"] == 7, rd)
check("kept = 2 clean rows only", rd["retained"] == {"total": 2, "clean": 2, "flagged": 0}, rd["retained"])
check("review file holds every DNC row (5)", len(rev) - 1 == 5, len(rev) - 1)
check("review download is offered when only DNC rows exist", rd["has_review_file"] is True)
check("'flagged, still in cleaned file' breakdown only lists rows that ARE in the cleaned file", sum(b["count"] for b in rd["flagged_breakdown"]) == rd["retained"]["flagged"], rd["flagged_breakdown"])
check("DNC review rows are reported separately", sum(b["count"] for b in rd.get("held_for_review", [])) == 5, rd.get("held_for_review"))
check("review row keeps the original data", any(r[2] == "Bo Kay" for r in rev[1:]))

print("6c. Address-only and ambiguous Do Not Contact matches")
AMB = "Owner Name,Mailing Address,City,State,Zip\n" + "\n".join([
    "Sam New,12 Oak St,Austin,TX,78701",       # r2 address matches John Smith, name does not -> address only
    "Mary Jones,12 Oak St,Austin,TX,78701",    # r3 name = Mary Jones, address = John Smith's -> ambiguous
    "Zed Ok,3 Fir St,Austin,TX,78701",         # r4 no match -> kept
]) + "\n"
ua = upload(c, AMB, "amb.csv").get_json()
ra = clean(c, ua).get_json()
rv = {r[0]: r[1] for r in rows_of(out_path(ra, "review"))[1:]}
cn = [r[0] for r in rows_of(out_path(ra, "clean"))[1:]]
check("address-only DNC: in review only", "address only" in rv.get("2", "").lower() and "Sam New" not in cn, rv)
check("ambiguous DNC: in review only", "ambiguous" in rv.get("3", "").lower() and "Mary Jones" not in cn, rv)
check("no-match row kept, nothing else lost", cn == ["Zed Ok"] and ra["reconciles"], (cn, ra["retained"]))

print("7. Bad input")
check("Excel extension rejected", upload(c, "x", "a.xlsx").status_code == 400)
check("zip/Excel bytes rejected", upload(c, "", "a.csv", raw=b"PK\x03\x04junk").status_code == 400)
check("binary rejected", upload(c, "", "a.csv", raw=b"a,b\n\x00\x01\x02\n").status_code == 400)
check("empty rejected", upload(c, "", "a.csv", raw=b"").status_code == 400)
check("header only rejected", upload(c, "Owner,Address\n").status_code == 400)
check("single column rejected", upload(c, "Owner\nA\nB\n").status_code == 400)
check("malformed (wrong delimiter / ragged) rejected", upload(c, "a,b,c\n1\n2\n3\n4\n5,6,7\n").status_code == 400)
old = csvtools.MAX_ROWS
csvtools.MAX_ROWS = 5
big = upload(c, "Owner,Address\n" + "\n".join("N%d,A%d" % (i, i) for i in range(10)) + "\n")
check("row cap enforced with a clear message", big.status_code == 400 and "rows" in big.get_json()["error"], big.get_json())
csvtools.MAX_ROWS = old
before = set(os.listdir(csvtools.UPLOAD_DIR))
upload(c, "x", "a.xlsx"); upload(c, "Owner\nA\n")
check("rejected uploads leave no files behind", set(os.listdir(csvtools.UPLOAD_DIR)) == before)
big25 = c.post("/api/csv/upload", data={"file": (io.BytesIO(b"a,b\n" + b"x,y\n" * (7 * 1024 * 1024)), "big.csv")}, content_type="multipart/form-data")
check("over 25 MB rejected (413)", big25.status_code == 413, big25.status_code)
check("semicolon file detected", upload(c, "Owner;Address\nA;1 St\n").get_json()["delimiter"] == "semicolon")
check("latin-1 file accepted", upload(c, "", "a.csv", raw="Owner,Address\nJos\xe9,1 St\n".encode("latin-1")).status_code == 200)
check("bad mapping index rejected", c.post("/api/csv/clean", json={"id": up["id"], "mapping": {"owner": 99}}).status_code == 400)
check("one column for two roles rejected", c.post("/api/csv/clean", json={"id": up["id"], "mapping": {"owner": 0, "address": 0}}).status_code == 400)

print("8. Path safety and expiry")
check("path traversal id rejected", c.post("/api/csv/clean", json={"id": "../../etc/passwd", "mapping": {}}).status_code == 404)
check("unknown download 404", c.get("/api/csv/download/aaaaaaaaaaaaaaaa/aaaaaaaa/clean").status_code == 404)
check("bad kind 404", c.get("/api/csv/download/%s/%s/meta" % (rep["id"], rep["run"])).status_code == 404)
old_file = os.path.join(csvtools.UPLOAD_DIR, "stale_test.csv")
open(old_file, "w").write("x")
t = time.time() - 25 * 3600
os.utime(old_file, (t, t))
c.get("/api/csv/sample?id=nope")
check("files older than 24 hours are deleted", not os.path.exists(old_file))
check("uploads are outside static/", not csvtools.UPLOAD_DIR.startswith(os.path.abspath("static")))

print("8b. Size and speed at the limits")
import resource
rows = ["Owner Name,Mailing Address,City,State,Zip,APN,County,Acres"]
for i in range(100000):
    rows.append("Owner %d,%d Main St,Town,TX,7%04d,P-%d,Hays,%d" % (i % 90000, i, i % 10000, i % 95000, i % 40))
t0 = time.time()
bigfile = upload(c, "\n".join(rows) + "\n", "big.csv")
check("100,000 rows accepted", bigfile.status_code == 200, bigfile.get_json())
bu = bigfile.get_json()
bigrep = clean(c, bu).get_json()
secs = time.time() - t0
check("100,000 rows cleaned in under 20 seconds (%.1fs)" % secs, secs < 20)
check("100,000-row run reconciles", bigrep["reconciles"] and bigrep["total_rows"] == 100000, bigrep.get("total_rows"))
check("duplicates found at scale", bigrep["excluded"]["duplicates"] == 5000, bigrep["excluded"])
print("   peak memory: %.0f MB" % (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024))
over = upload(c, "\n".join(rows) + "\nExtra,1 St,T,TX,1,P-1,Hays,1\n", "over.csv")
check("100,001 rows rejected", over.status_code == 400 and "rows" in over.get_json()["error"])

print("9. Existing app still works")
check("health open", client(False).get("/health").status_code == 200)
check("login page open", client(False).get("/login").status_code == 200)
check("chat route still guarded", client(False).post("/api/chat", json={}).status_code == 401)
check("crm confirm route still registered", any(str(rule) == "/api/confirm" for rule in app.url_map.iter_rules()))


print("10. Durable run records (separate save step; fake storage and fake run-record table)")
import copy, inspect, importlib.util

# --- fakes -------------------------------------------------------------------------------
class FakeStorage(types.ModuleType):
    """In-memory stand-in for storage.py. put() refuses an existing key, like the real one.
    It has no delete on purpose: QASALO has none."""
    def __init__(self):
        super().__init__("storage")
        self.objects, self.calls, self.on = {}, [], True
        self.put_error = lambda key: None      # return an exception to raise for that key
        self.corrupt_get = set()
        self.overwrites = 0
    def enabled(self): return self.on
    def put(self, key, data, content_type="application/octet-stream"):
        self.calls.append(("put", key))
        err = self.put_error(key)
        if err:
            raise err
        if key in self.objects:
            raise FileExistsError("exists")
        self.objects[key] = bytes(data)
    def get(self, key):
        self.calls.append(("get", key))
        data = self.objects[key]
        return data + b"x" if key in self.corrupt_get else data
    def puts(self): return [k for (op, k) in self.calls if op == "put"]


class FakeRuns:
    """In-memory run-record table. Mirrors what the SQL guard enforces: write-once identity,
    counts and mapping; a saved file entry may never change; no deletes."""
    def __init__(self):
        self.rows, self.log, self.fail = {}, [], set()
    def get(self, u, r):
        if "get" in self.fail: raise RuntimeError("db down")
        row = self.rows.get((u, r))
        return copy.deepcopy(row) if row else None
    def create(self, u, r, rules_version, filename, counts, mapping, dnc, files):
        self.log.append("create")
        if "create" in self.fail: raise RuntimeError("db down")
        if (u, r) not in self.rows:
            self.rows[(u, r)] = json.loads(json.dumps({
                "upload_id": u, "run_id": r, "rules_version": rules_version, "cleaning_status": "completed",
                "storage_status": "pending", "original_filename": filename, "counts": counts,
                "mapping": mapping, "dnc": dnc, "files": files}))
        return self.get(u, r)
    def set_storage(self, u, r, status, files):
        self.log.append("update")
        if "update" in self.fail: raise RuntimeError("db down")
        row = self.rows[(u, r)]
        for k, old in row["files"].items():
            if old.get("status") == "saved":
                assert files[k] == old, "a saved file entry changed"
        row["storage_status"], row["files"] = status, json.loads(json.dumps(files))

fs, runs = FakeStorage(), FakeRuns()
sys.modules["storage"] = fs
db.run_record_get, db.run_record_create, db.run_record_set_storage = runs.get, runs.create, runs.set_storage
c10 = client()

def fresh(text=BASE, name="rr.csv"):
    up = upload(c10, text, name).get_json()
    return up, clean(c10, up).get_json()

def save(rep, extra=None, cc=None):
    return (cc or c10).post("/api/csv/save", json=dict({"id": rep["id"], "run": rep["run"]}, **(extra or {})))

def reset_fakes():
    fs.objects.clear(); fs.calls.clear(); fs.on = True; fs.put_error = lambda key: None; fs.corrupt_get.clear()
    runs.rows.clear(); runs.log.clear(); runs.fail.clear()
    db_state["mode"] = "ok"

def key_of(rep, name): return "csv-runs/%s/%s/%s" % (rep["id"], rep["run"], name)

# --- 10a rules version ---------------------------------------------------------------
PINNED = ("1", "01532559e33f16ea")   # (RULES_VERSION, fingerprint of the cleaning code)
def fingerprint():
    h = hashlib.sha256()
    for fn in (csvtools.run_clean, csvtools._dnc_verdict, csvtools._load_dnc, csvtools._safe_cell, csvtools.detect_mapping):
        text = "\n".join(l.rstrip() for l in inspect.getsource(fn).replace("\r\n", "\n").split("\n")).strip()
        h.update(text.encode())
    return h.hexdigest()[:16]
print("   cleaning-logic fingerprint:", fingerprint(), " RULES_VERSION:", csvtools.RULES_VERSION)
check("RULES_VERSION is a non-empty string", isinstance(csvtools.RULES_VERSION, str) and csvtools.RULES_VERSION != "")
check("cleaning code is unchanged since RULES_VERSION was last bumped (if this fails: change the number in csvtools.py, then update PINNED here)",
      (csvtools.RULES_VERSION, fingerprint()) == PINNED, (csvtools.RULES_VERSION, fingerprint()))

# --- 10b cleaning stays independent ------------------------------------------------------
class Trap(types.ModuleType):
    def __getattr__(self, n): raise AssertionError("storage touched during cleaning: " + n)
hits = []
def trap(*a, **k): hits.append(1); raise AssertionError("database write during cleaning")
real_exec, real_tx = db.execute, db.tx
saved_fns = (db.run_record_get, db.run_record_create, db.run_record_set_storage)
sys.modules["storage"] = Trap("storage")
db.execute = db.tx = db.run_record_get = db.run_record_create = db.run_record_set_storage = trap
up_t, rep_t = fresh()
db.execute, db.tx = real_exec, real_tx
db.run_record_get, db.run_record_create, db.run_record_set_storage = saved_fns
sys.modules["storage"] = fs
check("cleaning works with storage and every database write trapped", rep_t.get("reconciles") is True and not hits, rep_t)
check("clean route and run_clean contain no storage or run-record calls",
      not any(w in inspect.getsource(f) for f in (csvtools.clean, csvtools.run_clean)
              for w in ("storage", "run_record", "db.execute", "db.tx", "put(")))
check("clean report is unchanged in shape: no storage_status in it", "storage_status" not in rep_t)

# --- 10c not configured ------------------------------------------------------------------
reset_fakes()
up, rep = fresh()
check("save requires login", save(rep, cc=client(False)).status_code == 401)
fs.on = False
r = save(rep); d = r.get_json()
check("storage not configured: reports not_configured (200, not an error)", r.status_code == 200 and d["storage_status"] == "not_configured", d)
check("not_configured: cleaning_status stays completed", d["cleaning_status"] == "completed")
check("not_configured: nothing written to storage or the run-record table", not fs.objects and not [x for x in fs.calls if x[0] == "put"] and not runs.rows and not runs.log)
check("not_configured: downloads still work", c10.get("/api/csv/download/%s/%s/clean" % (rep["id"], rep["run"])).status_code == 200)
sys.modules["storage"] = None            # simulates the storage library not being installed
d = save(rep).get_json()
check("storage library missing: not_configured, app keeps working", d["storage_status"] == "not_configured", d)
sys.modules["storage"] = fs
fs.on = True; db_state["mode"] = "off"
d = save(rep).get_json()
check("database not connected: not_configured and storage untouched", d["storage_status"] == "not_configured" and not fs.calls and not runs.log, d)
db_state["mode"] = "ok"

# --- 10d happy path ----------------------------------------------------------------------
reset_fakes()
up, rep = fresh()
check("test list produces a review file", rep["has_review_file"] is True)
hostile = {"counts": {"total_rows": 999999}, "mapping": [{"role": "owner", "column_index": 9}], "storage_status": "saved",
           "rules_version": "99", "cleaning_status": "failed", "files": {"original": {"status": "saved"}}}
r = save(rep, hostile); d = r.get_json()
check("save succeeds when storage and database are configured", r.status_code == 200 and d["storage_status"] == "saved", d)
check("cleaning_status is completed", d["cleaning_status"] == "completed")
check("per-file status: original, clean, review all saved", all(d["files"][k]["status"] == "saved" for k in ("original", "clean", "review")), d["files"])
check("record is created before any file is written", runs.log[0] == "create" and fs.calls[0][0] == "put")
for kind, name, path in (("original", "original.csv", os.path.join(csvtools.UPLOAD_DIR, up["id"] + ".csv")),
                         ("clean", "cleaned.csv", out_path(rep, "clean")), ("review", "needs-review.csv", out_path(rep, "review"))):
    body = open(path, "rb").read()
    check("%s: stored bytes equal the file, checksum and size match" % kind,
          fs.objects.get(key_of(rep, name)) == body and d["files"][kind]["sha256"] == hashlib.sha256(body).hexdigest()
          and d["files"][kind]["size_bytes"] == len(body))
check("exactly three objects stored, under per-run keys", sorted(fs.objects) == sorted(key_of(rep, n) for n in ("original.csv", "cleaned.csv", "needs-review.csv")))
rec = runs.rows[(rep["id"], rep["run"])]
check("record: rules version and cleaning/storage status", rec["rules_version"] == csvtools.RULES_VERSION and rec["cleaning_status"] == "completed" and rec["storage_status"] == "saved")
check("record: counts come from the server's report, not the request",
      rec["counts"]["total_rows"] == rep["total_rows"] and rec["counts"]["excluded"] == rep["excluded"]
      and rec["counts"]["retained"] == rep["retained"] and rec["counts"]["review_rows"] == rep["review_rows"]
      and rec["counts"]["held_for_review"] == rep["held_for_review"])
check("record: mapping comes from the server's report (role, column index, header)",
      all(m["column_index"] == rep["mapping_indexes"][m["role"]] for m in rec["mapping"]) and any(m["header"] == "Owner Name" for m in rec["mapping"]))
check("record: hostile values in the request were ignored", rec["counts"]["total_rows"] != 999999 and rec["rules_version"] != "99")
blob = json.dumps(rec)
leaks = [v for v in ("Ann Lee", "Bob Roe", "Cy Diaz", "John Smith", "Mary Jones", "Dee Fox", "Eve Ray", "1 Main St", "12 Oak St",
                     "Tulsa", "Pawnee", "111-1", "keep me", "HYPERLINK", "74101") if v in blob]
check("record holds no cell values from the file", not leaks, leaks)
check("record holds the DNC outcome as status text only", set(rec["dnc"]) == {"status", "detail"})

# --- 10e idempotent ----------------------------------------------------------------------
n_calls = len(fs.calls); n_log = len(runs.log)
d2 = save(rep).get_json()
check("saving a saved run again is a no-op", d2["storage_status"] == "saved" and len(fs.calls) == n_calls and len(runs.log) == n_log, d2)

# --- 10f no review file --------------------------------------------------------------------
reset_fakes()
NOREV = "Owner Name,Mailing Address,City,State,Zip,APN,County\nZed Quill,3 Elm St,Tulsa,OK,74101,901-1,Pawnee\nAmy Vale,4 Elm St,Tulsa,OK,74101,902-2,Pawnee\n"
up, rep = fresh(NOREV, "norev.csv")
d = save(rep).get_json()
check("run with no review rows: review is not_applicable and overall status is saved",
      rep["has_review_file"] is False and d["storage_status"] == "saved" and d["files"]["review"]["status"] == "not_applicable", d)
check("run with no review rows: only two objects stored", len(fs.objects) == 2)

# --- 10g partial, then retry only the missing file ----------------------------------------
reset_fakes()
up, rep = fresh()
rk = key_of(rep, "needs-review.csv")
fs.put_error = lambda key: RuntimeError("SECRET-ENDPOINT-VALUE") if key == rk else None
d = save(rep).get_json()
check("one file fails: storage_status is partial", d["storage_status"] == "partial", d)
check("per-file status: original and clean saved, review failed",
      d["files"]["original"]["status"] == "saved" and d["files"]["clean"]["status"] == "saved" and d["files"]["review"]["status"] == "failed")
check("failure detail names the error class only, never the message", "RuntimeError" in d["files"]["review"]["detail"] and "SECRET-ENDPOINT-VALUE" not in json.dumps(d))
check("record shows partial", runs.rows[(rep["id"], rep["run"])]["storage_status"] == "partial")
fs.put_error = lambda key: None
before = len(fs.puts())
d = save(rep).get_json()
check("retry stores only the missing file", d["storage_status"] == "saved" and fs.puts()[before:] == [rk], (d, fs.puts()[before:]))
check("saved files were not rewritten on retry", fs.puts().count(key_of(rep, "original.csv")) == 1 and fs.puts().count(key_of(rep, "cleaned.csv")) == 1)

# --- 10h everything fails ---------------------------------------------------------------------
reset_fakes()
up, rep = fresh()
fs.put_error = lambda key: ConnectionError("down")
d = save(rep).get_json()
check("every file fails: storage_status is failed, cleaning still completed", d["storage_status"] == "failed" and d["cleaning_status"] == "completed", d)
check("failed run is recorded as failed", runs.rows[(rep["id"], rep["run"])]["storage_status"] == "failed")
fs.put_error = lambda key: None
check("a failed run can be saved later", save(rep).get_json()["storage_status"] == "saved")

# --- 10i never overwrite -------------------------------------------------------------------------
reset_fakes()
up, rep = fresh()
ok_key = key_of(rep, "original.csv")
fs.objects[ok_key] = b"someone else's bytes"
d = save(rep).get_json()
check("existing key with different content is refused, not replaced",
      d["files"]["original"]["status"] == "failed" and fs.objects[ok_key] == b"someone else's bytes" and d["storage_status"] == "partial", d)
check("refusal says why", "different file already exists" in d["files"]["original"]["detail"])
reset_fakes()
up, rep = fresh()
fs.objects[ok_key2 := key_of(rep, "original.csv")] = open(os.path.join(csvtools.UPLOAD_DIR, up["id"] + ".csv"), "rb").read()
d = save(rep).get_json()
check("existing key with the same checksum is accepted as saved", d["files"]["original"]["status"] == "saved" and "checksum matches" in d["files"]["original"]["detail"] and d["storage_status"] == "saved", d)
check("the pre-existing object was left exactly as it was", fs.objects[ok_key2] == open(os.path.join(csvtools.UPLOAD_DIR, up["id"] + ".csv"), "rb").read() and len(fs.objects) == 3)
check("the fake storage has no delete, and the save code never mentions one",
      not hasattr(fs, "delete") and not any(w in inspect.getsource(f).lower() for f in (csvtools.save_run, csvtools._store_one) for w in ("delete", "remove(", "unlink")))
reset_fakes()
up, rep = fresh()
fs.corrupt_get.add(key_of(rep, "cleaned.csv"))
d = save(rep).get_json()
check("read-back that does not match is not reported as saved", d["files"]["clean"]["status"] == "failed" and d["storage_status"] == "partial" and "read-back" in d["files"]["clean"]["detail"], d)

# --- 10j database trouble ----------------------------------------------------------------------------
reset_fakes()
up, rep = fresh()
runs.fail.add("create")
d = save(rep).get_json()
check("record cannot be created: nothing is stored", d["storage_status"] == "failed" and not fs.objects, d)
reset_fakes()
up, rep = fresh()
runs.fail.add("get")
d = save(rep).get_json()
check("record store unreachable: nothing is stored", d["storage_status"] == "failed" and not fs.objects, d)
reset_fakes()
up, rep = fresh()
runs.fail.add("update")
d = save(rep).get_json()
check("files stored but record update fails: status stays pending, honest message", d["storage_status"] == "pending" and len(fs.objects) == 3 and "record could not be updated" in d["message"], d)
runs.fail.clear()
n_objs = len(fs.objects)
d = save(rep).get_json()
check("retry after that completes the record without duplicating objects", d["storage_status"] == "saved" and len(fs.objects) == n_objs, d)

# --- 10k expiry and bad input ------------------------------------------------------------------------------
reset_fakes()
up, rep = fresh()
for p in (os.path.join(csvtools.UPLOAD_DIR, up["id"] + ".csv"), out_path(rep, "clean"), out_path(rep, "review"), os.path.join(csvtools.UPLOAD_DIR, "%s_%s.json" % (rep["id"], rep["run"]))):
    os.remove(p)
r = save(rep)
check("expired run with no record: 404 and nothing written", r.status_code == 404 and not runs.rows and not fs.objects)
reset_fakes()
up, rep = fresh()
fs.put_error = lambda key: RuntimeError("x") if key == key_of(rep, "needs-review.csv") else None
save(rep)
os.remove(out_path(rep, "review"))
fs.put_error = lambda key: None
d = save(rep).get_json()
check("file expired before a retry: that file fails with a clear reason, saved ones stay saved",
      d["files"]["review"]["status"] == "failed" and "expired" in d["files"]["review"]["detail"] and d["files"]["original"]["status"] == "saved", d)
check("bad ids rejected", c10.post("/api/csv/save", json={"id": "../x", "run": "zz"}).status_code == 400
      and c10.post("/api/csv/save", json={}).status_code == 400)
check("unknown run: 404", c10.post("/api/csv/save", json={"id": "A" * 20, "run": "abcdef12"}).status_code == 404)
check("save route is registered and POST only", c10.get("/api/csv/save").status_code == 405)

# --- 10l the real db.py functions (SQL text and parameters; Postgres itself is NOT run here) ------------------
spec = importlib.util.spec_from_file_location("db_real", "db.py")
dbr = importlib.util.module_from_spec(spec); spec.loader.exec_module(dbr)
class Cur:
    def __init__(self, log, fail_on): self.log, self.fail_on, self.description, self._rows = log, fail_on, None, []
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=None):
        self.log.append((sql, params))
        if self.fail_on and self.fail_on in sql: raise RuntimeError("boom")
        if sql.strip().upper().startswith("SELECT"):
            self.description = [1]; self._rows = [{"upload_id": "u", "run_id": "r"}]
    def fetchall(self): return self._rows
class Conn:
    def __init__(self, log, fail_on): self.log, self.fail_on = log, fail_on
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self): return Cur(self.log, self.fail_on)
sql_log, conns = [], []
dbr._conn = lambda: (conns.append(1), Conn(sql_log, None))[1]
dbr.run_record_get("u", "r")
dbr.run_record_create("u", "r", "1", "f.csv", {"a": 1}, [{"role": "owner"}], {"status": "screened"}, {"original": {"status": "pending"}})
dbr.run_record_set_storage("u", "r", "saved", {"original": {"status": "saved"}})
stmts = [x[0].upper() for x in sql_log]
check("run-record SQL: only SELECT, INSERT and UPDATE; never DELETE, TRUNCATE or DROP",
      all(s.lstrip().split()[0] in ("SELECT", "INSERT", "UPDATE") for s in stmts) and not any(w in " ".join(stmts) for w in ("DELETE", "TRUNCATE", "DROP")))
ins = [x for x in sql_log if x[0].lstrip().upper().startswith("INSERT")][0]
check("insert never replaces an existing run (ON CONFLICT DO NOTHING) and passes JSON as parameters",
      "ON CONFLICT (upload_id, run_id) DO NOTHING" in ins[0] and json.loads(ins[1][4]) == {"a": 1} and ins[1][0] == "u" and ins[1][1] == "r" and ins[1][3] == "f.csv")
upd = [x for x in sql_log if x[0].lstrip().upper().startswith("UPDATE")][0]
check("update touches only storage_status, files and updated_at",
      upd[0].split("WHERE")[0].replace("\n", " ").split("SET")[1].replace(" ", "").lower() == "storage_status=%s,files=%s::jsonb,updated_at=now()")
check("no cell data or ids are built into SQL text (parameters only)", "'u'" not in " ".join(x[0] for x in sql_log) and "f.csv" not in " ".join(x[0] for x in sql_log))
sql_log.clear(); conns.clear()
dbr.init_db()
check("init_db applies the main schema and the run-record schema in separate connections", len(conns) == 2 and "csv_run_records" not in sql_log[0][0] and "csv_run_records" in sql_log[1][0])
dbr._conn = lambda: Conn(sql_log, "csv_run_records")
try:
    dbr.init_db(); raised = False
except Exception:
    raised = True
check("a failure in the run-record schema never stops init_db (the rest of the app still starts)", not raised)
rs = dbr.RUN_RECORDS_SCHEMA
check("schema text: table, unique run, delete/truncate guard, write-once fields, saved entries locked",
      "CREATE TABLE IF NOT EXISTS csv_run_records" in rs and "UNIQUE (upload_id, run_id)" in rs
      and "BEFORE UPDATE OR DELETE" in rs and "BEFORE TRUNCATE" in rs and "write-once" in rs and "saved file entry cannot be changed" in rs
      and "cleaning_status = 'completed'" in rs and "'not_configured'" in rs and "DROP TABLE" not in rs.upper())
reset_fakes()


print("11. Qalo cleans lists from chat (counts only; same cleaner, same report, same checks)")
import gm
_real_dir = csvtools.UPLOAD_DIR
csvtools.UPLOAD_DIR = tempfile.mkdtemp(prefix="qalo_t_")
reset_fakes()
fs.on = True

def run_tool(name, args=None, ctx=None):
    ctx = ctx if ctx is not None else {"cards": [], "pending": []}
    return gm.run_tool(name, args or {}, ctx), ctx

PRIVATE = ["555-0199", "secret.owner@example.com", "Ann Lee", "Bob Roe", "Cy Diaz", "John Smith", "Mary Jones",
           "Dee Fox", "Eve Ray", "1 Main St", "12 Oak St", "Tulsa", "111-1", "keep me", "HYPERLINK"]
QTEXT = BASE.replace("Owner Name,Mailing Address,City,State,Zip,APN,County,Acres,Site Address,Notes",
                     "Owner Name,Mailing Address,City,State,Zip,APN,County,Acres,Site Address,Notes,Phone,Email")
QTEXT = "\n".join((l + ",555-0199,secret.owner@example.com") if (l and not l.startswith("Owner Name") and l.count(",") >= 9) else l
                  for l in QTEXT.split("\n"))

check("four CSV tools are registered with Qalo", all(n in gm.TOOL_FUNCS for n in ("list_csv_uploads", "suggest_csv_mapping", "clean_csv", "get_csv_run_status")))
check("there is no save tool: Qalo cannot write to storage or the run record himself",
      not any("save" in n for n in gm.TOOL_FUNCS if "csv" in n))
check("instructions no longer claim Qalo cannot see uploaded CSV lists, and say he never sees rows",
      "uploaded CSV lists" not in gm.INSTRUCTIONS and "never the rows" in gm.INSTRUCTIONS and "paperclip" in gm.INSTRUCTIONS)
check("instructions: clean the newest upload without asking, say which file; ask only for a named file that matches several or an old upload",
      "clean the newest upload without asking" in gm.INSTRUCTIONS and "over an hour old" in gm.INSTRUCTIONS and "if several could match" not in gm.INSTRUCTIONS)
check("instructions: review rows are already counted in removed", "already counted in removed" in gm.INSTRUCTIONS)
check("list tool says newest first", "newest first" in [t for t in gm.TOOLS if t["function"]["name"] == "list_csv_uploads"][0]["function"]["description"])
check("instructions still format cleanly", "{today}" in gm.INSTRUCTIONS and len(gm.INSTRUCTIONS.format(today="x")) > 1000)

res, _ = run_tool("list_csv_uploads")
check("no uploads: tells Qalo to point the owner at the paperclip", res["uploads"] == [] and "paperclip" in res["note"], res)

upA = upload(c10, QTEXT, "hays_list.csv").get_json()
res, _ = run_tool("list_csv_uploads")
u0 = res["uploads"][0]
check("upload listed with name, row count and column names", u0["upload_id"] == upA["id"] and u0["filename"] == "hays_list.csv"
      and u0["data_rows"] == upA["rows"] and "Owner Name" in u0["columns"] and "Phone" in u0["columns"], u0)
check("list result holds no cell values", not [v for v in PRIVATE if v in json.dumps(res)], json.dumps(res)[:300])

res, _ = run_tool("suggest_csv_mapping", {"upload_id": upA["id"]})
maprows = {m["role"]: m for m in res["mapping"]}
check("suggested mapping names a column and confidence per role", maprows["owner"]["column"] == "Owner Name" and maprows["owner"]["confidence"] == "high", maprows["owner"])
check("roles with low confidence are listed for owner confirmation",
      set(res["needs_owner_confirmation"]) == {m["role"] for m in res["mapping"] if m["column"] and m["confidence"] != "high"})
check("suggest result holds no cell values", not [v for v in PRIVATE if v in json.dumps(res)])
check("suggest on a missing or hostile id is a clean error, not a crash",
      "error" in run_tool("suggest_csv_mapping", {"upload_id": "nope"})[0] and "error" in run_tool("suggest_csv_mapping", {"upload_id": "../../etc/passwd"})[0])

# same cleaner, same answer as the page
upB = upload(c10, QTEXT, "hays_list.csv").get_json()
page_rep = clean(c10, upB).get_json()
files_before = set(os.listdir(csvtools.UPLOAD_DIR))
res, ctx = run_tool("clean_csv", {"upload_id": upA["id"]})
if res.get("status") == "needs_owner_confirmation":
    res, ctx = run_tool("clean_csv", {"upload_id": upA["id"], "mapping": {r["role"]: r["column"] for r in maprows.values() if r["column"]}})
check("clean_csv runs and reports cleaned", res.get("status") == "cleaned" and res["reconciles"] is True, res)
check("Qalo's run gives the same counts as the page's run on the same file",
      all(res[k] == page_rep[k] for k in ("total_rows", "excluded", "retained", "held_for_review", "review_rows", "has_review_file")))
check("counts only: no rows, phone numbers or emails in the tool result", not [v for v in PRIVATE if v in json.dumps(res)], [v for v in PRIVATE if v in json.dumps(res)])
check("'_report' never reaches the model; it becomes a csv_report card", "_report" not in res and len(ctx["cards"]) == 1 and ctx["cards"][0]["type"] == "csv_report"
      and ctx["cards"][0]["report"]["run"] == res["run"])
card_rep = ctx["cards"][0]["report"]
check("the card is the full page report (same shape the page already draws)", all(k in card_rep for k in ("total_rows", "excluded", "retained", "dnc", "mapping", "has_review_file", "run", "id")))
check("cleaned and review files exist and download through the normal route",
      c10.get("/api/csv/download/%s/%s/clean" % (card_rep["id"], card_rep["run"])).status_code == 200
      and c10.get("/api/csv/download/%s/%s/review" % (card_rep["id"], card_rep["run"])).status_code == 200)
check("original upload untouched by Qalo's run", open(os.path.join(csvtools.UPLOAD_DIR, upA["id"] + ".csv"), "rb").read() == QTEXT.encode("utf-8"))
check("DNC screening ran by default", res["dnc"]["status"] == "screened" and res["excluded"]["dnc_neon"] > 0, res["dnc"])

# uncertain columns are never guessed
AMBIG = "Name,Address,Parcel,Notes\nAnn,1 St,1,x\nBob,2 St,2,y\n"
upC = upload(c10, AMBIG, "ambig.csv").get_json()
det = csvtools.detect_mapping(upC["headers"])
low = [r for r in csvtools.ROLES if det[r]["index"] is not None and det[r]["confidence"] != "high"]
n_json = len([f for f in os.listdir(csvtools.UPLOAD_DIR) if f.endswith(".json") and not f.endswith(".meta.json")])
res, ctx = run_tool("clean_csv", {"upload_id": upC["id"]})
if low:
    check("uncertain columns: asks the owner instead of cleaning", res.get("status") == "needs_owner_confirmation" and res["uncertain_roles"] == low, res)
    check("nothing was cleaned and no card or report was created",
          not ctx["cards"] and len([f for f in os.listdir(csvtools.UPLOAD_DIR) if f.endswith(".json") and not f.endswith(".meta.json")]) == n_json)
else:
    check("(test file had no uncertain roles; adjust the headers)", False, det)

# owner-named columns
res, ctx = run_tool("clean_csv", {"upload_id": upC["id"], "mapping": {"owner": "name", "address": "ADDRESS", "apn": "Parcel"}})
check("explicit mapping by column name (any case) is accepted", res.get("status") == "cleaned" and res["total_rows"] == 2, res)
check("columns_used reports exactly what was used", {c["column"] for c in res["columns_used"]} == {"Name", "Address", "Parcel"}, res.get("columns_used"))
check("unknown role rejected", "Unknown role" in run_tool("clean_csv", {"upload_id": upC["id"], "mapping": {"phone": "Name"}})[0].get("error", ""))
check("unknown column rejected without echoing data", "not found" in run_tool("clean_csv", {"upload_id": upC["id"], "mapping": {"owner": "Nope"}})[0].get("error", ""))
DUPH = "Name,Name,Address\nA,B,1 St\n"
upD = upload(c10, DUPH, "duph.csv").get_json()
check("two columns with the same name: ambiguous, refused", "ambiguous" in run_tool("clean_csv", {"upload_id": upD["id"], "mapping": {"owner": "Name"}})[0].get("error", ""))
check("one column for two roles refused (same rule as the page)", "only be used for one role" in run_tool("clean_csv", {"upload_id": upC["id"], "mapping": {"owner": "Name", "address": "Name"}})[0].get("error", ""))
check("expired or unknown upload: clean error", "not found" in run_tool("clean_csv", {"upload_id": "x" * 22})[0].get("error", ""))

# DNC options and fail-safe
res, _ = run_tool("clean_csv", {"upload_id": upA["id"], "mapping": {r["role"]: r["column"] for r in maprows.values() if r["column"]}, "screen_dnc": False})
check("screen_dnc false is honoured and reported as off", res["dnc"]["status"] == "off" and res["excluded"]["dnc_neon"] == 0, res["dnc"])
db_state["mode"] = "down"
res, _ = run_tool("clean_csv", {"upload_id": upA["id"], "mapping": {r["role"]: r["column"] for r in maprows.values() if r["column"]}})
check("database down: DNC reported NOT completed, never as screened", res["dnc"]["status"] == "not_completed", res["dnc"])
check("not-screened run still downloads with the NOT-SCREENED suffix",
      "_DNC-NOT-SCREENED" in c10.get("/api/csv/download/%s/%s/clean" % (res["id"], res["run"])).headers.get("Content-Disposition", ""))
db_state["mode"] = "ok"

# cleaning stays independent of saving
sys.modules["storage"] = Trap("storage")
hits.clear()
saved_fns = (db.run_record_get, db.run_record_create, db.run_record_set_storage)
db.run_record_create = db.run_record_set_storage = trap
res, _ = run_tool("clean_csv", {"upload_id": upA["id"], "mapping": {r["role"]: r["column"] for r in maprows.values() if r["column"]}})
db.run_record_get, db.run_record_create, db.run_record_set_storage = saved_fns
sys.modules["storage"] = fs
check("Qalo's clean never touches storage or writes a run record", res.get("status") == "cleaned" and not hits)

# status tool + automatic save by the page
res, ctx = run_tool("clean_csv", {"upload_id": upA["id"], "mapping": {r["role"]: r["column"] for r in maprows.values() if r["column"]}})
rep_q = ctx["cards"][0]["report"]
st, _ = run_tool("get_csv_run_status", {"upload_id": rep_q["id"], "run": rep_q["run"]})
check("before the page saves: status says no saved copy, and Qalo is told not to claim one", st["saved_copy"]["storage_status"] == "none", st)
check("Qalo is told in the clean result not to say it is saved", "do not say it is saved" in res["note"])
sv = save(rep_q).get_json()
st, _ = run_tool("get_csv_run_status", {"upload_id": rep_q["id"], "run": rep_q["run"]})
check("after the page saves: status shows saved with per-file results", sv["storage_status"] == "saved" and st["saved_copy"]["storage_status"] == "saved"
      and st["saved_copy"]["files"]["clean"]["status"] == "saved", st)
st, _ = run_tool("get_csv_run_status", {"upload_id": rep_q["id"]})
check("run defaults to the latest for that upload", st["report"]["run"] in csvtools._run_ids(rep_q["id"]) and "saved_copy" in st)
db_state["mode"] = "off"
st, _ = run_tool("get_csv_run_status", {"upload_id": rep_q["id"], "run": rep_q["run"]})
check("database off: status is 'unknown', never 'saved'", st["saved_copy"]["storage_status"] == "unknown", st)
db_state["mode"] = "ok"
check("status on unknown run or id is a clean error", "error" in run_tool("get_csv_run_status", {"upload_id": rep_q["id"], "run": "zzzzzzzz"})[0]
      and "error" in run_tool("get_csv_run_status", {"upload_id": "../x"})[0])
check("status result holds no cell values", not [v for v in PRIVATE if v in json.dumps(st)])

# list is capped
for i in range(12):
    upload(c10, "Owner Name,Mailing Address\nZ%d,%d X St\n" % (i, i), "bulk%d.csv" % i)
res, _ = run_tool("list_csv_uploads")
check("list shows at most 10 uploads", len(res["uploads"]) == 10)
check("newest upload is listed first (to the second, not just the minute)", res["uploads"][0]["filename"] == "bulk11.csv" and res["uploads"][1]["filename"] == "bulk10.csv", [u["filename"] for u in res["uploads"][:3]])

# the whole chat loop with a scripted model: nothing private ever reaches it
class FakeResp:
    status_code = 200
    def __init__(self, msg): self._m = msg; self.text = ""
    def json(self): return {"choices": [{"message": self._m}]}
sent_to_model = []
def scripted_model(url, headers=None, json=None, timeout=None):
    import json as _j
    sent_to_model.append(_j_dumps(json["messages"]))
    msgs = json["messages"]
    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    def call(i, name, args): return {"id": "c%d" % i, "type": "function", "function": {"name": name, "arguments": _j.dumps(args)}}
    n = len(tool_msgs)
    if n == 0: return FakeResp({"content": "", "tool_calls": [call(1, "list_csv_uploads", {})]})
    if n == 1:
        uid = _j.loads(tool_msgs[0]["content"])["uploads"][0]["upload_id"]
        return FakeResp({"content": "", "tool_calls": [call(2, "clean_csv", {"upload_id": uid, "mapping": {r["role"]: r["column"] for r in maprows.values() if r["column"]}})]})
    return FakeResp({"content": "Cleaned the list. See the report below.", "tool_calls": None})
import json as _jmod
_j_dumps = _jmod.dumps
real_post, gm.requests.post = gm.requests.post, scripted_model
real_key, gm.API_KEY = gm.API_KEY, "test-key"
sent_to_model.clear()
for f in list(os.listdir(csvtools.UPLOAD_DIR)):
    if f.startswith("bulk"): pass
upZ = upload(c10, QTEXT, "chat_run.csv").get_json()
r = c10.post("/api/chat", json={"messages": [{"role": "user", "content": "clean my list"}]})
body = r.get_json()
gm.requests.post, gm.API_KEY = real_post, real_key
check("/api/chat with the scripted model: reply and a csv_report card come back",
      r.status_code == 200 and body["reply"].startswith("Cleaned") and [c["type"] for c in body["cards"]] == ["csv_report"], body)
leaked = [v for v in PRIVATE if any(v in m for m in sent_to_model)]
check("nothing the model was sent contains a phone number, email, name or address", not leaked, leaked)
check("the chat response carries only counts and labels, not cell values", not [v for v in PRIVATE if v in _jmod.dumps(body)])
check("the card in the chat response is for the newest upload", body["cards"][0]["report"]["id"] == upZ["id"])
check("chat route is still login-guarded", client(False).post("/api/chat", json={"messages": []}).status_code == 401)

csvtools.UPLOAD_DIR = _real_dir
reset_fakes()

print("12. Temporary upload diagnostics are removed")
_app_src = open(appmod.__file__, encoding="utf-8").read()
check("/api/diag no longer exists (logged in: not found)", c10.post("/api/diag", data="{}", content_type="application/json").status_code == 404)
check("/api/diag gives a logged-out caller nothing either", client(False).post("/api/diag", data="{}", content_type="application/json").status_code in (401, 404))
check("no diagnostics route, logger or event list is left in app.py", "diag" not in _app_src.lower() and not any("diag" in str(r) for r in appmod.app.url_map.iter_rules()))
check("the page is still served and the login guard still protects /api/*", client(False).get("/api/dashboard").status_code == 401)

print("13. Qalo talks only to OpenAI (key, model, endpoint, error handling)")
_gm_src = open(gm.__file__, encoding="utf-8").read()
check("no Groq or LLM_* setting is left in gm.py", not any(w in _gm_src for w in ("GROQ", "groq", "LLM_API", "LLM_MODEL", "LLM_BASE", "BASE_URL", "gpt-oss", "temperature")))
check("the default model is gpt-6-luna and the endpoint is OpenAI's chat endpoint", gm.MODEL == "gpt-6-luna" and gm.CHAT_URL == "https://api.openai.com/v1/chat/completions", (gm.MODEL, gm.CHAT_URL))
def _load_gm_with(env):
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        spec = importlib.util.spec_from_file_location("gm_env_probe", gm.__file__)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
    finally:
        for k, v in saved.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
_probe = _load_gm_with({"OPENAI_API_KEY": "  sk-test\u200b ", "OPENAI_MODEL": "gpt-6-test", "GROQ_API_KEY": "old", "LLM_API_KEY": "old"})
check("the key comes from OPENAI_API_KEY only, cleaned; OPENAI_MODEL overrides the model", _probe.API_KEY == "sk-test" and _probe.MODEL == "gpt-6-test", (_probe.API_KEY, _probe.MODEL))
_probe2 = _load_gm_with({"GROQ_API_KEY": "old", "LLM_API_KEY": "old"})
check("old GROQ_API_KEY / LLM_API_KEY are ignored: Qalo reports the key missing", _probe2.API_KEY == "" and "OPENAI_API_KEY" in _probe2.answer([{"role": "user", "content": "hi"}])[0])

seen = {}
class Resp:
    def __init__(self, code, text="", msg=None): self.status_code, self.text, self._m = code, text, msg
    def json(self): return {"choices": [{"message": self._m or {"content": "ok", "tool_calls": None}}]}
def probe_post(url, headers=None, json=None, timeout=None):
    seen.update(url=url, headers=headers, payload=json); return seen["resp"]
real_post, gm.requests.post = gm.requests.post, probe_post
real_key, gm.API_KEY = gm.API_KEY, "sk-test-key"
seen["resp"] = Resp(200)
out, _ = gm.answer([{"role": "user", "content": "hello"}])
check("the request goes to OpenAI with the bearer key and the model", seen["url"] == gm.CHAT_URL and seen["headers"] == {"Authorization": "Bearer sk-test-key"} and seen["payload"]["model"] == "gpt-6-luna" and out == "ok", (seen["url"], out))
check("gpt-6 gets reasoning_effort none; no temperature is sent; tools and token cap unchanged", seen["payload"].get("reasoning_effort") == "none" and "temperature" not in seen["payload"] and seen["payload"]["max_completion_tokens"] == 700 and seen["payload"]["tools"] == gm.TOOLS)
gm._usage["count"] = 0
seen["resp"] = Resp(429, '{"error":"quota"}')
out429, _ = gm.answer([{"role": "user", "content": "hello"}])
check("429 tells him to wait or check credit (no Groq wording)", "OpenAI" in out429 and "free" not in out429.lower(), out429)
gm._usage["count"] = 0
seen["resp"] = Resp(401, '{"error":{"message":"Incorrect API key provided: sk-test-key"}}')
out401, _ = gm.answer([{"role": "user", "content": "hello"}])
check("an error body, which can echo part of the key, is never shown in chat", "sk-" not in out401 and "401" in out401, out401)
import io as _io, contextlib as _ctx
gm._usage["count"] = 0
_buf = _io.StringIO()
with _ctx.redirect_stdout(_buf):
    gm.answer([{"role": "user", "content": "hello"}])
check("the log line has status and model only, never the error body", "status=401" in _buf.getvalue() and "sk-" not in _buf.getvalue() and "Incorrect" not in _buf.getvalue(), _buf.getvalue())
gm.requests.post, gm.API_KEY = real_post, real_key
gm._usage["count"] = 0

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
