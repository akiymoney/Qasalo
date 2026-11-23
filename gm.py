import os
import json
import datetime
import requests

from sample_data import PROPERTIES, SELLERS

API_KEY = os.environ.get("GROQ_API_KEY", "")
MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
BASE_URL = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
DAILY_LIMIT = int(os.environ.get("GM_DAILY_LIMIT", "300"))
_usage = {"day": None, "count": 0}

STAGES = ["Researched", "Contacted", "Negotiating", "Under Contract", "Listed", "Sold"]
SELLER_BY_ID = {s["id"]: s for s in SELLERS}

INSTRUCTIONS = (
    "You are the QASALO General Manager, a records librarian for a land-acquisition "
    "company. The owner is your principal. Answer only from tool results and never "
    "invent records. The data is fictional sample data for now; say so if asked. "
    "You are read-only: you cannot send mail, make offers, edit records or sign "
    "contracts. If asked, say that needs the owner's approval and is not built yet. "
    "Be brief. Never use tables or markdown; use short plain lines, one record per "
    "line. If a question is ambiguous, state your interpretation in one sentence. "
    "Today is {date}. Pipeline stages: " + ", ".join(STAGES) + "."
)


# ---------- Tools (plain Python does the searching and counting) ----------

def search_properties(county=None, state=None, status=None,
                      min_acres=None, max_acres=None):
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


def search_sellers(name=None, responded=None, responded_since=None):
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


def pipeline_summary():
    counts = {st: 0 for st in STAGES}
    for p in PROPERTIES:
        counts[p["status"]] += 1
    return {"total_properties": len(PROPERTIES), "by_stage": counts}


TOOL_FUNCS = {
    "search_properties": search_properties,
    "search_sellers": search_sellers,
    "pipeline_summary": pipeline_summary,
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
        "description": "Find sample sellers and whether they responded. Dates are YYYY-MM-DD.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string"},
            "responded": {"type": "boolean"},
            "responded_since": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "pipeline_summary",
        "description": "Count of properties in each pipeline stage.",
        "parameters": {"type": "object", "properties": {}}}},
]


def run_tool(name, args):
    func = TOOL_FUNCS.get(name)
    if not func:
        return {"error": "unknown tool"}
    try:
        return func(**args)
    except Exception as exc:
        return {"error": str(exc)}


# ---------- Model adapter + tool loop ----------

def answer(history):
    if not API_KEY:
        return "The GM isn't connected yet: GROQ_API_KEY is missing in Render."

    today = datetime.date.today().isoformat()
    if _usage["day"] != today:
        _usage["day"], _usage["count"] = today, 0
    if _usage["count"] >= DAILY_LIMIT:
        return "The daily GM chat limit was reached. It resets tomorrow."
    _usage["count"] += 1

    msgs = [{"role": "system", "content": INSTRUCTIONS.format(date=today)}] + history

    for _ in range(4):
        payload = {
            "model": MODEL,
            "messages": msgs,
            "tools": TOOLS,
            "tool_choice": "auto",
            "max_completion_tokens": 1000,
            "temperature": 0.2,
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
            return "I couldn't reach the AI service. Try again in a moment."
        if r.status_code == 429:
            return "The free AI limit was reached. Wait a minute and try again."
        if r.status_code != 200:
            return "The AI service returned an error (%d): %s" % (r.status_code, r.text[:200])

        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls")
        if not calls:
            return (msg.get("content") or "").strip() or "I don't have an answer for that."

        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            result = run_tool(c["function"]["name"], args)
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result)})

    return "That took too many steps. Try a simpler question."
