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

PRIORITY = ["confirmed_dnc", "possible_dnc_name", "possible_dnc_address",
            "possible_dnc_ambiguous", "apn_no_county", "similar", "ragged",
            "no_owner", "incomplete_address"]
REASON_LABEL = {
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
    breakdown = {}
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

                # 1) Do Not Contact, from the file's own column (preserve existing behaviour)
                if idx.get("dnc") is not None and g(cells, "dnc").casefold() in TRUTHY:
                    ex["dnc_file"] += 1
                    continue
                # 2) Do Not Contact, from QASALO's owners (read-only).
                # All Neon DNC outcomes are excluded from the cleaned file and
                # written only to the review file with a distinct reason.
                dnc_exclude = False
                if dnc["active"]:
                    verdict = _dnc_verdict(dnc, name, full)
                    if verdict == "match":
                        reasons.append(("confirmed_dnc", REASON_LABEL["confirmed_dnc"]))
                        dnc_exclude = True
                    elif verdict == "name_only":
                        reasons.append(("possible_dnc_name", REASON_LABEL["possible_dnc_name"]))
                        dnc_exclude = True
                    elif verdict == "address_only":
                        reasons.append(("possible_dnc_address", REASON_LABEL["possible_dnc_address"]))
                        dnc_exclude = True
                    elif verdict == "ambiguous":
                        reasons.append(("possible_dnc_ambiguous",
                                        REASON_LABEL["possible_dnc_ambiguous"]))
                        dnc_exclude = True
                    if dnc_exclude:
                        ex["dnc_neon"] += 1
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

                out_cells = [_safe_cell(c) for c in cells]
                if reasons:
                    # Always write review rows when there is any reason.
                    primary = min((r[0] for r in reasons), key=PRIORITY.index)
                    breakdown[primary] = breakdown.get(primary, 0) + 1
                    wr.writerow([line, "; ".join(r[1] for r in reasons)] + out_cells)
                    if dnc_exclude:
                        # Neon DNC: review only; already counted in ex["dnc_neon"]
                        pass
                    else:
                        # Non-DNC flagged rows stay in the cleaned file as before
                        flagged += 1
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

    # Keep the review file if any rows were written to it (DNC or other reasons).
    # flagged only counts non-DNC review rows; breakdown covers all review reasons.
    if not breakdown:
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
        "has_review_file": bool(breakdown),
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


@bp.route("/api/csv/clean", methods=["POST"])
def clean():
    _sweep()
    data = request.get_json(silent=True) or {}
    fid = str(data.get("id") or "")
    meta = _read_meta(fid)
    if not meta:
        return _fail("That upload was not found. It may have expired; upload it again.", 404)
    raw_map = data.get("mapping") or {}
    if not isinstance(raw_map, dict):
        return _fail("Invalid column mapping.")
    idx, used = {}, set()
    for role in ROLES:
        v = raw_map.get(role)
        if v is None or v == "":
            idx[role] = None
            continue
        try:
            v = int(v)
        except (TypeError, ValueError):
            return _fail("Invalid column mapping.")
        if v < 0 or v >= meta["ncols"]:
            return _fail("Invalid column mapping.")
        if v in used:
            return _fail("Each column can only be used for one role.")
        used.add(v)
        idx[role] = v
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
