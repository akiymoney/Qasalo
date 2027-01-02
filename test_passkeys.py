"""Tests for the passkey login. Run:  python test_passkeys.py
Needs a local PostgreSQL (set QTEST_PSQL to the psql arguments, for example "-h /tmp/pgsock -p 5433 -d qtest") and node.
A software authenticator built with the cryptography package plays the part of the phone or tablet, so the real
signature checks run. No production database is touched."""
import os, sys, json, types, subprocess, hashlib, struct, contextlib, time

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
SETUP = "setup-code-123"
os.environ.update(QASALO_PASSCODE=SETUP, SECRET_KEY="test-secret", DATABASE_URL="postgresql://placeholder", OPENAI_API_KEY="test-key")

PSQL = os.environ.get("QTEST_PSQL")
if not PSQL:
    sys.exit("Set QTEST_PSQL (see the top of this file).")

from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

import db, passkeys, app as appmod  # noqa: E402


# ---------- a psql-backed stand-in for db.query / db.execute ----------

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
DOWN = [False]


def lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'%s'" % str(v).replace("'", "''")


def fill(sql, params):
    params = list(params or [])
    parts = sql.split("%s")
    assert len(parts) - 1 == len(params), (sql, params)
    out = parts[0]
    for prm, rest in zip(params, parts[1:]):
        out += lit(prm) + rest
    return out


def run(sql, params=None):
    if DOWN[0]:
        raise RuntimeError("database is down")
    s = fill(sql, params).strip().rstrip(";")
    head = s.split(None, 1)[0].upper()
    if head == "CREATE":
        SESSION.run(s + ";")
        return []
    if head == "SELECT":
        q = "SELECT COALESCE(jsonb_agg(_t), '[]'::jsonb) FROM (%s) _t;" % s
    else:
        if "RETURNING" not in s.upper():
            s += " RETURNING 1 AS x"
        q = "WITH _q AS (%s) SELECT COALESCE(jsonb_agg(_q), '[]'::jsonb) FROM _q;" % s
    lines = SESSION.run(q)
    return json.loads(lines[0]) if lines else []


db.enabled = lambda: True
db.query = run
db.execute = run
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


# ---------- a software authenticator: the part a phone plays ----------

ORIGIN = "https://" + passkeys.RP
b64 = passkeys.b64


class Device:
    def __init__(self, counts=True):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred = os.urandom(32)
        self.n = 0
        self.counts = counts

    def pub(self):
        return self.key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)

    def cose(self):
        nums = self.key.public_key().public_numbers()
        return (bytes([0xa5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 0x20]) + nums.x.to_bytes(32, "big")
                + bytes([0x22, 0x58, 0x20]) + nums.y.to_bytes(32, "big"))

    def _count(self, n):
        if n is not None:
            return n
        if self.counts:
            self.n += 1
        return self.n

    def create(self, options, origin=ORIGIN, rp=passkeys.RP, flags=0x45, kind="webauthn.create", label="Tablet"):
        client = json.dumps({"type": kind, "challenge": options["challenge"], "origin": origin}).encode()
        auth = (hashlib.sha256(rp.encode()).digest() + bytes([flags]) + struct.pack(">I", self._count(None)) + bytes(16)
                + struct.pack(">H", len(self.cred)) + self.cred + self.cose())
        return {"client": b64(client), "auth": b64(auth), "pub": b64(self.pub()), "label": label}

    def get(self, options, origin=ORIGIN, rp=passkeys.RP, flags=0x05, kind="webauthn.get", count=None, key=None, extra=None):
        c = {"type": kind, "challenge": options["challenge"], "origin": origin}
        c.update(extra or {})
        client = json.dumps(c).encode()
        auth = hashlib.sha256(rp.encode()).digest() + bytes([flags]) + struct.pack(">I", self._count(count))
        sig = (key or self.key).sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.cred), "client": b64(client), "auth": b64(auth), "sig": b64(sig)}


def reset():
    SESSION.run("DELETE FROM owner_keys;")
    for store in (passkeys._asked, passkeys._tries, passkeys._fails):
        store.clear()
    passkeys._ready[0] = False


def fresh(ip="10.0.0.1"):
    c = app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    return c


def post(c, url, body=None):
    r = c.post(url, json=body if body is not None else {})
    return r.status_code, (r.get_json(silent=True) or {})


def logged_in(c):
    with c.session_transaction() as s:
        return bool(s.get("ok"))


def setup_first(dev, c=None, label="Tablet"):
    c = c or fresh()
    code, opts = post(c, "/api/passkey/enroll/start", {"code": SETUP})
    assert code == 200, opts
    code, body = post(c, "/api/passkey/enroll", dev.create(opts, label=label))
    assert code == 200, body
    return c


passkeys._table()
reset()

print("1. first visit: setup, not a password")
c = fresh()
r = c.get("/login")
html = r.get_data(as_text=True)
check("login page opens", r.status_code == 200)
check("first visit shows setup, with a setup code box", 'id="code"' in html and "Create passkey" in html)
check("no passcode login form anywhere", 'name="passcode"' not in html and 'action="/login"' not in html)
check("a password POST to /login is gone", c.post("/login", data={"passcode": SETUP}).status_code == 405)
check("the setup code is not written into the page", SETUP not in html)

print("2. everything else is closed until you are in")
check("home redirects to login", fresh().get("/").status_code == 302)
check("chat answers 401", fresh().post("/api/chat", json={"messages": []}).status_code == 401)
check("devices page redirects", fresh().get("/devices").status_code == 302)
check("device list is closed", fresh().get("/api/passkey/devices").status_code == 401)
check("remove is closed", fresh().post("/api/passkey/remove", json={"id": "x"}).status_code == 401)
check("health stays open", fresh().get("/health").status_code == 200)
check("nothing to unlock yet", post(fresh(), "/api/passkey/open/start")[0] == 404)

print("3. setting up the first device")
c = fresh("10.0.0.2")
code, body = post(c, "/api/passkey/enroll/start", {"code": "wrong"})
check("wrong setup code refused", code == 403 and not logged_in(c), body)
code, body = post(c, "/api/passkey/enroll/start", {})
check("no setup code refused", code == 403)
code, opts = post(c, "/api/passkey/enroll/start", {"code": SETUP})
check("right code gets a question", code == 200 and opts["rp"]["id"] == passkeys.RP and opts["authenticatorSelection"]["userVerification"] == "required"
      and opts["authenticatorSelection"]["residentKey"] == "required", opts)
A = Device()
code, body = post(c, "/api/passkey/enroll", A.create(opts, label="  My   Tablet  "))
check("device added, first=true, and you are logged in", code == 200 and body == {"first": True} and logged_in(c), body)
rows = run("SELECT id, label, uses FROM owner_keys")
check("one key stored with a tidy label, only public data", len(rows) == 1 and rows[0]["label"] == "My Tablet" and rows[0]["id"] == b64(A.cred), rows)
check("the database holds no private key", all(len(str(v)) < 400 for v in run("SELECT * FROM owner_keys")[0].values()))
check("logged in, home is not sent back to login", c.get("/").status_code != 302)

print("4. the setup code is dead once a device exists")
code, body = post(fresh("10.0.0.3"), "/api/passkey/enroll/start", {"code": SETUP})
check("right setup code no longer works", code == 403 and "Log in first" in body["message"], body)
check("login page now shows unlock", 'id="code"' not in fresh().get("/login").get_data(as_text=True) and "Unlock with passkey" in fresh().get("/login").get_data(as_text=True))

print("5. unlocking with the device")
c2 = fresh("10.0.0.4")
code, opts = post(c2, "/api/passkey/open/start")
check("unlock question asked", code == 200 and opts["rpId"] == passkeys.RP and opts["userVerification"] == "required", opts)
good = A.get(opts)
code, body = post(c2, "/api/passkey/open", good)
check("signature accepted, logged in", code == 200 and logged_in(c2), body)
check("home is not sent back to login", c2.get("/").status_code != 302)
check("counter stored", run("SELECT uses FROM owner_keys")[0]["uses"] >= 1)
code, body = post(fresh("10.0.0.5"), "/api/passkey/open", good)
check("the same answer replayed is refused", code == 400, body)
c2.get("/logout")
check("logout closes the session", not logged_in(c2) and c2.get("/").status_code == 302)

print("6. bad answers are refused")
def unlock(mod=None, **kw):
    c = fresh("10.0.0.%d" % (20 + unlock.n)); unlock.n += 1
    _, opts = post(c, "/api/passkey/open/start")
    answer = (mod or A.get)(opts, **kw)
    code, body = post(c, "/api/passkey/open", answer)
    return code, body, logged_in(c)
unlock.n = 0
for label, kw in [("wrong site name (rpId hash)", dict(rp="evil.example")), ("wrong page address", dict(origin="https://evil.example")),
                  ("answer to a create question", dict(kind="webauthn.create")), ("device not unlocked (no UV flag)", dict(flags=0x01)),
                  ("no touch flag", dict(flags=0x04)), ("cross-origin frame", dict(extra={"crossOrigin": True}))]:
    code, body, inn = unlock(**kw)
    check("refused: " + label, code in (400, 403) and not inn, (code, body))
code, body, inn = unlock(key=ec.generate_private_key(ec.SECP256R1()))
check("refused: signed by a different key", code == 403 and not inn, body)
other = Device()
c3 = fresh("10.0.0.60")
_, opts = post(c3, "/api/passkey/open/start")
code, body = post(c3, "/api/passkey/open", other.get(opts))
check("refused: a device nobody set up", code == 404 and not logged_in(c3), body)
c3 = fresh("10.0.0.61")
code, body = post(c3, "/api/passkey/open", A.get({"challenge": b64(os.urandom(32))}))
check("refused: a question we never asked", code == 400 and not logged_in(c3), body)
c3 = fresh("10.0.0.62")
_, opts = post(c3, "/api/passkey/open/start")
for q in passkeys._asked.values():
    q["till"] = time.monotonic() - 1
code, body = post(c3, "/api/passkey/open", A.get(opts))
check("refused: a question that went stale", code == 400 and "too long" in body["message"], body)
c3 = fresh("10.0.0.63")
for bad in ({}, {"client": "!!", "auth": "x", "id": "x", "sig": "x"}, {"client": b64(b"not json"), "auth": "AA", "id": "AA", "sig": "AA"}):
    check("refused without a crash: %s" % str(bad)[:40], post(c3, "/api/passkey/open", bad)[0] == 400)

print("7. the counter only goes up")
reset(); B = Device(); setup_first(B)
def assertion(dev, count):
    c = fresh("10.0.1.%d" % (assertion.n % 200)); assertion.n += 1
    _, opts = post(c, "/api/passkey/open/start")
    return post(c, "/api/passkey/open", dev.get(opts, count=count))[0]
assertion.n = 0
check("count 10 accepted", assertion(B, 10) == 200)
check("count 10 again refused", assertion(B, 10) == 403)
check("count 3 (a cloned key) refused", assertion(B, 3) == 403)
check("count 11 accepted", assertion(B, 11) == 200)
reset(); Z = Device(counts=False); setup_first(Z)
check("a device that never counts still works, twice", assertion(Z, 0) == 200 and assertion(Z, 0) == 200)

print("8. guessing is slowed down")
reset(); A = Device(); setup_first(A)
ip = "10.0.9.9"
codes = []
for i in range(7):
    c = fresh(ip); _, opts = post(c, "/api/passkey/open/start")
    codes.append(post(c, "/api/passkey/open", Device().get(opts))[0])
check("five wrong unlocks, then locked out for that address", codes[:5] == [404] * 5 and codes[5] == 429, codes)
c = fresh(ip); _, opts = post(c, "/api/passkey/open/start")
check("even the real device waits during the lock", post(c, "/api/passkey/open", A.get(opts))[0] == 429 and not logged_in(c))
check("another address is not locked", unlock()[0] == 200)
reset()
codes = [post(fresh("10.0.8.8"), "/api/passkey/enroll/start", {"code": "no%d" % i})[0] for i in range(7)]
check("wrong setup codes run into the lock too", codes[:5] == [403] * 5 and codes[5] == 429, codes)
check("and the right code is refused while locked", post(fresh("10.0.8.8"), "/api/passkey/enroll/start", {"code": SETUP})[0] == 429)

print("9. adding a second device needs a login, not the code")
reset(); A = Device(); ca = setup_first(A)
B = Device()
code, opts = post(ca, "/api/passkey/enroll/start", {})
check("logged in: no code needed", code == 200, opts)
code, body = post(fresh("10.0.2.2"), "/api/passkey/enroll", B.create(opts))
check("finishing from a session that is not logged in is refused", code == 403 and len(run("SELECT id FROM owner_keys")) == 1, body)
code, opts = post(ca, "/api/passkey/enroll/start", {})
code, body = post(ca, "/api/passkey/enroll", B.create(opts, label="Phone"))
check("second device added, not first", code == 200 and body == {"first": False} and len(run("SELECT id FROM owner_keys")) == 2, body)
code, opts = post(ca, "/api/passkey/enroll/start", {})
code, body = post(ca, "/api/passkey/enroll", B.create(opts))
check("the same device cannot be added twice", code == 409, body)
cb = fresh("10.0.2.3"); _, opts = post(cb, "/api/passkey/open/start")
check("the new device unlocks", post(cb, "/api/passkey/open", B.get(opts))[0] == 200 and logged_in(cb))
code, body = post(fresh("10.0.2.4"), "/api/passkey/enroll/start", {"code": SETUP})
check("the setup code still cannot add a device from outside", code == 403)
d = ca.get("/api/passkey/devices").get_json()["devices"]
check("Devices page lists both, labels and dates only", [x["label"] for x in d] == ["Tablet", "Phone"] and set(d[0]) == {"id", "label", "since"}, d)
check("Devices page opens when logged in", "DEVICES" in ca.get("/devices").get_data(as_text=True))

print("10. removing devices never locks you out")
code, body = post(ca, "/api/passkey/remove", {"id": b64(B.cred)})
check("one of two can be removed", code == 200 and len(run("SELECT id FROM owner_keys")) == 1, body)
cb = fresh("10.0.2.5"); _, opts = post(cb, "/api/passkey/open/start")
check("the removed device can no longer unlock", post(cb, "/api/passkey/open", B.get(opts))[0] == 404)
code, body = post(ca, "/api/passkey/remove", {"id": b64(A.cred)})
check("the last device cannot be removed", code == 409 and len(run("SELECT id FROM owner_keys")) == 1, body)
check("removing nothing is refused", post(ca, "/api/passkey/remove", {"id": "nope"})[0] == 409)

print("11. two first-time setups cannot both win")
reset()
c1, c2 = fresh("10.0.3.1"), fresh("10.0.3.2")
_, o1 = post(c1, "/api/passkey/enroll/start", {"code": SETUP})
_, o2 = post(c2, "/api/passkey/enroll/start", {"code": SETUP})
D1, D2 = Device(), Device()
r1 = post(c1, "/api/passkey/enroll", D1.create(o1))[0]
r2 = post(c2, "/api/passkey/enroll", D2.create(o2))[0]
check("first wins, second refused, one key", (r1, r2) == (200, 403) and len(run("SELECT id FROM owner_keys")) == 1 and not logged_in(c2), (r1, r2))

print("12. setup not available without a code in Render")
reset()
os.environ["QASALO_PASSCODE"] = ""
code, body = post(fresh("10.0.4.1"), "/api/passkey/enroll/start", {"code": ""})
check("no QASALO_PASSCODE: setup refused, an empty code never matches", code == 503, body)
os.environ["QASALO_PASSCODE"] = SETUP

print("13. when the database is down")
DOWN[0] = True
r = fresh("10.0.5.1").get("/login")
check("login page still opens with a message, no crash", r.status_code == 200 and "not reachable" in r.get_data(as_text=True))
check("unlock answers with a plain 500, not a stack trace", post(fresh("10.0.5.2"), "/api/passkey/open/start")[0] == 500)
DOWN[0] = False
passkeys._ready[0] = False

print("14. the pages' own JavaScript, run in Node with a fake browser")
reset(); A = Device(); setup_first(A)
unlock_html = fresh().get("/login").get_data(as_text=True)
reset()
setup_html = fresh().get("/login").get_data(as_text=True)
devices_html = passkeys.DEVICES_HTML
HARNESS = r"""
const vm = require("vm"), fs = require("fs");
const cfg = JSON.parse(fs.readFileSync(0, "utf8"));
const script = cfg.html.split("<script>")[1].split("</script>")[0];
function el(id) { return { id, value: cfg.values[id] || "", textContent: "", innerHTML: "", disabled: false, className: "", listeners: {}, children: [],
  addEventListener(t, f) { this.listeners[t] = f; }, appendChild(c) { this.children.push(c); }, set type(v) {}, get type() { return ""; } }; }
const ids = new Set(Array.from(cfg.html.matchAll(/id="(\w+)"/g)).map(m => m[1]));
const els = {}; const calls = []; const loc = { href: "" };
const sandbox = {
  document: { getElementById: id => ids.has(id) ? (els[id] || (els[id] = el(id))) : null, createElement: () => el("new") },
  location: loc, atob, btoa, Uint8Array, JSON, String, Promise, Object,
  window: { PublicKeyCredential: cfg.noSupport ? undefined : function () {} },
  navigator: { credentials: cfg.noSupport ? undefined : {
    get: async opts => { calls.push(["get", Array.from(opts.publicKey.challenge), opts.publicKey.rpId, opts.publicKey.userVerification]);
      if (cfg.cancel) { const e = new Error("no"); e.name = "NotAllowedError"; throw e; }
      return { rawId: new Uint8Array([9, 9, 251]).buffer, response: { clientDataJSON: new Uint8Array([1, 2, 255]).buffer, authenticatorData: new Uint8Array([3, 4, 254]).buffer, signature: new Uint8Array([5, 6, 253]).buffer } }; },
    create: async opts => { calls.push(["create", Array.from(opts.publicKey.challenge), Array.from(opts.publicKey.user.id), opts.publicKey.rp.id]);
      return { response: { clientDataJSON: new Uint8Array([1, 2, 255]).buffer, getAuthenticatorData: () => new Uint8Array([3, 4, 254]).buffer, getPublicKey: () => new Uint8Array([7, 8, 250]).buffer } }; } } },
  fetch: async (url, o) => { const body = o && o.body ? JSON.parse(o.body) : null; calls.push(["fetch", url, body]);
    const a = cfg.answers[url] || { ok: true, data: {} };
    return { ok: a.ok, json: async () => a.data }; },
};
sandbox.window.location = loc;
vm.createContext(sandbox);
(async () => {
  vm.runInContext(script, sandbox);
  await new Promise(r => setTimeout(r, 20));
  if (cfg.click) { await els[cfg.click].listeners.click(); await new Promise(r => setTimeout(r, 50)); }
  console.log(JSON.stringify({ calls, href: loc.href, err: (els.err || {}).textContent, disabled: (els.go || {}).disabled, list: els.list ? els.list.children.length : 0, html: els.list ? els.list.children.map(c => c.innerHTML).join("|") : "" }));
})();
"""
def node(cfg):
    p = subprocess.run(["node", "-e", HARNESS], input=json.dumps(cfg), capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        print(p.stderr[-600:])
    return json.loads(p.stdout.strip().splitlines()[-1])
OK = {"ok": True, "data": {}}
r = node({"html": unlock_html, "click": "go", "values": {}, "answers": {
    "/api/passkey/open/start": {"ok": True, "data": {"challenge": "AQID", "rpId": "qasalo.onrender.com", "userVerification": "required", "timeout": 1000}}, "/api/passkey/open": OK}})
sent = next(c for c in r["calls"] if c[0] == "fetch" and c[1] == "/api/passkey/open")[2]
check("unlock page: the question is read as bytes 1,2,3 and asked for our site", ["get", [1, 2, 3], "qasalo.onrender.com", "required"] in r["calls"], r["calls"])
check("unlock page: the answer is sent as web-safe base64 of the exact bytes", sent == {"id": b64(bytes([9, 9, 251])), "client": b64(bytes([1, 2, 255])), "auth": b64(bytes([3, 4, 254])), "sig": b64(bytes([5, 6, 253]))}, sent)
check("unlock page: goes home when it works", r["href"] == "/")
r = node({"html": unlock_html, "click": "go", "cancel": True, "values": {}, "answers": {
    "/api/passkey/open/start": {"ok": True, "data": {"challenge": "AQID", "rpId": "x", "userVerification": "required", "timeout": 1}}}})
check("unlock page: cancelling shows a calm message and re-enables the button", "Cancelled" in r["err"] and r["href"] == "" and r["disabled"] is False, r)
r = node({"html": unlock_html, "click": "go", "values": {}, "answers": {"/api/passkey/open/start": {"ok": False, "data": {"message": "Too many attempts. Try again in 10 minutes"}}}})
check("unlock page: a refusal is shown in plain words", "Too many attempts" in r["err"] and r["href"] == "")
r = node({"html": unlock_html, "click": "go", "noSupport": True, "values": {}, "answers": {}})
check("unlock page: a browser without passkeys is told so", "cannot use passkeys" in r["err"] and not any(c[0] == "fetch" for c in r["calls"]))
r = node({"html": setup_html, "click": "go", "values": {"code": "abc", "label": "Tablet"}, "answers": {
    "/api/passkey/enroll/start": {"ok": True, "data": {"challenge": "AQID", "rp": {"id": "qasalo.onrender.com", "name": "QASALO"}, "user": {"id": b64(passkeys.USER), "name": "owner", "displayName": "QASALO owner"},
        "pubKeyCredParams": [], "timeout": 1, "authenticatorSelection": {}, "attestation": "none"}}, "/api/passkey/enroll": {"ok": True, "data": {"first": True}}}})
start = next(c for c in r["calls"] if c[0] == "fetch" and c[1] == "/api/passkey/enroll/start")[2]
fin = next(c for c in r["calls"] if c[0] == "fetch" and c[1] == "/api/passkey/enroll")[2]
check("setup page: sends the typed code, then the key the device made", start == {"code": "abc"} and fin == {"client": b64(bytes([1, 2, 255])), "auth": b64(bytes([3, 4, 254])), "pub": b64(bytes([7, 8, 250])), "label": "Tablet"}, (start, fin))
check("setup page: the user handle is the fixed owner id, and it goes home", ["create", [1, 2, 3], list(passkeys.USER), "qasalo.onrender.com"] in r["calls"] and r["href"] == "/", r["calls"])
r = node({"html": devices_html, "values": {}, "answers": {"/api/passkey/devices": {"ok": True, "data": {"devices": [{"id": "k1", "label": "<img src=x onerror=alert(1)>", "since": "2027-01-01"}]}}}})
check("Devices page: a hostile device name is shown as text, not run", "<img" not in r["html"] and "&lt;img" in r["html"], r["html"])
check("Devices page loads nothing from outside", "src=\"http" not in devices_html and "href=\"http" not in devices_html)

print("15. tidy")
check("no password is checked anywhere in app.py", "compare_digest" not in open("app.py").read() and "PASSCODE" not in open("app.py").read())
check("QASALO_PASSCODE is read only as the setup code", "QASALO_PASSCODE" in open("passkeys.py").read() and "QASALO_PASSCODE" not in open("app.py").read())

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
