"""QASALO owner login: a passkey (WebAuthn), opened with the lock the tablet or phone already has.

There is no password to guess, lose or steal. The device makes a key pair; the secret half never leaves it, and
neither face, fingerprint nor screen lock is ever sent. Here we keep only the public half and check a signature with it.
On a computer the browser itself shows a QR code and the phone answers it, so this server needs nothing extra.

QASALO_PASSCODE is no longer a login. It is the setup code that lets the FIRST device be added, and only while no device
exists. After that, a new device can be added only from inside a logged-in session (the /devices page).
The keys live in one table of their own, made on first use. Nothing here is ever printed to the log.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import threading
import time

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

import db

RP = "qasalo.onrender.com"  # keys belong to this name and work nowhere else; a new web address means adding devices again
ORIGINS = ("https://qasalo.onrender.com",)
WAIT = 300                  # seconds a question to a device stays good
MOST_WAITING = 50           # questions kept at once; the oldest goes first
TRIES = 40                  # questions per internet address and hour
WINDOW = 600                # seconds
USER = b"qasalo-owner"      # one owner: every key belongs to the same user

TABLE = ("CREATE TABLE IF NOT EXISTS owner_keys (id text PRIMARY KEY, pub text NOT NULL, "
         "uses bigint NOT NULL DEFAULT 0, label text NOT NULL DEFAULT '', made timestamptz NOT NULL DEFAULT now())")
_lock = threading.Lock()
_ready = [False]
_asked = {}   # question -> what it was for. In memory only, each good once
_tries = {}
_fails = {}
AGAIN = "That took too long. Try again"


class No(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


def _setup_code():
    return os.environ.get("QASALO_PASSCODE", "")


def _table():
    if not _ready[0]:
        db.execute(TABLE)
        _ready[0] = True


def count():
    _table()
    return int(db.query("SELECT COUNT(*) AS n FROM owner_keys")[0]["n"])


# ---------- slowing down guessers ----------

def _recent(store, key, span):
    now = time.time()
    store[key] = [t for t in store.get(key, []) if now - t < span]
    return store[key]


def locked(ip):
    """Too many wrong setup codes or failed unlocks from one address, or from everywhere."""
    with _lock:
        return len(_recent(_fails, ip, WINDOW)) >= 5 or len(_recent(_fails, "*", WINDOW)) >= 20


def record_fail(ip):
    with _lock:
        now = time.time()
        _recent(_fails, ip, WINDOW).append(now)
        _recent(_fails, "*", WINDOW).append(now)


def _bad(ip, status, msg):
    """A failed unlock or setup code: remember it, so guessing runs into the lock."""
    record_fail(ip)
    return No(status, msg)


def _calm(ip):
    with _lock:
        if len(_tries) > 500:
            for k in [k for k, v in _tries.items() if not v or time.time() - v[-1] > 3600]:
                del _tries[k]
        got = _recent(_tries, ip, 3600)
        if len(got) >= TRIES:
            raise No(429, "That was a lot of tries. Wait an hour")
        got.append(time.time())


# ---------- the small questions we ask a device ----------

def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _raw(v, most=2048):
    if not isinstance(v, str) or not 0 < len(v) <= most * 2 or not re.fullmatch(r"[A-Za-z0-9_-]+", v):
        raise No(400, "That could not be read")
    try:
        return base64.urlsafe_b64decode(v + "=" * (-len(v) % 4))
    except ValueError:
        raise No(400, "That could not be read")


def _ask(**what):
    q, now = b64(secrets.token_bytes(32)), time.monotonic()
    with _lock:
        for k in [k for k, v in _asked.items() if v["till"] < now]:
            del _asked[k]
        while len(_asked) >= MOST_WAITING:
            del _asked[next(iter(_asked))]
        _asked[q] = dict(what, till=now + WAIT)
    return q


def _client(d, kind):
    """What the device says it answered: our question, asked by our page, and only once."""
    raw = _raw(d.get("client"))
    try:
        said = json.loads(raw)
        q = said["challenge"]
        fine = (said["type"] == {"enroll": "webauthn.create", "open": "webauthn.get"}[kind]
                and said["origin"] in ORIGINS and not said.get("crossOrigin"))
    except (ValueError, KeyError, TypeError):
        raise No(400, "That could not be read")
    with _lock:
        was = _asked.pop(q, None) if isinstance(q, str) else None
    if not was or was["till"] < time.monotonic() or was["kind"] != kind:
        raise No(400, AGAIN)
    if not fine:
        raise No(400, "That came from another page")
    return raw, was


def _auth(v):
    """The device's own statement: which site, and that its owner unlocked it just now."""
    a = _raw(v)
    if len(a) < 37 or not hmac.compare_digest(a[:32], hashlib.sha256(RP.encode()).digest()):
        raise No(400, "That key belongs to another site")
    if a[32] & 5 != 5:  # 1 = someone touched it, 4 = and unlocked it
        raise No(400, "The device was not unlocked")
    return a, struct.unpack(">I", a[33:37])[0]


def _key(der):
    try:
        k = serialization.load_der_public_key(der)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        k = None
    if isinstance(k, ec.EllipticCurvePublicKey) and k.curve.name == "secp256r1" or isinstance(k, rsa.RSAPublicKey) and 2048 <= k.key_size <= 4096:
        return k
    raise No(400, "This device's key could not be read")


# ---------- unlocking ----------

def open_start(ip):
    _calm(ip)
    if count() == 0:
        raise No(404, "No device is set up yet")
    return {"challenge": _ask(kind="open"), "rpId": RP, "userVerification": "required", "timeout": WAIT * 1000}


def open_finish(d, ip):
    """True when the signature is from a device we know. Raises No otherwise."""
    _calm(ip)
    if locked(ip):
        raise No(429, "Too many attempts. Try again in 10 minutes")
    raw, _ = _client(d, "open")
    a, uses = _auth(d.get("auth"))
    key, sig = b64(_raw(d.get("id"))), _raw(d.get("sig"))
    _table()
    m = db.query("SELECT pub, uses FROM owner_keys WHERE id = %s", (key,))
    if not m:
        raise _bad(ip, 404, "This device is not set up here")
    k, said = _key(_raw(m[0]["pub"])), a + hashlib.sha256(raw).digest()
    try:
        if isinstance(k, rsa.RSAPublicKey):
            k.verify(sig, said, padding.PKCS1v15(), hashes.SHA256())
        else:
            k.verify(sig, said, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise _bad(ip, 403, "That did not open. Try again")
    if (uses or m[0]["uses"]) and uses <= m[0]["uses"]:  # a key that counts must count up; most devices never count
        raise _bad(ip, 403, "That did not open. Try again")
    if uses:
        db.execute("UPDATE owner_keys SET uses = %s WHERE id = %s", (uses, key))
    return True


# ---------- adding a device ----------

def enroll_start(d, via_session, ip):
    """Allowed from a logged-in session, or with the setup code while no device exists at all."""
    _calm(ip)
    setup = False
    if not via_session:
        if locked(ip):
            raise No(429, "Too many attempts. Try again in 10 minutes")
        code, mine = str(d.get("code") or ""), _setup_code()
        if count() != 0:
            raise No(403, "Log in first, then add devices from the Devices page")
        if not mine:
            raise No(503, "Setup is not available. Add QASALO_PASSCODE in Render")
        if not hmac.compare_digest(code.encode(), mine.encode()):
            raise _bad(ip, 403, "That setup code is not right")
        setup = True
    return {"challenge": _ask(kind="enroll", setup=setup), "rp": {"id": RP, "name": "QASALO"},
            "user": {"id": b64(USER), "name": "owner", "displayName": "QASALO owner"},
            "pubKeyCredParams": [{"type": "public-key", "alg": -7}, {"type": "public-key", "alg": -257}],
            "timeout": WAIT * 1000,
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"},
            "attestation": "none"}


def enroll_finish(d, via_session, ip):
    """Stores the new device's public key. Returns {"first": True} when it is the very first device."""
    _calm(ip)
    _, was = _client(d, "enroll")
    if not was["setup"] and not via_session:
        raise No(403, "Log in first, then add devices from the Devices page")
    a, uses = _auth(d.get("auth"))
    if not a[32] & 64 or len(a) < 55:
        raise No(400, "That could not be read")
    size = struct.unpack(">H", a[53:55])[0]
    key = a[55:55 + size]
    if not 16 <= size <= 1023 or len(key) != size:
        raise No(400, "That could not be read")
    pub = _raw(d.get("pub"))
    _key(pub)
    label = " ".join(str(d.get("label") or "").split())[:40] or "Device"
    _table()
    if was["setup"]:  # atomic: only while the table is still empty, so two setups cannot both win
        got = db.query("INSERT INTO owner_keys (id, pub, uses, label) SELECT %s, %s, %s, %s "
                       "WHERE NOT EXISTS (SELECT 1 FROM owner_keys) RETURNING id", (b64(key), b64(pub), uses, label))
        if not got:
            raise No(403, "A device is already set up. Log in, then add devices from the Devices page")
        return {"first": True}
    got = db.query("INSERT INTO owner_keys (id, pub, uses, label) VALUES (%s, %s, %s, %s) "
                   "ON CONFLICT DO NOTHING RETURNING id", (b64(key), b64(pub), uses, label))
    if not got:
        raise No(409, "This device is already added")
    return {"first": False}


# ---------- the Devices page ----------

def devices():
    _table()
    return db.query("SELECT id, label, made::date::text AS since FROM owner_keys ORDER BY made, id")


def remove(key_id):
    """Never removes the last device, so the owner cannot lock themselves out by a tap."""
    _table()
    got = db.query("DELETE FROM owner_keys WHERE id = %s AND (SELECT COUNT(*) FROM owner_keys) > 1 RETURNING id",
                   (str(key_id or ""),))
    if not got:
        raise No(409, "Add another device before removing the last one")
    return {}


# ---------- pages ----------

_STYLE = """
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center;
    justify-content: center; padding: 20px;
    font-family: "Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif;
    color: #14204a;
    background: linear-gradient(160deg, #bfe9ff 0%, #c9f2dc 55%, #6fcfb4 100%);
  }
  .card {
    width: 100%; max-width: 380px; padding: 28px 24px; text-align: center;
    background: rgba(255,255,255,0.65); border: 1px solid rgba(255,255,255,0.8);
    border-radius: 22px; box-shadow: 0 8px 28px rgba(20,32,74,0.15);
    -webkit-backdrop-filter: blur(14px); backdrop-filter: blur(14px);
  }
  h1 { margin: 0; font-size: 1.4rem; letter-spacing: 0.28em; }
  p { margin: 4px 0 20px; font-size: 0.8rem; color: #4a5680; letter-spacing: 0.06em; }
  input {
    width: 100%; font: inherit; padding: 12px 16px; border-radius: 999px;
    border: 1px solid rgba(20,32,74,0.2); background: #fff; margin-bottom: 12px;
  }
  button {
    width: 100%; font: inherit; font-weight: 600; color: #fff; border: 0;
    padding: 12px; border-radius: 999px; cursor: pointer; margin-bottom: 10px;
    background: linear-gradient(135deg, #3b6fe0, #6b4fd8);
  }
  button.quiet { background: #fff; color: #14204a; border: 1px solid rgba(20,32,74,0.2); }
  button:disabled { opacity: 0.6; }
  .err { color: #b3261e; font-size: 0.85rem; margin: 0 0 12px; letter-spacing: 0; min-height: 1em; }
  .row { display: flex; gap: 8px; align-items: center; justify-content: space-between; text-align: left;
         padding: 8px 0; border-top: 1px solid rgba(20,32,74,0.12); font-size: 0.9rem; }
  .row button { width: auto; padding: 6px 12px; margin: 0; font-size: 0.8rem; }
  a { color: #3b6fe0; font-size: 0.85rem; }
"""

_JS = """
const b64 = b => btoa(String.fromCharCode.apply(null, new Uint8Array(b))).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
const raw = s => { s = s.replace(/-/g, "+").replace(/_/g, "/"); while (s.length % 4) s += "="; return Uint8Array.from(atob(s), c => c.charCodeAt(0)); };
const say = t => { document.getElementById("err").textContent = t || ""; };
async function post(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  let data = {};
  try { data = await r.json(); } catch (e) { data = { message: "Could not read the answer" }; }
  return { ok: r.ok, data: data };
}
function supported() {
  if (window.PublicKeyCredential && navigator.credentials) return true;
  say("This browser cannot use passkeys. Use Chrome.");
  return false;
}
function why(e) {
  return e && e.name === "NotAllowedError" ? "Cancelled. Tap to try again." : "That did not work. Try again.";
}
async function unlock() {
  if (!supported()) return false;
  const s = await post("/api/passkey/open/start");
  if (!s.ok) { say(s.data.message); return false; }
  let cred;
  try {
    cred = await navigator.credentials.get({ publicKey: { challenge: raw(s.data.challenge), rpId: s.data.rpId,
      userVerification: s.data.userVerification, timeout: s.data.timeout } });
  } catch (e) { say(why(e)); return false; }
  const r = cred.response;
  const f = await post("/api/passkey/open", { id: b64(cred.rawId), client: b64(r.clientDataJSON),
    auth: b64(r.authenticatorData), sig: b64(r.signature) });
  if (!f.ok) { say(f.data.message); return false; }
  return true;
}
async function addDevice(code, label) {
  if (!supported()) return false;
  const s = await post("/api/passkey/enroll/start", { code: code });
  if (!s.ok) { say(s.data.message); return false; }
  const o = s.data;
  let cred;
  try {
    cred = await navigator.credentials.create({ publicKey: { challenge: raw(o.challenge), rp: o.rp,
      user: { id: raw(o.user.id), name: o.user.name, displayName: o.user.displayName },
      pubKeyCredParams: o.pubKeyCredParams, timeout: o.timeout,
      authenticatorSelection: o.authenticatorSelection, attestation: o.attestation } });
  } catch (e) { say(why(e)); return false; }
  const r = cred.response;
  const f = await post("/api/passkey/enroll", { client: b64(r.clientDataJSON), auth: b64(r.getAuthenticatorData()),
    pub: b64(r.getPublicKey()), label: label });
  if (!f.ok) { say(f.data.message); return false; }
  return true;
}
"""

LOGIN_HTML = ("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>QASALO | Log in</title>
<style>""" + _STYLE + """</style>
</head>
<body>
  <div class="card">
    <h1>QASALO</h1>
    <p>Real Estate Intelligence</p>
    <div class="err" id="err">{{ error }}</div>
    {% if mode == "unlock" %}
    <button id="go" type="button">Unlock with passkey</button>
    {% elif mode == "setup" %}
    <p>First time on this device. Enter the setup code, then unlock the device when it asks.</p>
    <input type="password" id="code" placeholder="Setup code" autocomplete="off">
    <input type="text" id="label" placeholder="Name this device (for example Tablet)" maxlength="40">
    <button id="go" type="button">Create passkey</button>
    {% endif %}
  </div>
<script>""" + _JS + """
const go = document.getElementById("go");
if (go) {
  go.addEventListener("click", async () => {
    go.disabled = true; say("");
    const done = document.getElementById("code")
      ? await addDevice(document.getElementById("code").value, document.getElementById("label").value)
      : await unlock();
    if (done) location.href = "/"; else go.disabled = false;
  });
}
</script>
</body>
</html>""")

DEVICES_HTML = ("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>QASALO | Devices</title>
<style>""" + _STYLE + """</style>
</head>
<body>
  <div class="card">
    <h1>DEVICES</h1>
    <p>Devices that can unlock QASALO</p>
    <div class="err" id="err"></div>
    <div id="list"></div>
    <input type="text" id="label" placeholder="Name this device (for example Phone)" maxlength="40">
    <button id="add" type="button">Add this device</button>
    <a href="/">Back to QASALO</a>
  </div>
<script>""" + _JS + """
const esc = t => String(t).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let sure = null;
async function show() {
  const r = await fetch("/api/passkey/devices");
  const d = await r.json();
  const list = document.getElementById("list");
  list.innerHTML = "";
  (d.devices || []).forEach(x => {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = "<span>" + esc(x.label) + "<br><small>added " + esc(x.since) + "</small></span>";
    const b = document.createElement("button");
    b.className = "quiet"; b.type = "button"; b.textContent = "Remove";
    b.addEventListener("click", async () => {
      if (sure !== x.id) { sure = x.id; b.textContent = "Tap again"; return; }
      const f = await post("/api/passkey/remove", { id: x.id });
      sure = null; say(f.ok ? "" : f.data.message); show();
    });
    row.appendChild(b);
    list.appendChild(row);
  });
}
document.getElementById("add").addEventListener("click", async () => {
  say("");
  if (await addDevice("", document.getElementById("label").value)) { document.getElementById("label").value = ""; show(); }
});
show();
</script>
</body>
</html>""")
