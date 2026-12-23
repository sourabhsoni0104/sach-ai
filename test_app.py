"""Webhook, storage and web page tests. Nothing here touches the network."""
import hashlib
import hmac
import json
import time

import pytest

import app as bot
import fact_checker as fc
import store as store_module
from store import Store, fingerprint

RESULT = fc.Result("LIKELY_FALSE", "Debunked.", claim="A claim")


class Inline:
    """Runs background jobs immediately."""
    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "tok")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "secret")
    monkeypatch.delenv("ALLOW_UNSIGNED", raising=False)
    monkeypatch.setattr(bot, "store", Store())
    monkeypatch.setattr(bot, "workers", Inline())
    monkeypatch.setattr(bot, "sender_limit", bot.RateLimiter(15, 600))
    monkeypatch.setattr(bot, "web_limit", bot.RateLimiter(2, 600))
    monkeypatch.setattr(bot, "show_typing", lambda mid: None)
    monkeypatch.setattr(bot, "send", lambda to, body, reply_to=None: out.append(body) or True)
    monkeypatch.setattr(fc, "analyse", lambda text: RESULT)
    return out


def message(mid="m1", type="text", **part):
    return {"from": "911234567890", "id": mid, "type": type, type: part}


def post(*messages, secret="secret"):
    raw = json.dumps({"entry": [{"changes": [{"value": {"messages": list(messages)}}]}]}).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return bot.app.test_client().post("/whatsapp", data=raw, content_type="application/json",
                                      headers={"X-Hub-Signature-256": sig})


@pytest.mark.parametrize("token,status", [("tok", 200), ("wrong", 403), ("", 403)])
def test_verification(sent, token, status):
    r = bot.app.test_client().get("/whatsapp", query_string={"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "1"})
    assert r.status_code == status


def test_unset_verify_token_never_matches(sent, monkeypatch):
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "")
    assert bot.app.test_client().get("/whatsapp?hub.mode=subscribe&hub.verify_token=").status_code == 403


def test_forged_or_unsigned_webhooks_are_rejected(sent, monkeypatch):
    assert post(message(body="a long enough claim"), secret="other").status_code == 403
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "")
    assert post(message(body="a long enough claim")).status_code == 403
    assert sent == []


def test_claim_gets_a_verdict_once_even_if_delivered_twice(sent):
    post(message(body="a long enough claim"))
    post(message(body="a long enough claim"))
    assert len(sent) == 1 and "Likely False" in sent[0]


def test_every_message_in_a_batch_is_answered(sent):
    post(message("a", body="first long claim"), message("b", body="second long claim"))
    assert len(sent) == 2


@pytest.mark.parametrize("body,expect", [("", "Forward Fact-Check"), ("Hello!", "Forward Fact-Check"), ("why", "too short")])
def test_short_messages(sent, body, expect):
    post(message(body=body))
    assert expect in sent[0]


def test_image_and_audio_are_read(sent, monkeypatch):
    seen = []
    monkeypatch.setattr(bot, "download_media", lambda mid: (b"x", "image/jpeg"))
    monkeypatch.setattr(fc, "read_image", lambda *a: "text in picture")
    monkeypatch.setattr(fc, "transcribe", lambda *a: "words in the voice note")
    monkeypatch.setattr(fc, "analyse", lambda text: seen.append(text) or RESULT)
    post(message("a", "image", id="1", caption="share this"), message("b", "audio", id="2"), message("c", "sticker", id="3"))
    assert seen == ["share this\ntext in picture", "words in the voice note"]
    assert "I can check text" in sent[2]


@pytest.mark.parametrize("error,expect", [(RuntimeError("x"), "went wrong"), (fc.ServiceError("x"), "try again"), (fc.SetupError("x"), "not set up")])
def test_errors_still_get_a_reply(sent, monkeypatch, error, expect):
    def fail(text):
        raise error
    monkeypatch.setattr(fc, "analyse", fail)
    assert post(message(body="a long enough claim")).status_code == 200
    assert expect in sent[0]


def test_sender_is_rate_limited(sent, monkeypatch):
    monkeypatch.setattr(bot, "sender_limit", bot.RateLimiter(1, 600))
    post(message("a", body="first long claim"), message("b", body="second long claim"))
    assert "a lot of messages" in sent[1]


@pytest.mark.parametrize("body", [b"[]", b"null", b'{"entry":[{"changes":[{"value":{"statuses":[{}]}}]}]}', b"{bad"])
def test_other_payloads_are_ignored(sent, monkeypatch, body):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "")
    monkeypatch.setenv("ALLOW_UNSIGNED", "1")
    r = bot.app.test_client().post("/whatsapp", data=body, content_type="application/json")
    assert r.status_code == 200 and sent == []


def test_web_is_off_by_default_and_limited_when_on(sent, monkeypatch):
    client = bot.app.test_client()
    monkeypatch.delenv("ENABLE_WEB", raising=False)
    assert client.post("/api/check", json={"text": "a long enough claim"}).status_code == 404
    monkeypatch.setenv("ENABLE_WEB", "1")
    assert b"Check it before" in client.get("/").data
    assert client.post("/api/check", json=["x"]).status_code == 400
    codes = [client.post("/api/check", json={"text": "a long enough claim"}) for _ in range(3)]
    assert [c.status_code for c in codes] == [200, 200, 429]
    assert codes[0].json["label"].startswith("Likely False")


def test_cache_ignores_decoration_and_expires(monkeypatch):
    s = Store()
    s.save("Hot water CURES covid!! 🙏", RESULT)
    assert s.cached("hot water   cures covid") == RESULT
    assert s.stats() == {"checks": 2, "by_verdict": {"LIKELY_FALSE": 2}}
    now = time.time()
    monkeypatch.setattr(store_module.time, "time", lambda: now + 8 * 86400)
    assert s.cached("hot water cures covid") is None


def test_fingerprint_keeps_numbers_and_hindi_apart():
    assert fingerprint("Rs 100") != fingerprint("Rs 1000")
    assert fingerprint("कि") != fingerprint("की")
