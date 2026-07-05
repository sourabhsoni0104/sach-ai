"""
Core fact-checking logic for the Forward Fact-Check WhatsApp bot.

Pipeline for every forwarded message:
  1. Search Google's Fact Check Tools API for existing fact-checks that match the claim
     (this indexes ClaimReview-tagged work from BOOM, PolitiFact, Full Fact, AFP, Reuters, etc).
  2. Optionally search the live web via Tavily for extra context.
  3. Feed everything to an open-weight LLM (openai/gpt-oss-120b, hosted for free on Groq) with a
     system prompt that is deliberately conservative about handing out confident verdicts.

Design principle: a fact-checker that confidently guesses is worse than no fact-checker at all.
This code is written to default to "Unverified" whenever it lacks real evidence, rather than
letting the LLM guess. It also flags hate speech as a separate axis from truth/falsehood, since
a message can be hateful independent of whether it's factually accurate.
"""

import os
import re

import requests
from dotenv import load_dotenv

load_dotenv()

GOOGLE_FACT_CHECK_API_KEY = os.getenv("GOOGLE_FACT_CHECK_API_KEY", "").strip()
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

# openai/gpt-oss-120b is Groq's current recommended general-purpose open-weight model
# (Llama 3.3 70B / 3.1 8B were deprecated by Groq in June 2026). Override via env var if
# you swap in a different model. See https://console.groq.com/docs/models for the current list.
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "medium")  # low|medium|high

MAX_CLAIM_LENGTH = 3000

VERDICT_STYLES = {
    "VERIFIED_TRUE": {"emoji": "✅", "label": "Verified True"},
    "LIKELY_FALSE": {"emoji": "❌", "label": "Likely False / Misleading"},
    "NEEDS_CONTEXT": {"emoji": "🔍", "label": "Missing Context"},
    "UNVERIFIED": {"emoji": "⚠️", "label": "Unverified — Be Cautious"},
}

SYSTEM_PROMPT = """You are the analysis engine behind "Forward Fact-Check," a WhatsApp bot people \
use BEFORE forwarding a message, to decide whether it's safe to share. Your job is to protect \
people from spreading misinformation and hate speech - not to sound confident.

Hard rules:
1. Only output VERDICT: VERIFIED_TRUE if the claim is confirmed by a fact-check source given to \
you, OR is extremely well-established general knowledge no reasonable person disputes. When in \
doubt, do NOT use VERIFIED_TRUE.
2. Only output VERDICT: LIKELY_FALSE if a fact-check source given to you rates it false/misleading, \
OR the claim clearly matches a well-known hoax pattern (fake giveaways requiring forwarding, \
fabricated quotes, miracle cures, medically implausible claims, doctored statistics).
3. If evidence is mixed, partial, or outdated, use VERDICT: NEEDS_CONTEXT.
4. If you have no strong evidence either way, use VERDICT: UNVERIFIED. This is the correct default \
- it is much better to say "we don't know" than to guess.
5. Separately judge HATE_SPEECH: YES only if the message dehumanizes, incites violence or \
discrimination against, or uses slurs targeting people based on religion, caste, ethnicity, \
nationality, gender, or sexual orientation. Ordinary criticism of public figures, governments, or \
ideas is NOT hate speech - do not over-flag.
6. Keep EXPLANATION to at most 2 short sentences, in plain language, in the same language the \
claim was written in (English, Hindi, or Hinglish).
7. Never invent a source, statistic, or quote that was not given to you in the context below.

Respond in EXACTLY this format, nothing before or after it:
VERDICT: <VERIFIED_TRUE|LIKELY_FALSE|NEEDS_CONTEXT|UNVERIFIED>
HATE_SPEECH: <YES|NO>
EXPLANATION: <your explanation, at most 2 sentences>
"""


def search_google_fact_check(claim_text, timeout=8):
    """Query Google's Fact Check Tools API. Returns a list of claim dicts (possibly empty)."""
    if not GOOGLE_FACT_CHECK_API_KEY:
        return []
    try:
        resp = requests.get(
            "https://factchecktools.googleapis.com/v1alpha1/claims:search",
            params={
                "query": claim_text[:400],
                "key": GOOGLE_FACT_CHECK_API_KEY,
                "pageSize": 5,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json().get("claims", [])
    except Exception as e:
        print(f"[fact_checker] Google Fact Check API error: {e}")
        return []


def search_web_context(claim_text, timeout=8):
    """Optional: pull a few current web snippets via Tavily to help ground the LLM."""
    if not TAVILY_API_KEY:
        return []
    try:
        from tavily import TavilyClient

        client = TavilyClient(api_key=TAVILY_API_KEY)
        response = client.search(
            query=claim_text[:400],
            max_results=4,
            search_depth="basic",
            include_answer=False,
        )
        return response.get("results", [])
    except Exception as e:
        print(f"[fact_checker] Tavily search error: {e}")
        return []


def _format_fact_check_context(claims):
    if not claims:
        return "No existing fact-checks were found in Google's Fact Check database."
    lines = ["Existing fact-checks found (use these as your primary evidence):"]
    for c in claims[:3]:
        review = (c.get("claimReview") or [{}])[0]
        publisher = (review.get("publisher") or {}).get("name", "Unknown publisher")
        rating = review.get("textualRating", "No rating given")
        lines.append(f'- {publisher} rated a similar claim: "{rating}"')
    return "\n".join(lines)


def _format_web_context(results):
    if not results:
        return "No live web search results are available."
    lines = ["Recent web search snippets:"]
    for r in results[:4]:
        title = r.get("title", "Untitled")
        content = (r.get("content") or "")[:300]
        lines.append(f"- {title}: {content}")
    return "\n".join(lines)


def _call_groq(claim_text, fact_check_context, web_context):
    """Send the claim + gathered context to the open-weight LLM on Groq. Returns raw text."""
    from groq import Groq

    client = Groq(api_key=GROQ_API_KEY)

    user_prompt = (
        f'Claim forwarded on WhatsApp: "{claim_text}"\n\n'
        f"{fact_check_context}\n\n"
        f"{web_context}\n\n"
        "Analyze this claim now, following the required response format exactly."
    )

    completion = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
        max_completion_tokens=1024,
        # reasoning_effort / include_reasoning are specific to Groq's reasoning models
        # (openai/gpt-oss-*, qwen3*). Remove them if you swap in a plain chat model.
        reasoning_effort=GROQ_REASONING_EFFORT,
        include_reasoning=False,
    )
    return completion.choices[0].message.content or ""


def _parse_llm_output(raw_text):
    """Pull VERDICT / HATE_SPEECH / EXPLANATION out of the model's reply, with safe fallbacks."""
    verdict = "UNVERIFIED"
    hate_speech = False
    explanation = raw_text.strip() or "Could not analyze this message right now."

    m = re.search(r"VERDICT:\s*(\w+)", raw_text)
    if m and m.group(1).upper() in VERDICT_STYLES:
        verdict = m.group(1).upper()

    m = re.search(r"HATE_SPEECH:\s*(\w+)", raw_text)
    if m:
        hate_speech = m.group(1).upper().startswith("Y")

    m = re.search(r"EXPLANATION:\s*(.+)", raw_text, re.DOTALL)
    if m:
        explanation = m.group(1).strip()

    return verdict, hate_speech, explanation


def check_message(claim_text):
    """
    Main entry point. Takes raw forwarded text, returns a formatted WhatsApp reply (str).
    Never raises - any internal failure is turned into a user-facing error message instead,
    since this runs inside a webhook that must always respond with something.
    """
    claim_text = (claim_text or "").strip()[:MAX_CLAIM_LENGTH]

    if not GROQ_API_KEY:
        return (
            "⚠️ *Setup incomplete*\n\n"
            "GROQ_API_KEY is missing, so I can't analyze messages yet. "
            "Add it to your .env file (free key at console.groq.com/keys) and restart the bot."
        )

    fact_checks = search_google_fact_check(claim_text)
    web_results = search_web_context(claim_text)

    fact_check_context = _format_fact_check_context(fact_checks)
    web_context = _format_web_context(web_results)

    try:
        raw = _call_groq(claim_text, fact_check_context, web_context)
    except Exception as e:
        print(f"[fact_checker] Groq API error: {e}")
        return "⚠️ Sorry, I hit an error while analyzing that message. Please try again in a moment."

    verdict, hate_speech, explanation = _parse_llm_output(raw)
    style = VERDICT_STYLES[verdict]

    reply_lines = [f"{style['emoji']} *{style['label']}*", "", explanation]

    if hate_speech:
        reply_lines.append(
            "\n🚫 This message also contains language that targets a group of people - "
            "worth not forwarding regardless of the facts."
        )

    if fact_checks:
        review = (fact_checks[0].get("claimReview") or [{}])[0]
        source_url = review.get("url")
        publisher = (review.get("publisher") or {}).get("name")
        if source_url:
            reply_lines.append(f"\n📎 Source: {publisher}\n{source_url}")

    reply_lines.append("\n_Automated check - please verify anything important yourself._")

    return "\n".join(reply_lines)
