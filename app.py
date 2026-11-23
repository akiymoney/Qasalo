from flask import Flask, send_from_directory, request, jsonify

import gm

app = Flask(__name__, static_folder="static", static_url_path="/static")


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return {"status": "ok"}


@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    clean = []
    for m in (data.get("messages") or [])[-6:]:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            clean.append({"role": m["role"], "content": m["content"][:800]})
    if not clean or clean[-1]["role"] != "user":
        return jsonify({"reply": "Please type a question.", "cards": []}), 400
    reply, cards = gm.answer(clean)
    return jsonify({"reply": reply, "cards": cards})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
