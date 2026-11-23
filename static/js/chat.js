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
    const card = cardShell("#fff8e6", "rgba(180,120,0,0.4)");
    const title = document.createElement("div");
    title.textContent = "Please confirm";
    title.style.fontWeight = "700";
    title.style.marginBottom = "6px";
    card.appendChild(title);

    (c.lines || []).forEach(function (t) {
      const row = document.createElement("div");
      row.textContent = "\u2022 " + t;
      row.style.margin = "3px 0";
      card.appendChild(row);
    });

    const actions = document.createElement("div");
    actions.style.display = "flex";
    actions.style.gap = "8px";
    actions.style.marginTop = "10px";

    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "btn";
    yes.textContent = "Confirm";
    const no = document.createElement("button");
    no.type = "button";
    no.textContent = "Cancel";
    no.style.cssText =
      "font:inherit;padding:10px 18px;border-radius:999px;border:1px solid rgba(20,32,74,0.25);background:#fff;cursor:pointer;";
    actions.appendChild(yes);
    actions.appendChild(no);
    card.appendChild(actions);

    const result = document.createElement("div");
    result.style.marginTop = "8px";
    result.style.fontWeight = "600";
    card.appendChild(result);

    async function decide(decision) {
      yes.disabled = true;
      no.disabled = true;
      let msg;
      try {
        const res = await fetch("/api/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: c.id, decision: decision })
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

  add("assistant", "Hi, I'm Qalo, the QASALO General Manager. I work with fictional sample records only. Try: \"Any new sellers?\" or \"I spoke with Gus about P009, he'll sell for $7,500. Record it and remind me Friday.\"");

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
      else addContact(c);
    });
    // A new Confirm card changes the "awaiting confirmation" count on the Contracts tile.
    if (cards.some(function (c) { return c.type === "confirm"; })) refreshTiles();
    body.scrollTop = body.scrollHeight;
    busy = false;
  }

  sendBtn.addEventListener("click", send);
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter") send();
  });
})();
