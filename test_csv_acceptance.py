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

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
