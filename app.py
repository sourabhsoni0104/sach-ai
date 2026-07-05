"""
Forward Fact-Check - WhatsApp bot entry point.

Receives forwarded messages via the Meta WhatsApp Cloud API webhook, runs them through
fact_checker.check_message(), and replies with a verdict + short explanation.

Run locally:
    python app.py
Then expose it with ngrok and point your Meta App's WhatsApp webhook at <ngrok-url>/whatsapp.
See README.md for the full setup walkthrough.
"""

import hashlib
import hmac
import os

import requests
from flask import Flask, jsonify, request

from fact_checker import check_message

app = Flask(__name__)

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "verify-me").strip()
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "").strip()
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v20.0")

WELCOME_MESSAGE = (
    "👋 *Forward Fact-Check*\n\n"
    "Forward me any suspicious message, claim, or news snippet *before* you share it further, "
    "and I'll check it against fact-check databases and the web.\n\n"
    "Just paste or forward the text now."
)


def send_whatsapp_message(to, body):
    """Push a text reply back out through Meta's WhatsApp Cloud API (Graph API).

    The Cloud API expects you to proactively POST the reply to Graph, then just ack the
    original webhook with 200 OK.
    """
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        print("[app] WHATSAPP_TOKEN or WHATSAPP_PHONE_NUMBER_ID missing - can't send reply.")
        return False

    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": body},
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=10)
        if resp.status_code >= 400:
            print(f"[app] WhatsApp send error {resp.status_code}: {resp.text}")
            return False
        return True
    except Exception as e:
        print(f"[app] WhatsApp send exception: {e}")
        return False


def _signature_is_valid(raw_body, signature_header):
    """Check Meta's X-Hub-Signature-256 header against the raw request body.

    Meta signs every webhook POST with your App Secret (HMAC-SHA256) so you can confirm a
    request really came from Meta and not a forged call to your public URL. Skipped entirely
    if WHATSAPP_APP_SECRET isn't set, so local/ngrok testing works without it.
    """
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(WHATSAPP_APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.split("=", 1)[1])


@app.route("/whatsapp", methods=["GET"])
def verify_webhook():
    """One-time handshake Meta performs when you save the webhook URL in the App Dashboard."""
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == WHATSAPP_VERIFY_TOKEN:
        return challenge or "", 200
    return "Verification failed", 403


@app.route("/whatsapp", methods=["POST"])
def whatsapp_webhook():
    if WHATSAPP_APP_SECRET and not _signature_is_valid(
        request.get_data(), request.headers.get("X-Hub-Signature-256", "")
    ):
        print("[app] Rejected webhook POST with missing/invalid X-Hub-Signature-256.")
        return jsonify(status="invalid signature"), 403

    data = request.get_json(silent=True) or {}

    try:
        value = data["entry"][0]["changes"][0]["value"]
        messages = value.get("messages") or []
    except (KeyError, IndexError, TypeError):
        messages = []

    if not messages:
        # Delivery/read/status callbacks land here too - just acknowledge and move on.
        return jsonify(status="ignored"), 200

    message = messages[0]
    sender = message.get("from")
    msg_type = message.get("type")

    if msg_type != "text":
        send_whatsapp_message(
            sender,
            "📷 I can only read text right now. Please type or paste the claim/caption "
            "you'd like me to check - image support is on the roadmap!",
        )
        return jsonify(status="ok"), 200

    incoming_msg = (message.get("text", {}).get("body") or "").strip()

    if not incoming_msg:
        send_whatsapp_message(sender, WELCOME_MESSAGE)
        return jsonify(status="ok"), 200

    if len(incoming_msg) < 8:
        send_whatsapp_message(
            sender, "⚠️ That's too short to check. Please forward the full message or claim."
        )
        return jsonify(status="ok"), 200

    try:
        reply_text = check_message(incoming_msg)
    except Exception as e:
        print(f"[app] Unexpected error: {e}")
        reply_text = "⚠️ Something went wrong on my end. Please try again shortly."

    send_whatsapp_message(sender, reply_text)
    return jsonify(status="ok"), 200


@app.route("/", methods=["GET"])
def health_check():
    return "Forward Fact-Check bot is alive. ✅"


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
