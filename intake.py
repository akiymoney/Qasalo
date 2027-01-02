"""QASALO seller intake: the one public door into the CRM.

The VA Equity Group website posts its "Sell your land" form here. A good submission becomes a seller, a property,
a note and a follow-up task in one transaction, so it is already in QASALO when the owner looks. There is no login
on this route, so it is built to do very little: it only ever ADDS rows, never reads or changes existing ones, it
accepts only the fields below, and it limits how often anyone can use it.

What a submission becomes:
  sellers     name, phone, email, responded = true, relationship_status 'Responded'
  properties  apn, county, state, acres, asking, source 'website', qualification_status 'Web lead', stage 'Web lead'
  activity    one note holding the seller's own words (description, history, paperwork)
  tasks       "Review new web lead", due today
  audit_log   one row: what was added and the consent that was ticked (phone and email are not copied there)

Phone numbers and emails are stored like any other seller contact, so Qalo never sees them. The description is
the seller's free text: it is stored as data and never as an instruction.
"""
import re
import json
import time
import threading
import logging

from flask import request, jsonify

import db

ORIGINS = ("https://vaequitygroup.aakiymolabs.workers.dev",)  # the websites allowed to post here
CONSENT_VERSION = "website form v1"
MAX_BODY = 6765          # bytes
DESCRIPTION_MAX = 1597   # characters
PER_IP = 5               # submissions per address per hour
HOUR = 3600
DAILY_CAP = 233          # submissions in any 24 hours, all addresses together
TOO_FAST = 3.0           # seconds: a person cannot fill the form in less
LOCK = 5500              # database advisory lock key that keeps new ids in order

STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
             "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

log = logging.getLogger("qasalo.intake")
_seen = {}
_lock = threading.Lock()


class Refused(Exception):
    def __init__(self, status, body):
        super().__init__(body.get("message", "refused"))
        self.status, self.body = status, body


def _one_line(v, limit):
    if not isinstance(v, str):
        return None
    return re.sub(r"\s+", " ", _CONTROL.sub("", v)).strip()[:limit + 1] if v.strip() else ""


def _check_text(errors, key, v, limit, label, required=False):
    s = _one_line(v, limit) if v is not None else ""
    if s is None:
        errors[key] = "%s is not valid." % label
        return ""
    if len(s) > limit:
        errors[key] = "%s is too long (most %d characters)." % (label, limit)
        return ""
    if required and not s:
        errors[key] = "%s is required." % label
    return s


def _number(v):
    s = str(v).strip().lower().replace(",", "").replace("$", "")
    s = re.sub(r"\s*(acres?|ac)$", "", s).strip()
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None
    return float(s)


def _phone(v):
    digits = re.sub(r"\D", "", v)
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if len(digits) == 10:
        return "(%s) %s-%s" % (digits[:3], digits[3:6], digits[6:])
    if 10 <= len(digits) <= 15:
        return "+" + digits
    return None


def clean(body):
    """Returns (values, errors). Nothing is trusted: every field is type-checked, trimmed and limited."""
    e = {}
    v = {}
    v["name"] = _check_text(e, "name", body.get("name"), 89, "Name", True)
    v["county"] = re.sub(r"(^|\s+)county$", "", _check_text(e, "county", body.get("county"), 55, "County", True),
                         flags=re.I)
    if "county" not in e and not v["county"]:
        e["county"] = "County is required."
    st = _check_text(e, "state", body.get("state"), 2, "State", True).upper()
    if "state" not in e and st not in STATES:
        e["state"] = "Choose a two-letter state."
    v["state"] = st
    v["apn"] = _check_text(e, "apn", body.get("apn"), 89, "Parcel ID")
    raw = body.get("acres")
    v["acres"] = None
    if raw not in (None, ""):
        n = _number(raw) if isinstance(raw, (str, int, float)) and not isinstance(raw, bool) else None
        if n is None or not 0 < n <= 100000:
            e["acres"] = "Size must be a number of acres, more than 0 and at most 100000."
        else:
            v["acres"] = round(n, 4)
    raw = body.get("asking")
    v["asking"] = None
    if raw not in (None, ""):
        n = _number(raw) if isinstance(raw, (str, int, float)) and not isinstance(raw, bool) else None
        if n is None or not 0 < n <= 1000000000:
            e["asking"] = "Asking price must be a dollar amount, more than 0."
        else:
            v["asking"] = int(round(n))
    v["email"] = _check_text(e, "email", body.get("email"), 144, "Email")
    if v["email"] and "email" not in e and not _EMAIL.match(v["email"]):
        e["email"] = "That email address does not look right."
    ph = _check_text(e, "phone", body.get("phone"), 40, "Phone")
    v["phone"] = ""
    if ph and "phone" not in e:
        v["phone"] = _phone(ph) or ""
        if not v["phone"]:
            e["phone"] = "That phone number does not look right."
    if not v["email"] and not v["phone"] and "email" not in e and "phone" not in e:
        e["contact"] = "Give us an email address or a phone number so we can reach you."
    d = body.get("description")
    if d is None or d == "":
        v["description"] = ""
    elif not isinstance(d, str):
        e["description"] = "Description is not valid."
        v["description"] = ""
    else:
        v["description"] = _CONTROL.sub("", d).replace("\r\n", "\n").strip()
        if len(v["description"]) > DESCRIPTION_MAX:
            e["description"] = "Description is too long (most %d characters)." % DESCRIPTION_MAX
    if body.get("consent") is not True:
        e["consent"] = "Please tick the box so we may contact you about your property."
    return v, e


def _rate(ip, now):
    with _lock:
        hits = [t for t in _seen.get(ip, []) if now - t < HOUR]
        if len(hits) >= PER_IP:
            _seen[ip] = hits
            return False
        hits.append(now)
        _seen[ip] = hits
        if len(_seen) > 2584:
            for k in [k for k, ts in _seen.items() if not [t for t in ts if now - t < HOUR]]:
                del _seen[k]
        return True


def save(v):
    """Adds the seller, property, note, task and audit row in one transaction. Returns the property id."""
    with db.tx() as cur:
        cur.execute("SELECT 1 AS l FROM (SELECT pg_advisory_xact_lock(%s)) x", (LOCK,))
        cur.execute("SELECT COUNT(*) AS n FROM activity WHERE note LIKE 'Website form:%' "
                    "AND created_at > now() - interval '24 hours'")
        if cur.fetchone()["n"] >= DAILY_CAP:
            raise Refused(503, {"ok": False, "message": "We are receiving a lot of submissions right now. "
                                                       "Please try again tomorrow."})
        dup = None
        if v["apn"]:
            cur.execute("SELECT id FROM properties WHERE LOWER(apn) = LOWER(%s) AND LOWER(county) = LOWER(%s) "
                        "AND UPPER(state) = %s ORDER BY id LIMIT 1", (v["apn"], v["county"], v["state"]))
            row = cur.fetchone()
            dup = row["id"] if row else None
        cur.execute("SELECT COALESCE(MAX(SUBSTRING(id FROM 2)::int), 0) + 1 AS n FROM sellers WHERE id ~ '^S[0-9]+$'")
        sid = "S%02d" % cur.fetchone()["n"]
        cur.execute("SELECT COALESCE(MAX(SUBSTRING(id FROM 2)::int), 0) + 1 AS n FROM properties WHERE id ~ '^P[0-9]+$'")
        pid = "P%03d" % cur.fetchone()["n"]
        cur.execute("INSERT INTO sellers (id, name, phone, email, responded, last_response, note, added, "
                    "relationship_status) VALUES (%s,%s,%s,%s,TRUE,CURRENT_DATE,%s,CURRENT_DATE,'Responded')",
                    (sid, v["name"], v["phone"] or None, v["email"] or None, "Came in through the website form"))
        cur.execute("INSERT INTO properties (id, apn, county, state, acres, status, owner_id, asking, updated, "
                    "source, qualification_status) VALUES (%s,%s,%s,%s,%s,'Web lead',%s,%s,CURRENT_DATE,'website',"
                    "'Web lead')", (pid, v["apn"] or None, v["county"], v["state"], v["acres"], sid, v["asking"]))
        words = v["description"] or "(nothing written)"
        cur.execute("INSERT INTO activity (seller_id, property_id, kind, note) VALUES (%s,%s,'note',%s)",
                    (sid, pid, "Website form: the seller wrote: " + words))
        title = "Review new web lead: %s, %s County %s" % (v["name"], v["county"], v["state"])
        if dup:
            title += " (same parcel ID as %s: check for a duplicate)" % dup
        cur.execute("INSERT INTO tasks (seller_id, property_id, title, due) VALUES (%s,%s,%s,CURRENT_DATE)",
                    (sid, pid, title))
        info = {"source": "website", "seller_id": sid, "property_id": pid, "county": v["county"],
                "state": v["state"], "apn": v["apn"] or None, "acres": v["acres"], "asking": v["asking"],
                "consent": CONSENT_VERSION, "possible_duplicate_of": dup}
        cur.execute("INSERT INTO audit_log (batch, action, target_table, target_id, old_value, new_value, summary) "
                    "VALUES (%s,'web_intake','properties',%s,NULL,%s::jsonb,%s)",
                    ("web-" + pid, pid, json.dumps(info), "Website form added %s and %s" % (sid, pid)))
    return pid


def _cors(resp):
    origin = request.headers.get("Origin", "")
    if origin in ORIGINS:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Max-Age"] = "600"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _reply(status, body):
    resp = jsonify(body)
    resp.status_code = status
    return _cors(resp)


def handle(ip, now=None):
    now = time.time() if now is None else now
    if request.method == "OPTIONS":
        return _cors(jsonify({}))
    origin = request.headers.get("Origin", "")
    if origin and origin not in ORIGINS:
        return _reply(403, {"ok": False, "message": "This page may not send that."})
    if (request.content_length or 0) > MAX_BODY:
        return _reply(413, {"ok": False, "message": "That is too much to send at once."})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _reply(400, {"ok": False, "message": "That did not look like a form."})
    # A hidden field no person sees, and a form sent faster than a person can fill it: pretend it worked.
    opened = body.get("opened")
    fast = isinstance(opened, (int, float)) and not isinstance(opened, bool) and (now * 1000 - opened) < TOO_FAST * 1000
    if body.get("website") or fast:
        return _reply(200, {"ok": True, "ref": "-"})
    if not _rate(ip, now):
        return _reply(429, {"ok": False, "message": "Too many submissions from this connection. Try again later."})
    v, errors = clean(body)
    if errors:
        return _reply(400, {"ok": False, "errors": errors, "message": "Please fix the marked fields."})
    try:
        pid = save(v)
    except Refused as r:
        return _reply(r.status, r.body)
    except Exception:
        log.exception("website intake could not be saved")
        return _reply(503, {"ok": False, "message": "We could not save that just now. Please try again in a minute."})
    return _reply(200, {"ok": True, "ref": pid})


def init_app(app, client_ip):
    @app.route("/api/intake", methods=["POST", "OPTIONS"])
    def api_intake():
        return handle(client_ip())
