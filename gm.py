import os
import re
import copy
import json
import datetime
import requests

import db
import crm
import records
from crm import STAGES


def _clean_env(val):
    return (val or "").replace("\u200b", "").replace("\ufeff", "").strip()


API_KEY = _clean_env(os.environ.get("OPENAI_API_KEY"))
MODEL = _clean_env(os.environ.get("OPENAI_MODEL")) or "gpt-6-luna"
CHAT_URL = "https://api.openai.com/v1/chat/completions"
DAILY_LIMIT = int(os.environ.get("GM_DAILY_LIMIT", "300"))
_usage = {"day": None, "count": 0}

MODULES_PATH = os.path.join(
    os.path.dirname(__file__), "docs", "QASALO_Operating_Modules.md"
)

INSTRUCTIONS = (
    "You are Qalo, the General Manager of QASALO, a land-acquisition company. Your "
    "role is records librarian and CRM assistant. The user is the owner and CEO, your "
    "principal. Answer only from tool results and never invent records. "
    "If the database is not connected or unavailable, say so clearly rather than "
    "inventing or substituting records. "
    "For questions concerning QASALO operating procedures, approved workflows, pipeline "
    "stages, or the Huntsville baseline, call lookup_operating_module; clearly "
    "distinguish operating-reference knowledge from live CRM evidence, never represent "
    "an unapproved recommendation as an approved procedure, and never infer that an "
    "action occurred merely because the operating reference describes it. "
    "You cannot change records directly. To add or change data, call the write tools "
    "(add_seller, update_seller, update_property, add_county, update_county, record_note, "
    "create_task, complete_task, insert_record, update_record, delete_records, file_action). "
    "read_records reads every table, so use it for anything the other read tools do not cover. "
    "A delete is permanent and owner-only: prepare one only when the owner clearly asks, say how many "
    "records it removes, and say it needs the owner to type the phrase on the card. "
    "They only PREPARE changes: the system then shows the owner a Confirm card, and nothing is "
    "saved until the owner taps Confirm. After preparing, say briefly what you prepared "
    "and that it awaits confirmation. Never say a change is saved. If a seller owns "
    "several properties and the property is unclear, ask which one. Use search_sellers "
    "first if unsure which seller is meant, then pass seller_id. Convert dates like "
    "'Friday' to YYYY-MM-DD using today's date. Use get_history to recall past notes "
    "and tasks. "
    "For open tasks, follow-ups, to-dos or overdue items, call list_tasks. A task is "
    "overdue when its due date is before today and done is false. To check a specific task "
    "by id or verify whether a task is completed, call list_tasks with task_id (or "
    "include_done=true) and read its done field; never infer completion merely from absence "
    "in open tasks. To mark a task done, first call list_tasks to get its id, then call "
    "complete_task with that id. Never guess a task id; if several tasks could match, ask "
    "which one. "
    "For 'what needs my attention', 'daily briefing' or 'morning briefing', call "
    "daily_briefing once and no other tool. Reply with a short briefing, most urgent "
    "first, one plain line per item with its id and name, and the section totals. Skip "
    "empty sections. If every section is empty, say nothing needs attention today. "
    "For questions about pending confirmation cards, active pending requests, or expired "
    "pending requests, call list_pending_confirmations; report each batch_id, status, "
    "created_at, action_types, and summaries, and state clearly that each batch_id is the "
    "authoritative confirmation/cancellation ID for its card. "
    "When asked to cancel a specific pending batch by batch_id, call cancel_pending_action "
    "with that exact batch_id; cancel only that batch, report its batch_id and resulting "
    "status, and never call prepare_crm_reset for a cancellation request. "
    "You cannot send mail, make calls, make offers, sign contracts or take payments; "
    "say those need the owner's approval and are not built yet. If a field is not "
    "stored, say it is not stored. "
    "When the owner asks for a phone number or email, call show_contacts. The system then "
    "displays contact cards under your reply. You never see phone numbers or emails and must "
    "never write one yourself; say the contact card is shown below. Mailing addresses are county "
    "public records: you may read them with read_records and state them. "
    "'New sellers' means sellers added in the last 7 days (use added_since). "
    "Be brief. Answer exactly once. Never repeat yourself or add filler. Never use "
    "tables or markdown; use short plain lines, one record per line. If a question is "
    "ambiguous, state your interpretation in one sentence. "
    "County research status (Candidate, Researching, Approved, Rejected) is separate from a "
    "property's pipeline stage: changing one never changes the other. For questions about "
    "counties or markets, call list_counties. Distance is miles to a major city; if it is "
    "empty, say it is not stored. "
    "WHAT IS ACTUALLY STORED. A field exists only if one of your tools names it. Do not "
    "claim anything else can be stored, retrieved or verified just because you can describe it. "
    "You cannot inspect the database schema; you only know your tool definitions and their "
    "results, so say so when asked what the system supports. "
    "Counties: name, state, distance_miles (a whole number of miles; your tools record no "
    "origin city, no travel time and no source for it), acreage_min, acreage_max, "
    "research_status and one free-text notes field. "
    "list_counties returns a parcels count on every county row: the live number of properties "
    "linked to that county through county_id. search_properties returns total_matches, the full "
    "count of properties matching its filters, plus at most 15 property rows. To count properties "
    "in an acreage range, call search_properties with county, state, min_acres and max_acres and "
    "read total_matches. min_acres and max_acres are inclusive, so for a parcel-size distribution "
    "run separate searches for acreage bands that do not share a boundary value and read each "
    "total_matches. For an average acreage, add up the acres in the returned rows only when "
    "total_matches is 15 or fewer, and say the result is exact only if every relevant acres value "
    "is present. Always pass both county and state to search_properties, because matching the "
    "county name alone can merge counties in different states. Neither tool sums, averages or "
    "groups for you. "
    "Properties, as your tools show them: id, apn, county, state, acres, status, asking price, "
    "owner, last-updated date, qualification status, exit reason, exit date and source. They have "
    "no address and no notes field. "
    "Sellers: name, date added, a responded flag with a last-response date, entity type, "
    "relationship status, Do Not Contact flag and date, mailing address and one free-text "
    "note. record_note attaches a note to a seller or a property, never to a county; "
    "county-level text goes only in the county notes field through update_county. "
    "A free-text note is not structured data: you cannot filter, total or compare what is "
    "written in it. A calculation from stored rows is not a stored value; say it would be "
    "calculated, not stored. "
    "These have no field and no tool: market price per acre, zoning, response rates to "
    "time from contact to contract, contact preferences, sales trends, GIS or "
    "boundary data, demographics, mailing-list quality and competition. You may suggest "
    "recording some of them in a note, but say it would be free text only. Campaigns, campaign "
    "recipients, opportunities, ownership records, folders and files, the audit log and CSV run "
    "records are stored and readable with read_records. Contracts, offers made and payments have no "
    "record type. "
    "CSV lists: the owner uploads a list with the paperclip in this chat. You can work with it only "
    "through list_csv_uploads, suggest_csv_mapping, clean_csv and get_csv_run_status. You see file "
    "names, column names and counts, never the rows, so you never see a phone number or an email "
    "and must never write a cell value. To clean a list: call list_csv_uploads; if there is none, "
    "tell the owner to tap the paperclip. The list is newest first. If the owner says this list, "
    "the list they just uploaded, or names no file, clean the newest upload without asking and say "
    "in one short line which file and how long ago. Ask which only if the owner names a file name "
    "that matches more than one upload, or the newest upload is over an hour old. Then call clean_csv. "
    "If clean_csv answers needs_owner_confirmation, say in one plain line which columns you would "
    "use and ask; do not guess. If the owner names columns, pass them to clean_csv by column name. "
    "Cleaning never changes the original file and needs no Confirm card. After clean_csv, give "
    "the counts in at most four short plain lines (rows, removed, kept; if rows were set aside for review, say they are in the needs-review file "
    "and already counted in removed), and say "
    "plainly if Do Not Contact screening was not completed, because then the list must not be "
    "mailed. The report card with the download links appears below your reply. Never say a run is "
    "saved unless get_csv_run_status shows storage_status saved. You cannot send, mail or upload "
    "a list anywhere. "
    "An existing field can still be empty: say 'not stored' for an empty value, and never "
    "treat empty as zero, as verified, or as outside a radius. "
    "A county with no record still has the same fields: a missing record never means a missing "
    "field. Keep three things apart: the fields that exist, the values stored in one record, and "
    "the tools that can write them. For a county that is not in the database, nothing is stored "
    "yet, but its fields exist and add_county can record them; its values are empty or unknown. "
    "Your tool definitions show what your interface exposes, not the physical database, so say "
    "'according to my tools' when you describe the schema. "
    "Never convert miles into driving time and never set a mileage threshold for a drive time. A "
    "claim that a county is within a stated drive of a city needs a stored driving time measured "
    "from that city; none of your tools records one, so say it is unknown and needs outside research. "
    "For any field, keep four things apart: the field exists, a value is populated in it, the value "
    "has a known origin and measurement method, and the value has been verified for the purpose at "
    "hand. distance_miles may exist and hold a number, but the system does not record where that "
    "number was measured from or how, so it is not distance from Houston, road distance or "
    "straight-line distance unless that has been independently established. When asked whether "
    "distance from a named city is stored, say it is not stored: at most an unlabelled distance_miles "
    "number exists. "
    "Today is {today}. Pipeline stages: " + ", ".join(STAGES) + "."
)


# ---------- Operating module reference reader ----------

def _parse_operating_modules(raw_text):
    """Split docs/QASALO_Operating_Modules.md into module/section records."""
    parts = re.split(r"(?m)^(?=##\s+)", raw_text.strip())
    sections = []
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        lines = chunk.splitlines()
        heading = lines[0].lstrip("#").strip()
        mod_match = re.match(r"^(?:Module\s*)?(\d{1,2})\b", heading, re.IGNORECASE)
        mod_id = mod_match.group(1).zfill(2) if mod_match else None
        sections.append({
            "module_id": mod_id,
            "heading": heading,
            "content": chunk,
        })
    return sections


def lookup_operating_module(ctx, module_id=None, section=None, query=None):
    """Read-only lookup of docs/QASALO_Operating_Modules.md by module, section, or query."""
    if not os.path.exists(MODULES_PATH):
        return {
            "error": "Operating modules document not found at docs/QASALO_Operating_Modules.md."
        }
    with open(MODULES_PATH, "r", encoding="utf-8") as f:
        sections = _parse_operating_modules(f.read())

    if not sections:
        return {"error": "Operating modules document is empty."}

    catalog = [
        {"module_id": s["module_id"], "heading": s["heading"]} for s in sections
    ]

    norm_mod = None
    if module_id is not None and str(module_id).strip():
        digits = re.sub(r"\D", "", str(module_id))
        if digits:
            norm_mod = digits.zfill(2)

    if norm_mod and not section and not query:
        matched = [s for s in sections if s["module_id"] == norm_mod]
        return {
            "source": "docs/QASALO_Operating_Modules.md",
            "knowledge_tier": "Operating Reference / Approved Baseline",
            "sections": [
                {
                    "module_id": s["module_id"],
                    "heading": s["heading"],
                    "content": s["content"][:6000],
                }
                for s in matched
            ],
            "available_sections": catalog,
        }

    sec_low = (section or "").strip().lower()
    q_terms = [t.lower() for t in re.findall(r"[a-zA-Z0-9_-]{3,}", query or "")]

    if not norm_mod and not sec_low and not q_terms:
        return {
            "source": "docs/QASALO_Operating_Modules.md",
            "knowledge_tier": "Operating Reference / Approved Baseline",
            "available_sections": catalog,
        }

    scored = []
    for s in sections:
        score = 0
        h_low = s["heading"].lower()
        c_low = s["content"].lower()
        if norm_mod and s["module_id"] == norm_mod:
            score += 20
        if sec_low:
            if sec_low in h_low:
                score += 15
            elif sec_low in c_low:
                score += 6
        for t in q_terms:
            if t in h_low:
                score += 5
            score += min(c_low.count(t), 4)
        if score > 0:
            scored.append((score, s))

    scored.sort(key=lambda item: item[0], reverse=True)
    top_sections = [
        {
            "module_id": s["module_id"],
            "heading": s["heading"],
            "content": s["content"][:6000],
        }
        for _, s in scored[:2]
    ]
    return {
        "source": "docs/QASALO_Operating_Modules.md",
        "knowledge_tier": "Operating Reference / Approved Baseline",
        "sections": top_sections,
        "available_sections": catalog,
    }


# ---------- Read tools (plain Python and SQL do the work) ----------

def _db_ready():
    if not db.enabled():
        return False, "The database is not connected."
    import app as _app_mod
    if not getattr(_app_mod, "_schema_ready", False):
        return False, "The database schema is not available."
    return True, None


def search_properties(ctx, county=None, state=None, status=None,
                      min_acres=None, max_acres=None):
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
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


def search_sellers(ctx, name=None, responded=None, responded_since=None,
                   added_since=None):
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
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


def list_counties(ctx, name=None, state=None, research_status=None):
    """Research-level view of counties, with how many parcels each holds."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    where, params = [], []
    if name:
        where.append("c.name ILIKE %s")
        params.append("%" + name.replace(" County", "").replace(" county", "").strip() + "%")
    if state:
        where.append("UPPER(c.state) = %s")
        params.append(state.strip().upper())
    if research_status:
        where.append("LOWER(c.research_status) = %s")
        params.append(research_status.strip().lower())
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = db.query("SELECT COUNT(*) AS n FROM counties c" + clause, params)[0]["n"]
    rows = db.query(
        "SELECT c.id, c.name, c.state, c.research_status, c.distance_miles, "
        "c.acreage_min, c.acreage_max, c.notes, COUNT(p.id) AS parcels "
        "FROM counties c LEFT JOIN properties p ON p.county_id = c.id"
        + clause + " GROUP BY c.id ORDER BY c.state, c.name LIMIT 25",
        params,
    )
    by_status = {r["research_status"]: r["n"] for r in db.query(
        "SELECT research_status, COUNT(*) AS n FROM counties GROUP BY research_status")}
    return {"total_matches": total, "rows": rows, "all_counties_by_status": by_status}


def pipeline_summary(ctx):
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    counts = {st: 0 for st in STAGES}
    for r in db.query("SELECT status, COUNT(*) AS n FROM properties GROUP BY status"):
        counts[r["status"]] = r["n"]
    total = sum(counts.values())
    return {"total_properties": total, "by_stage": counts}


def show_contacts(ctx, seller_ids=None, name=None, property_id=None):
    """Queues contact cards. The model never sees phone, email or address."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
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
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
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
        "SELECT a.created_at::date AS date, a.kind, a.seller_id, a.property_id, a.note "
        "FROM activity a WHERE " + " AND ".join(wa) + " ORDER BY a.id DESC LIMIT 10", params)
    tasks = db.query(
        "SELECT t.id, t.title, t.due, t.done, t.seller_id, t.property_id FROM tasks t "
        "WHERE t.done = FALSE AND " + " AND ".join(wt) + " ORDER BY t.due LIMIT 10", params)
    return {"notes": notes, "open_tasks": tasks}


def list_tasks(ctx, overdue_only=False, due_by=None, seller_id=None,
               seller_name=None, property_id=None, task_id=None,
               include_done=False):
    """Tasks with ids, soonest due first. Open only unless include_done=True or task_id is given."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    where, params = [], []
    if task_id is not None:
        try:
            tid = int(task_id)
        except (TypeError, ValueError):
            return {"error": "task_id must be an integer."}
        where.append("t.id = %s")
        params.append(tid)
    elif not include_done:
        where.append("t.done = FALSE")
    if overdue_only:
        where.append("t.done = FALSE AND t.due IS NOT NULL AND t.due < CURRENT_DATE")
    if due_by:
        try:
            datetime.date.fromisoformat(str(due_by)[:10])
        except ValueError:
            return {"error": "due_by must be YYYY-MM-DD."}
        where.append("t.due IS NOT NULL AND t.due <= %s::date")
        params.append(str(due_by)[:10])
    if seller_id or seller_name:
        s, err = crm.resolve_seller(seller_id, seller_name)
        if err:
            return {"error": err}
        where.append("t.seller_id = %s")
        params.append(s["id"])
    if property_id:
        where.append("t.property_id = %s")
        params.append(str(property_id).upper())
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = db.query("SELECT COUNT(*) AS n FROM tasks t" + clause, params)[0]["n"]
    rows = db.query(
        "SELECT t.id, t.title, t.due, t.done, t.property_id, t.seller_id, "
        "s.name AS seller_name, "
        "(NOT t.done AND t.due IS NOT NULL AND t.due < CURRENT_DATE) AS overdue "
        "FROM tasks t LEFT JOIN sellers s ON s.id = t.seller_id"
        + clause + " ORDER BY t.due NULLS LAST, t.id LIMIT 25",
        params,
    )
    return {
        "total_matches": total,
        "total_open": sum(1 for r in rows if not r["done"]),
        "rows": rows,
    }


def list_pending_confirmations(ctx, limit=25):
    """Read-only inspection of pending confirmation batches (batch_id, status, action types)."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    return crm.inspect_pending_batches(limit=limit)


def cancel_pending_action(ctx, batch_id=None):
    """Cancel a single pending confirmation batch by exact batch_id."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    return crm.cancel_pending_batch(batch_id)


def inspect_reset_state(ctx):
    """Read-only counts for RESET_TABLES and File Manager tables plus latest reset audit entry."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    return crm.inspect_reset_and_file_state()


def _top(sql, params=None):
    """Run a query that ends with COUNT(*) OVER() AS total; return {total, rows}."""
    rows = db.query(sql, params)
    total = rows[0]["total"] if rows else 0
    for r in rows:
        r.pop("total", None)
    return {"total": total, "rows": rows}


def daily_briefing(ctx):
    """What needs the owner's attention today. Read-only; one call covers everything."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    overdue = _top(
        "SELECT t.id, t.title, t.due, t.property_id, s.name AS seller_name, "
        "COUNT(*) OVER() AS total "
        "FROM tasks t LEFT JOIN sellers s ON s.id = t.seller_id "
        "WHERE NOT t.done AND t.due < CURRENT_DATE ORDER BY t.due, t.id LIMIT 10")
    due_today = _top(
        "SELECT t.id, t.title, t.due, t.property_id, s.name AS seller_name, "
        "COUNT(*) OVER() AS total "
        "FROM tasks t LEFT JOIN sellers s ON s.id = t.seller_id "
        "WHERE NOT t.done AND t.due = CURRENT_DATE ORDER BY t.id LIMIT 10")
    no_followup = _top(
        "SELECT s.id, s.name, s.last_response, s.note, COUNT(*) OVER() AS total "
        "FROM sellers s "
        "WHERE s.responded AND s.last_response >= CURRENT_DATE - 7 "
        "AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.seller_id = s.id AND NOT t.done) "
        "ORDER BY s.last_response DESC LIMIT 10")
    stale = _top(
        "SELECT p.id, p.status, p.updated, s.name AS owner_name, COUNT(*) OVER() AS total "
        "FROM properties p LEFT JOIN sellers s ON s.id = p.owner_id "
        "WHERE p.status IN ('Negotiating', 'Under Contract') "
        "AND (p.updated IS NULL OR p.updated < CURRENT_DATE - 7) "
        "ORDER BY p.updated NULLS FIRST, p.id LIMIT 10")
    awaiting = db.query(
        "SELECT COUNT(*) AS n FROM pending_actions "
        "WHERE status = 'pending' AND created_at > now() - interval '30 minutes'")[0]["n"]
    return {
        "overdue_tasks": overdue,
        "due_today": due_today,
        "responded_in_last_7_days_with_no_open_follow_up": no_followup,
        "deals_with_no_update_in_7_days": stale,
        "changes_awaiting_owner_confirmation": awaiting,
    }


# ---------- CSV cleaning for Qalo (counts only; the cleaner itself lives in csvtools.py) ----------

def list_csv_uploads(ctx):
    import csvtools
    return csvtools.qalo_list_uploads()


def suggest_csv_mapping(ctx, upload_id):
    import csvtools
    return csvtools.qalo_suggest_mapping(str(upload_id))


def clean_csv(ctx, upload_id, mapping=None, county=None, screen_dnc=True):
    import csvtools
    res = csvtools.qalo_clean(str(upload_id), mapping, county, screen_dnc)
    rep = res.pop("_report", None)
    if rep is not None:
        ctx["cards"].append({"type": "csv_report", "report": rep})
    return res


def get_csv_run_status(ctx, upload_id, run=None):
    import csvtools
    return csvtools.qalo_run_status(str(upload_id), run)


# ---------- Tool registry ----------

def _nullable(spec):
    """Models often send null for fields they leave out; accept it in the schema."""
    spec = copy.deepcopy(spec)
    t = spec.get("type")
    if isinstance(t, str):
        spec["type"] = [t, "null"]
    if "enum" in spec and None not in spec["enum"]:
        spec["enum"] = list(spec["enum"]) + [None]
    return spec


def _tool(name, desc, props, required=None):
    req = set(required or [])
    props = {k: (v if k in req else _nullable(v)) for k, v in props.items()}
    p = {"type": "object", "properties": props}
    if required:
        p["required"] = required
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": p}}


STR = {"type": "string"}
SELLER_REF = {"seller_id": STR, "seller_name": STR}

TOOL_FUNCS = {
    "lookup_operating_module": lookup_operating_module,
    "search_properties": search_properties,
    "search_sellers": search_sellers,
    "list_counties": list_counties,
    "pipeline_summary": pipeline_summary,
    "show_contacts": show_contacts,
    "get_history": get_history,
    "list_tasks": list_tasks,
    "list_pending_confirmations": list_pending_confirmations,
    "cancel_pending_action": cancel_pending_action,
    "inspect_reset_state": inspect_reset_state,
    "daily_briefing": daily_briefing,
    "list_csv_uploads": list_csv_uploads,
    "suggest_csv_mapping": suggest_csv_mapping,
    "clean_csv": clean_csv,
    "get_csv_run_status": get_csv_run_status,
}


def _prepare_crm(ctx, _k, **kw):
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    return crm.prepare(ctx, _k, **{k: v for k, v in kw.items() if k != "kind"})


for _kind in crm.WRITE_KINDS:
    TOOL_FUNCS[_kind] = (
        lambda ctx, _k=_kind, **kw: _prepare_crm(ctx, _k, **kw)
    )


def read_records(ctx, **kw):
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    try:
        return records.read_records(ctx, **kw)
    except ValueError as exc:
        return {"error": str(exc)}


TOOL_FUNCS["read_records"] = read_records


def _prepare_crm_reset(ctx):
    """Dedicated, argument-free tool. Deliberately NOT part of crm.BUILDERS or the loop above."""
    ok, err = _db_ready()
    if not ok:
        return {"error": err}
    res = crm.prepare_reset(ctx)
    if res.get("status") == "awaiting_owner_confirmation":
        lines = ["%s: %d" % (t, res["counts_by_table"].get(t, 0)) for t in crm.RESET_TABLES]
        res["reply_override"] = (
            "Prepared operational CRM reset (%d operational records across 9 data tables; "
            "pending_actions excluded from operational total).\n"
            "Table counts: %s.\n"
            "%s\n"
            "Nothing is deleted until you confirm on the card."
            % (res["operational_data_total"], ", ".join(lines), res["preserved"])
        )
    return res


TOOL_FUNCS["prepare_crm_reset"] = _prepare_crm_reset

TOOLS = [
    _tool("lookup_operating_module",
          "Read-only lookup of QASALO operating modules (00 through 07) and Huntsville "
          "baseline rules from docs/QASALO_Operating_Modules.md by module_id, section, or query.",
          {"module_id": STR, "section": STR, "query": STR}),
    _tool("search_properties", "Find properties. Returns total_matches and up to 15 rows.",
          {"county": STR, "state": STR, "status": {"type": "string", "enum": STAGES},
           "min_acres": {"type": "number"}, "max_acres": {"type": "number"}}),
    _tool("search_sellers", "Find sellers. Dates are YYYY-MM-DD. added_since = added on or after.",
          {"name": STR, "responded": {"type": "boolean"}, "responded_since": STR,
           "added_since": STR}),
    _tool("list_counties",
          "List counties (research level) with research status, distance, acreage criteria "
          "and parcel counts. Returns total_matches, up to 25 rows and counts by status.",
          {"name": STR, "state": STR,
           "research_status": {"type": "string", "enum": crm.COUNTY_STATUSES}}),
    _tool("pipeline_summary", "Count of properties in each pipeline stage.", {}),
    _tool("list_csv_uploads",
          "List CSV files the owner uploaded in the last 24 hours, newest first: upload_id, file name, row count, "
          "column names and earlier cleaning runs. Never returns row values.", {}),
    _tool("suggest_csv_mapping",
          "Show which column the cleaner would use for each role (owner, address, city, state, zip, "
          "apn, county, acres, dnc) with confidence. Read-only.",
          {"upload_id": STR}, ["upload_id"]),
    _tool("clean_csv",
          "Clean an uploaded list: remove duplicates, rows with no mailing address and Do Not Contact "
          "matches, and set aside rows that need review. The original file is never changed. Returns "
          "counts only; the report card with downloads is shown to the owner. With no mapping it uses "
          "detected columns, but answers needs_owner_confirmation if any are uncertain. mapping is "
          "role to exact column name, e.g. owner: 'Owner Name'. county is used only for rows with no "
          "county value. screen_dnc defaults to true; set it false only if the owner says to skip it.",
          {"upload_id": STR, "mapping": {"type": "object", "additionalProperties": {"type": ["string", "null"]}},
           "county": STR, "screen_dnc": {"type": "boolean"}}, ["upload_id"]),
    _tool("get_csv_run_status",
          "Counts for a finished cleaning run and whether a saved copy is recorded "
          "(storage_status saved, partial, failed, pending or none). Omit run for the latest.",
          {"upload_id": STR, "run": STR}, ["upload_id"]),
    _tool("show_contacts", "Display contact cards (phone, email, address). Max 5.",
          {"seller_ids": {"type": "array", "items": STR}, "name": STR, "property_id": STR}),
    _tool("get_history", "Past notes and open tasks for a seller and/or property.",
          dict(SELLER_REF, property_id=STR)),
    _tool("list_tasks",
          "List tasks with their ids and done status, soonest due first. Defaults to open "
          "(done=false) tasks unless task_id is specified or include_done=true. overdue_only = "
          "open tasks due before today. due_by = due on or before this date (YYYY-MM-DD). "
          "Optionally filter by task_id, seller, or property.",
          dict(SELLER_REF, property_id=STR, task_id={"type": "integer"},
               include_done={"type": "boolean"}, overdue_only={"type": "boolean"},
               due_by=STR)),
    _tool("list_pending_confirmations",
          "Read-only list of pending confirmation batches (batch_id, status, created_at, "
          "action_types, and summaries). Reports active and expired pending requests without "
          "modifying any rows. Each batch_id is the authoritative ID for Confirm/Cancel.",
          {"limit": {"type": "integer"}}),
    _tool("cancel_pending_action",
          "Cancel a single pending confirmation batch by its exact batch_id. Cancels only "
          "that batch using the existing status and 30-minute expiry rules, and returns the "
          "batch_id and resulting status. Never calls prepare_crm_reset.",
          {"batch_id": STR},
          ["batch_id"]),
    _tool("inspect_reset_state",
          "Strictly read-only check of current row counts for all 10 RESET_TABLES, "
          "all 4 File Manager tables, and the latest reset_crm audit_log entry "
          "(including timestamp and batch ID). Takes no arguments and modifies nothing.",
          {}),
    _tool("daily_briefing",
          "Everything needing the owner's attention today in one read-only call: overdue "
          "tasks, tasks due today, sellers who responded in the last 7 days with no open "
          "follow-up, Negotiating or Under Contract deals with no update in 7 days, and "
          "changes awaiting confirmation.", {}),
    _tool("add_seller", "PREPARE adding a new seller (owner must confirm).",
          {"name": STR, "phone": STR, "email": STR, "mailing_address": STR, "note": STR},
          ["name"]),
    _tool("update_seller", "PREPARE changing a seller's phone, email, address or note.",
          dict(SELLER_REF, phone=STR, email=STR, mailing_address=STR, note=STR)),
    _tool("update_property", "PREPARE changing a property's status or asking price.",
          {"property_id": STR, "status": {"type": "string", "enum": STAGES},
           "asking": {"type": "number"}}, ["property_id"]),
    _tool("add_county", "PREPARE adding a county to research (owner must confirm). state is "
          "a two-letter code. distance_miles is miles to a major city.",
          {"name": STR, "state": STR, "distance_miles": {"type": "number"},
           "acreage_min": {"type": "number"}, "acreage_max": {"type": "number"},
           "research_status": {"type": "string", "enum": crm.COUNTY_STATUSES}, "notes": STR},
          ["name", "state"]),
    _tool("update_county", "PREPARE changing a county's research status, distance, acreage "
          "criteria or notes. Identify it by county_id, or by name and state. Never changes "
          "any property's stage.",
          {"county_id": {"type": "integer"}, "name": STR, "state": STR,
           "research_status": {"type": "string", "enum": crm.COUNTY_STATUSES},
           "distance_miles": {"type": "number"}, "acreage_min": {"type": "number"},
           "acreage_max": {"type": "number"}, "notes": STR}),
    _tool("record_note", "PREPARE recording a call, email, visit or note.",
          dict(SELLER_REF, property_id=STR, note=STR,
               kind={"type": "string", "enum": crm.KINDS}), ["note"]),
    _tool("create_task", "PREPARE a follow-up task. due is YYYY-MM-DD.",
          dict(SELLER_REF, property_id=STR, title=STR, due=STR), ["title"]),
    _tool("prepare_crm_reset",
          "PREPARE the owner-only reset that permanently deletes ALL temporary CRM records. "
          "Takes no arguments. Call it only when the owner explicitly asks to clear or reset the "
          "CRM data. It only shows a confirmation card with the record counts; the owner must "
          "type a phrase on the card to confirm. Never suggest it otherwise.", {}),
    _tool("complete_task",
          "PREPARE marking an open task complete (owner must confirm). task_id comes "
          "from list_tasks; never guess it.",
          {"task_id": {"type": "integer"}}, ["task_id"]),
    _tool("read_records",
          "Read any table. Tables and columns (phone and email are never available): "
          + records.schema_text() + ". where is a list of {column, op, value}; op is eq, ne, gt, gte, "
          "lt, lte, like or is_null (dates YYYY-MM-DD). Returns total_matches and up to limit rows "
          "(default 25, max 50). group_by returns counts per value instead of rows. Archived folders "
          "and files are hidden unless include_archived is true.",
          {"table": {"type": "string", "enum": records.READ_TABLES},
           "where": {"type": "array", "items": {"type": "object", "properties": {
               "column": STR, "op": STR, "value": {}}, "required": ["column"]}},
           "columns": {"type": "array", "items": STR}, "order_by": STR,
           "descending": {"type": "boolean"}, "limit": {"type": "integer"},
           "group_by": STR, "include_archived": {"type": "boolean"}}, ["table"]),
    _tool("insert_record",
          "PREPARE adding a row to a table (owner must confirm). values maps column to value. Use "
          "add_seller, add_county, record_note and create_task for sellers, counties, notes and "
          "tasks. Properties get their id automatically. Dates YYYY-MM-DD.",
          {"table": {"type": "string", "enum": records.INSERT_TABLES},
           "values": {"type": "object"}}, ["table", "values"]),
    _tool("update_record",
          "PREPARE changing columns of one row (owner must confirm). id is the row's id from "
          "read_records. Only the columns in values change. Phone and email go through update_seller.",
          {"table": {"type": "string", "enum": records.UPDATE_TABLES},
           "id": {"type": ["string", "integer"]}, "values": {"type": "object"}}, ["table", "id", "values"]),
    _tool("delete_records",
          "PREPARE permanently deleting rows (up to 100, one table). Owner-only: the card asks the "
          "owner to type a phrase, and a delete is confirmed alone. Nothing cascades: rows that "
          "other rows point to can go only after those rows, so prepare the children first in the "
          "same turn. Use only when the owner clearly asks to delete. Files and folders are archived, "
          "never deleted.",
          {"table": {"type": "string", "enum": records.DELETE_TABLES},
           "ids": {"type": "array", "items": {"type": ["string", "integer"]}}}, ["table", "ids"]),
    _tool("file_action",
          "PREPARE a File Manager change (owner must confirm): create_folder (name, optional "
          "parent_id), rename_folder/rename_file (id, name), move_folder (id, parent_id or none for "
          "the top level), move_file (id, folder_id), archive_folder/archive_file/restore_folder/"
          "restore_file (id). Archiving hides; nothing is deleted. You cannot upload or read file contents.",
          {"op": {"type": "string", "enum": list(records.FILE_OPS)}, "id": {"type": "integer"},
           "name": STR, "parent_id": {"type": "integer"}, "folder_id": {"type": "integer"}}, ["op"]),
]


def _log_tool(name, result):
    if isinstance(result, dict) and result.get("error"):
        outcome = "error"
    elif isinstance(result, dict) and result.get("status") == "awaiting_owner_confirmation":
        outcome = "prepared"
    else:
        outcome = "ok"
    print("GM_TOOL name=%s outcome=%s" % (name, outcome), flush=True)


def run_tool(name, args, ctx):
    func = TOOL_FUNCS.get(name)
    if not func:
        res = {"error": "unknown tool"}
        _log_tool(name, res)
        return res
    args = {k: v for k, v in (args or {}).items() if v is not None}
    try:
        res = func(ctx, **args)
    except TypeError as exc:
        res = {"error": "invalid arguments: %s" % str(exc)[:160]}
    except Exception as exc:
        res = {"error": str(exc)[:200]}
    _log_tool(name, res)
    return res


# ---------- Model adapter + tool loop ----------

def _finish(text, ctx):
    cards = list(ctx["cards"])
    if ctx["pending"]:
        try:
            cards.append(crm.store_pending(ctx["pending"]))
        except Exception as exc:
            text += " (I couldn't prepare the confirmation: %s)" % str(exc)[:120]
    return text, cards


def _prepared_reply(pending):
    summaries = "; ".join(item["summary"] for item in pending)
    return "Prepared: %s. Awaiting your confirmation before anything is saved." % summaries


def answer(history):
    """Returns (reply_text, cards)."""
    if not API_KEY:
        return "Qalo isn't connected yet: OPENAI_API_KEY is missing in Render.", []

    now = datetime.date.today()
    day = now.isoformat()
    if _usage["day"] != day:
        _usage["day"], _usage["count"] = day, 0
    if _usage["count"] >= DAILY_LIMIT:
        return "The daily chat limit was reached. It resets tomorrow.", []
    _usage["count"] += 1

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
        }
        if "gpt-6" in MODEL:
            payload["reasoning_effort"] = "none"
        try:
            r = requests.post(
                CHAT_URL,
                headers={"Authorization": "Bearer " + API_KEY},
                json=payload,
                timeout=40,
            )
        except requests.RequestException:
            return "I couldn't reach the AI service. Try again in a moment.", []
        if r.status_code == 429:
            return "OpenAI asked me to slow down, or the account is out of credit. Wait a minute and try again.", []
        if r.status_code != 200:
            # status only: an error body can echo part of the key
            print("GM_LLM_ERR status=%d model=%s" % (r.status_code, MODEL), flush=True)
            return "OpenAI returned an error (%d). Check the key and the model name in Render." % r.status_code, []

        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls")
        if not calls:
            text = (msg.get("content") or "").strip() or "I don't have an answer for that."
            return _finish(text, ctx)

        pending_before = len(ctx["pending"])
        failed_write_err = None
        reply_override = None
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for c in calls:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            tool_name = c["function"]["name"]
            result = run_tool(tool_name, args, ctx)
            if isinstance(result, dict) and result.get("reply_override"):
                reply_override = result["reply_override"]
            if (tool_name in crm.WRITE_KINDS or tool_name == "prepare_crm_reset") and isinstance(result, dict) and result.get("error"):
                failed_write_err = result["error"]
            msgs.append({"role": "tool", "tool_call_id": c["id"],
                         "content": json.dumps(result, default=str)})

        if len(ctx["pending"]) > pending_before:
            return _finish(reply_override or _prepared_reply(ctx["pending"]), ctx)
        if failed_write_err is not None:
            return _finish("Couldn't prepare that change: %s" % str(failed_write_err)[:200], ctx)

    return _finish("That took too many steps. Try a simpler request.", ctx)
