// QASALO: chat with Qalo: contact cards and confirm cards
(function () {
  const body = document.getElementById("chat-body");
  const input = document.getElementById("chat-text");
  const sendBtn = document.querySelector(".chat-input .btn");
  const history = [];
  let busy = false;

  input.disabled = false;
  sendBtn.disabled = false;
  input.placeholder = "Ask Qalo...";
  body.innerHTML = "";

  // Paperclip: upload a CSV to clean. File contents never go to the AI.
  const MAX_UPLOAD = 25 * 1024 * 1024;
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.style.display = "none";
  const attach = document.createElement("button");
  attach.type = "button";
  attach.title = "Upload a CSV to clean";
  attach.setAttribute("aria-label", "Upload a CSV to clean");
  attach.textContent = "\uD83D\uDCCE";
  attach.style.cssText =
    "font:inherit;font-size:1.2rem;width:44px;height:44px;flex:none;border-radius:50%;" +
    "border:1px solid rgba(20,32,74,0.2);background:#fff;cursor:pointer;";
  if (input.parentNode) {
    input.parentNode.insertBefore(attach, input);
    input.parentNode.appendChild(fileInput);
  }
  attach.addEventListener("click", function () { fileInput.click(); });
  fileInput.addEventListener("change", function () {
    const f = fileInput.files && fileInput.files[0];
    fileInput.value = "";
    if (f) handleFile(f);
  });

  // Ask the home-screen tiles and pipeline to re-read Neon right now.
  function refreshTiles() {
    try {
      if (window.QasaloDashboard) window.QasaloDashboard.refresh();
    } catch (err) { /* tiles are optional; never break chat */ }
  }

  function add(role, text) {
    const div = document.createElement("div");
    div.className = "msg " + (role === "user" ? "you" : "gm");
    div.style.whiteSpace = "pre-wrap";
    div.textContent = text;
    body.appendChild(div);
    body.scrollTop = body.scrollHeight;
    return div;
  }

  function line(label, value, href) {
    const row = document.createElement("div");
    row.style.margin = "3px 0";
    const lab = document.createElement("span");
    lab.textContent = label + " ";
    lab.style.opacity = "0.65";
    lab.style.fontSize = "0.75rem";
    row.appendChild(lab);
    if (href) {
      const a = document.createElement("a");
      a.href = href;
      a.textContent = value;
      a.style.color = "#3b3fd8";
      a.style.fontWeight = "600";
      row.appendChild(a);
    } else {
      row.appendChild(document.createTextNode(value));
    }
    return row;
  }

  function cardShell(bg, border) {
    const card = document.createElement("div");
    card.className = "msg gm";
    card.style.background = bg;
    card.style.color = "#14204a";   // dark text: these cards are light, the panel text is light
    card.style.border = "1px solid " + border;
    card.style.maxWidth = "92%";
    card.style.fontSize = "0.88rem";
    return card;
  }

  function addContact(c) {
    const card = cardShell("#ffffff", "rgba(20,32,74,0.15)");
    const title = document.createElement("div");
    title.textContent = c.name;
    title.style.fontWeight = "700";
    title.style.marginBottom = "4px";
    card.appendChild(title);
    if (c.phone) card.appendChild(line("Phone", c.phone, "tel:" + c.phone.replace(/[^0-9+]/g, "")));
    if (c.email) card.appendChild(line("Email", c.email, "mailto:" + c.email));
    if (c.mailing_address) card.appendChild(line("Mail", c.mailing_address));
    if (c.properties && c.properties.length) {
      card.appendChild(line("Properties", c.properties.join(", ")));
    }
    if (!c.phone && !c.email && !c.mailing_address) {
      card.appendChild(line("", "No contact details on file."));
    }
    body.appendChild(card);
  }

  function addConfirm(c) {
    const card = cardShell(c.destructive ? "#fdeceb" : "#fff8e6",
                           c.destructive ? "rgba(179,38,30,0.45)" : "rgba(180,120,0,0.4)");
    const title = document.createElement("div");
    title.textContent = c.title || (c.destructive ? "Please confirm destructive reset" : "Please confirm");
    title.style.fontWeight = "700";
    title.style.marginBottom = "2px";
    card.appendChild(title);

    if (c.id) {
      const batchRow = document.createElement("div");
      batchRow.textContent = "Batch ID: " + c.id;
      batchRow.style.cssText = "margin:0 0 6px;font-size:0.74rem;opacity:0.75;font-family:monospace;";
      card.appendChild(batchRow);
    }

    (c.lines || []).forEach(function (t) {
      const row = document.createElement("div");
      row.textContent = "\u2022 " + t;
      row.style.margin = "3px 0";
      card.appendChild(row);
    });
    (c.detail || []).forEach(function (d) {
      const row = document.createElement("div");
      row.textContent = "  - " + d;
      row.style.cssText = "margin:2px 0 2px 10px;font-size:0.78rem;opacity:0.85;";
      card.appendChild(row);
    });

    let typedInput = null;
    if (c.phrase) {
      const hint = document.createElement("div");
      hint.textContent = "Type \"" + c.phrase + "\" to enable Confirm:";
      hint.style.cssText = "margin:8px 0 4px;font-size:0.8rem;font-weight:600;color:#b3261e;";
      card.appendChild(hint);
      typedInput = document.createElement("input");
      typedInput.type = "text";
      typedInput.placeholder = c.phrase;
      typedInput.style.cssText =
        "width:100%;font:inherit;font-size:0.82rem;padding:6px 10px;border-radius:8px;" +
        "border:1px solid rgba(179,38,30,0.45);background:#fff;";
      card.appendChild(typedInput);
    }

    const actions = document.createElement("div");
    actions.style.display = "flex";
    actions.style.gap = "8px";
    actions.style.marginTop = "10px";

    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "btn";
    yes.textContent = "Confirm";
    if (c.phrase) yes.disabled = true;
    const no = document.createElement("button");
    no.type = "button";
    no.textContent = "Cancel";
    no.style.cssText =
      "font:inherit;padding:10px 18px;border-radius:999px;border:1px solid rgba(20,32,74,0.25);background:#fff;cursor:pointer;";
    actions.appendChild(yes);
    actions.appendChild(no);
    card.appendChild(actions);

    if (typedInput) {
      typedInput.addEventListener("input", function () {
        yes.disabled = typedInput.value.trim() !== c.phrase;
      });
    }

    const result = document.createElement("div");
    result.style.marginTop = "8px";
    result.style.fontWeight = "600";
    card.appendChild(result);

    async function decide(decision) {
      yes.disabled = true;
      no.disabled = true;
      if (typedInput) typedInput.disabled = true;
      let msg;
      try {
        const payload = { id: c.id, decision: decision };
        if (typedInput) payload.typed = typedInput.value.trim();
        const res = await fetch("/api/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        const data = await res.json();
        msg = data.message || "No response.";
      } catch (err) {
        msg = "Connection problem. Nothing was changed.";
      }
      actions.remove();
      result.textContent = msg;
      history.push({ role: "assistant", content: "[System] " + msg });
      body.scrollTop = body.scrollHeight;
      refreshTiles();
    }
    yes.addEventListener("click", function () { decide("confirm"); });
    no.addEventListener("click", function () { decide("cancel"); });

    body.appendChild(card);
  }

  // ---------- CSV upload and cleaning ----------
  function el(tag, css, text) {
    const e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  function fmt(n) { return Number(n).toLocaleString(); }

  const uploadCards = {};   // upload id -> its mapping card, so Qalo's clean can retire it

  function addUploadCard(up) {
    const card = cardShell("#eef6ff", "rgba(59,111,224,0.35)");
    uploadCards[up.id] = card;
    card.appendChild(el("div", "font-weight:700;margin-bottom:4px;", "File ready: " + up.filename));
    card.appendChild(el("div", "margin:3px 0;",
      fmt(up.rows) + " rows, " + up.headers.length + " columns, " + up.size_kb + " KB, " +
      up.delimiter + "-separated" + (up.blank ? ", " + up.blank + " blank lines skipped" : "")));
    if (up.ragged) {
      card.appendChild(el("div", "margin:3px 0;color:#8a5a00;",
        up.ragged + " row(s) have the wrong number of columns. They will be flagged for review."));
    }
    card.appendChild(el("div", "margin:3px 0;font-size:0.78rem;opacity:0.75;",
      "The AI never sees this file. Only you do."));
    const shown = up.headers.slice(0, 30).join(", ") + (up.headers.length > 30 ? ", ..." : "");
    card.appendChild(el("div", "margin:6px 0;font-size:0.8rem;", "Columns: " + shown));

    // optional 3-row sample, hidden until asked for
    const sampleBtn = el("button", "font:inherit;font-size:0.8rem;padding:4px 10px;border-radius:999px;" +
      "border:1px solid rgba(20,32,74,0.25);background:#fff;cursor:pointer;", "Show sample");
    sampleBtn.type = "button";
    const sampleBox = el("div", "overflow-x:auto;margin:6px 0;font-size:0.75rem;");
    sampleBox.hidden = true;
    let loaded = false;
    sampleBtn.addEventListener("click", async function () {
      if (!sampleBox.hidden) { sampleBox.hidden = true; sampleBtn.textContent = "Show sample"; return; }
      if (!loaded) {
        try {
          const r = await fetch("/api/csv/sample?id=" + encodeURIComponent(up.id));
          const d = await r.json();
          if (d.error) { sampleBox.textContent = d.error; }
          else {
            const t = el("table", "border-collapse:collapse;");
            const hr = el("tr");
            d.headers.forEach(function (h) { hr.appendChild(el("th", "text-align:left;padding:2px 6px;border-bottom:1px solid #ccc;", h)); });
            t.appendChild(hr);
            d.rows.forEach(function (row) {
              const tr = el("tr");
              row.forEach(function (c) { tr.appendChild(el("td", "padding:2px 6px;white-space:nowrap;", c)); });
              t.appendChild(tr);
            });
            sampleBox.appendChild(t);
          }
          loaded = true;
        } catch (err) { sampleBox.textContent = "Couldn't load the sample."; }
      }
      sampleBox.hidden = false;
      sampleBtn.textContent = "Hide sample";
    });
    card.appendChild(sampleBtn);
    card.appendChild(sampleBox);

    // column mapping: always confirmed by the owner before anything runs
    card.appendChild(el("div", "font-weight:700;margin:10px 0 4px;", "Check which column is which"));
    const selects = {};
    up.roles.forEach(function (r) {
      const guess = up.mapping[r.role] || {};
      const row = el("div", "display:flex;align-items:center;gap:8px;margin:4px 0;flex-wrap:wrap;");
      const lab = el("span", "flex:1 1 150px;font-size:0.82rem;", r.label +
        (guess.confidence === "low" ? "  \u26A0 please check" : ""));
      if (guess.confidence === "low") lab.style.color = "#8a5a00";
      const sel = el("select", "flex:1 1 150px;font:inherit;font-size:0.82rem;padding:5px;border-radius:8px;");
      const none = document.createElement("option");
      none.value = "";
      none.textContent = "(not in this file)";
      sel.appendChild(none);
      up.headers.forEach(function (h, i) {
        const o = document.createElement("option");
        o.value = String(i);
        o.textContent = h;
        sel.appendChild(o);
      });
      sel.value = guess.index === null || guess.index === undefined ? "" : String(guess.index);
      selects[r.role] = sel;
      row.appendChild(lab);
      row.appendChild(sel);
      card.appendChild(row);
    });

    const county = el("input", "width:100%;font:inherit;font-size:0.82rem;padding:7px 10px;margin-top:8px;" +
      "border-radius:10px;border:1px solid rgba(20,32,74,0.2);");
    county.type = "text";
    county.maxLength = 80;
    county.placeholder = "County for this file (only if it has no county column)";
    card.appendChild(county);

    const dncRow = el("label", "display:flex;gap:8px;align-items:flex-start;margin:8px 0;font-size:0.8rem;");
    const dnc = document.createElement("input");
    dnc.type = "checkbox";
    dnc.checked = true;
    dncRow.appendChild(dnc);
    dncRow.appendChild(el("span", "", "Screen against Do Not Contact owners in QASALO (read-only, nothing is changed there)"));
    card.appendChild(dncRow);

    const go = el("button", "", "Confirm mapping and clean");
    go.type = "button";
    go.className = "btn";
    const status = el("div", "margin-top:8px;font-weight:600;font-size:0.85rem;");
    go.addEventListener("click", async function () {
      go.disabled = true;
      status.textContent = "Cleaning...";
      const mapping = {};
      Object.keys(selects).forEach(function (k) { mapping[k] = selects[k].value === "" ? null : Number(selects[k].value); });
      try {
        const res = await fetch("/api/csv/clean", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: up.id, mapping: mapping, county: county.value.trim(), dnc_neon: dnc.checked })
        });
        const data = await res.json();
        if (!res.ok || data.error) { status.textContent = data.error || data.reply || "Cleaning failed."; }
        else {
          status.textContent = "Done. Report below. To change the mapping, adjust it here and run again.";
          addReport(data);
        }
      } catch (err) { status.textContent = "Connection problem. Nothing was changed."; }
      go.disabled = false;
    });
    card.appendChild(go);
    card.appendChild(status);
    body.appendChild(card);
    body.scrollTop = body.scrollHeight;
  }

  function addReport(rep) {
    const card = cardShell("#ffffff", "rgba(20,32,74,0.2)");
    card.appendChild(el("div", "font-weight:700;margin-bottom:6px;", "Cleaning report: " + rep.filename));

    const ok = rep.dnc.status === "screened";
    card.appendChild(el("div",
      "margin:4px 0 8px;padding:6px 8px;border-radius:8px;font-size:0.82rem;font-weight:600;" +
      (ok ? "background:#e6f6ec;color:#1d6b47;" : "background:#fdeceb;color:#b3261e;"),
      (ok ? "Do Not Contact: " : "Do Not Contact screening NOT completed. ") + rep.dnc.detail));

    const e = rep.excluded, k = rep.retained;
    function ln(text, indent, bold) {
      card.appendChild(el("div", "margin:2px 0;" + (indent ? "padding-left:14px;font-size:0.82rem;" : "") +
        (bold ? "font-weight:700;" : ""), text));
    }
    ln("Rows in file: " + fmt(rep.total_rows) + (rep.blank_rows_skipped ? " (" + rep.blank_rows_skipped + " blank lines skipped)" : ""), false, true);
    ln("Removed: " + fmt(e.total), false, true);
    ln("Duplicates: " + fmt(e.duplicates), true);
    ln("No mailing address: " + fmt(e.missing_address), true);
    ln("Do Not Contact (file column): " + fmt(e.dnc_file), true);
    ln("Rows held by Neon DNC screening (confirmed + possible): " + fmt(e.dnc_neon), true);
    ln("Kept: " + fmt(k.total), false, true);
    ln("Clean: " + fmt(k.clean), true);
    ln("Flagged for review (still in the cleaned file): " + fmt(k.flagged), true);
    rep.flagged_breakdown.forEach(function (b) { ln(b.reason + ": " + fmt(b.count), true); });
    card.appendChild(el("div", "margin:6px 0;font-size:0.8rem;" + (rep.reconciles ? "color:#1d6b47;" : "color:#b3261e;font-weight:700;"),
      rep.reconciles ? "Counts reconcile: removed + kept = rows in file." : "Counts do NOT reconcile. Do not use this file; tell me."));

    rep.rules_not_run.forEach(function (t) {
      card.appendChild(el("div", "margin:4px 0;padding:5px 8px;border-radius:8px;background:#fff4dc;color:#8a5a00;font-size:0.8rem;", "Not run: " + t));
    });
    rep.notes.forEach(function (t) { card.appendChild(el("div", "margin:3px 0;font-size:0.78rem;opacity:0.85;", t)); });

    card.appendChild(el("div", "font-weight:700;margin:8px 0 3px;font-size:0.82rem;", "Columns used"));
    rep.mapping.forEach(function (m) {
      card.appendChild(el("div", "font-size:0.78rem;margin:1px 0;", m.label + ": " + (m.header || "not mapped")));
    });

    const base = "/api/csv/download/" + encodeURIComponent(rep.id) + "/" + encodeURIComponent(rep.run) + "/";
    const links = el("div", "display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;");
    function dl(label, kind) {
      const a = el("a", "text-decoration:none;display:inline-block;", label);
      a.className = "btn";
      a.href = base + kind;
      a.setAttribute("download", "");
      links.appendChild(a);
    }
    dl("Download cleaned CSV", "clean");
    if (rep.has_review_file) dl("Download needs-review CSV", "review");
    card.appendChild(links);
    const saveBox = el("div", "");
    card.appendChild(saveBox);
    body.appendChild(card);
    body.scrollTop = body.scrollHeight;

    // Qalo gets counts only: no names, addresses or file contents.
    history.push({ role: "assistant", content: "[System] A CSV was cleaned: " + rep.total_rows +
      " rows, " + e.total + " removed, " + k.total + " kept (" + k.flagged +
      " flagged for review). Do Not Contact screening: " + rep.dnc.status + "." });

    // Saving is its own step, started once the report is on screen. Cleaning never waits on it,
    // and the downloads above work whatever the result is.
    saveRun(rep, saveBox);
  }

  // Ask the server to keep the original, cleaned and review files with a run record.
  // The request carries only the ids; the server uses its own copy of the counts and mapping.
  const SAVE_LABELS = { original: "Original", clean: "Cleaned", review: "Needs-review" };
  async function saveRun(rep, box) {
    function show(text, tone) {
      box.textContent = "";
      const colors = { ok: "background:#e6f6ec;color:#1d6b47;", warn: "background:#fff4dc;color:#8a5a00;",
                       bad: "background:#fdeceb;color:#b3261e;", wait: "background:#f1f3f8;color:#33415c;" };
      box.style.cssText = "margin-top:10px;padding:6px 8px;border-radius:8px;font-size:0.8rem;" + (colors[tone] || colors.wait);
      box.appendChild(el("div", "font-weight:600;", text));
    }
    function retry() {
      const b = el("button", "margin-top:6px;", "Try saving again");
      b.type = "button";
      b.className = "btn";
      b.addEventListener("click", function () { saveRun(rep, box); });
      box.appendChild(b);
    }
    show("Saving a copy of this run...", "wait");
    try {
      const res = await fetch("/api/csv/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: rep.id, run: rep.run })
      });
      const d = await res.json();
      if (!res.ok || d.error) {
        show(d.error || d.reply || "Couldn't save this run.", "bad");
        return;
      }
      const tone = d.storage_status === "saved" ? "ok" : (d.storage_status === "not_configured" ? "warn" : "bad");
      show(d.message || ("Save status: " + d.storage_status), tone);
      Object.keys(SAVE_LABELS).forEach(function (k) {
        const f = d.files && d.files[k];
        if (!f) return;
        const word = f.status === "saved" ? "saved" : f.status === "not_applicable" ? "not needed" :
                     f.status === "failed" ? "not saved" : "waiting";
        box.appendChild(el("div", "margin-top:2px;font-weight:400;",
          SAVE_LABELS[k] + ": " + word + (f.status === "failed" && f.detail ? " (" + f.detail + ")" : "")));
      });
      if (d.storage_status === "partial" || d.storage_status === "failed" || d.storage_status === "pending") retry();
    } catch (err) {
      show("Couldn't confirm the save (connection problem). Your downloads still work.", "bad");
      retry();
    }
  }

  async function handleFile(file) {
    if (file.size > MAX_UPLOAD) { add("assistant", "That file is over the 25 MB limit."); return; }
    const note = add("assistant", "Uploading " + file.name + "...");
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await fetch("/api/csv/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok || data.error) {
        note.textContent = data.error || data.reply || "Upload failed.";
        return;
      }
      note.textContent = "Got it. Check the column mapping below, then confirm.";
      addUploadCard(data);
    } catch (err) {
      note.textContent = "Connection problem. Nothing was uploaded.";
    }
  }

  add("assistant", "Hi, I'm Qalo, the QASALO General Manager. Ask about your live CRM records or operating modules, or tell me what change to prepare. Tap the paperclip to clean a CSV list.");

  async function send() {
    const text = input.value.trim();
    if (!text || busy) return;
    busy = true;
    input.value = "";
    add("user", text);
    history.push({ role: "user", content: text });
    const pending = add("assistant", "Thinking...");
    let reply, cards = [];
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: history })
      });
      const data = await res.json();
      reply = data.reply || "No reply.";
      cards = data.cards || [];
    } catch (err) {
      reply = "Connection problem. Try again.";
    }
    pending.textContent = reply;
    history.push({ role: "assistant", content: reply });
    cards.forEach(function (c) {
      if (c.type === "confirm") addConfirm(c);
      else if (c.type === "csv_report") addReport(c.report);
      else addContact(c);
    });
    // A new Confirm card changes the "awaiting confirmation" count on the Contracts tile.
    if (cards.some(function (c) { return c.type === "confirm"; })) refreshTiles();
    // Qalo cleaned a list: the old mapping panel for that file is done (tapping it would run it twice),
    // and the chat shows Qalo's reply first, not the bottom of the tall report card.
    const cleaned = cards.filter(function (c) { return c.type === "csv_report"; });
    cleaned.forEach(function (c) { const u = uploadCards[c.report.id]; if (u) u.style.display = "none"; });
    if (cleaned.length && pending.scrollIntoView) pending.scrollIntoView({ block: "start" });
    else body.scrollTop = body.scrollHeight;
    busy = false;
  }

  sendBtn.addEventListener("click", send);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") send();
  });
})();
