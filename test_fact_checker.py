"""Runs offline: every external call is replaced."""
import json

import pytest

import fact_checker as fc

BOOM = fc.Source("BOOM", "No, hot water does not cure COVID", "https://boom.example/1", "fact-check", "False")


def judge(**over):
    return {"verdict": "UNVERIFIED", "basis": "none", "sources": [], "hate_speech": False,
            "explanation": "Nothing found.", **over}


@pytest.fixture
def pipeline(monkeypatch):
    """Call with the judge's answer and the available sources; returns a runner."""
    monkeypatch.setenv("GROQ_API_KEY", "k")
    prompts = []

    def setup(answer, sources=(), read=None):
        replies = [read or {"claim": "Hot water cures COVID", "query_en": "hot water covid", "language": "en"}, answer]

        def fake(model, system, user, schema):
            prompts.append(user)
            return replies.pop(0)
        monkeypatch.setattr(fc, "_ask_json", fake)
        monkeypatch.setattr(fc, "gather", lambda *a: list(sources))
        return prompts
    return setup


def test_cited_verdict_shows_only_the_cited_source(pipeline):
    other = fc.Source("AFP", "Unrelated", "https://afp.example/2", "fact-check")
    pipeline(judge(verdict="LIKELY_FALSE", basis="sources", sources=[2], explanation="Debunked."), [other, BOOM])
    reply = fc.check_message("Drinking hot water cures COVID")
    assert "Likely False" in reply and "BOOM (False)" in reply and "boom.example" in reply
    assert "afp.example" not in reply


@pytest.mark.parametrize("verdict", ["VERIFIED_TRUE", "LIKELY_FALSE", "NEEDS_CONTEXT"])
def test_verdict_with_invented_source_becomes_unverified(pipeline, verdict):
    pipeline(judge(verdict=verdict, basis="sources", sources=[7, 0, -1], explanation="Source 7 says so."), [BOOM])
    result = fc.analyse("some claim here")
    assert result.verdict == "UNVERIFIED" and result.sources == []
    assert "Source 7" not in result.explanation


def test_hoax_pattern_needs_no_source_but_cannot_prove_truth():
    assert fc.enforce(judge(verdict="LIKELY_FALSE", basis="hoax_pattern"), [])[0] == "LIKELY_FALSE"
    assert fc.enforce(judge(verdict="VERIFIED_TRUE", basis="hoax_pattern"), [])[0] == "UNVERIFIED"
    assert fc.enforce(judge(verdict="SURE"), [])[0] == "UNVERIFIED"


def test_hindi_reply_and_hate_speech_flag(pipeline):
    pipeline(judge(hate_speech=True, explanation="पुष्टि नहीं हुई।"), read={"claim": "दावा", "query_en": "x", "language": "hi"})
    reply = fc.check_message("यह एक लंबा दावा है")
    assert "पुष्टि नहीं हुई — सावधान रहें" in reply and "🚫 यह संदेश" in reply


def test_message_without_a_claim_is_not_searched(pipeline, monkeypatch):
    pipeline(judge(), read={"claim": "", "query_en": "", "language": "en"})
    monkeypatch.setattr(fc, "gather", lambda *a: pytest.fail("should not search"))
    assert fc.analyse("good morning everyone").verdict == "UNVERIFIED"


def test_gather_merges_duplicates_and_keeps_fact_checks_first(monkeypatch):
    web = fc.Source("bbc.com", "t", "https://bbc.example", "web")
    monkeypatch.setattr(fc, "search_fact_checks", lambda q: [BOOM])
    monkeypatch.setattr(fc, "search_web", lambda q: [web, BOOM])
    assert fc.gather("a", "b") == [BOOM, web]


def test_missing_key_gives_setup_message(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert "Setup incomplete" in fc.check_message("Any claim at all")


class Reply:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self.ok, self.body, self.headers, self.text = status, status < 400, body, headers or {}, "no"

    def json(self):
        return self.body

    def raise_for_status(self):
        if not self.ok:
            raise fc.requests.HTTPError("https://x/?key=SECRET")


def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    replies = [Reply(429, headers={"retry-after": "0"}),
               Reply(200, {"choices": [{"message": {"content": json.dumps({"a": 1})}}]})]
    monkeypatch.setattr(fc.requests, "post", lambda *a, **k: replies.pop(0))
    assert fc._ask_json("m", "s", "u", {}) == {"a": 1}


def test_search_failure_never_logs_the_key(monkeypatch, caplog):
    monkeypatch.setenv("GOOGLE_FACT_CHECK_API_KEY", "SECRET")
    monkeypatch.setattr(fc.requests, "get", lambda *a, **k: Reply(500))
    assert fc.search_fact_checks("x") == []
    assert "failed" in caplog.text and "SECRET" not in caplog.text


def test_upstream_failure_is_a_polite_reply(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setattr(fc.requests, "post", lambda *a, **k: Reply(500))
    assert "try again" in fc.check_message("Some claim to check")
