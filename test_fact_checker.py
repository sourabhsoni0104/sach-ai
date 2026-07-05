"""
Sanity tests for fact_checker.py that run WITHOUT real API keys or network access, by mocking
the external calls (Google Fact Check API, Tavily, Groq). Use this to confirm the logic works
before you've even set up any accounts.

Run with plain Python:
    python test_fact_checker.py
Or with pytest, if installed:
    python -m pytest test_fact_checker.py -v
"""

import os

os.environ.setdefault("GROQ_API_KEY", "test-key-for-local-tests-only")

from unittest.mock import patch  # noqa: E402

import fact_checker  # noqa: E402


def test_parses_likely_false_verdict():
    raw = (
        "VERDICT: LIKELY_FALSE\n"
        "HATE_SPEECH: NO\n"
        "EXPLANATION: This matches a known forward-for-reward hoax pattern."
    )
    verdict, hate_speech, explanation = fact_checker._parse_llm_output(raw)
    assert verdict == "LIKELY_FALSE"
    assert hate_speech is False
    assert "hoax" in explanation.lower()
    print("test_parses_likely_false_verdict passed")


def test_parses_hate_speech_flag():
    raw = (
        "VERDICT: UNVERIFIED\n"
        "HATE_SPEECH: YES\n"
        "EXPLANATION: Contains dehumanizing language about a religious group."
    )
    verdict, hate_speech, explanation = fact_checker._parse_llm_output(raw)
    assert verdict == "UNVERIFIED"
    assert hate_speech is True
    print("test_parses_hate_speech_flag passed")


def test_falls_back_gracefully_on_malformed_output():
    raw = "I'm not sure how to answer that."
    verdict, hate_speech, explanation = fact_checker._parse_llm_output(raw)
    assert verdict == "UNVERIFIED"  # safe default when the model doesn't follow the format
    assert hate_speech is False
    print("test_falls_back_gracefully_on_malformed_output passed")


@patch("fact_checker.search_web_context", return_value=[])
@patch("fact_checker.search_google_fact_check", return_value=[])
@patch("fact_checker._call_groq")
def test_check_message_end_to_end(mock_groq, mock_fc, mock_web):
    mock_groq.return_value = (
        "VERDICT: UNVERIFIED\nHATE_SPEECH: NO\nEXPLANATION: No supporting evidence found either way."
    )
    reply = fact_checker.check_message("Drinking bleach cures the flu")
    assert "Unverified" in reply
    assert "No supporting evidence" in reply
    print("test_check_message_end_to_end passed")


@patch("fact_checker.search_web_context", return_value=[])
@patch("fact_checker.search_google_fact_check")
@patch("fact_checker._call_groq")
def test_check_message_includes_source_link(mock_groq, mock_fc, mock_web):
    mock_fc.return_value = [
        {
            "claimReview": [
                {
                    "publisher": {"name": "BOOM"},
                    "textualRating": "False",
                    "url": "https://example.com/fact-check",
                }
            ]
        }
    ]
    mock_groq.return_value = "VERDICT: LIKELY_FALSE\nHATE_SPEECH: NO\nEXPLANATION: Debunked by fact-checkers."
    reply = fact_checker.check_message("Some viral hoax claim")
    assert "example.com/fact-check" in reply
    assert "BOOM" in reply
    print("test_check_message_includes_source_link passed")


def test_missing_groq_key_gives_friendly_setup_message():
    original = fact_checker.GROQ_API_KEY
    fact_checker.GROQ_API_KEY = ""
    try:
        reply = fact_checker.check_message("Any claim")
        assert "Setup incomplete" in reply
    finally:
        fact_checker.GROQ_API_KEY = original
    print("test_missing_groq_key_gives_friendly_setup_message passed")


if __name__ == "__main__":
    test_parses_likely_false_verdict()
    test_parses_hate_speech_flag()
    test_falls_back_gracefully_on_malformed_output()
    test_check_message_end_to_end()
    test_check_message_includes_source_link()
    test_missing_groq_key_gives_friendly_setup_message()
    print("\nAll tests passed! ✅")
