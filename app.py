"""
WhatsApp webhook and optional web page for Forward Fact-Check.

The webhook answers Meta at once and does the checking in the background. Meta resends a
webhook that is slow to answer, which would otherwise produce duplicate replies.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, abort, jsonify, render_template, request

import fact_checker as fc
from store import Store

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
store = Store(os.getenv("DATABASE_PATH", "factcheck.db"))
workers = ThreadPoolExecutor(max_workers=4)

GRAPH = "https://graph.facebook.com/" + os.getenv("GRAPH_API_VERSION", "v23.0")
MIN_LENGTH = 8
MAX_MEDIA = 10 * 1024 * 1024

WELCOME = (
    "👋 *Forward Fact-Check*\n\n"
    "Send me a suspicious forward *before* you share it. I read text, images and voice notes, "
    "in English and Hindi, and look for fact-checks and news about them.\n\n"
    "Paste or forward one now."
)
GREETING = re.compile(r"^(hi+|hello|hey|help|start|namaste|नमस्ते|मदद)[\s!.?]*$", re.I)


class RateLimiter:
    def __init__(self, limit: int, window: int):
        self.limit, self.window, self.hits = limit, window, defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        if len(self.hits) > 10_000:
            self.hits.clear()
        hits = self.hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


sender_limit = RateLimiter(limit=15, window=600)
web_limit = RateLimiter(limit=10, window=600)


def check(text: str) -> fc.Result:
    if result := store.cached(text):
        return result
    result = fc.analyse(text)
    store.save(text, result)
    return result


# ---------- WhatsApp ----------

def _auth() -> dict:
    return {"Authorization": f"Bearer {os.getenv('WHATSAPP_TOKEN', '').strip()}"}


def _post_message(payload: dict) -> bool:
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    if not phone_id or not os.getenv("WHATSAPP_TOKEN", "").strip():
        log.error("WHATSAPP_TOKEN or WHATSAPP_PHONE_NUMBER_ID is missing, cannot reply")
        return False
    try:
        resp = requests.post(f"{GRAPH}/{phone_id}/messages", headers=_auth(), timeout=10,
                             json={"messaging_product": "whatsapp", **payload})
    except requests.RequestException as exc:
        log.error("WhatsApp send failed: %s", type(exc).__name__)
        return False
    if not resp.ok:
        log.error("WhatsApp send returned %s: %s", resp.status_code, resp.text[:300])
    return resp.ok


def send(to: str, body: str, reply_to: str | None = None) -> bool:
    payload = {"to": to, "type": "text", "text": {"body": body[:4096], "preview_url": False}}
    if reply_to:
        payload["context"] = {"message_id": reply_to}
    return _post_message(payload)


def show_typing(message_id: str) -> None:
    _post_message({"status": "read", "message_id": message_id, "typing_indicator": {"type": "text"}})


def download_media(media_id: str) -> tuple[bytes, str]:
    try:
        meta = requests.get(f"{GRAPH}/{media_id}", headers=_auth(), timeout=10)
        meta.raise_for_status()
        info = meta.json()
        if int(info.get("file_size") or 0) > MAX_MEDIA:
            raise ValueError("too large")
        media = requests.get(info["url"], headers=_auth(), timeout=20)
        media.raise_for_status()
    except (requests.RequestException, KeyError) as exc:
        raise fc.ServiceError(f"media download failed: {type(exc).__name__}") from exc
    return media.content, info.get("mime_type", "")


def message_text(message: dict) -> str | None:
    """Text of any supported message, or None if the type is not supported."""
    kind = message.get("type")
    part = message.get(kind) or {}
    if kind == "text":
        return (part.get("body") or "").strip()
    if kind == "image":
        content, mime = download_media(part["id"])
        return f"{part.get('caption') or ''}\n{fc.read_image(content, mime)}".strip()
    if kind == "audio":
        return fc.transcribe(*download_media(part["id"]))
    if kind in ("video", "document") and part.get("caption"):
        return part["caption"].strip()
    return None


def handle(message: dict) -> None:
    sender, message_id = message["from"], message.get("id")
    try:
        if not sender_limit.allow(sender):
            send(sender, "⏳ That is a lot of messages at once. Please try again in a few minutes.")
            return
        if message_id:
            show_typing(message_id)
        text = message_text(message)
        if text is None:
            reply = "I can check text, images and voice notes. For anything else, please type out the claim."
        elif not text or GREETING.match(text):
            reply = WELCOME
        elif len(text) < MIN_LENGTH:
            reply = "⚠️ That's too short to check. Please forward the full message or claim."
        else:
            reply = fc.format_reply(check(text))
    except ValueError:
        reply = "That file is too large. Please send a smaller one, or type out the claim."
    except fc.SetupError as exc:
        log.error("%s", exc)
        reply = "⚠️ This bot is not set up yet."
    except fc.ServiceError as exc:
        log.error("check failed: %s", exc)
        reply = "⚠️ Sorry, I could not check that just now. Please try again in a minute."
    except Exception:
        log.exception("unexpected error")
        reply = "⚠️ Something went wrong on my end. Please try again shortly."
    send(sender, reply, message_id)




def _signature_ok() -> bool:
    secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    if not secret:
        if os.getenv("ALLOW_UNSIGNED") == "1":
            return True
        log.error("Rejected a webhook: set WHATSAPP_APP_SECRET, or ALLOW_UNSIGNED=1 for local testing")
        return False
    expected = "sha256=" + hmac.new(secret.encode(), request.get_data(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), request.headers.get("X-Hub-Signature-256", "").encode())


@app.get("/whatsapp")
def verify_webhook():
    """Handshake Meta performs when the webhook URL is saved."""
    token = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    if token and request.args.get("hub.mode") == "subscribe" and hmac.compare_digest(
            request.args.get("hub.verify_token", "").encode(), token.encode()):
        return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain"}
    return "Verification failed", 403


@app.post("/whatsapp")
def whatsapp_webhook():
    if not _signature_ok():
        return jsonify(status="invalid signature"), 403
    data = request.get_json(silent=True)
    accepted = 0
    for message in _messages(data if isinstance(data, dict) else {}):
        if message.get("from") and store.first_time(message.get("id") or os.urandom(8).hex()):
            workers.submit(handle, message)
            accepted += 1
    return jsonify(status="ok", accepted=accepted)


def _messages(data: dict):
    for entry in data.get("entry") or []:
        for change in entry.get("changes") or []:
            yield from (change.get("value") or {}).get("messages") or []


# ---------- web page ----------

def _web_enabled() -> bool:
    return os.getenv("ENABLE_WEB") == "1"


@app.get("/")
def home():
    return render_template("index.html") if _web_enabled() else "Forward Fact-Check bot is alive. ✅"


@app.get("/health")
def health():
    return jsonify(status="ok", **store.stats())


@app.post("/api/check")
def api_check():
    if not _web_enabled():
        abort(404)
    body = request.get_json(silent=True)
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str) or len(text.strip()) < MIN_LENGTH:
        return jsonify(error="Paste the full message first."), 400
    if not web_limit.allow(request.remote_addr or ""):
        return jsonify(error="Too many checks. Please wait a few minutes."), 429
    try:
        result = check(text.strip()[:fc.MAX_CLAIM_LENGTH])
    except fc.SetupError:
        return jsonify(error="This server has no Groq key set up."), 503
    except fc.ServiceError as exc:
        log.error("check failed: %s", exc)
        return jsonify(error="Could not check that just now. Please try again in a minute."), 502
    emoji, labels = fc.VERDICTS[result.verdict]
    return jsonify(**result.to_dict(), emoji=emoji, label=labels[result.language])


if __name__ == "__main__":
    # Local only. A tunnel such as ngrok still reaches it. Never enable Flask's debugger here:
    # on a public URL it lets anyone run code.
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")))
