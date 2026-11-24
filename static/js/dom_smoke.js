// Minimal fake DOM to prove chat.js loads, builds the upload card and report card, and sends the right requests.
const fs = require("fs"), vm = require("vm");
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.style = { cssText: "" }; this.listeners = {}; this._text = ""; this.hidden = false; this.attrs = {}; this.parentNode = null; this.value = ""; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(""); }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  insertBefore(c, ref) { c.parentNode = this; const i = this.children.indexOf(ref); this.children.splice(i < 0 ? 0 : i, 0, c); return c; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(x => x !== this); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  setAttribute(k, v) { this.attrs[k] = v; }
  click() { (this.listeners.click || []).forEach(f => f()); }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.find(pred, out)); return out; }
}
const body = new El("div"), input = new El("input"), sendBtn = new El("button"), wrap = new El("div");
wrap.appendChild(input); wrap.appendChild(sendBtn);
const doc = {
  getElementById: id => ({ "chat-body": body, "chat-text": input })[id],
  querySelector: sel => sel === ".chat-input .btn" ? sendBtn : null,
  createElement: t => new El(t),
  createTextNode: t => { const e = new El("#text"); e._text = t; return e; },
};
const calls = [];
const UP = { type: "csv_upload", id: "abcdefghijklmnop", filename: "county.csv", size_kb: 12, rows: 11, ragged: 1, blank: 1, delimiter: "comma",
  headers: ["Owner Name", "Mailing Address", "APN", "County", "Notes"],
  roles: [{ role: "owner", label: "Owner name" }, { role: "address", label: "Mailing address (street)" }, { role: "apn", label: "Parcel number (APN)" }, { role: "county", label: "County" }],
  mapping: { owner: { index: 0, confidence: "high" }, address: { index: 1, confidence: "low" }, apn: { index: 2, confidence: "high" }, county: { index: 3, confidence: "high" } } };
const REP = { type: "csv_report", id: "abcdefghijklmnop", run: "deadbeef", filename: "county.csv", total_rows: 11, blank_rows_skipped: 1,
  excluded: { dnc_file: 0, dnc_neon: 1, missing_address: 1, duplicates: 1, total: 3 }, retained: { total: 8, clean: 5, flagged: 3 },
  flagged_breakdown: [{ reason: "Possible Do Not Contact match", count: 1 }], reconciles: true,
  mapping: [{ role: "owner", label: "Owner name", header: "Owner Name" }, { role: "dnc", label: "Do Not Contact flag", header: null }],
  dnc: { status: "not_completed", detail: "The database could not be reached, so Do Not Contact screening could not run." },
  rules_not_run: ["Missing mailing address check: no address column is mapped."], notes: ["1 column(s) were not recognised and are kept unchanged."], has_review_file: true };
const fetchStub = async (url, opts) => {
  calls.push({ url, opts });
  const json = url.startsWith("/api/csv/upload") ? UP : url.startsWith("/api/csv/clean") ? REP : { headers: UP.headers, rows: [["A", "1 St", "9", "X", "n"]] };
  return { ok: true, json: async () => json };
};
const ctx = { document: doc, fetch: fetchStub, FormData: class { constructor() { this.d = {}; } append(k, v) { this.d[k] = v; } }, encodeURIComponent, Number, JSON, window: {}, console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("chat.js", "utf8"), ctx);
const tick = () => new Promise(r => setTimeout(r, 5));
(async () => {
  let fail = 0; const ok = (l, c) => { console.log(c ? "  PASS" : "  FAIL", l); if (!c) fail++; };
  const attach = wrap.children.find(c => c.attrs["aria-label"] === "Upload a CSV to clean");
  const fileInput = wrap.children.find(c => c.type === "file");
  ok("paperclip button added before the text box", attach && wrap.children.indexOf(attach) < wrap.children.indexOf(input));
  ok("hidden file input has no accept filter (server validates the extension)", fileInput && !fileInput.accept && fileInput.style.display === "none");
  fileInput.files = [{ name: "county.csv", size: 1000 }];
  (fileInput.listeners.change || []).forEach(f => f());
  await tick();
  ok("upload posted to /api/csv/upload", calls[0] && calls[0].url === "/api/csv/upload" && calls[0].opts.method === "POST");
  const text = body.textContent;
  ok("upload card shows file, rows, privacy note", /File ready: county\.csv/.test(text) && /11 rows/.test(text) && /AI never sees this file/.test(text));
  ok("low-confidence mapping is highlighted", /Mailing address \(street\)\s+\u26A0 please check/.test(text));
  ok("wrong-column-count warning shown", /1 row\(s\) have the wrong number of columns/.test(text));
  ok("no cell values on the card until sample is requested", !/1 St/.test(text));
  const sampleBtn = body.find(e => e.tag === "button" && e._text === "Show sample")[0];
  sampleBtn.click(); await tick();
  ok("sample fetched only after tap", calls.some(c => c.url.startsWith("/api/csv/sample")) && /1 St/.test(body.textContent));
  const go = body.find(e => e.className === "btn" && e._text === "Confirm mapping and clean")[0];
  go.click(); await tick();
  const clean = calls.find(c => c.url === "/api/csv/clean");
  const sent = JSON.parse(clean.opts.body);
  ok("clean sends confirmed mapping, county and DNC flag", sent.id === UP.id && sent.mapping.owner === 0 && sent.mapping.address === 1 && sent.dnc_neon === true, JSON.stringify(sent));
  const t2 = body.textContent;
  ok("report shows counts and reconciliation", /Removed: 3/.test(t2) && /Kept: 8/.test(t2) && /Counts reconcile/.test(t2));
  ok("unscreened DNC shown as NOT completed", /Do Not Contact screening NOT completed/.test(t2));
  ok("rules not run are listed", /Not run: Missing mailing address check/.test(t2));
  const links = body.find(e => e.tag === "a");
  ok("two download links with safe URLs", links.length === 2 && links[0].href === "/api/csv/download/abcdefghijklmnop/deadbeef/clean" && links[1].href.endsWith("/review"));
  ok("filenames/headers rendered as text, not HTML", !body.find(e => e.tag === "script").length);
  console.log(fail ? "\n" + fail + " FAILED" : "\nAll chat.js smoke checks passed");
  process.exit(fail ? 1 : 0);
})();
