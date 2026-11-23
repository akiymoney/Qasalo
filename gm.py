import os
import json
import datetime
import requests

import db
import seed
from sample_data import PROPERTIES, SELLERS

API_KEY = os.environ.get("GROQ_API_KEY", "")
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
BASE_URL = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
DAILY_LIMIT = int(os.environ.get("GM_DAILY_LIMIT", "300"))
_usage = {"day": None, "count": 0}

STAGES = ["Researched", "Contacted", "Negotiating", "Under Contract", "Listed", "Sold"]
SELLER_BY_ID = {s["id"]: s for s in SELLERS}

INSTRUCTIONS = (
    "You are Qalo, the General Manager of QASALO, a land-acquisition company. Your "
    "role is records librarian. The user is the owner and CEO, your principal. "
    "Answer only from tool results and never invent records. The data is fictional "
    "sample data for now; say so if asked. "
    "You are read-only: you cannot send mail, make offers, edit records or sign "
    "contracts. If asked to do those, say it needs the owner's approval and is not "
    "built yet. If a field is not stored, say it is not stored. "
    "When the owner asks for a phone number, email or mailing address, call "
    "show_contacts. The system then displays contact cards under your reply. "
    "Never write phone numbers, emails or street addresses yourself; just say the "
    "contact card is shown below. "
    "'New sellers' means sellers added in the last 7 days (use added_since). "
    "Be brief. Answer exactly once. Never repeat yourself or add filler. "
    "Never use tables or markdown; use short plain lines, one record per line. "
    "If a question is ambiguous, state your interpretation in one sentence. "
    "Today is {date}. Pipeline stages: " + ", ".join(STAGES) + "."
)


# ---------- Tools (plain Python and SQL do the work) ----------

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
        for r in db.query("SELECT owner_id FROM properties WHERE id = %s", (property_id,)):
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
            "name": r["name"],
            "phone": r["phone"],
            "email": r["email"],
            "mailing_address": r["mailing_address"],
            "properties": r["properties"],
        })
    return {"cards_shown": len(rows),
            "sellers": [{"id": r["id"], "name": r["name"]} for r in rows]}


TOOL_FUNCS = {
    "search_properties": search_properties,
    "search_sellers": search_sellers,
    "pipeline_summary": pipeline_summary,
    "show_contacts": show_contacts,
}

TOOLS = [
    {"type": "function", "function": {
        "name": "search_properties",
        "description": "Find sample properties. Returns total_matches and up to 15 rows.",
        "parameters": {"type": "object", "properties": {
            "county": {"type": "string"},
            "state": {"type": "string", "description": "2-letter code"},
            "status": {"type": "string", "enum": STAGES},
            "min_acres": {"type": "number"},
            "max_acres": {"type": "number"}}}}},
    {"type": "function", "function": {
        "name": "search_sellers",
        "description": "Find sellers. Dates are YYYY-MM-DD. added_since finds sellers "
                       "added to the system on or after that date.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string"},
            "responded": {"type": "boolean"},
            "responded_since": {"type": "string"},
            "added_since": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "pipeline_summary",
        "description": "Count of properties in each pipeline stage.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "show_contacts",
        "description": "Display contact cards (phone, email, mailing address) for sellers. "
                       "Use seller ids, a name, or a property id. Max 5 cards.",
        "parameters": {"type": "object", "properties": {
            "seller_ids": {"type": "array", "items": {"type": "string"}},
            "name": {"type": "string"},
            "property_id": {"type": "string"}}}}},
]


def run_tool(name, args, ctx):
    func = TOOL_FUNCS.get(name)
    if not func:
        return {"error": "unknown tool"}
    try:
        return func(ctx, **args)
    except Exception as exc:
        return {"error": str(exc)[:200]}


# ---------- Model adapter + tool loop ----------

def answer(history):
    """Returns (reply_text, contact_cards)."""
    if not API_KEY:
        return "Qalo isn't connected yet: GROQ_API_KEY is missing in Render.", []

    today = datetime.date.today().isoformat()
    if _usage["day"] != today:
        _usage["day"], _usage["count"] = today, 0
    if _usage["count"] >= DAILY_LIMIT:
        return "The daily chat limit was reached. It resets tomorrow.", []
    _usage["count"] += 1

    try:
        seed.ensure_seeded()
    except Exception as exc:
        return "The database isn't reachable: %s" % str(exc)[:160], []

    ctx = {"cards": []}
    msgs = [{"role": "system", "content": INSTRUCTIONS.format(date=today)}] + history

    for _ in range(4):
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
            return text, ctx["cards"]

        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            result = run_tool(c["function"]["name"], args, ctx)
            msgs.append({"role": "tool", "tool_call_id": c["id"],
                         "content": json.dumps(result, default=str)})

    return "That took too many steps. Try a simpler question.", ctx["cards"]
