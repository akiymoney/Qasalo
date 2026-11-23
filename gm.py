import os
import json
import datetime
import requests

import db
import seed
import crm
from crm import STAGES
from sample_data import PROPERTIES, SELLERS

API_KEY = os.environ.get("GROQ_API_KEY", "")
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
BASE_URL = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
DAILY_LIMIT = int(os.environ.get("GM_DAILY_LIMIT", "300"))
_usage = {"day": None, "count": 0}

SELLER_BY_ID = {s["id"]: s for s in SELLERS}

INSTRUCTIONS = (
    "You are Qalo, the General Manager of QASALO, a land-acquisition company. Your "
    "role is records librarian and CRM assistant. The user is the owner and CEO, your "
    "principal. Answer only from tool results and never invent records. The data is "
    "fictional sample data for now; say so if asked. "
    "You cannot change records directly. To add or change data, call the write tools "
    "(add_seller, update_seller, update_property, record_note, create_task). They only "
    "PREPARE changes: the system then shows the owner a Confirm card, and nothing is "
    "saved until the owner taps Confirm. After preparing, say briefly what you prepared "
    "and that it awaits confirmation. Never say a change is saved. If a seller owns "
    "several properties and the property is unclear, ask which one. Use search_sellers "
    "first if unsure which seller is meant, then pass seller_id. Convert dates like "
    "'Friday' to YYYY-MM-DD using today's date. Use get_history to recall past notes "
    "and tasks. "
    "You cannot send mail, make calls, make offers, sign contracts or take payments; "
    "say those need the owner's approval and are not built yet. If a field is not "
    "stored, say it is not stored. "
    "When the owner asks for a phone number, email or mailing address, call "
    "show_contacts. The system then displays contact cards under your reply. Never "
    "write phone numbers, emails or street addresses yourself; say the contact card is "
    "shown below. "
    "'New sellers' means sellers added in the last 7 days (use added_since). "
    "Be brief. Answer exactly once. Never repeat yourself or add filler. Never use "
    "tables or markdown; use short plain lines, one record per line. If a question is "
    "ambiguous, state your interpretation in one sentence. "
    "Today is {today}. Pipeline stages: " + ", ".join(STAGES) + "."
)


# ---------- Read tools (plain Python and SQL do the work) ----------

def search_properties(ctx, county=None, state=None, status=None,
                      min_acres=None, max_acres=None):
    if db.enabled():
        where, params = [], []
        if county:
            where.append("LOWER(p.county) = %s")
            params.append(county.lower().replace(" county", "").strip())
        if state:
            where.append("LOWER(p.state) = %s")
            params.append(state.lower())
        if status:
            where.append("LOWER(p.status) = %s")
            params.append(status.lower())
        if min_acres is not None:
            where.append("p.acres >= %s")
            params.append(float(min_acres))
        if max_acres is not None:
            where.append("p.acres <= %s")
            params.append(float(max_acres))
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        total = db.query("SELECT COUNT(*) AS n FROM properties p" + clause, params)[0]["n"]
        rows = db.query(
            "SELECT p.id, p.apn, p.county, p.state, p.acres, p.status, p.asking, "
            "p.updated, p.owner_id, s.name AS owner_name "
            "FROM properties p LEFT JOIN sellers s ON s.id = p.owner_id"
            + clause + " ORDER BY p.id LIMIT 15",
            params,
        )
        return {"total_matches": total, "rows": rows}

    rows = PROPERTIES
    if county:
        c = county.lower().replace(" county", "").strip()
        rows = [p for p in rows if p["county"].lower() == c]
    if state:
        rows = [p for p in rows if p["state"].lower() == state.lower()]
    if status:
        rows = [p for p in rows if p["status"].lower() == status.lower()]
    if min_acres is not None:
        rows = [p for p in rows if p["acres"] >= float(min_acres)]
    if max_acres is not None:
        rows = [p for p in rows if p["acres"] <= float(max_acres)]
    out = [dict(p, owner_name=SELLER_BY_ID[p["owner"]]["name"]) for p in rows[:15]]
    return {"total_matches": len(rows), "rows": out}


def search_sellers(ctx, name=None, responded=None, responded_since=None,
                   added_since=None):
    if db.enabled():
        where, params = [], []
        if name:
            where.append("s.name ILIKE %s")
            params.append("%" + name + "%")
        if responded is not None:
            where.append("s.responded = %s")
            params.append(bool(responded))
        if responded_since:
            where.append("s.last_response >= %s::date")
            params.append(responded_since)
        if added_since:
            where.append("s.added >= %s::date")
            params.append(added_since)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        total = db.query("SELECT COUNT(*) AS n FROM sellers s" + clause, params)[0]["n"]
        rows = db.query(
            "SELECT s.id, s.name, s.added, s.responded, s.last_response, s.note, "
            "COALESCE(array_agg(p.id) FILTER (WHERE p.id IS NOT NULL), '{}') AS properties "
            "FROM sellers s LEFT JOIN properties p ON p.owner_id = s.id"
            + clause + " GROUP BY s.id ORDER BY s.id LIMIT 15",
            params,
        )
        return {"total_matches": total, "rows": rows}

    rows = SELLERS
    if name:
        rows = [s for s in rows if name.lower() in s["name"].lower()]
    if responded is not None:
        rows = [s for s in rows if s["responded"] == bool(responded)]
    if responded_since:
        rows = [s for s in rows if s["last_response"] and s["last_response"] >= responded_since]
    out = []
    for s in rows[:15]:
        owned = [p["id"] for p in PROPERTIES if p["owner"] == s["id"]]
        out.append(dict(s, properties=owned))
    return {"total_matches": len(rows), "rows": out}


def pipeline_summary(ctx):
    counts = {st: 0 for st in STAGES}
    if db.enabled():
        for r in db.query("SELECT status, COUNT(*) AS n FROM properties GROUP BY status"):
            counts[r["status"]] = r["n"]
        total = sum(counts.values())
    else:
        for p in PROPERTIES:
            counts[p["status"]] += 1
        total = len(PROPERTIES)
    return {"total_properties": total, "by_stage": counts}


def show_contacts(ctx, seller_ids=None, name=None, property_id=None):
    """Queues contact cards. The model never sees phone, email or address."""
    if not db.enabled():
        return {"error": "Contact details need the database, which is not connected."}
    ids = list(seller_ids or [])
    if property_id:
        for r in db.query("SELECT owner_id FROM properties WHERE id = %s", (property_id.upper(),)):
            if r["owner_id"]:
                ids.append(r["owner_id"])
    if name:
        for r in db.query("SELECT id FROM sellers WHERE name ILIKE %s", ("%" + name + "%",)):
            ids.append(r["id"])
    ids = list(dict.fromkeys(ids))[:5]
    if not ids:
        return {"cards_shown": 0, "note": "No matching seller found."}
    rows = db.query(
        "SELECT s.id, s.name, s.phone, s.email, s.mailing_address, "
        "COALESCE(array_agg(p.id) FILTER (WHERE p.id IS NOT NULL), '{}') AS properties "
        "FROM sellers s LEFT JOIN properties p ON p.owner_id = s.id "
        "WHERE s.id = ANY(%s) GROUP BY s.id ORDER BY s.id",
        (ids,),
    )
    for r in rows:
        ctx["cards"].append({
            "type": "contact",
            "name": r["name"],
            "phone": r["phone"],
            "email": r["email"],
            "mailing_address": r["mailing_address"],
            "properties": r["properties"],
        })
    return {"cards_shown": len(rows),
            "sellers": [{"id": r["id"], "name": r["name"]} for r in rows]}


def get_history(ctx, seller_id=None, seller_name=None, property_id=None):
    if not db.enabled():
        return {"error": "The database is not connected."}
    sid = None
    if seller_id or seller_name:
        s, err = crm.resolve_seller(seller_id, seller_name)
        if err:
            return {"error": err}
        sid = s["id"]
    if not sid and not property_id:
        return {"error": "Specify a seller or property."}
    wa, wt, params = [], [], []
    if sid:
        wa.append("a.seller_id = %s")
        wt.append("t.seller_id = %s")
        params.append(sid)
    if property_id:
        wa.append("a.property_id = %s")
        wt.append("t.property_id = %s")
        params.append(property_id.upper())
    notes = db.query(
        "SELECT a.created_at::date AS date, a.kind, a.property_id, a.note FROM activity a "
        "WHERE " + " AND ".join(wa) + " ORDER BY a.id DESC LIMIT 10", params)
    tasks = db.query(
        "SELECT t.title, t.due, t.property_id FROM tasks t "
        "WHERE t.done = FALSE AND " + " AND ".join(wt) + " ORDER BY t.due LIMIT 10", params)
    return {"notes": notes, "open_tasks": tasks}


# ---------- Tool registry ----------

def _tool(name, desc, props, required=None):
    p = {"type": "object", "properties": props}
    if required:
        p["required"] = required
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": p}}


STR = {"type": "string"}
SELLER_REF = {"seller_id": STR, "seller_name": STR}

TOOL_FUNCS = {
    "search_properties": search_properties,
    "search_sellers": search_sellers,
    "pipeline_summary": pipeline_summary,
    "show_contacts": show_contacts,
    "get_history": get_history,
}
for _kind in crm.BUILDERS:
    TOOL_FUNCS[_kind] = (lambda ctx, _k=_kind, **kw: crm.prepare(ctx, _k, **kw))

TOOLS = [
    _tool("search_properties", "Find properties. Returns total_matches and up to 15 rows.",
          {"county": STR, "state": STR, "status": {"type": "string", "enum": STAGES},
           "min_acres": {"type": "number"}, "max_acres": {"type": "number"}}),
    _tool("search_sellers", "Find sellers. Dates are YYYY-MM-DD. added_since = added on or after.",
          {"name": STR, "responded": {"type": "boolean"}, "responded_since": STR,
           "added_since": STR}),
    _tool("pipeline_summary", "Count of properties in each pipeline stage.", {}),
    _tool("show_contacts", "Display contact cards (phone, email, address). Max 5.",
          {"seller_ids": {"type": "array", "items": STR}, "name": STR, "property_id": STR}),
    _tool("get_history", "Past notes and open tasks for a seller and/or property.",
          dict(SELLER_REF, property_id=STR)),
    _tool("add_seller", "PREPARE adding a new seller (owner must confirm).",
          {"name": STR, "phone": STR, "email": STR, "mailing_address": STR, "note": STR},
          ["name"]),
    _tool("update_seller", "PREPARE changing a seller's phone, email, address or note.",
          dict(SELLER_REF, phone=STR, email=STR, mailing_address=STR, note=STR)),
    _tool("update_property", "PREPARE changing a property's status or asking price.",
          {"property_id": STR, "status": {"type": "string", "enum": STAGES},
           "asking": {"type": "number"}}, ["property_id"]),
    _tool("record_note", "PREPARE recording a call, email, visit or note.",
          dict(SELLER_REF, property_id=STR, note=STR,
               kind={"type": "string", "enum": crm.KINDS}), ["note"]),
    _tool("create_task", "PREPARE a follow-up task. due is YYYY-MM-DD.",
          dict(SELLER_REF, property_id=STR, title=STR, due=STR), ["title"]),
]


def run_tool(name, args, ctx):
    func = TOOL_FUNCS.get(name)
    if not func:
        return {"error": "unknown tool"}
    try:
        return func(ctx, **args)
    except TypeError:
        return {"error": "invalid arguments"}
    except Exception as exc:
        return {"error": str(exc)[:200]}


# ---------- Model adapter + tool loop ----------

def _finish(text, ctx):
    cards = list(ctx["cards"])
    if ctx["pending"]:
        try:
            cards.append(crm.store_pending(ctx["pending"]))
        except Exception as exc:
            text += " (I couldn't prepare the confirmation: %s)" % str(exc)[:120]
    return text, cards


def answer(history):
    """Returns (reply_text, cards)."""
    if not API_KEY:
        return "Qalo isn't connected yet: GROQ_API_KEY is missing in Render.", []

    now = datetime.date.today()
    day = now.isoformat()
    if _usage["day"] != day:
        _usage["day"], _usage["count"] = day, 0
    if _usage["count"] >= DAILY_LIMIT:
        return "The daily chat limit was reached. It resets tomorrow.", []
    _usage["count"] += 1

    try:
        seed.ensure_seeded()
    except Exception as exc:
        return "The database isn't reachable: %s" % str(exc)[:160], []

    ctx = {"cards": [], "pending": []}
    today = now.strftime("%A %Y-%m-%d")
    msgs = [{"role": "system", "content": INSTRUCTIONS.format(today=today)}] + history

    for _ in range(5):
        payload = {
            "model": MODEL,
            "messages": msgs,
            "tools": TOOLS,
            "tool_choice": "auto",
            "max_completion_tokens": 700,
            "temperature": 0.1,
        }
        if "gpt-oss" in MODEL:
            payload["reasoning_effort"] = "low"
        try:
            r = requests.post(
                BASE_URL + "/chat/completions",
                headers={"Authorization": "Bearer " + API_KEY},
                json=payload,
                timeout=40,
            )
        except requests.RequestException:
            return "I couldn't reach the AI service. Try again in a moment.", []
        if r.status_code == 429:
            return "The free AI limit was reached. Wait a minute and try again.", []
        if r.status_code != 200:
            return "The AI service returned an error (%d): %s" % (r.status_code, r.text[:200]), []

        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls")
        if not calls:
            text = (msg.get("content") or "").strip() or "I don't have an answer for that."
            return _finish(text, ctx)

        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            result = run_tool(c["function"]["name"], args, ctx)
            msgs.append({"role": "tool", "tool_call_id": c["id"],
                         "content": json.dumps(result, default=str)})

    return _finish("That took too many steps. Try a simpler request.", ctx)
