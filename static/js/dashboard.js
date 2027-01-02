// QASALO: live department tiles and pipeline. Reads /api/dashboard. Never shows demo numbers.
(function () {
  "use strict";

  var REFRESH_MS = 60000;   // background refresh while the page is visible
  var STALE_MS = 30000;     // refresh when returning to the tab after this long
  var root = document.getElementById("live-tiles");
  if (!root) return;

  var note = document.getElementById("live-note");
  var tag = document.getElementById("live-tag");
  var headerTag = document.getElementById("header-live-tag");
  var els = {};
  ["research", "seller_relations", "contracts"].forEach(function (key) {
    var tile = root.querySelector('[data-tile="' + key + '"]');
    if (!tile) return;
    els[key] = {
      tile: tile,
      status: tile.querySelector(".live-status"),
      value: tile.querySelector(".live-value"),
      detail: tile.querySelector(".live-detail"),
      updated: tile.querySelector(".live-updated")
    };
  });

  // The header chip tells the truth about the connection: it follows the same state as the summary chip.
  var HEADER_TEXT = {
    loading: "Connecting\u2026",
    ok: "Live workspace",
    empty: "Workspace ready \u00b7 no records",
    error: "Offline"
  };
  function setHeaderTag(state) {
    if (!headerTag) return;
    headerTag.setAttribute("data-state", state);
    headerTag.textContent = HEADER_TEXT[state] || HEADER_TEXT.loading;
  }
  setHeaderTag("loading");

  // ---------- Pipeline card ----------
  var PIPE_COLORS = {
    "Web lead": "var(--mut)",
    "Researched": "var(--blue)",
    "Contacted": "var(--peach)",
    "Negotiating": "var(--coral)",
    "Under Contract": "var(--lavender)",
    "Listed": "var(--teal)",
    "Sold": "var(--mint)"
  };
  var pipeBox = document.getElementById("pipeline");
  var pipeCard = pipeBox ? pipeBox.closest(".card") : null;
  var pipeTag = pipeCard ? pipeCard.querySelector(".demo-tag, .live-tag") : null;
  if (pipeTag) pipeTag.className = "live-tag";

  function setPipeTag(state, text) {
    if (!pipeTag) return;
    pipeTag.setAttribute("data-state", state);
    pipeTag.textContent = text;
  }

  // Small static icons for the empty state (constant strings, no user data)
  var ICONS = {
    empty: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 7.5l8-4 8 4v9l-8 4-8-4z"/><path d="M4 7.5l8 4 8-4M12 11.5v9"/></svg>',
    loading: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/></svg>',
    error: '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5v5.5M12 16.5v.01"/></svg>'
  };

  function pipeMessage(text, kind) {
    if (!pipeBox) return;
    kind = kind || "empty";
    pipeBox.textContent = "";
    var wrap = document.createElement("div");
    wrap.className = "empty-state";
    wrap.setAttribute("data-kind", kind);
    var icon = document.createElement("span");
    icon.className = "empty-icon";
    icon.innerHTML = ICONS[kind] || ICONS.empty;
    var p = document.createElement("p");
    p.textContent = text;
    wrap.appendChild(icon);
    wrap.appendChild(p);
    pipeBox.appendChild(wrap);
  }

  function renderPipeline(rows) {
    if (!pipeBox) return;
    pipeBox.textContent = "";
    var max = 1;
    rows.forEach(function (r) { max = Math.max(max, Number(r.count) || 0); });
    rows.forEach(function (r) {
      var n = Number(r.count) || 0;
      var row = document.createElement("div");
      row.className = "stage";

      var label = document.createElement("span");
      label.className = "stage-label";
      label.textContent = r.label;

      var bar = document.createElement("div");
      bar.className = "bar";
      var fill = document.createElement("span");
      fill.style.width = (n / max * 100) + "%";
      fill.style.background = PIPE_COLORS[r.label] || "var(--blue)";
      bar.appendChild(fill);

      var cnt = document.createElement("span");
      cnt.className = "stage-count";
      cnt.textContent = n.toLocaleString();

      row.appendChild(label);
      row.appendChild(bar);
      row.appendChild(cnt);
      pipeBox.appendChild(row);
    });
  }

  setPipeTag("loading", "Checking\u2026");
  pipeMessage("Loading\u2026", "loading");

  // ---------- Shared helpers ----------
  var lastOk = null;
  var inFlight = false;

  function count(n, one, many) {
    return Number(n).toLocaleString() + " " + (Number(n) === 1 ? one : many);
  }

  function ago(ts) {
    var s = Math.max(0, Math.round((Date.now() - ts) / 1000));
    if (s < 45) return "just now";
    var m = Math.round(s / 60);
    if (m < 60) return m + " min ago";
    return Math.round(m / 60) + " h ago";
  }

  function setTile(key, state, status, value, detail) {
    var el = els[key];
    if (!el) return;
    el.tile.setAttribute("data-state", state);
    el.status.textContent = status;
    el.value.textContent = value;
    el.detail.textContent = detail;
  }

  function setTag(state, text) {
    if (!tag) return;
    tag.setAttribute("data-state", state);
    tag.textContent = text;
    setHeaderTag(state);
  }

  function setNote(text) {
    if (!note) return;
    note.textContent = text || "";
    note.hidden = !text;
  }

  function updateLabels() {
    var text = lastOk ? "Updated " + ago(lastOk) : "";
    Object.keys(els).forEach(function (k) { els[k].updated.textContent = text; });
  }

  function showError(message) {
    lastOk = null;
    Object.keys(els).forEach(function (k) {
      setTile(k, "error", "Offline", "\u2013", "Live data unavailable");
    });
    updateLabels();
    setTag("error", "Offline");
    setPipeTag("error", "Offline");
    pipeMessage("Live data unavailable.", "error");
    setNote(message);
  }

  function render(d) {
    if (d.state === "unavailable" || !d.tiles) {
      showError("Database unavailable: " + (d.reason || "try again shortly") + ". Figures hidden.");
      return;
    }
    var t = d.tiles;
    lastOk = Date.parse(d.as_of) || Date.now();
    setNote("");

    if (d.state === "empty") {
      Object.keys(els).forEach(function (k) {
        setTile(k, "empty", "No records", "0", "No records found");
      });
      setTag("empty", "No records");
      setPipeTag("empty", "No records");
      pipeMessage("No records found. Add your first property and it will show up here.", "empty");
      updateLabels();
      return;
    }

    var r = t.research || {};
    setTile("research", "ok", "Live", Number(r.value).toLocaleString(),
      Number(r.researched_stage) + " in Researched stage");

    var s = t.seller_relations || {};
    var sd = count(s.open_tasks, "follow-up open", "follow-ups open");
    if (Number(s.overdue_tasks) > 0) sd += " \u00b7 " + Number(s.overdue_tasks) + " overdue";
    setTile("seller_relations", "ok", "Live", Number(s.value).toLocaleString(), sd);

    var c = t.contracts || {};
    var cd = Number(c.awaiting_confirmation) > 0
      ? count(c.awaiting_confirmation, "change awaiting your confirmation", "changes awaiting your confirmation")
      : "Nothing awaiting confirmation";
    setTile("contracts", "ok", "Live", Number(c.value).toLocaleString(), cd);

    setTag("ok", "Live from database");
    updateLabels();

    if (Array.isArray(d.pipeline) && d.pipeline.length) {
      renderPipeline(d.pipeline);
      setPipeTag("ok", "Live from database");
    } else {
      pipeMessage("Stage data unavailable.", "error");
      setPipeTag("error", "Offline");
    }
  }

  function load() {
    if (inFlight) return;
    inFlight = true;
    fetch("/api/dashboard", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Accept": "application/json" }
    }).then(function (resp) {
      if (resp.status === 401) {
        showError("Your session expired. Reload the page and log in.");
        return null;
      }
      return resp.json().then(function (d) {
        if (!d || !d.state) throw new Error("bad response");
        render(d);
      });
    }).catch(function () {
      showError("Can't reach QASALO. Check your connection. Figures hidden.");
    }).then(function () {
      inFlight = false;
    });
  }

  setInterval(function () { if (!document.hidden) load(); }, REFRESH_MS);
  setInterval(updateLabels, 30000);
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && (!lastOk || Date.now() - lastOk > STALE_MS)) load();
  });

  // Other scripts (e.g. chat.js after a confirmed change) can call this.
  window.QasaloDashboard = { refresh: load };

  load();
})();
