// QASALO: live chat with Qalo, with contact cards
(function () {
  const body = document.getElementById("chat-body");
  const input = document.getElementById("chat-text");
  const sendBtn = document.querySelector(".chat-input .btn");
  const history = [];
  let busy = false;

  input.disabled = false;
  sendBtn.disabled = false;
  input.placeholder = "Ask Qalo about the sample records...";
  body.innerHTML = "";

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

  function addCard(c) {
    const card = document.createElement("div");
    card.className = "msg gm";
    card.style.background = "#ffffff";
    card.style.border = "1px solid rgba(20,32,74,0.15)";
    card.style.maxWidth = "92%";
    card.style.fontSize = "0.88rem";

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

  add("assistant", "Hi, I'm Qalo, the QASALO General Manager. I search fictional sample records only. Try: \"Any new sellers?\" or \"Show me Priya's contact info.\"");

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
    cards.forEach(addCard);
    body.scrollTop = body.scrollHeight;
    busy = false;
  }

  sendBtn.addEventListener("click", send);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") send();
  });
})();
