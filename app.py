from urllib.parse import urlparse

from flask import Flask, Response, render_template, request, jsonify
import requests
import os
import re
import secrets
import threading
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
from dotenv import load_dotenv

load_dotenv()  # loads variables from .env
import json
from flask import session

from agents.router import answer_question, book_agent, configure
from agents.memory import ConversationMemory

# Load the data.json file
with open("data.json", "r", encoding="utf-8") as f:
    DATA = json.load(f)

configure(DATA.get("trained_knowledge", []), DATA.get("word_meanings", {}))
memory = ConversationMemory(os.environ.get("MEMORY_DATABASE", "e_chat_memory.sqlite3"))

def _remembered_facts(username, message):
    """Save a stated favourite club, then return facts this person already permitted in memory."""
    found = re.search(
        r"\bmy favou?rite football club is\s+([^.?!,]+)",
        message or "",
        re.IGNORECASE,
    )
    if username and found:
        memory.remember_fact(username, "football club", found.group(1))
    stored = {}
    if username:
        club = memory.known_fact(username, "football club")
        if club:
            stored["football club"] = club
    return stored


def _index_books():
    book_agent().refresh()

threading.Thread(target=_index_books, daemon=True).start()

app = Flask(__name__)

# FRONTEND ROUTES
def _local_secret_key():
    secret_file = Path(".flask-secret")
    if secret_file.exists():
        return secret_file.read_text(encoding="utf-8").strip()
    value = secrets.token_hex(32)
    secret_file.write_text(value, encoding="utf-8")
    return value


app.secret_key = os.environ.get("FLASK_SECRET_KEY") or _local_secret_key()
app.permanent_session_lifetime = timedelta(days=30)


def _conversation_id(requested=None):
    session.permanent = True
    if requested and re.fullmatch(r"[A-Za-z0-9-]{8,64}", str(requested)):
        session["conversation_id"] = str(requested)
    if "conversation_id" not in session:
        session["conversation_id"] = uuid4().hex
    return session["conversation_id"]

@app.route('/get-username', methods=['POST'])
def get_username():
    data = request.get_json()
    session['username'] = data.get('username')
    session['email'] = data.get('email')
    session.modified = True
    return jsonify({"status": "saved"})

@app.route("/")
def home():
    return render_template("index.html")

@app.route("/e-Chat")
def chat():
    return render_template("e-Chat.html")

@app.route("/login")
def login():
    return render_template("login.html")

def _chat_turn():
    data = request.get_json(silent=True) or {}
    message = str(data.get("message") or "").strip()
    file = data.get("file") if isinstance(data.get("file"), dict) else None
    browser_memory = data.get("memory") if isinstance(data.get("memory"), list) else []
    has_file = bool(file and file.get("data"))
    if not message and not has_file:
        return jsonify({"error": "message is required"}), 400

    conversation_id = _conversation_id(data.get("conversation_id"))
    if not memory.recent(conversation_id, limit=1):
        recent_browser_messages = browser_memory[-40:]
        for index, item in enumerate(recent_browser_messages):
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and isinstance(content, str):
                if (
                    index == len(recent_browser_messages) - 1
                    and role == "user"
                    and content.strip() == message
                ):
                    continue
                memory.add(conversation_id, role, content)
    recent = memory.recent(conversation_id, limit=1)
    if message and not (
        recent
        and recent[-1]["role"] == "user"
        and recent[-1]["content"] == message
    ):
        memory.add(conversation_id, "user", message)

    conversation = memory.recent(conversation_id, limit=20)
    history = [item["content"] for item in conversation if item["role"] == "user"]

    recalled = memory.recall(conversation_id, message) if message and not has_file else None
    if recalled:
        result = {
            "response": recalled,
            "source": "memory",
            "provider": "local-sqlite",
        }
    else:
        raw_name = session.get("username") or data.get("username") or ""
        username = re.sub(r"\s+", " ", str(raw_name)).strip()[:80] or None
        incoming_focus = data.get("focus") if isinstance(data.get("focus"), dict) else {}
        stored_focus = session.get("focus") if isinstance(session.get("focus"), dict) else {}
        focus = {**stored_focus, **{key: value for key, value in incoming_focus.items() if value}}
        result = answer_question(
            message=message,
            username=username,
            history=history,
            file=file,
            conversation=conversation,
            previous_image=session.get("image_text") or "",
            previous_reply=session.get("image_reply") or "",
            focus=focus,
            remembered=_remembered_facts(username, message),
        )
        if "image_text" in result:
            session["image_text"] = result.get("image_text") or ""
        if result.get("image_reply"):
            session["image_reply"] = result["image_reply"]
        if isinstance(result.get("focus"), dict):
            session["focus"] = result["focus"]
    if result.get("response"):
        memory.add(conversation_id, "assistant", result["response"])
    return jsonify(result)


# Both routes use the same local-only brain.
_IMAGE_HOSTS = (
    ".mm.bing.net",
    ".gstatic.com",
    ".googleusercontent.com",
    ".wikimedia.org",
    ".content.ces.ncsu.edu",
    ".pexels.com",
    ".ytimg.com",
    ".fotmob.com",
    ".espncdn.com",
    ".thesportsdb.com",
)


@app.route("/chat-image")
def chat_image():
    """Load a picture through this site so the browser is allowed to show it."""
    raw = request.args.get("src") or ""
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    allowed = parsed.scheme == "https" and any(
        host == name[1:] or host.endswith(name) for name in _IMAGE_HOSTS
    )
    if not allowed:
        return "", 404
    try:
        upstream = requests.get(
            raw,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": (
                    "https://www.pexels.com/"
                    if "pexels" in host
                    else "https://www.google.com/"
                    if "google" in host or "gstatic" in host
                    else "https://www.fotmob.com/"
                    if "fotmob" in host
                    else "https://www.espn.com/"
                    if "espn" in host
                    else "https://www.bing.com/"
                ),
            },
            timeout=12,
        )
    except requests.RequestException:
        return "", 404
    kind = upstream.headers.get("content-type") or ""
    if not upstream.ok or not kind.startswith("image/"):
        return "", 404
    return Response(upstream.content, mimetype=kind.split(";")[0])


@app.route("/bible-more")
def bible_more():
    from agents.bible_agent import gateway_overview
    book = re.sub(r"\s+", " ", str(request.args.get("book") or "")).strip()
    try:
        chapter = int(request.args.get("chapter") or 0)
        start = int(request.args.get("start") or 0)
        end = int(request.args.get("end") or start)
    except ValueError:
        return jsonify({"error": "overview unavailable"}), 404
    found = gateway_overview(book, chapter, start, end) if book and chapter and start else None
    if not found:
        return jsonify({"error": "overview unavailable"}), 404
    return jsonify(found)


@app.route("/bible")
def bible_now():
    from agents.bible_agent import read_passage
    book = re.sub(r"\s+", " ", str(request.args.get("book") or "")).strip()
    try:
        chapter = int(request.args.get("chapter") or 0)
        start = int(request.args.get("start") or 0)
        end = int(request.args.get("end") or start)
    except ValueError:
        return jsonify({"error": "verse unavailable"}), 404
    found = read_passage(book, chapter, start, end, request.args.get("version") or "nkjv") if book and chapter and start else None
    if not found or not found.get("card"):
        return jsonify({"error": "verse unavailable"}), 404
    return jsonify(found)


@app.route("/weather")
def weather_now():
    from agents.knowledge_agent import weather_reply
    place = re.sub(r"\s+", " ", str(request.args.get("place") or "")).strip()
    reply = weather_reply(f"what is the weather in {place}") if place else None
    if not reply or not reply.get("card"):
        return jsonify({"error": "weather unavailable"}), 404
    return jsonify({"response": reply["text"], "weather": reply["card"]})


@app.route("/ask", methods=["POST"])
@app.route("/brain", methods=["POST"])
def ask():
    return _chat_turn()


@app.route("/memory", methods=["GET", "DELETE"])
def conversation_memory():
    conversation_id = _conversation_id(request.args.get("conversation_id"))
    if request.method == "DELETE":
        memory.clear(conversation_id)
        return jsonify({"status": "cleared"})
    return jsonify({"messages": memory.recent(conversation_id)})


# RUN SERVER
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)