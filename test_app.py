"""
Tests for the Flask webhook layer (app.py) - separate from the fact-checking logic itself.
These confirm the bot replies sensibly to the GET verification handshake, and to empty,
media-only, short, normal, and error-triggering incoming messages, all without needing real
API keys or hitting the real Graph API (send_whatsapp_message is mocked throughout).

Run with plain Python:
    python test_app.py
"""

import hashlib
import hmac
import json
import os

os.environ.setdefault("GROQ_API_KEY", "test-key-for-local-tests-only")
os.environ.setdefault("WHATSAPP_TOKEN", "test-token-for-local-tests-only")
os.environ.setdefault("WHATSAPP_PHONE_NUMBER_ID", "123456")
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "verify-me")

from unittest.mock import patch  # noqa: E402

import app as bot_app  # noqa: E402


def _incoming_payload(body=None, msg_type="text", sender="15551234567"):
    """Build a minimal Meta Cloud API webhook payload for an incoming message."""
    message = {"from": sender, "type": msg_type}
    if msg_type == "text":
        message["text"] = {"body": body if body is not None else ""}
    return {
        "entry": [
            {
                "changes": [
                    {"value": {"messages": [message]}}
                ]
            }
        ]
    }


def _post(client, **kwargs):
    return client.post("/whatsapp", json=_incoming_payload(**kwargs))


def test_health_check():
    client = bot_app.app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    print("test_health_check passed")


def test_webhook_verification_succeeds_with_correct_token():
    client = bot_app.app.test_client()
    resp = client.get(
        "/whatsapp",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 200
    assert resp.data == b"12345"
    print("test_webhook_verification_succeeds_with_correct_token passed")


def test_webhook_verification_fails_with_wrong_token():
    client = bot_app.app.test_client()
    resp = client.get(
        "/whatsapp",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "12345",
        },
    )
    assert resp.status_code == 403
    print("test_webhook_verification_fails_with_wrong_token passed")


@patch("app.send_whatsapp_message")
def test_empty_message_gets_welcome(mock_send):
    client = bot_app.app.test_client()
    _post(client, body="")
    mock_send.assert_called_once()
    assert "Forward Fact-Check" in mock_send.call_args[0][1]
    print("test_empty_message_gets_welcome passed")


@patch("app.send_whatsapp_message")
def test_media_only_message_asks_for_text(mock_send):
    client = bot_app.app.test_client()
    _post(client, msg_type="image")
    mock_send.assert_called_once()
    assert "read text right now" in mock_send.call_args[0][1]
    print("test_media_only_message_asks_for_text passed")


@patch("app.send_whatsapp_message")
def test_short_message_rejected(mock_send):
    client = bot_app.app.test_client()
    _post(client, body="hi")
    mock_send.assert_called_once()
    assert "too short" in mock_send.call_args[0][1]
    print("test_short_message_rejected passed")


@patch("app.check_message", return_value="✅ *Verified True*\n\nLooks accurate.")
@patch("app.send_whatsapp_message")
def test_normal_message_returns_verdict(mock_send, mock_check):
    client = bot_app.app.test_client()
    _post(client, body="The Reserve Bank of India is headquartered in Mumbai")
    mock_check.assert_called_once()
    mock_send.assert_called_once()
    assert "Verified True" in mock_send.call_args[0][1]
    print("test_normal_message_returns_verdict passed")


@patch("app.check_message", side_effect=RuntimeError("boom"))
@patch("app.send_whatsapp_message")
def test_internal_error_is_handled_gracefully(mock_send, mock_check):
    client = bot_app.app.test_client()
    resp = _post(client, body="Some claim that triggers an internal error")
    assert resp.status_code == 200
    mock_send.assert_called_once()
    assert "went wrong" in mock_send.call_args[0][1]
    print("test_internal_error_is_handled_gracefully passed")


@patch("app.send_whatsapp_message")
def test_status_callback_is_ignored(mock_send):
    """Delivery/read receipts have no 'messages' key - should be a no-op, not an error."""
    client = bot_app.app.test_client()
    resp = client.post(
        "/whatsapp",
        json={"entry": [{"changes": [{"value": {"statuses": [{"status": "delivered"}]}}]}]},
    )
    assert resp.status_code == 200
    mock_send.assert_not_called()
    print("test_status_callback_is_ignored passed")


@patch("app.send_whatsapp_message")
def test_signature_required_when_secret_configured(mock_send):
    """If WHATSAPP_APP_SECRET is set, an unsigned/wrongly-signed POST must be rejected."""
    client = bot_app.app.test_client()
    with patch.object(bot_app, "WHATSAPP_APP_SECRET", "test-secret"):
        resp = _post(client, body="This request has no signature header at all")
    assert resp.status_code == 403
    mock_send.assert_not_called()
    print("test_signature_required_when_secret_configured passed")


@patch("app.check_message", return_value="✅ *Verified True*\n\nLooks accurate.")
@patch("app.send_whatsapp_message")
def test_valid_signature_is_accepted(mock_send, mock_check):
    client = bot_app.app.test_client()
    secret = "test-secret"
    body = json.dumps(_incoming_payload(body="The Reserve Bank of India is in Mumbai")).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    with patch.object(bot_app, "WHATSAPP_APP_SECRET", secret):
        resp = client.post(
            "/whatsapp",
            data=body,
            content_type="application/json",
            headers={"X-Hub-Signature-256": signature},
        )
    assert resp.status_code == 200
    mock_send.assert_called_once()
    print("test_valid_signature_is_accepted passed")


if __name__ == "__main__":
    test_health_check()
    test_webhook_verification_succeeds_with_correct_token()
    test_webhook_verification_fails_with_wrong_token()
    test_empty_message_gets_welcome()
    test_media_only_message_asks_for_text()
    test_short_message_rejected()
    test_normal_message_returns_verdict()
    test_internal_error_is_handled_gracefully()
    test_status_callback_is_ignored()
    test_signature_required_when_secret_configured()
    test_valid_signature_is_accepted()
    print("\nAll app tests passed! ✅")
