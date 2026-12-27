// Minimal fake DOM to prove chat.js loads, builds the upload card and report card, and sends the right requests.
// Part 2 covers the TEMPORARY upload diagnostics logger.
const fs = require("fs"), vm = require("vm");
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.style = { cssText: "" }; this.listeners = {}; this._text = ""; this.hidden = false; this.attrs = {}; this.parentNode = null; this.value = ""; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(""); }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  insertBefore(c, ref) { c.parentNode = this; const i = this.children.indexOf(ref); this.children.splice(i < 0 ? 0 : i, 0, c); return c; }
  scrollIntoView(o) { this.scrolledTo = o; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(x => x !== this); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  setAttribute(k, v) { this.attrs[k] = v; }
  click() { (this.listeners.click || []).forEach(f => f()); }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.find(pred, out)); return out; }
}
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

// Save-step replies (what /api/csv/save returns). Only ids go up; only statuses and counts come back.
const SAVE_NC = { type: "csv_save", id: "abcdefghijklmnop", run: "deadbeef", cleaning_status: "completed", storage_status: "not_configured", rules_version: "1",
  message: "Saving is not set up yet (object storage is not configured). Your cleaned file is still available to download.", files: {} };
const f_ok = { status: "saved", detail: "Saved and verified.", size_bytes: 10, sha256: "ab" };
const SAVE_OK = { type: "csv_save", id: "abcdefghijklmnop", run: "deadbeef", cleaning_status: "completed", storage_status: "saved", rules_version: "1",
  message: "Saved: the files are stored with the run record.", files: { original: f_ok, clean: f_ok, review: f_ok } };

// Builds a fresh page. rich=true supplies window/document events, sessionStorage, navigator, performance.
function boot(o) {
  o = o || {};
  const body = new El("div"), input = new El("input"), sendBtn = new El("button"), wrap = new El("div");
  wrap.appendChild(input); wrap.appendChild(sendBtn);
  const calls = [], docH = {}, winH = {};
  const doc = {
    getElementById: id => ({ "chat-body": body, "chat-text": input })[id],
    querySelector: sel => sel === ".chat-input .btn" ? sendBtn : null,
    createElement: t => new El(t),
    createTextNode: t => { const e = new El("#text"); e._text = t; return e; },
  };
  const win = {};
  const clip = { text: null, fail: false };
  const beacons = [];
  if (o.rich) {
    doc.visibilityState = "visible";
    doc.addEventListener = (t, f) => (docH[t] = docH[t] || []).push(f);
    win.addEventListener = (t, f) => (winH[t] = winH[t] || []).push(f);
    win.sessionStorage = o.store;
  }
  const fetchStub = o.fetch || (async (url, opts) => {
    const json = url.startsWith("/api/csv/upload") ? UP : url.startsWith("/api/csv/clean") ? REP : url.startsWith("/api/csv/save") ? SAVE_NC : { headers: UP.headers, rows: [["A", "1 St", "9", "X", "n"]] };
    return { ok: true, status: 200, json: async () => json };
  });
  const ctx = { document: doc, fetch: async (u, op) => { calls.push({ url: u, opts: op }); return fetchStub(u, op); }, FormData: class { constructor() { this.d = {}; } append(k, v) { this.d[k] = v; } }, encodeURIComponent, Number, JSON, window: win, console };
  if (o.rich) {
    ctx.Blob = class { constructor(parts, opts) { this.parts = parts; this.type = opts && opts.type; } };
    ctx.navigator = { userAgent: "TestUA/1.0", clipboard: { writeText: async t => { if (clip.fail) throw new Error("denied"); clip.text = t; } } };
    if (!o.noBeacon) ctx.navigator.sendBeacon = (url, blob) => { if (o.beaconThrows) throw new Error("beacon blocked"); beacons.push({ url, type: blob.type, text: blob.parts.join("") }); return true; };
    ctx.performance = { getEntriesByType: () => [{ type: "navigate" }] };
  }
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync("chat.js", "utf8"), ctx);
  return { body, input, wrap, calls, doc, win, docH, winH, clip, beacons, ctx,
    attach: wrap.children.find(c => c.attrs["aria-label"] === "Upload a CSV to clean"),
    fileInput: wrap.children.find(c => c.type === "file") };
}
const tick = () => new Promise(r => setTimeout(r, 5));
function mkStore(failSet) {
  const m = {};
  return { m, getItem: k => (k in m ? m[k] : null), setItem: (k, v) => { if (failSet && failSet.fail) throw new Error("quota"); m[k] = v; } };
}
function mkFile(name, size, readOk) {
  return { name, size, type: "text/csv", lastModified: 1700000000000,
    slice() { return { arrayBuffer: readOk === false ? async () => { throw new Error("NotReadableError") } : async () => new ArrayBuffer(1024) }; } };
}
function pick(p, file) { p.fileInput.files = [file]; (p.fileInput.listeners.change || []).forEach(f => f()); }
function events(store) { return JSON.parse(store.m["qasalo_diag_v1"] || "[]"); }
function names(store) { return events(store).map(e => e.e); }
function inOrder(list, expected) { let i = 0; for (const n of list) { if (n === expected[i]) i++; } return i === expected.length; }

(async () => {
  let fail = 0; const ok = (l, c, extra) => { console.log(c ? "  PASS" : "  FAIL", l, c ? "" : (extra || "")); if (!c) fail++; };

  console.log("Part 1: upload and report cards (browser without lifecycle events or storage)");
  const p = boot();
  const attach = p.attach, fileInput = p.fileInput, wrap = p.wrap, input = p.input, body = p.body, calls = p.calls;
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

  console.log("\nPart 2: diagnostics logger");
  // 2a. normal flow
  const store = mkStore();
  const a = boot({ rich: true, store });
  ok("loading chat.js logs chat_js_loaded with navigation type", events(store)[0] && events(store)[0].e === "chat_js_loaded" && events(store)[0].d.nav === "navigate" && events(store)[0].d.visibility === "visible");
  a.attach.click();
  pick(a, mkFile("county.csv", 2048, true));
  await tick(); await tick();
  const n1 = names(store);
  ok("event order: click, picker, selection, handleFile, upload start, response, parsed, success, exit",
    inOrder(n1, ["paperclip_click", "picker_open_called", "picker_change", "file_selected", "handleFile_enter", "upload_request_started", "upload_response", "upload_body_parsed", "upload_succeeded", "handleFile_exit"]), n1.join(","));
  const sel = events(store).find(e => e.e === "file_selected").d;
  ok("file metadata logged: name, size, MIME type, lastModified", sel.name === "county.csv" && sel.size === 2048 && sel.type === "text/csv" && sel.lastModified === "2023-11-14T22:13:20.000Z", JSON.stringify(sel));
  const pr = events(store).find(e => e.e === "file_probe");
  ok("file readability test logged as readable", pr && pr.d.ok === true && pr.d.bytes === 1024, JSON.stringify(pr));
  const resp = events(store).find(e => e.e === "upload_response").d;
  ok("response status and ok flag logged", resp.status === 200 && resp.ok === true);
  const ev = events(store);
  ok("every event has an increasing sequence number and an ISO timestamp", ev.every((e, i) => (i === 0 || e.n === ev[i - 1].n + 1) && /^\d{4}-\d\d-\d\dT[\d:.]+Z$/.test(e.t)));
  ok("upload still reached the server exactly as before", a.calls.length === 1 && a.calls[0].url === "/api/csv/upload" && /File ready: county\.csv/.test(a.body.textContent));

  // 2b. privacy: sample tap shows cell values on screen but never in storage
  const sb = a.body.find(e => e.tag === "button" && e._text === "Show sample")[0];
  sb.click(); await tick();
  const raw = store.m["qasalo_diag_v1"];
  ok("cell values are on screen after the sample tap", /1 St/.test(a.body.textContent));
  ok("stored diagnostics contain no cell values, headers or file contents", !/1 St/.test(raw) && !/Mailing Address/.test(raw) && !/Owner Name/.test(raw));

  // 2c. unreadable file: logged, upload behaviour unchanged
  const s2 = mkStore(); const b = boot({ rich: true, store: s2 });
  pick(b, mkFile("locked.csv", 500, false)); await tick(); await tick();
  const pb = events(s2).find(e => e.e === "file_probe");
  ok("unreadable file: probe logs ok:false with an error name", pb && pb.d.ok === false && pb.d.msg === "NotReadableError", JSON.stringify(pb));
  ok("unreadable file: upload is still attempted, as before", b.calls.length === 1 && b.calls[0].url === "/api/csv/upload");

  // 2d. transport failure
  const s3 = mkStore();
  const c = boot({ rich: true, store: s3, fetch: async () => { throw new TypeError("Failed to fetch"); } });
  pick(c, mkFile("x.csv", 10, true)); await tick(); await tick();
  const uf = events(s3).find(e => e.e === "upload_failed");
  ok("fetch rejection logged as upload_failed with the error", uf && uf.d.name === "TypeError" && uf.d.msg === "Failed to fetch", JSON.stringify(uf));
  ok("transport failure: same message shown to the user", /Connection problem\. Nothing was uploaded\./.test(c.body.textContent));
  ok("handleFile_exit still logged after a failure", names(s3).includes("handleFile_exit"));

  // 2e. server rejection: status logged, message text NOT logged
  const s4 = mkStore();
  const d = boot({ rich: true, store: s4, fetch: async () => ({ ok: false, status: 400, json: async () => ({ error: "SECRET-ROW-VALUE" }) }) });
  pick(d, mkFile("bad.csv", 10, true)); await tick(); await tick();
  const ur = events(s4).find(e => e.e === "upload_rejected");
  ok("server rejection logged with status", ur && ur.d.status === 400, JSON.stringify(ur));
  ok("server message text is shown to the user but never stored", /SECRET-ROW-VALUE/.test(d.body.textContent) && !/SECRET-ROW-VALUE/.test(s4.m["qasalo_diag_v1"]));

  // 2f. picker cancel and empty selection
  const s5 = mkStore(); const e5 = boot({ rich: true, store: s5 });
  (e5.fileInput.listeners.cancel || []).forEach(f => f());
  e5.fileInput.files = []; (e5.fileInput.listeners.change || []).forEach(f => f());
  ok("picker cancel and empty selection are logged", names(s5).includes("picker_cancel") && events(s5).some(e => e.e === "picker_change" && e.d.files === 0));
  ok("no upload is attempted for an empty selection", e5.calls.length === 0);

  // 2g. lifecycle and errors
  const s6 = mkStore(); const f = boot({ rich: true, store: s6 });
  f.doc.visibilityState = "hidden"; f.docH.visibilitychange.forEach(h => h());
  f.docH.freeze.forEach(h => h()); f.docH.resume.forEach(h => h());
  f.winH.pagehide.forEach(h => h({ persisted: true })); f.winH.pageshow.forEach(h => h({ persisted: false }));
  f.winH.beforeunload.forEach(h => h());
  f.winH.error.forEach(h => h({ message: "boom", lineno: 5, colno: 7, filename: "https://x/y.js" }));
  f.winH.unhandledrejection.forEach(h => h({ reason: new Error("rejected") }));
  const l6 = events(s6);
  ok("visibilitychange logs the new state", l6.some(e => e.e === "visibilitychange" && e.d.state === "hidden"));
  ok("freeze, resume, pagehide, pageshow, beforeunload logged", ["freeze", "resume", "pagehide", "pageshow", "beforeunload"].every(n => l6.some(e => e.e === n)));
  ok("pagehide records whether the page was cached", l6.find(e => e.e === "pagehide").d.persisted === true);
  ok("window errors and unhandled rejections logged", l6.some(e => e.e === "js_error" && e.d.msg === "boom" && e.d.line === 5) && l6.some(e => e.e === "unhandled_rejection" && e.d.msg === "rejected"));
  ok("error script URL is not stored", !/y\.js/.test(s6.m["qasalo_diag_v1"]));

  // 2h. survives a reload; capped at 300
  const before = events(store); const lastN = before[before.length - 1].n;
  const g = boot({ rich: true, store });
  const after = events(store);
  ok("events survive a reload and the sequence continues", after.length === before.length + 1 && after[after.length - 1].e === "chat_js_loaded" && after[after.length - 1].d.prior_events === before.length && after[after.length - 1].n === lastN + 1);
  for (let i = 0; i < 350; i++) g.docH.visibilitychange.forEach(h => h());
  ok("log is capped at the latest 300 events", events(store).length === 300 && events(store)[299].n === lastN + 351);

  // 2i. panel
  const s7 = mkStore(); const h = boot({ rich: true, store: s7 });
  h.attach.click();
  const toggle = h.body.find(e => e.tag === "button" && /^Diagnostics/.test(e._text))[0];
  ok("Diagnostics toggle shows the event count", toggle && /Diagnostics \(\d+\)/.test(toggle._text), toggle && toggle._text);
  ok("trace is hidden until the toggle is tapped", !/paperclip_click/.test(h.body.textContent));
  toggle.click();
  ok("tapping shows the trace", /paperclip_click/.test(h.body.textContent) && /chat_js_loaded/.test(h.body.textContent));
  const copyBtn = h.body.find(e => e.tag === "button" && e._text === "Copy Diagnostics")[0];
  copyBtn.click(); await tick();
  ok("Copy Diagnostics puts the full trace on the clipboard", h.clip.text && /paperclip_click/.test(h.clip.text) && /#1 /.test(h.clip.text));
  ok("copy confirmation is shown", /Copied \d+ events/.test(h.body.textContent));
  h.clip.fail = true; copyBtn.click(); await tick();
  ok("blocked clipboard falls back to manual selection", /Copy is blocked here/.test(h.body.textContent));
  const clr = h.body.find(e => e.tag === "button" && e._text === "Clear")[0];
  clr.click();
  ok("Clear empties the stored trace", events(s7).length === 0);

  // 2j. logger can never break the app
  const flaky = { fail: true }; const s8 = mkStore(flaky);
  const k = boot({ rich: true, store: s8 });
  pick(k, mkFile("ok.csv", 10, true)); await tick(); await tick();
  ok("blocked or full sessionStorage: upload still works", /File ready: county\.csv/.test(k.body.textContent));
  const s9 = mkStore(); s9.m["qasalo_diag_v1"] = "{not json";
  let loaded = true; try { const l = boot({ rich: true, store: s9 }); pick(l, mkFile("ok.csv", 10, true)); await tick(); await tick(); loaded = /File ready/.test(l.body.textContent); } catch (e) { loaded = false; }
  ok("corrupt stored trace is ignored and chat still works", loaded && events(s9)[0].e === "chat_js_loaded");


  // 2k. every event is also sent to the server (Render logs) via sendBeacon
  const s10 = mkStore(); const q = boot({ rich: true, store: s10 });
  q.attach.click();
  pick(q, mkFile("county.csv", 2048, true)); await tick(); await tick();
  const sentEv = q.beacons.map(b => JSON.parse(b.text));
  const storedEv = events(s10);
  ok("each stored event was sent to /api/diag as JSON", q.beacons.length === storedEv.length && q.beacons.every(b => b.url === "/api/diag" && b.type === "application/json"), q.beacons.length + " vs " + storedEv.length);
  ok("sent events carry the same sequence number, time, name and data as the panel", sentEv.every((m, i) => m.n === storedEv[i].n && m.t === storedEv[i].t && m.e === storedEv[i].e && JSON.stringify(m.d) === JSON.stringify(storedEv[i].d)));
  ok("one page id per page load, valid for the server", sentEv.every(m => m.pl === sentEv[0].pl) && /^[a-z0-9]{4,16}$/.test(sentEv[0].pl) && sentEv[0].d.page === sentEv[0].pl);
  const q2 = boot({ rich: true, store: s10 });
  ok("a reload gets a new page id", JSON.parse(q2.beacons[0].text).pl !== sentEv[0].pl);
  q.body.find(e => e.tag === "button" && e._text === "Show sample")[0].click(); await tick();
  const allSent = q.beacons.map(b => b.text).join("\n");
  ok("nothing sent to the server contains cell values, headers or file contents", !/1 St/.test(allSent) && !/Mailing Address/.test(allSent) && !/Owner Name/.test(allSent));
  const s11 = mkStore();
  const r1 = boot({ rich: true, store: s11, fetch: async () => ({ ok: false, status: 400, json: async () => ({ error: "SECRET-ROW-VALUE" }) }) });
  pick(r1, mkFile("bad.csv", 10, true)); await tick(); await tick();
  ok("server error text is never sent back to the server logs", !/SECRET-ROW-VALUE/.test(r1.beacons.map(b => b.text).join("")));
  ok("lifecycle events are sent too", (() => { r1.docH.visibilitychange.forEach(h => h()); r1.winH.pagehide.forEach(h => h({ persisted: false })); return r1.beacons.some(b => /"e":"pagehide"/.test(b.text)) && r1.beacons.some(b => /"e":"visibilitychange"/.test(b.text)); })());
  const nb = boot({ rich: true, store: mkStore(), noBeacon: true });
  pick(nb, mkFile("ok.csv", 10, true)); await tick(); await tick();
  ok("no sendBeacon in this browser: upload and panel still work", /File ready: county\.csv/.test(nb.body.textContent));
  const tb = boot({ rich: true, store: mkStore(), beaconThrows: true });
  pick(tb, mkFile("ok.csv", 10, true)); await tick(); await tick();
  ok("sendBeacon throwing never breaks the upload", /File ready: county\.csv/.test(tb.body.textContent));
  ok("beacon requests are the only extra network calls (fetch is untouched)", q.calls.every(c => !/\/api\/diag/.test(c.url)));

  console.log("\nPart 3: saving a run (separate step after the report)");
  const defaultFetch = async (url) => ({ ok: true, status: 200, json: async () => url.startsWith("/api/csv/upload") ? UP : url.startsWith("/api/csv/clean") ? REP : SAVE_NC });
  async function runFlow(saveFn) {
    const pg = boot({ fetch: async (url, opts) => url.startsWith("/api/csv/save") ? saveFn(url, opts) : defaultFetch(url) });
    pg.fileInput.files = [{ name: "county.csv", size: 1000 }];
    (pg.fileInput.listeners.change || []).forEach(f => f());
    await tick();
    pg.body.find(e => e.className === "btn" && e._text === "Confirm mapping and clean")[0].click();
    await tick(); await tick(); await tick();
    return pg;
  }
  const respond = (obj, status) => async () => ({ ok: !status || status < 400, status: status || 200, json: async () => obj });
  const saveCalls = pg => pg.calls.filter(c => c.url === "/api/csv/save");
  const retryBtn = pg => pg.body.find(e => e.tag === "button" && e._text === "Try saving again");

  // 3a. default flow from Part 1 (stub answers not_configured)
  const firstSave = calls.findIndex(c => c.url === "/api/csv/save");
  ok("no save request is made before cleaning finishes", firstSave > calls.findIndex(c => c.url === "/api/csv/clean") && calls.findIndex(c => c.url === "/api/csv/save") !== -1);
  ok("exactly one save request per cleaning run", calls.filter(c => c.url === "/api/csv/save").length === 1);
  const saveBody = JSON.parse(calls[firstSave].opts.body);
  ok("save request carries only the upload id and run id (no cell values)", JSON.stringify(Object.keys(saveBody).sort()) === '["id","run"]' && saveBody.id === REP.id && saveBody.run === REP.run, JSON.stringify(saveBody));
  ok("save request is a POST with JSON", calls[firstSave].opts.method === "POST" && calls[firstSave].opts.headers["Content-Type"] === "application/json");

  // 3b. not configured
  const nc = await runFlow(respond(SAVE_NC));
  ok("not_configured is shown as 'not set up', not as a failure", /Saving is not set up yet/.test(nc.body.textContent) && !/not saved/i.test(nc.body.textContent));
  ok("not_configured offers no retry button", retryBtn(nc).length === 0);
  ok("downloads still present when saving is not configured", nc.body.find(e => e.tag === "a").length === 2 && /Counts reconcile/.test(nc.body.textContent));

  // 3c. saved
  const sv = await runFlow(respond(SAVE_OK));
  const sv_t = sv.body.textContent;
  ok("saved: per-file status shown for original, cleaned and needs-review", /Original: saved/.test(sv_t) && /Cleaned: saved/.test(sv_t) && /Needs-review: saved/.test(sv_t));
  ok("saved: no retry button", retryBtn(sv).length === 0);

  // 3d. review file not needed
  const nr = await runFlow(respond(Object.assign({}, SAVE_OK, { files: { original: f_ok, clean: f_ok, review: { status: "not_applicable", detail: "No rows needed review." } } })));
  ok("review not applicable is shown as 'not needed'", /Needs-review: not needed/.test(nr.body.textContent) && /Original: saved/.test(nr.body.textContent));

  // 3e. partial, then retry succeeds
  let attempt = 0;
  const pr3 = await runFlow(async () => {
    attempt++;
    const body = attempt === 1
      ? Object.assign({}, SAVE_OK, { storage_status: "partial", message: "Some files were saved and some were not. Saving again will retry only the missing ones.",
          files: { original: f_ok, clean: f_ok, review: { status: "failed", detail: "Storage error (EndpointConnectionError)." } } })
      : SAVE_OK;
    return { ok: true, status: 200, json: async () => body };
  });
  ok("partial: failed file is named with its reason", /Needs-review: not saved \(Storage error/.test(pr3.body.textContent) && /Original: saved/.test(pr3.body.textContent));
  ok("partial: retry button offered", retryBtn(pr3).length === 1);
  retryBtn(pr3)[0].click(); await tick(); await tick();
  ok("retry sends a second save request with the same ids only", saveCalls(pr3).length === 2 && saveCalls(pr3)[1].opts.body === saveCalls(pr3)[0].opts.body);
  ok("retry that succeeds shows saved and removes the retry button", /Needs-review: saved/.test(pr3.body.textContent) && retryBtn(pr3).length === 0);

  // 3f. server says nothing could be saved
  const fl = await runFlow(respond(Object.assign({}, SAVE_OK, { storage_status: "failed", message: "Nothing could be saved. Your cleaned file is still available to download.", files: {} })));
  ok("failed: honest message and retry offered", /Nothing could be saved/.test(fl.body.textContent) && retryBtn(fl).length === 1);

  // 3g. error replies and network trouble never hide the report or downloads
  const er = await runFlow(respond({ error: "That run was not found. It may have expired; run the cleaning again." }, 404));
  ok("404 error text is shown and the report stays", /That run was not found/.test(er.body.textContent) && /Counts reconcile/.test(er.body.textContent));
  const e401 = await runFlow(respond({ reply: "Your session expired. Reload the page and log in.", cards: [] }, 401));
  ok("401 shows the session message", /Your session expired/.test(e401.body.textContent));
  const net = await runFlow(async () => { throw new Error("offline"); });
  ok("network failure: says it could not confirm, keeps downloads, offers retry",
    /Couldn't confirm the save/.test(net.body.textContent) && net.body.find(e => e.tag === "a").length === 2 && retryBtn(net).length === 1);
  const junk = await runFlow(async () => ({ ok: true, status: 200, json: async () => { throw new Error("bad json"); } }));
  ok("unreadable save reply does not break the page", /Couldn't confirm the save/.test(junk.body.textContent) && /Counts reconcile/.test(junk.body.textContent));

  // 3h. server text is rendered as text, never as HTML
  const xss = await runFlow(respond(Object.assign({}, SAVE_OK, { message: "<script>x</script>" })));
  ok("save message is rendered as text, not HTML", xss.body.find(e => e.tag === "script").length === 0 && /<script>x<\/script>/.test(xss.body.textContent));


  console.log("\nPart 4: Qalo cleans a list from chat (csv_report card)");
  const CONTACT = { type: "contact", name: "Pat Example", phone: "555-0100", email: "p@example.com", mailing_address: "1 Test St", properties: [] };
  async function chatFlow(cards, saveFn) {
    const pg = boot({ fetch: async (url, opts) => {
      if (url === "/api/chat") return { ok: true, status: 200, json: async () => ({ reply: "Cleaned county.csv: 11 rows, 3 removed, 8 kept.", cards }) };
      if (url.startsWith("/api/csv/save")) return saveFn ? saveFn(url, opts) : { ok: true, status: 200, json: async () => SAVE_OK };
      return defaultFetch(url);
    } });
    pg.input.value = "clean my list";
    (pg.input.listeners.keydown || []).forEach(f => f({ key: "Enter" }));
    await tick(); await tick(); await tick(); await tick();
    return pg;
  }
  const qa = await chatFlow([{ type: "csv_report", report: REP }]);
  const qt = qa.body.textContent;
  ok("Qalo's reply text is shown", /Cleaned county\.csv: 11 rows/.test(qt));
  ok("the same report card appears under the reply (counts, reconcile line)", /Cleaning report: county\.csv/.test(qt) && /Removed: 3/.test(qt) && /Kept: 8/.test(qt) && /Counts reconcile/.test(qt));
  const qlinks = qa.body.find(e => e.tag === "a");
  ok("download links are on the card", qlinks.length === 2 && qlinks[0].href === "/api/csv/download/abcdefghijklmnop/deadbeef/clean" && qlinks[1].href.endsWith("/review"));
  ok("the chat request carried only the conversation", qa.calls.filter(c => c.url === "/api/chat").length === 1 && Object.keys(JSON.parse(qa.calls[0].opts.body)).join() === "messages");
  ok("exactly one save request, started after the card, with ids only", qa.calls.filter(c => c.url === "/api/csv/save").length === 1
    && JSON.stringify(Object.keys(JSON.parse(qa.calls.find(c => c.url === "/api/csv/save").opts.body)).sort()) === '["id","run"]');
  ok("per-file save status shown on Qalo's card", /Original: saved/.test(qt) && /Cleaned: saved/.test(qt));
  ok("the page did not run its own cleaning (Qalo did it on the server)", !qa.calls.some(c => c.url === "/api/csv/clean" || c.url === "/api/csv/upload"));
  const lightCards = qa.body.find(e => e.className === "msg gm" && /#fff/i.test(e.style.background || ""));
  ok("light cards set dark text, so the report is readable on the light card", lightCards.length >= 1 && lightCards.every(e => /^#14204a$/i.test(e.style.color || "")));
  const qn = await chatFlow([{ type: "csv_report", report: REP }], respond(SAVE_NC));
  ok("storage not set up: Qalo's card says so in plain words and keeps downloads", /Saving is not set up yet/.test(qn.body.textContent) && qn.body.find(e => e.tag === "a").length === 2);
  const qc = await chatFlow([CONTACT]);
  ok("contact cards still render as before", /Pat Example/.test(qc.body.textContent) && !qc.calls.some(c => c.url === "/api/csv/save"));
  const q0 = await chatFlow([]);
  ok("a reply with no cards makes no save request", /Cleaned county\.csv/.test(q0.body.textContent) && !q0.calls.some(c => c.url === "/api/csv/save"));

  console.log("\nPart 5: Qalo cleans a file that is on the page (mapping panel and scroll)");
  async function uploadThenChat(cards) {
    const pg = boot({ fetch: async (url, opts) => {
      if (url === "/api/chat") return { ok: true, status: 200, json: async () => ({ reply: "Cleaned county.csv: 11 rows, 3 removed, 8 kept.", cards }) };
      return defaultFetch(url);
    } });
    pg.fileInput.files = [{ name: "county.csv", size: 1000 }];
    (pg.fileInput.listeners.change || []).forEach(f => f());
    await tick();
    pg.input.value = "clean this list";
    (pg.input.listeners.keydown || []).forEach(f => f({ key: "Enter" }));
    await tick(); await tick(); await tick(); await tick();
    return pg;
  }
  const upCard = pg => pg.body.find(e => e.className === "msg gm" && /File ready/.test(e.textContent))[0];
  const u1 = await uploadThenChat([{ type: "csv_report", report: REP }]);
  ok("mapping panel is visible after the upload, before Qalo cleans", !!upCard(u1));
  ok("once Qalo cleans that file, its mapping panel is hidden", upCard(u1).style.display === "none");
  const reply1 = u1.body.find(e => e.className === "msg gm" && /^Cleaned county\.csv/.test(e._text))[0];
  ok("chat scrolls to the start of Qalo's reply, not the bottom of the report", reply1 && reply1.scrolledTo && reply1.scrolledTo.block === "start");
  ok("the report card is still shown", /Cleaning report: county\.csv/.test(u1.body.textContent));
  const u2 = await uploadThenChat([]);
  ok("a reply with no csv_report leaves the mapping panel alone", upCard(u2).style.display !== "none");
  const OTHER = Object.assign({}, REP, { id: "zzzzzzzzzzzzzzzz" });
  const u3 = await uploadThenChat([{ type: "csv_report", report: OTHER }]);
  ok("a report for a different file does not hide this file's panel", upCard(u3).style.display !== "none");

  console.log(fail ? "\n" + fail + " FAILED" : "\nAll chat.js smoke checks passed");
  process.exit(fail ? 1 : 0);
})();
