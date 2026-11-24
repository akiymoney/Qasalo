"""Tests for the TEMPORARY /api/diag route. Run:  python test_diag_route.py
Imports the real app.py with the other modules stubbed, so no database, keys or CSV code is needed."""
import os, sys, io, json, types, subprocess

os.environ["QASALO_PASSCODE"] = "test-pass"
os.environ["SECRET_KEY"] = "test-secret"


def install_stubs():
    from flask import Blueprint
    db = types.ModuleType("db"); db.enabled = lambda: False
    gm = types.ModuleType("gm"); gm.answer = lambda m: ("ok", [])
    crm = types.ModuleType("crm"); crm.bp = Blueprint("crm_stub", __name__); crm.STAGES = ["Researched"]
    csvtools = types.ModuleType("csvtools"); csvtools.init_app = lambda app: None
    seed = types.ModuleType("seed"); seed.ensure_seeded = lambda: None
    for m in (db, gm, crm, csvtools, seed):
        sys.modules[m.__name__] = m


def beacon(c, payload, ctype="application/json", raw=None):
    data = raw if raw is not None else json.dumps(payload)
    return c.post("/api/diag", data=data, content_type=ctype)


def ev(e="paperclip_click", **kw):
    p = {"pl": "ab12cd34", "n": 1, "t": "2026-11-24T12:00:01.234Z", "e": e, "d": {}}
    p.update(kw)
    return p


if "--child" in sys.argv:
    # A real process: proves DIAG lines reach stdout, which is where Render collects logs.
    install_stubs()
    import app as appmod
    c = appmod.app.test_client()
    with c.session_transaction() as s:
        s["ok"] = True
    beacon(c, ev("file_selected", d={"name": "county.csv", "size": 2048, "type": "text/csv"}))
    sys.exit(0)

install_stubs()
sys.path.insert(0, os.getcwd())
import logging
import app as appmod

app = appmod.app
app.config["TESTING"] = True
lines = []


class Grab(logging.Handler):
    def emit(self, record):
        lines.append(record.getMessage())


for _h in list(appmod.diag_log.handlers):  # keep this run quiet; section 6 checks stdout in a child process
    appmod.diag_log.removeHandler(_h)
appmod.diag_log.addHandler(Grab())
passed = failed = 0


def check(label, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1; print("  PASS", label)
    else:
        failed += 1; print("  FAIL", label, extra)


def client(logged_in=True):
    c = app.test_client()
    if logged_in:
        with c.session_transaction() as s:
            s["ok"] = True
    return c


def logged(c, payload, **kw):
    before = len(lines)
    r = beacon(c, payload, **kw)
    return r, lines[before:]


print("1. Access")
r = beacon(client(False), ev())
check("login required (401, nothing logged)", r.status_code == 401 and not lines)
check("GET not allowed", client().get("/api/diag").status_code == 405)

print("2. A good event reaches the log")
c = client()
r, out = logged(c, ev("file_selected", d={"name": "county.csv", "size": 2048, "type": "text/csv", "lastModified": "2023-11-14T22:13:20.000Z"}))
check("204 and exactly one DIAG line", r.status_code == 204 and len(out) == 1 and out[0].startswith("DIAG "), out)
rec = json.loads(out[0][5:])
check("line carries page id, sequence, UTC time, event and data", rec["pl"] == "ab12cd34" and rec["n"] == 1 and rec["t"].endswith("Z") and rec["e"] == "file_selected" and rec["d"]["name"] == "county.csv" and rec["d"]["size"] == 2048, rec)
r, out = logged(c, ev("upload_response", d={"status": 200, "ok": True}), ctype="text/plain")
check("text/plain beacons are accepted too", len(out) == 1 and json.loads(out[0][5:])["d"]["status"] == 200)

print("3. Only known events and fields are kept")
r, out = logged(c, ev("something_else"))
check("unknown event name dropped", r.status_code == 204 and not out)
r, out = logged(c, ev("file_selected", d={"name": "a.csv", "cells": "John Smith 12 Oak St", "rows_data": [["x"]], "headers": ["Owner"]}))
rec = json.loads(out[0][5:])
check("unknown fields (cells, rows, headers) dropped", set(rec["d"]) == {"name"}, rec)
r, out = logged(c, ev("file_selected", d={"name": {"nested": "x"}, "size": [1, 2], "msg": "ok"}))
check("nested values dropped, plain values kept", json.loads(out[0][5:])["d"] == {"msg": "ok"})

print("4. The log cannot be forged or flooded")
r, out = logged(c, ev("js_error", d={"msg": "boom\nDIAG {\"e\":\"fake\"}\r\x00end"}))
check("newlines and control characters cannot split a log line", len(out) == 1 and "\n" not in out[0] and "\r" not in out[0] and "\x00" not in out[0], out)
r, out = logged(c, ev("js_error", d={"msg": "x" * 1000}))
check("long text capped at 160 characters", len(json.loads(out[0][5:])["d"]["msg"]) == 160)
r, out = logged(c, ev(pl="BAD ID!", n="1; DROP", t="yesterday"))
rec = json.loads(out[0][5:])
check("bad page id, sequence and time are neutralised", rec["pl"] == "?" and rec["n"] is None and rec["t"] is None, rec)
r, out = logged(c, None, raw=b"{" + b"a" * 5000 + b"}")
check("oversize body ignored", r.status_code == 204 and not out)
r, out = logged(c, None, raw=b"not json at all")
check("malformed body ignored", r.status_code == 204 and not out)
r, out = logged(c, None, raw=b"[1,2,3]")
check("non-object body ignored", r.status_code == 204 and not out)
r, out = logged(c, ev("js_error", d={"msg": "x", "size": float("inf")}), raw=b'{"e":"js_error","d":{"size":1e999}}')
check("infinite numbers dropped", r.status_code == 204 and (not out or "size" not in json.loads(out[0][5:])["d"]), out)

print("5. Rate limit")
appmod._diag_hits.clear()
start = len(lines)
for i in range(150):
    beacon(c, ev(n=i))
check("no more than 120 events per minute are logged per client", len(lines) - start == appmod.DIAG_PER_MINUTE, len(lines) - start)
r = beacon(c, ev())
check("rate-limited requests still answer 204 quietly", r.status_code == 204)
appmod._diag_hits.clear()

print("6. Reaches stdout (what Render collects)")
p = subprocess.run([sys.executable, os.path.abspath(__file__), "--child"], capture_output=True, text=True, cwd=os.getcwd())
diag_lines = [l for l in p.stdout.splitlines() if l.startswith("DIAG ")]
check("a separate process prints the DIAG line to stdout", p.returncode == 0 and len(diag_lines) == 1 and '"e":"file_selected"' in diag_lines[0], (p.stdout, p.stderr[-300:]))
check("the line is one valid JSON record after the tag", diag_lines and json.loads(diag_lines[0][5:])["d"]["name"] == "county.csv")

print("7. Existing app untouched")
check("health still open", client(False).get("/health").status_code == 200)
check("login page still open", client(False).get("/login").status_code == 200)
check("chat route still guarded", client(False).post("/api/chat", json={}).status_code == 401)
check("dashboard route still guarded", client(False).get("/api/dashboard").status_code == 401)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
