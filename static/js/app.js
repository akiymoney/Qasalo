// QASALO: interface rendering and interactions (visual prototype)

(function () {
  const $ = (id) => document.getElementById(id);

  // ---------- Departments ----------
  $("departments").innerHTML = DEPARTMENTS.map(
    (d) => `
    <div class="dept" style="--tile:${d.color}">
      <div class="dept-icon">${d.icon}</div>
      <div class="dept-name">${d.name}</div>
      <div class="dept-desc">${d.desc}</div>
      <div class="bar"><span style="width:${d.progress}%"></span></div>
      <div class="dept-foot">
        <span>${d.progress}% (demo)</span>
        <span class="badge">${d.pending} pending</span>
      </div>
    </div>`
  ).join("");

  // ---------- Pipeline ----------
  const maxCount = Math.max(...PIPELINE.map((p) => p.count));
  $("pipeline").innerHTML = PIPELINE.map(
    (p) => `
    <div class="stage">
      <span class="stage-label">${p.label}</span>
      <div class="bar"><span style="width:${(p.count / maxCount) * 100}%;background:${p.color}"></span></div>
      <span class="stage-count">${p.count}</span>
    </div>`
  ).join("");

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
    const W = 300, H = 160, pad = 24;
    const vals = LINE_CHART.values;
    const max = Math.max(...vals);
    const step = (W - pad * 2) / (vals.length - 1);
    const pts = vals.map((v, i) => [
      pad + i * step,
      H - pad - (v / max) * (H - pad * 2)
    ]);
    const line = pts.map((p) => p.join(",")).join(" ");
    const area = `${pad},${H - pad} ${line} ${pad + (vals.length - 1) * step},${H - pad}`;
    const labels = pts
      .map(
        (p, i) =>
          `<text x="${p[0]}" y="${H - 6}" font-size="9" text-anchor="middle" fill="#4a5680">${LINE_CHART.labels[i]}</text>`
      )
      .join("");
    const dots = pts
      .map((p) => `<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="#6b4fd8"/>`)
      .join("");
    $("line-chart").innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <linearGradient id="areaFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stop-color="#3b6fe0" stop-opacity="0.35"/>
            <stop offset="1" stop-color="#3b6fe0" stop-opacity="0"/>
          </linearGradient>
        </defs>
        <line x1="${pad}" y1="${H - pad}" x2="${W - pad}" y2="${H - pad}" stroke="#14204a" stroke-opacity="0.15"/>
        <polygon points="${area}" fill="url(#areaFill)"/>
        <polyline points="${line}" fill="none" stroke="#3b6fe0" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
        ${dots}${labels}
      </svg>`;
  })();

  // ---------- Bar chart ----------
  (function drawBars() {
    const W = 300, H = 160, pad = 24;
    const n = BAR_CHART.length;
    const slot = (W - pad * 2) / n;
    const bw = slot * 0.6;
    const bars = BAR_CHART.map((b, i) => {
      const h = (b.value / 100) * (H - pad * 2);
      const x = pad + i * slot + (slot - bw) / 2;
      const y = H - pad - h;
      return `
        <rect x="${x}" y="${y}" width="${bw}" height="${h}" rx="5" fill="${b.color}" stroke="#14204a" stroke-opacity="0.12"/>
        <text x="${x + bw / 2}" y="${H - 8}" font-size="8" text-anchor="middle" fill="#4a5680">${b.label}</text>`;
    }).join("");
    $("bar-chart").innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
        <line x1="${pad}" y1="${H - pad}" x2="${W - pad}" y2="${H - pad}" stroke="#14204a" stroke-opacity="0.15"/>
        ${bars}
      </svg>`;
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
      ? `Selected: ${MONTHS[selected.m]} ${selected.d}, ${selected.y} (no events: demo calendar)`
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

  // ---------- GM chat panel (visual only) ----------
  const panel = $("chat-panel");
  const overlay = $("chat-overlay");

  $("chat-body").innerHTML = GM_CHAT.map(
    (m) => `<div class="msg ${m.from}">${m.text}</div>`
  ).join("");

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
