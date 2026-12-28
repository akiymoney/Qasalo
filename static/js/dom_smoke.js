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

  console.log("\nPart 2: the temporary upload diagnostics are gone");
  const dsrc = fs.readFileSync("chat.js", "utf8");
  ok("chat.js has no diagnostics code, endpoint, storage key or panel", !/diag/i.test(dsrc) && !/sendBeacon/.test(dsrc) && !/sessionStorage/.test(dsrc) && !/probeFile|fileInfo|errInfo/.test(dsrc));
  const dstore = mkStore();
  const dpg = boot({ rich: true, store: dstore });
  ok("no Diagnostics panel or button on the page", !/Diagnostics/.test(dpg.body.textContent) && dpg.body.find(e => e.tag === "button" && /Diagnostics/i.test(e._text || "")).length === 0);
  dpg.fileInput.files = [{ name: "county.csv", size: 1000, lastModified: 1700000000000 }];
  (dpg.fileInput.listeners.change || []).forEach(f => f());
  await tick(); await tick();
  ok("upload still works", /File ready: county\.csv/.test(dpg.body.textContent) && dpg.calls.filter(c => c.url === "/api/csv/upload").length === 1);
  ok("nothing is sent to /api/diag and no beacon is used", dpg.calls.every(c => c.url !== "/api/diag") && dpg.beacons.length === 0);
  ok("nothing about the file or the page is written to browser storage", Object.keys(dstore.m).length === 0, JSON.stringify(Object.keys(dstore.m)));
  const dclick = boot();
  let clicked = 0; dclick.fileInput.click = () => { clicked++; };
  dclick.attach.click();
  ok("tapping the paperclip still opens the file picker", clicked === 1);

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
