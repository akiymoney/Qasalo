// QASALO: live GM chat (fictional sample data only)
(function () {
  const body = document.getElementById("chat-body");
  const input = document.getElementById("chat-text");
  const sendBtn = document.querySelector(".chat-input .btn");
  const history = [];
  let busy = false;

  input.disabled = false;
  sendBtn.disabled = false;
  input.placeholder = "Ask the GM about the sample records...";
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

  add("assistant", "Hi, I'm the QASALO GM. I search fictional sample records only. Try: \"How many properties are under contract?\"");

  async function send() {
    const text = input.value.trim();
    if (!text || busy) return;
    busy = true;
    input.value = "";
    add("user", text);
    history.push({ role: "user", content: text });
    const pending = add("assistant", "Thinking...");
    let reply;
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: history })
      });
      const data = await res.json();
      reply = data.reply || "No reply.";
    } catch (err) {
      reply = "Connection problem. Try again.";
    }
    pending.textContent = reply;
    history.push({ role: "assistant", content: reply });
    body.scrollTop = body.scrollHeight;
    busy = false;
  }

  sendBtn.addEventListener("click", send);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") send();
  });
})();
