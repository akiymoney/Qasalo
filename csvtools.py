# QASALO: CSV upload, cleaning and export. Additive module: it adds four routes and
# touches nothing else. The AI never sees file contents; all processing is plain Python.
#
#   POST /api/csv/upload     save the file, inspect headers, guess the column mapping
#   GET  /api/csv/sample     first 3 rows, shown to the owner only on request
#   POST /api/csv/clean      owner-confirmed mapping -> cleaned CSV + needs-review CSV
#   GET  /api/csv/download/<id>/<run>/<clean|review>
#
# The original upload is never modified; every clean run writes new files.
# Files live in the OS temp folder (never in static/ or GitHub) and are deleted after 24 hours.
import os
import re
import csv
import json
import time
import hashlib
import codecs
import secrets
import tempfile

from flask import Blueprint, jsonify, request, send_file

import db

bp = Blueprint("csvtools", __name__)

MAX_BYTES = 25 * 1024 * 1024
MAX_ROWS = 100000
MAX_COLS = 200
KEEP_SECONDS = 24 * 3600
UPLOAD_DIR = os.path.join(tempfile.gettempdir(), "qasalo_csv")

# Bump by hand whenever ANY cleaning rule changes (run_clean, DNC matching, column detection,
# formula neutralising). Every saved run record carries this number so an old run can be read
# against the rules that produced it. test_csv_acceptance.py section 10 fails if the cleaning
# code changes while this number stays the same.
RULES_VERSION = "1"
STORAGE_PREFIX = "csv-runs"
# (record key, object name). Keys are fixed per run, so a retry targets the same objects.
FILE_KINDS = (("original", "original.csv"), ("clean", "cleaned.csv"), ("review", "needs-review.csv"))

ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,32}$")
RUN_RE = re.compile(r"^[a-f0-9]{8}$")

ROLES = ["owner", "address", "city", "state", "zip", "apn", "county", "acres", "dnc"]
LABELS = {
    "owner": "Owner name",
    "address": "Mailing address (street)",
    "city": "City",
    "state": "State",
    "zip": "ZIP",
    "apn": "Parcel number (APN)",
    "county": "County",
    "acres": "Acres (kept, not used yet)",
    "dnc": "Do Not Contact flag",
}

PRIORITY = ["uploaded_dnc", "confirmed_dnc", "possible_dnc_name", "possible_dnc_address",
            "possible_dnc_ambiguous", "apn_no_county", "similar", "ragged",
            "no_owner", "incomplete_address"]
REASON_LABEL = {
    "uploaded_dnc": "Uploaded Do Not Contact flag",
    "confirmed_dnc": "Confirmed Do Not Contact (name + address)",
    "possible_dnc_name": "Possible Do Not Contact (name only)",
    "possible_dnc_address": "Possible Do Not Contact (address only)",
    "possible_dnc_ambiguous": "Possible Do Not Contact (ambiguous partial match)",
    "apn_no_county": "Parcel number but no county",
    "similar": "Similar to an earlier row",
    "ragged": "Wrong number of columns",
    "no_owner": "Missing owner name",
    "incomplete_address": "Incomplete mailing address",
}
DNC_VERDICT_CODE = {"match": "confirmed_dnc", "name_only": "possible_dnc_name",
                    "address_only": "possible_dnc_address", "ambiguous": "possible_dnc_ambiguous"}
TRUTHY = {"y", "yes", "true", "t", "1", "x", "dnc", "do not contact", "do not mail"}
DELIMITER_NAMES = {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}


class CsvError(Exception):
    pass


def init_app(app):
    app.config["MAX_CONTENT_LENGTH"] = MAX_BYTES + 1024 * 1024
    app.register_blueprint(bp)


@bp.app_errorhandler(413)
def too_big(_e):
    return _json({"error": "That file is too large. The limit is 25 MB."}, 413)


# ---------- small helpers ----------

def _json(payload, status=200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _fail(message, status=400):
    return _json({"error": message}, status)


def _sweep():
    """Delete anything older than 24 hours. Called on every upload, clean and download."""
    try:
        os.makedirs(UPLOAD_DIR, mode=0o700, exist_ok=True)
        cutoff = time.time() - KEEP_SECONDS
        for name in os.listdir(UPLOAD_DIR):
            path = os.path.join(UPLOAD_DIR, name)
            try:
                if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                    os.remove(path)
            except OSError:
                pass
    except OSError:
        pass


def _p(name):
    return os.path.join(UPLOAD_DIR, name)


def _clean_cell(v):
    return re.sub(r"\s+", " ", (v or "").replace("\x00", "")).strip()


def _norm(v):
    return _clean_cell(v).casefold()


def _loose(v):
    return re.sub(r"[\W_]+", "", (v or "").casefold())


_NUMBERISH = re.compile(r"^[+\-]?[\d\s().\-]*\d[\d\s().\-]*$")


def _safe_cell(v):
    """Stop spreadsheets from running a cell as a formula. Plain numbers and phones are left alone."""
    if not v:
        return v
    if v[0] in "=@\t\r":
        return "'" + v
    if v[0] in "+-" and not _NUMBERISH.match(v):
        return "'" + v
    return v


def _full_address(street, city, state, zipc):
    return ", ".join(p for p in (street, city, state, zipc) if p)


def _read_meta(fid):
    if not ID_RE.match(fid or ""):
        return None
    try:
        with open(_p(fid + ".meta.json"), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# ---------- reading and inspecting a file ----------

def _detect_encoding(head):
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if b"\x00" in head:
        raise CsvError("This doesn't look like a CSV file (it contains binary data).")
    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
        return "utf-8-sig"
    except UnicodeDecodeError:
        return "cp1252"


def _detect_delimiter(text):
    first = ""
    for line in text.splitlines():
        if line.strip():
            first = line
            break
    best, best_n = ",", 1
    for d in (",", ";", "\t", "|"):
        try:
            n = len(next(csv.reader([first], delimiter=d)))
        except (csv.Error, StopIteration):
            n = 1
        if n > best_n:
            best, best_n = d, n
    return best


def _open(path, meta):
    return open(path, "r", encoding=meta["encoding"], errors="replace", newline="")


def _read_header(reader):
    for row in reader:
        if any(c.strip() for c in row):
            return row
    return None


def inspect(path, size):
    with open(path, "rb") as fh:
        head = fh.read(65536)
    if head.startswith(b"PK\x03\x04"):
        raise CsvError("That looks like an Excel file. In Excel choose Save As, CSV, then upload the CSV.")
    enc = _detect_encoding(head)
    delim = _detect_delimiter(head.decode(enc, errors="replace"))
    meta = {"encoding": enc, "delimiter": delim, "size": size}
    rows = ragged = blank = 0
    try:
        with _open(path, meta) as fh:
            reader = csv.reader(fh, delimiter=delim)
            header = _read_header(reader)
            if header is None:
                raise CsvError("The file is empty.")
            ncols = len(header)
            if ncols < 2:
                raise CsvError("Only one column was found. Check that the file is comma, semicolon or tab separated.")
            if ncols > MAX_COLS:
                raise CsvError("The file has more than %d columns." % MAX_COLS)
            for row in reader:
                if not any(c.strip() for c in row):
                    blank += 1
                    continue
                rows += 1
                if rows > MAX_ROWS:
                    raise CsvError("The file has more than {:,} rows. Split it and upload the parts.".format(MAX_ROWS))
                if len(row) != ncols:
                    ragged += 1
    except csv.Error as exc:
        raise CsvError("The file couldn't be read as a CSV (%s)." % str(exc)[:80])
    if rows == 0:
        raise CsvError("The file has a header row but no data rows.")
    if ragged > rows * 0.2:
        raise CsvError("Many rows have a different number of columns than the header, so the file looks malformed.")
    headers = []
    for i, h in enumerate(header):
        h = _clean_cell(h)[:80]
        headers.append(h or "(column %d)" % (i + 1))
    meta.update({"headers": headers, "ncols": len(headers), "rows": rows,
                 "ragged": ragged, "blank": blank})
    return meta


# ---------- guessing which column is which ----------

_SITE = ("site", "situs", "property", "prop", "location", "legal")


def _score(role, n):
    """0 = not this role, 1 = possible, 2 = confident."""
    if role == "owner":
        if any(x in n for x in ("addr", "city", "state", "zip", "phone", "email", "street", "type")):
            return 0
        if n in ("ownername", "owner", "owner1", "owner1name", "ownerfullname", "ownersname",
                 "fullname", "taxpayername", "taxpayer", "grantee"):
            return 2
        if n in ("name", "mailname", "mailingname") or "owner" in n:
            return 1
        return 0
    if role == "address":
        if any(x in n for x in _SITE) or any(x in n for x in ("city", "state", "zip", "postal", "phone", "email")):
            return 0
        if n.endswith("2"):
            return 0
        if ("mail" in n or "owner" in n) and ("addr" in n or "street" in n):
            return 2
        if n in ("address", "address1", "streetaddress", "street", "addr"):
            return 1
        return 0
    if role == "city":
        if any(x in n for x in _SITE) or "city" not in n:
            return 0
        return 2 if (n == "city" or "mail" in n or "owner" in n) else 1
    if role == "state":
        if any(x in n for x in _SITE) or "estate" in n:
            return 0
        if n == "st":
            return 1
        if "state" in n:
            return 2 if (n in ("state", "statecode") or "mail" in n or "owner" in n) else 1
        return 0
    if role == "zip":
        if any(x in n for x in _SITE) or not ("zip" in n or "postal" in n):
            return 0
        return 2 if (n in ("zip", "zipcode", "zip5", "postalcode") or "mail" in n or "owner" in n) else 1
    if role == "apn":
        if n in ("apn", "parcelnumber", "parcelno", "parcelnum", "parcelid", "parcel",
                 "assessorparcelnumber", "pin", "pid", "taxparcel", "taxid"):
            return 2
        return 1 if ("parcel" in n or "apn" in n) else 0
    if role == "county":
        if n in ("county", "countyname"):
            return 2
        if "county" in n and not any(x in n for x in ("code", "fips", "id", "number", "no")):
            return 1
        return 0
    if role == "acres":
        if n in ("acres", "acreage", "lotacres", "calcacres", "totalacres", "gisacres"):
            return 2
        return 1 if "acre" in n else 0
    if role == "dnc":
        if n in ("dnc", "donotcontact", "donotmail", "donotsolicit"):
            return 2
        if "dnc" in n or ("not" in n and any(x in n for x in ("contact", "mail", "solicit"))):
            return 1
        return 0
    return 0


def detect_mapping(headers):
    norm = [re.sub(r"[^a-z0-9]", "", h.lower()) for h in headers]
    used = set()
    out = {}
    for role in ROLES:
        best_i, best_s = None, 0
        for i, n in enumerate(norm):
            if i in used:
                continue
            s = _score(role, n)
            if s > best_s:
                best_i, best_s = i, s
        if best_i is not None:
            used.add(best_i)
            out[role] = {"index": best_i, "confidence": "high" if best_s == 2 else "low"}
        else:
            out[role] = {"index": None, "confidence": None}
    return out


# ---------- Do Not Contact screening (read-only) ----------

def _load_dnc(use_neon, idx):
    """Never reports an unchecked list as screened."""
    if not use_neon:
        return {"active": False, "status": "off",
                "detail": "Screening against QASALO's Do Not Contact owners was turned off."}
    if idx.get("owner") is None:
        return {"active": False, "status": "not_completed",
                "detail": "No owner name column is mapped, so Do Not Contact screening could not run."}
    if not db.enabled():
        return {"active": False, "status": "not_completed",
                "detail": "The database is not connected, so Do Not Contact screening could not run."}
    try:
        rows = db.query("SELECT name, mailing_address FROM sellers WHERE dnc = TRUE")
    except Exception:
        return {"active": False, "status": "not_completed",
                "detail": "The database could not be reached, so Do Not Contact screening could not run."}
    pairs, names, addrs = set(), set(), set()
    for r in rows:
        n = _loose(r.get("name"))
        a = _loose(r.get("mailing_address"))
        if n:
            names.add(n)
        if a:
            addrs.add(a)
        if n and a:
            pairs.add((n, a))
    detail = "Screened against %d Do Not Contact owner(s) on file." % len(rows)
    if not rows:
        detail += " None are recorded yet, so this check could not remove anyone."
    return {"active": True, "status": "screened", "detail": detail, "count": len(rows),
            "pairs": pairs, "names": names, "addrs": addrs}


def _dnc_verdict(dnc, name, address):
    n, a = _loose(name), _loose(address)
    if n and a and (n, a) in dnc["pairs"]:
        return "match"
    name_hit = bool(n and n in dnc["names"])
    addr_hit = bool(a and a in dnc["addrs"])
    if name_hit and addr_hit:
        # Name matches one DNC owner, address matches a different one
        return "ambiguous"
    if name_hit:
        return "name_only"
    if addr_hit:
        return "address_only"
    return None


# ---------- the cleaning run ----------

def run_clean(fid, meta, idx, file_county, use_neon):
    src = _p(fid + ".csv")
    run = secrets.token_hex(4)
    out_clean = _p("%s_%s_clean.csv" % (fid, run))
    out_review = _p("%s_%s_review.csv" % (fid, run))
    headers = meta["headers"]
    dnc = _load_dnc(use_neon, idx)

    def g(cells, role):
        i = idx.get(role)
        return cells[i] if (i is not None and i < len(cells)) else ""

    ex = {"dnc_file": 0, "dnc_neon": 0, "missing_address": 0, "duplicates": 0}
    total = blank = clean_n = flagged = 0
    breakdown = {}   # retained rows flagged for review (they ARE in the cleaned file)
    held = {}        # Do Not Contact rows removed from the cleaned file, recorded in the review file
    review_rows = 0
    seen_ex, seen_loose = {}, {}

    def dup_check(kind, ek, lk, line):
        k = (kind, ek)
        if k in seen_ex:
            return "dup", seen_ex[k]
        first = seen_loose.get((kind, lk))
        seen_ex[k] = line
        if first is None:
            seen_loose[(kind, lk)] = (line, ek)
            return None, None
        return ("similar", first[0]) if first[1] != ek else (None, None)

    try:
        with _open(src, meta) as fin, \
                open(out_clean, "w", encoding="utf-8-sig", newline="") as fc, \
                open(out_review, "w", encoding="utf-8-sig", newline="") as fr:
            reader = csv.reader(fin, delimiter=meta["delimiter"])
            _read_header(reader)
            wc, wr = csv.writer(fc), csv.writer(fr)
            wc.writerow([_safe_cell(h) for h in headers])
            wr.writerow(["qasalo_source_row", "qasalo_review_reason"] + [_safe_cell(h) for h in headers])
            ncols = meta["ncols"]

            for raw in reader:
                cells = [_clean_cell(c) for c in raw]
                if not any(cells):
                    blank += 1
                    continue
                total += 1
                line = reader.line_num
                ragged = len(raw) != ncols
                if len(cells) < ncols:
                    cells += [""] * (ncols - len(cells))

                name, street = g(cells, "owner"), g(cells, "address")
                city, state, zipc = g(cells, "city"), g(cells, "state"), g(cells, "zip")
                full = _full_address(street, city, state, zipc)
                reasons = []

                out_cells = [_safe_cell(c) for c in cells]

                # 1) Do Not Contact, from the file's own column.
                # Every Do Not Contact row is removed from the cleaned file and recorded once
                # in the review file with its reason. It skips all later rules, so it is
                # counted exactly once and never disappears from both files.
                if idx.get("dnc") is not None and g(cells, "dnc").casefold() in TRUTHY:
                    ex["dnc_file"] += 1
                    held["uploaded_dnc"] = held.get("uploaded_dnc", 0) + 1
                    wr.writerow([line, REASON_LABEL["uploaded_dnc"]] + out_cells)
                    review_rows += 1
                    continue
                # 2) Do Not Contact, from QASALO's owners (read-only lookup; nothing is written there)
                if dnc["active"]:
                    code = DNC_VERDICT_CODE.get(_dnc_verdict(dnc, name, full))
                    if code:
                        ex["dnc_neon"] += 1
                        held[code] = held.get(code, 0) + 1
                        wr.writerow([line, REASON_LABEL[code]] + out_cells)
                        review_rows += 1
                        continue
                # 3) No mailing address
                if idx.get("address") is not None and not street:
                    ex["missing_address"] += 1
                    continue
                # 4) Exact duplicates (APN + county, else owner + address); keep the first
                apn = g(cells, "apn")
                county = g(cells, "county") or file_county
                kind = None
                if idx.get("apn") is not None and apn:
                    if county:
                        kind = ("apn", _norm(apn) + "|" + _norm(county), _loose(apn) + "|" + _loose(county))
                    else:
                        reasons.append(("apn_no_county", REASON_LABEL["apn_no_county"]))
                elif idx.get("owner") is not None and idx.get("address") is not None:
                    if name and street:
                        kind = ("oa", _norm(name) + "|" + _norm(full), _loose(name) + "|" + _loose(full))
                if kind:
                    v, first_line = dup_check(kind[0], kind[1], kind[2], line)
                    if v == "dup":
                        ex["duplicates"] += 1
                        continue
                    if v == "similar":
                        reasons.append(("similar", "Similar to row %d (not removed)" % first_line))
                # 5) Other things worth a look (the row is kept unless DNC-excluded)
                if ragged:
                    reasons.append(("ragged", REASON_LABEL["ragged"]))
                if idx.get("owner") is not None and not name:
                    reasons.append(("no_owner", REASON_LABEL["no_owner"]))
                if (idx.get("address") is not None and street
                        and any(idx.get(r) is not None for r in ("city", "state", "zip"))
                        and not (city or state or zipc)):
                    reasons.append(("incomplete_address", REASON_LABEL["incomplete_address"]))

                if reasons:
                    flagged += 1
                    primary = min((r[0] for r in reasons), key=PRIORITY.index)
                    breakdown[primary] = breakdown.get(primary, 0) + 1
                    wr.writerow([line, "; ".join(r[1] for r in reasons)] + out_cells)
                    review_rows += 1
                    wc.writerow(out_cells)
                else:
                    clean_n += 1
                    wc.writerow(out_cells)
    except Exception:
        for path in (out_clean, out_review):
            try:
                os.remove(path)
            except OSError:
                pass
        raise

    if review_rows == 0:
        try:
            os.remove(out_review)
        except OSError:
            pass

    excluded_total = sum(ex.values())
    rules_not_run = []
    if idx.get("address") is None:
        rules_not_run.append("Missing mailing address check: no address column is mapped.")
    if idx.get("apn") is None and not (idx.get("owner") is not None and idx.get("address") is not None):
        rules_not_run.append("Duplicate check: map APN and County, or Owner and Address.")
    notes = []
    if idx.get("apn") is not None and idx.get("county") is None and not file_county:
        notes.append("Rows with a parcel number but no county were not de-duplicated; they are in the review file.")
    if file_county:
        notes.append("Rows with no county value were treated as county: %s." % file_county)
    unmapped = meta["ncols"] - len([v for v in idx.values() if v is not None])
    if unmapped:
        notes.append("%d column(s) were not recognised and are kept unchanged." % unmapped)

    report = {
        "type": "csv_report", "id": fid, "run": run, "filename": meta["filename"],
        "total_rows": total, "blank_rows_skipped": blank,
        "excluded": dict(ex, total=excluded_total),
        "retained": {"total": clean_n + flagged, "clean": clean_n, "flagged": flagged},
        "flagged_breakdown": [{"reason": REASON_LABEL[c], "count": breakdown[c]}
                              for c in PRIORITY if c in breakdown],
        "reconciles": total == excluded_total + clean_n + flagged,
        "mapping": [{"role": r, "label": LABELS[r],
                     "header": meta["headers"][idx[r]] if idx.get(r) is not None else None}
                    for r in ROLES],
        "mapping_indexes": {r: idx.get(r) for r in ROLES},
        "file_county": file_county,
        "dnc": {"status": dnc["status"], "detail": dnc["detail"]},
        "rules_not_run": rules_not_run, "notes": notes,
        "held_for_review": [{"reason": REASON_LABEL[c], "count": held[c]}
                            for c in PRIORITY if c in held],
        "review_rows": review_rows,
        "has_review_file": review_rows > 0,
    }
    with open(_p("%s_%s.json" % (fid, run)), "w", encoding="utf-8") as fh:
        json.dump(report, fh)
    return report


# ---------- routes ----------

@bp.route("/api/csv/upload", methods=["POST"])
def upload():
    _sweep()
    f = request.files.get("file")
    if not f or not f.filename:
        return _fail("Choose a CSV file to upload.")
    name = _clean_cell(f.filename)[:120]
    ext = os.path.splitext(name)[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls", ".ods"):
        return _fail("Excel files aren't supported yet. In Excel choose Save As, CSV, then upload that.")
    if ext not in (".csv", ".tsv", ".txt"):
        return _fail("Only CSV files are supported.")
    fid = secrets.token_urlsafe(16)
    path = _p(fid + ".csv")
    os.makedirs(UPLOAD_DIR, mode=0o700, exist_ok=True)
    try:
        f.save(path)
        size = os.path.getsize(path)
        if size == 0:
            raise CsvError("The file is empty.")
        if size > MAX_BYTES:
            raise CsvError("That file is too large. The limit is 25 MB.")
        meta = inspect(path, size)
    except CsvError as exc:
        _rm(path)
        return _fail(str(exc))
    except Exception:
        _rm(path)
        return _fail("The file couldn't be read. Check that it is a normal CSV.")
    meta["filename"] = name
    with open(_p(fid + ".meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh)
    return _json({
        "type": "csv_upload", "id": fid, "filename": name,
        "size_kb": max(1, round(size / 1024)), "rows": meta["rows"],
        "ragged": meta["ragged"], "blank": meta["blank"],
        "delimiter": DELIMITER_NAMES.get(meta["delimiter"], meta["delimiter"]),
        "headers": meta["headers"],
        "roles": [{"role": r, "label": LABELS[r]} for r in ROLES],
        "mapping": detect_mapping(meta["headers"]),
    })


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


@bp.route("/api/csv/sample")
def sample():
    _sweep()
    meta = _read_meta(request.args.get("id", ""))
    if not meta:
        return _fail("That upload was not found. It may have expired; upload it again.", 404)
    rows = []
    with _open(_p(request.args["id"] + ".csv"), meta) as fh:
        reader = csv.reader(fh, delimiter=meta["delimiter"])
        _read_header(reader)
        for row in reader:
            if any(c.strip() for c in row):
                rows.append([_clean_cell(c)[:60] for c in row])
            if len(rows) == 3:
                break
    return _json({"headers": meta["headers"], "rows": rows})


def _mapping_to_idx(meta, raw_map):
    """{role: column index or empty} -> {role: index or None}. Raises CsvError on a bad mapping."""
    if not isinstance(raw_map, dict):
        raise CsvError("Invalid column mapping.")
    idx, used = {}, set()
    for role in ROLES:
        v = raw_map.get(role)
        if v is None or v == "":
            idx[role] = None
            continue
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise CsvError("Invalid column mapping.")
        if v < 0 or v >= meta["ncols"]:
            raise CsvError("Invalid column mapping.")
        if v in used:
            raise CsvError("Each column can only be used for one role.")
        used.add(v)
        idx[role] = v
    return idx


@bp.route("/api/csv/clean", methods=["POST"])
def clean():
    _sweep()
    data = request.get_json(silent=True) or {}
    fid = str(data.get("id") or "")
    meta = _read_meta(fid)
    if not meta:
        return _fail("That upload was not found. It may have expired; upload it again.", 404)
    try:
        idx = _mapping_to_idx(meta, data.get("mapping") or {})
    except CsvError as exc:
        return _fail(str(exc))
    county = _clean_cell(str(data.get("county") or ""))[:80]
    try:
        report = run_clean(fid, meta, idx, county, bool(data.get("dnc_neon", True)))
    except Exception:
        return _fail("The cleaning run failed and nothing was saved. Try again or check the file.", 500)
    return _json(report)


@bp.route("/api/csv/download/<fid>/<run>/<kind>")
def download(fid, run, kind):
    _sweep()
    if not ID_RE.match(fid) or not RUN_RE.match(run) or kind not in ("clean", "review"):
        return _fail("Not found.", 404)
    meta = _read_meta(fid)
    path = _p("%s_%s_%s.csv" % (fid, run, kind))
    if not meta or not os.path.isfile(path):
        return _fail("That file was not found. It may have expired; run the cleaning again.", 404)
    suffix = ""
    try:
        with open(_p("%s_%s.json" % (fid, run)), "r", encoding="utf-8") as fh:
            if json.load(fh).get("dnc", {}).get("status") != "screened":
                suffix = "_DNC-NOT-SCREENED"
    except (OSError, ValueError):
        suffix = "_DNC-NOT-SCREENED"
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(meta["filename"])[0])[:60] or "list"
    resp = send_file(path, mimetype="text/csv", as_attachment=True,
                     download_name="%s_%s%s.csv" % (base, "cleaned" if kind == "clean" else "needs-review", suffix))
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- saving a run (separate from cleaning) ----------
# The cleaning route above never touches the database or object storage. Saving is its own
# step: the page calls /api/csv/save after the report appears. A run record is written FIRST,
# then each file is stored under a fixed key. Nothing here deletes or overwrites anything.

def _storage_module():
    """Imported only when a save is attempted, so a missing storage library cannot stop the app."""
    try:
        import storage
    except Exception:
        return None
    return storage


def _src_path(fid, run, kind):
    return _p(fid + ".csv") if kind == "original" else _p("%s_%s_%s.csv" % (fid, run, kind))


def _object_key(fid, run, name):
    return "%s/%s/%s/%s" % (STORAGE_PREFIX, fid, run, name)


def _read_report(fid, run):
    try:
        with open(_p("%s_%s.json" % (fid, run)), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _record_counts(rep):
    """Counts and labels taken from the server's own report. No cell values."""
    keys = ("total_rows", "blank_rows_skipped", "excluded", "retained", "flagged_breakdown",
            "held_for_review", "review_rows", "has_review_file", "reconciles", "file_county")
    return {k: rep.get(k) for k in keys}


def _record_mapping(rep):
    idxs = rep.get("mapping_indexes") or {}
    return [{"role": m["role"], "column_index": idxs.get(m["role"]), "header": m.get("header")}
            for m in rep.get("mapping", [])]


def _overall_status(files):
    live = [f["status"] for f in files.values() if f["status"] != "not_applicable"]
    if live and all(s == "saved" for s in live):
        return "saved"
    if any(s == "saved" for s in live):
        return "partial"
    return "failed"


def _save_reply(fid, run, status, files, message, rules_version=None):
    return {
        "type": "csv_save", "id": fid, "run": run, "cleaning_status": "completed",
        "storage_status": status, "rules_version": rules_version or RULES_VERSION,
        "message": message,
        "files": {k: {"status": v.get("status"), "detail": v.get("detail", ""),
                      "size_bytes": v.get("size_bytes"), "sha256": v.get("sha256")}
                  for k, v in (files or {}).items()},
    }


def _store_one(st, key, data, sha):
    """Write one object, never replacing one. An existing key is accepted only if its bytes
    hash to the same SHA-256. A new object is read back and checked before it counts as saved."""
    existed = False
    try:
        try:
            st.put(key, data, "text/csv")
        except FileExistsError:
            existed = True
        stored = st.get(key)
    except Exception as exc:
        return "failed", "Storage error (%s)." % type(exc).__name__
    if hashlib.sha256(stored).hexdigest() != sha:
        if existed:
            return "failed", "A different file already exists at this location. It was not changed."
        return "failed", "The stored copy did not match on read-back."
    return "saved", ("Already stored; checksum matches." if existed else "Saved and verified.")


@bp.route("/api/csv/save", methods=["POST"])
def save_run():
    _sweep()
    data = request.get_json(silent=True) or {}
    fid, run = str(data.get("id") or ""), str(data.get("run") or "")
    if not ID_RE.match(fid) or not RUN_RE.match(run):
        return _fail("Invalid request.")

    st = _storage_module()
    if st is None or not st.enabled():
        return _json(_save_reply(fid, run, "not_configured", {},
                                 "Saving is not set up yet (object storage is not configured). "
                                 "Your cleaned file is still available to download."))
    if not db.enabled():
        return _json(_save_reply(fid, run, "not_configured", {},
                                 "Saving is not set up yet (the database is not connected). "
                                 "Your cleaned file is still available to download."))

    try:
        rec = db.run_record_get(fid, run)
    except Exception:
        return _json(_save_reply(fid, run, "failed", {},
                                 "The run record store could not be reached. Nothing was saved."))
    if rec and rec.get("storage_status") == "saved":
        return _json(_save_reply(fid, run, "saved", rec["files"], "This run is already saved.",
                                 rec.get("rules_version")))

    if rec is None:
        rep, meta = _read_report(fid, run), _read_meta(fid)
        if not rep or not meta:
            return _fail("That run was not found. It may have expired; run the cleaning again.", 404)
        files = {}
        for kind, _name in FILE_KINDS:
            na = kind == "review" and not rep.get("has_review_file")
            files[kind] = {"status": "not_applicable" if na else "pending",
                           "detail": "No rows needed review." if na else ""}
        try:
            rec = db.run_record_create(
                fid, run, RULES_VERSION, meta.get("filename") or rep.get("filename") or "",
                _record_counts(rep), _record_mapping(rep),
                {"status": rep["dnc"]["status"], "detail": rep["dnc"]["detail"]}, files)
        except Exception:
            rec = None
        if not rec:
            return _json(_save_reply(fid, run, "failed", {},
                                     "The run record could not be created, so no files were stored."))

    files = json.loads(json.dumps(rec["files"]))   # work on a copy
    for kind, name in FILE_KINDS:
        entry = files.get(kind) or {"status": "pending", "detail": ""}
        files[kind] = entry
        if entry["status"] in ("saved", "not_applicable"):
            continue
        path = _src_path(fid, run, kind)
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            entry.update(status="failed", detail="The temporary copy expired before it could be saved.")
            continue
        sha = hashlib.sha256(body).hexdigest()
        if entry.get("sha256") and entry["sha256"] != sha:
            entry.update(status="failed", detail="The file no longer matches the checksum recorded earlier.")
            continue
        entry.update(key=_object_key(fid, run, name), sha256=sha, size_bytes=len(body))
        status, detail = _store_one(st, entry["key"], body, sha)
        entry.update(status=status, detail=detail)

    overall = _overall_status(files)
    try:
        db.run_record_set_storage(fid, run, overall, files)
    except Exception:
        return _json(_save_reply(fid, run, "pending", files,
                                 "Files were stored but the run record could not be updated. "
                                 "Saving again is safe.", rec.get("rules_version")))
    msg = {"saved": "Saved: the files are stored with the run record.",
           "partial": "Some files were saved and some were not. Saving again will retry only the missing ones.",
           "failed": "Nothing could be saved. Your cleaned file is still available to download."}[overall]
    return _json(_save_reply(fid, run, overall, files, msg, rec.get("rules_version")))


# ---------- for Qalo: the same cleaner, driven from chat (counts only, never row values) ----------
# Qalo gets file names, column names and counts. He never gets a cell value, so he never sees a
# phone number or an email. Cleaning changes nothing in the original, so it needs no Confirm card.

QALO_MAX_UPLOADS = 10


def _run_ids(fid):
    out = []
    try:
        names = os.listdir(UPLOAD_DIR)
    except OSError:
        return out
    for name in names:
        if name.startswith(fid + "_") and name.endswith(".json"):
            run = name[len(fid) + 1:-5]
            if RUN_RE.match(run):
                try:
                    out.append((os.path.getmtime(_p(name)), run))
                except OSError:
                    pass
    return [r for _t, r in sorted(out, reverse=True)]


def _report_for_qalo(rep):
    """The report minus nothing sensitive: counts, labels, column names and DNC status text."""
    keep = ("id", "run", "filename", "total_rows", "blank_rows_skipped", "excluded", "retained",
            "flagged_breakdown", "held_for_review", "review_rows", "has_review_file", "reconciles",
            "dnc", "rules_not_run", "notes", "file_county")
    out = {k: rep.get(k) for k in keep}
    out["columns_used"] = [{"role": m["label"], "column": m["header"]} for m in rep.get("mapping", [])
                           if m.get("header")]
    return out


def qalo_list_uploads():
    _sweep()
    items = []
    try:
        names = [n for n in os.listdir(UPLOAD_DIR) if n.endswith(".meta.json")]
    except OSError:
        names = []
    for name in names:
        fid = name[:-len(".meta.json")]
        meta = _read_meta(fid)
        if not meta:
            continue
        try:
            mtime = os.path.getmtime(_p(name))
        except OSError:
            continue
        age = max(0, int((time.time() - mtime) / 60))
        runs = []
        for run in _run_ids(fid)[:3]:
            rep = _read_report(fid, run)
            if rep:
                runs.append({"run": run, "total_rows": rep.get("total_rows"),
                             "kept": (rep.get("retained") or {}).get("total"),
                             "review_rows": rep.get("review_rows")})
        items.append((mtime, {"upload_id": fid, "filename": meta.get("filename"),
                            "data_rows": meta.get("rows"), "column_count": meta.get("ncols"),
                            "columns": meta.get("headers", [])[:60], "uploaded_minutes_ago": age,
                            "cleaning_runs": runs}))
    items.sort(key=lambda t: t[0], reverse=True)   # newest first, to the second
    return {"uploads": [i for _a, i in items[:QALO_MAX_UPLOADS]],
            "note": "Files are kept 24 hours. The owner uploads with the paperclip in this chat."
                    if items else "No uploaded files. The owner taps the paperclip in this chat to upload a CSV."}


def qalo_suggest_mapping(fid):
    meta = _read_meta(fid)
    if not meta:
        return {"error": "That upload was not found. It may have expired; ask the owner to upload it again."}
    det = detect_mapping(meta["headers"])
    rows, confirm = [], []
    for role in ROLES:
        d = det[role]
        col = meta["headers"][d["index"]] if d["index"] is not None else None
        rows.append({"role": role, "label": LABELS[role], "column": col, "confidence": d["confidence"]})
        if col is not None and d["confidence"] != "high":
            confirm.append(role)
    return {"upload_id": fid, "filename": meta.get("filename"), "mapping": rows,
            "needs_owner_confirmation": confirm,
            "note": "Roles with confidence 'low' are guesses. Ask the owner before using them."}


def qalo_clean(fid, mapping=None, county=None, screen_dnc=True):
    """Returns a counts-only result. A '_report' key (for the chat card) is added on success."""
    _sweep()
    meta = _read_meta(fid)
    if not meta:
        return {"error": "That upload was not found. It may have expired; ask the owner to upload it again."}
    headers = meta["headers"]
    if mapping:
        if not isinstance(mapping, dict):
            return {"error": "mapping must be an object of role to column name."}
        raw = {}
        folded = {}
        for i, h in enumerate(headers):
            folded.setdefault(_norm(h), []).append(i)
        for role, name in mapping.items():
            if role not in ROLES:
                return {"error": "Unknown role '%s'. Roles: %s." % (str(role)[:30], ", ".join(ROLES))}
            if name in (None, ""):
                continue
            hits = folded.get(_norm(str(name)), [])
            if len(hits) != 1:
                return {"error": "Column '%s' was %s." % (str(name)[:60], "not found" if not hits else "ambiguous (more than one column has that name)")}
            raw[role] = hits[0]
    else:
        det = detect_mapping(headers)
        low = [r for r in ROLES if det[r]["index"] is not None and det[r]["confidence"] != "high"]
        if low:
            return {"status": "needs_owner_confirmation", "uncertain_roles": low,
                    "note": "Not cleaned yet. Tell the owner which columns you would use and ask, "
                            "or pass an explicit mapping."}
        raw = {r: det[r]["index"] for r in ROLES if det[r]["index"] is not None}
    try:
        idx = _mapping_to_idx(meta, raw)
    except CsvError as exc:
        return {"error": str(exc)}
    county = _clean_cell(str(county or ""))[:80]
    try:
        rep = run_clean(fid, meta, idx, county, bool(screen_dnc))
    except Exception:
        return {"error": "The cleaning run failed and nothing was saved."}
    out = _report_for_qalo(rep)
    out["status"] = "cleaned"
    out["note"] = ("The report card with download links is shown below your reply. The page saves "
                   "the run automatically when storage is set up; do not say it is saved.")
    out["_report"] = rep
    return out


def qalo_run_status(fid, run=None):
    meta = _read_meta(fid)
    if not meta:
        return {"error": "That upload was not found. It may have expired."}
    runs = _run_ids(fid)
    run = run if run else (runs[0] if runs else None)
    if not run or not RUN_RE.match(str(run)):
        return {"error": "No cleaning run for that upload yet."}
    rep = _read_report(fid, run)
    if not rep:
        return {"error": "That run was not found. It may have expired."}
    out = {"report": _report_for_qalo(rep)}
    if not db.enabled():
        out["saved_copy"] = {"storage_status": "unknown", "detail": "The database is not connected."}
        return out
    try:
        rec = db.run_record_get(fid, run)
    except Exception:
        out["saved_copy"] = {"storage_status": "unknown", "detail": "The run record store could not be read."}
        return out
    if not rec:
        out["saved_copy"] = {"storage_status": "none",
                             "detail": "No saved copy is recorded for this run. Saving is automatic once "
                                       "storage is set up and the report has been shown."}
    else:
        out["saved_copy"] = {"storage_status": rec.get("storage_status"), "rules_version": rec.get("rules_version"),
                             "files": {k: {"status": v.get("status"), "detail": v.get("detail", "")}
                                       for k, v in (rec.get("files") or {}).items()}}
    return out
