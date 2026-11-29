// QASALO: interface rendering and interactions
// Department tiles and pipeline read live from /api/dashboard via dashboard.js.

(function () {
  const $ = (id) => document.getElementById(id);

  // ---------- Shortcuts ----------
  $("shortcuts").innerHTML = SHORTCUTS.map(
    (s) => `
    <div class="shortcut">
      <span class="shortcut-icon" style="--tile:${s.color}">${s.icon}</span>
      <span>${s.label}</span>
    </div>`
  ).join("");

  // ---------- Line chart ----------
  (function drawLine() {
    $("line-chart").innerHTML = `<p class="cal-selected">No historical pipeline series available yet.</p>`;
  })();

  // ---------- Bar chart ----------
  (function drawBars() {
    $("bar-chart").innerHTML = `<p class="cal-selected">No department activity series available yet.</p>`;
  })();

  // ---------- Calendar ----------
  const MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December"
  ];
  const DOW = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
  const now = new Date();
  let viewYear = now.getFullYear();
  let viewMonth = now.getMonth();
  let selected = null; // {y, m, d}

  function renderCalendar() {
    $("cal-title").textContent = `${MONTHS[viewMonth]} ${viewYear}`;
    const first = new Date(viewYear, viewMonth, 1).getDay();
    const days = new Date(viewYear, viewMonth + 1, 0).getDate();
    let html = DOW.map((d) => `<div class="cal-dow">${d}</div>`).join("");
    for (let i = 0; i < first; i++) html += `<div class="cal-day empty"></div>`;
    for (let d = 1; d <= days; d++) {
      const isToday =
        d === now.getDate() && viewMonth === now.getMonth() && viewYear === now.getFullYear();
      const isSel =
        selected && selected.d === d && selected.m === viewMonth && selected.y === viewYear;
      html += `<button type="button" class="cal-day${isToday ? " today" : ""}${isSel ? " selected" : ""}" data-day="${d}">${d}</button>`;
    }
    $("calendar").innerHTML = html;
    $("cal-selected").textContent = selected
      ? `Selected: ${MONTHS[selected.m]} ${selected.d}, ${selected.y} (Calendar is not connected to live tasks yet.)`
      : "Tap a date to select it.";
  }

  $("calendar").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-day]");
    if (!btn) return;
    selected = { y: viewYear, m: viewMonth, d: Number(btn.dataset.day) };
    renderCalendar();
  });
  $("cal-prev").addEventListener("click", () => {
    viewMonth--;
    if (viewMonth < 0) { viewMonth = 11; viewYear--; }
    renderCalendar();
  });
  $("cal-next").addEventListener("click", () => {
    viewMonth++;
    if (viewMonth > 11) { viewMonth = 0; viewYear++; }
    renderCalendar();
  });
  renderCalendar();

  // ---------- GM chat panel ----------
  const panel = $("chat-panel");
  const overlay = $("chat-overlay");

  function openChat() {
    panel.classList.add("open");
    panel.setAttribute("aria-hidden", "false");
    overlay.hidden = false;
  }
  function closeChat() {
    panel.classList.remove("open");
    panel.setAttribute("aria-hidden", "true");
    overlay.hidden = true;
  }

  $("open-chat").addEventListener("click", openChat);
  $("gm-card").addEventListener("click", (e) => {
    if (!e.target.closest("button")) openChat();
  });
  $("close-chat").addEventListener("click", closeChat);
  overlay.addEventListener("click", closeChat);
})();
