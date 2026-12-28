import os
import re
import sys
import json
import hmac
import time
import logging
import secrets
import datetime

from flask import (Flask, send_from_directory, request, jsonify,
                   session, redirect, render_template_string)

import db
import gm
import crm
import csvtools

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
_schema_ready = False


def _init_schema_on_startup():
    """Initialize database schema independently of demo seeding."""
    global _schema_ready
    _schema_ready = False
    if not db.enabled():
        return
    try:
        db.init_db()
        _schema_ready = True
    except Exception:
        app.logger.exception("database schema initialization failed at startup")


_init_schema_on_startup()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=14),
    SEND_FILE_MAX_AGE_DEFAULT=0,  # always revalidate, so updates show without a hard refresh
)

PASSCODE = os.environ.get("QASALO_PASSCODE", "")
OPEN_PATHS = {"/login", "/health"}
WINDOW = 600  # seconds
_fails = {}

DASH_TTL = 15  # seconds: shared cache so many refreshes never hammer Neon
_dash = {"at": 0.0, "data": None}


def client_ip():
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[0].strip() if fwd else request.remote_addr) or "?"


def _recent(key):
    now = time.time()
    _fails[key] = [t for t in _fails.get(key, []) if now - t < WINDOW]
    return _fails[key]


def locked(ip):
    return len(_recent(ip)) >= 5 or len(_recent("*")) >= 20


def record_fail(ip):
    now = time.time()
    _recent(ip).append(now)
    _recent("*").append(now)


LOGIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>QASALO | Log in</title>
<style>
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
    padding: 12px; border-radius: 999px; cursor: pointer;
    background: linear-gradient(135deg, #3b6fe0, #6b4fd8);
  }
  .err { color: #b3261e; font-size: 0.85rem; margin: 0 0 12px; letter-spacing: 0; }
</style>
</head>
<body>
  <form class="card" method="post" action="/login">
    <h1>QASALO</h1>
    <p>Real Estate Intelligence</p>
    {% if error %}<div class="err">{{ error }}</div>{% endif %}
    <input type="password" name="passcode" placeholder="Passcode"
           autocomplete="current-password" autofocus required>
    <button type="submit">Log in</button>
  </form>
</body>
</html>"""


@app.before_request
def guard():
    if request.path in OPEN_PATHS or session.get("ok"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"reply": "Your session expired. Reload the page and log in.",
                        "cards": []}), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if not PASSCODE:
        error = "Login is not configured. Add QASALO_PASSCODE in Render."
    elif request.method == "POST":
        ip = client_ip()
        if locked(ip):
            error = "Too many attempts. Try again in 10 minutes."
        else:
            given = request.form.get("passcode") or ""
            if hmac.compare_digest(given.encode(), PASSCODE.encode()):
                session.clear()
                session["ok"] = True
                session.permanent = True
                return redirect("/")
            record_fail(ip)
            error = "Incorrect passcode."
    return render_template_string(LOGIN_HTML, error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


app.register_blueprint(crm.bp)
csvtools.init_app(app)  # CSV upload, cleaning and download routes


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok"}


def _json(payload, status=200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


@app.route("/api/dashboard")
def dashboard():
    """Home-screen data. state is 'ok', 'empty' or 'unavailable'; never demo figures."""
    now = time.time()
    if _dash["data"] and now - _dash["at"] < DASH_TTL:
        return _json(_dash["data"])

    if not db.enabled():
        return _json({"state": "unavailable", "reason": "Database not connected",
                      "tiles": None, "pipeline": None, "as_of": _utc_now()}, 503)
    if not _schema_ready:
        return _json({"state": "unavailable", "reason": "Database schema unavailable",
                      "tiles": None, "pipeline": None, "as_of": _utc_now()}, 503)
    try:
        s = db.dashboard_summary()
    except Exception:
        app.logger.exception("dashboard query failed")
        return _json({"state": "unavailable", "reason": "Database unreachable",
                      "tiles": None, "pipeline": None, "as_of": _utc_now()}, 503)

    by_stage = s.get("by_stage") or {}
    empty = s["properties_total"] == 0 and s["sellers_total"] == 0
    data = {
        "state": "empty" if empty else "ok",
        "as_of": _utc_now(),
        "tiles": {
            "research": {
                "value": s["properties_total"],
                "researched_stage": s["researched"],
            },
            "seller_relations": {
                "value": s["recent_responses"],
                "window_days": 7,
                "open_tasks": s["open_tasks"],
                "overdue_tasks": s["overdue_tasks"],
            },
            "contracts": {
                "value": s["under_contract"],
                "awaiting_confirmation": s["awaiting_confirmation"],
            },
        },
        "pipeline": [{"label": st, "count": int(by_stage.get(st, 0))}
                     for st in crm.STAGES],
    }
    _dash["at"], _dash["data"] = now, data
    return _json(data)

@app.after_request
def drop_dashboard_cache(resp):
    # A confirmed or cancelled change, or a new Confirm card, alters the tile numbers.
    if request.method == "POST" and request.path in ("/api/confirm", "/api/chat"):
        _dash["data"] = None
    return resp
@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    clean = []
    for m in (data.get("messages") or [])[-6:]:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            clean.append({"role": m["role"], "content": m["content"][:800]})
    if not clean or clean[-1]["role"] != "user":
        return jsonify({"reply": "Please type a question.", "cards": []}), 400
    reply, cards = gm.answer(clean)
    return jsonify({"reply": reply, "cards": cards})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
