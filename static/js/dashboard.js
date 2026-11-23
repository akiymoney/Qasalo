// QASALO: live department tiles. Reads /api/dashboard. Never shows demo numbers.
(function () {
  "use strict";

  var REFRESH_MS = 60000;   // background refresh while the page is visible
  var STALE_MS = 30000;     // refresh when returning to the tab after this long
  var root = document.getElementById("live-tiles");
  if (!root) return;

  var note = document.getElementById("live-note");
  var tag = document.getElementById("live-tag");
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
