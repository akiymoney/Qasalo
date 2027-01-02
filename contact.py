"""QASALO website contact messages: the second public door, next to seller intake (intake.py).

The VA Equity Group website's Contact page posts here. A good message becomes a contact, a note holding the
words they wrote, and a reply task in one transaction, so it is already in QASALO when the owner looks. Like
the seller form, it has no login, so it only ever ADDS rows, accepts only the fields below, and limits how
often anyone can use it. It shares intake's rules for origins, size, robots and the per-address limit.

What a message becomes:
  sellers     name, phone, email, responded = true, relationship_status 'Responded', note 'Website contact form'
  activity    one note holding their own words ("Website contact: ...")
  tasks       "Reply to website message", due today
  audit_log   one row: what was added and the consent that was ticked (phone and email are not copied there)

Phone numbers and emails are stored like any other contact, so Qalo never sees them. The message is the
sender's free text: it is stored as data and never as an instruction.
"""
import json
import time
import logging

from flask import request

import db
import intake

CONSENT_VERSION = "website contact v1"
MESSAGE_MAX = 987        # characters
DAILY_CAP = 233          # messages in any 24 hours, all addresses together

log = logging.getLogger("qasalo.contact")


def clean(body):
    """Returns (values, errors). Nothing is trusted: every field is type-checked, trimmed and limited."""
    e = {}
    v = {}
    v["name"] = intake._check_text(e, "name", body.get("name"), 89, "Name", True)
    v["email"] = intake._check_text(e, "email", body.get("email"), 144, "Email")
    if v["email"] and "email" not in e and not intake._EMAIL.match(v["email"]):
        e["email"] = "That email address does not look right."
    ph = intake._check_text(e, "phone", body.get("phone"), 40, "Phone")
    v["phone"] = ""
    if ph and "phone" not in e:
        v["phone"] = intake._phone(ph) or ""
        if not v["phone"]:
            e["phone"] = "That phone number does not look right."
    if not v["email"] and not v["phone"] and "email" not in e and "phone" not in e:
        e["contact"] = "Give us an email address or a phone number so we can reply."
    m = body.get("message")
    v["message"] = ""
    if not isinstance(m, str):
        e["message"] = "Message is required." if m in (None, "") else "Message is not valid."
    else:
        v["message"] = intake._CONTROL.sub("", m).replace("\r\n", "\n").strip()
        if not v["message"]:
            e["message"] = "Message is required."
        elif len(v["message"]) > MESSAGE_MAX:
            e["message"] = "Message is too long (most %d characters)." % MESSAGE_MAX
    if body.get("consent") is not True:
        e["consent"] = "Please tick the box so we may reply to you."
    return v, e


def save(v):
    """Adds the contact, note, task and audit row in one transaction. Returns the new contact's id."""
    with db.tx() as cur:
        cur.execute("SELECT 1 AS l FROM (SELECT pg_advisory_xact_lock(%s)) x", (intake.LOCK,))
        cur.execute("SELECT COUNT(*) AS n FROM activity WHERE note LIKE 'Website contact:%' "
                    "AND created_at > now() - interval '24 hours'")
        if cur.fetchone()["n"] >= DAILY_CAP:
            raise intake.Refused(503, {"ok": False, "message": "We are receiving a lot of messages right now. "
                                                              "Please try again tomorrow."})
        cur.execute("SELECT COALESCE(MAX(SUBSTRING(id FROM 2)::int), 0) + 1 AS n FROM sellers WHERE id ~ '^S[0-9]+$'")
        sid = "S%02d" % cur.fetchone()["n"]
        cur.execute("INSERT INTO sellers (id, name, phone, email, responded, last_response, note, added, "
                    "relationship_status) VALUES (%s,%s,%s,%s,TRUE,CURRENT_DATE,%s,CURRENT_DATE,'Responded')",
                    (sid, v["name"], v["phone"] or None, v["email"] or None, "Website contact form"))
        cur.execute("INSERT INTO activity (seller_id, kind, note) VALUES (%s,'note',%s)",
                    (sid, "Website contact: %s wrote: %s" % (v["name"], v["message"])))
        cur.execute("INSERT INTO tasks (seller_id, title, due) VALUES (%s,%s,CURRENT_DATE)",
                    (sid, "Reply to website message from %s" % v["name"]))
        info = {"source": "website contact", "seller_id": sid, "consent": CONSENT_VERSION}
        cur.execute("INSERT INTO audit_log (batch, action, target_table, target_id, old_value, new_value, summary) "
                    "VALUES (%s,'web_contact','sellers',%s,NULL,%s::jsonb,%s)",
                    ("web-" + sid, sid, json.dumps(info), "Website contact form added %s" % sid))
    return sid


def handle(ip, now=None):
    now = time.time() if now is None else now
    if request.method == "OPTIONS":
        return intake._reply(200, {})
    origin = request.headers.get("Origin", "")
    if origin and origin not in intake.ORIGINS:
        return intake._reply(403, {"ok": False, "message": "This page may not send that."})
    if (request.content_length or 0) > intake.MAX_BODY:
        return intake._reply(413, {"ok": False, "message": "That is too much to send at once."})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return intake._reply(400, {"ok": False, "message": "That did not look like a form."})
    # A hidden field no person sees, and a form sent faster than a person can fill it: pretend it worked.
    opened = body.get("opened")
    fast = (isinstance(opened, (int, float)) and not isinstance(opened, bool)
            and (now * 1000 - opened) < intake.TOO_FAST * 1000)
    if body.get("website") or fast:
        return intake._reply(200, {"ok": True, "ref": "-"})
    if not intake._rate(ip, now):
        return intake._reply(429, {"ok": False, "message": "Too many submissions from this connection. "
                                                           "Try again later."})
    v, errors = clean(body)
    if errors:
        return intake._reply(400, {"ok": False, "errors": errors, "message": "Please fix the marked fields."})
    try:
        sid = save(v)
    except intake.Refused as r:
        return intake._reply(r.status, r.body)
    except Exception:
        log.exception("website contact could not be saved")
        return intake._reply(503, {"ok": False, "message": "We could not save that just now. "
                                                           "Please try again in a minute."})
    return intake._reply(200, {"ok": True, "ref": sid})


def init_app(app, client_ip):
    @app.route("/api/contact", methods=["POST", "OPTIONS"])
    def api_contact():
        return handle(client_ip())
