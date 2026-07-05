# Forward Fact-Check 🔍

A WhatsApp bot for countering misinformation & hate speech: forward it a suspicious message
*before* you share it, and it replies with a verdict — ✅ Verified / ❌ Likely False / 🔍 Missing
Context / ⚠️ Unverified — plus a 2-sentence explanation, and a separate hate-speech flag.

**100% open-weight LLM + free-tier APIs.** No OpenAI or other paid keys required.

## How it works

1. Someone forwards you a message you're unsure about.
2. You forward it to the bot instead of sharing it further.
3. The bot pipes it through three signals:
   - **Google Fact Check Tools API** — searches ClaimReview-tagged fact-checks from outlets like
     BOOM, PolitiFact, Full Fact, AFP, and Reuters (free, no LLM involved).
   - **Tavily web search** *(optional)* — live web snippets for claims with no existing fact-check.
   - **`openai/gpt-oss-120b`** — an open-weight reasoning model, run for free on Groq's fast
     inference — reads everything and writes the verdict + explanation.
4. It replies in under a few seconds with the verdict, explanation, and a source link when one exists.

```
WhatsApp ──(Meta Cloud API webhook)──▶ Flask app ──▶ fact_checker.py ──▶ Groq / Google / Tavily
                                                                          (all free tier)
```

## Why it defaults to "Unverified"

A fact-checker that confidently guesses is worse than no fact-checker — false confidence is how
misinformation spreads in the first place. The system prompt in `fact_checker.py` is deliberately
conservative: it only says True/False when it has real evidence, and says so when it doesn't.
That's a feature to highlight in your demo, not a limitation to apologize for.

## Setup (~15 minutes)

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Get your free API keys

| Service | Used for | Get a key | Required? |
|---|---|---|---|
| Groq | Runs the open LLM (`openai/gpt-oss-120b`) | [console.groq.com/keys](https://console.groq.com/keys) — instant | **Yes** |
| Google Fact Check Tools API | Looks up existing fact-checks | [console.cloud.google.com](https://console.cloud.google.com) → enable "Fact Check Tools API" → Credentials → API key | Recommended |
| Tavily | Live web-search grounding | [app.tavily.com](https://app.tavily.com) — instant, 1,000 free searches/mo | Optional |

Copy `.env.example` to `.env` and fill in what you have:
```bash
cp .env.example .env
```
The bot degrades gracefully — it works with just `GROQ_API_KEY` set, just with less grounding.

### 3. Test the logic first — no WhatsApp needed yet
```bash
python test_fact_checker.py     # mocked tests, no keys needed at all
python -c "from fact_checker import check_message; print(check_message('Drinking hot water cures COVID-19'))"
```
This is the fastest way to iterate on the prompt/logic before wiring up WhatsApp.

### 4. Connect WhatsApp via Meta's Cloud API
1. Create an app at [developers.facebook.com/apps](https://developers.facebook.com/apps) →
   **Create App** → type **Business** → add the **WhatsApp** product to it.
2. Under **WhatsApp → API Setup** you get a free test phone number, a temporary access token
   (valid 24h — swap for a permanent System User token before a real demo/deploy), and a
   **Phone Number ID**. Put those into `.env` as `WHATSAPP_TOKEN` and `WHATSAPP_PHONE_NUMBER_ID`.
3. Set `WHATSAPP_VERIFY_TOKEN` in `.env` to any string you choose — you'll re-enter it in the
   Dashboard in step 5.
4. Optional but recommended: under **App Settings → Basic**, copy the **App Secret** into
   `WHATSAPP_APP_SECRET` — this makes the bot verify that webhook requests genuinely came from
   Meta (see `app.py`'s `_signature_is_valid`).
5. Start the bot: `python app.py`
6. Expose it: `ngrok http 5000`, then copy the `https://xxxx.ngrok-free.app` URL ngrok gives you.
7. In your app's **WhatsApp → Configuration** page, set the **Callback URL** to
   `<your-ngrok-url>/whatsapp` and the **Verify token** to match `WHATSAPP_VERIFY_TOKEN`, then
   click **Verify and Save**. Subscribe to the `messages` webhook field.
8. Under **API Setup → To**, add your own phone as a test recipient (required in Development
   mode — test apps can only message up to 5 verified numbers), then message the test number
   shown in the dashboard from WhatsApp. 🎉

Going beyond a demo? Development mode caps you at 5 test recipients and a temporary token.
Moving to production requires **Business Verification** and **App Review** for the
`whatsapp_business_messaging` permission — see Meta's
[Cloud API docs](https://developers.facebook.com/docs/whatsapp/cloud-api) for that flow.

No ngrok? Deploy `app.py` to [Render](https://render.com) or [Railway](https://railway.app) free
tier instead and use that URL — more setup, but survives past the hackathon demo.

## Demo script ideas
- A well-known WhatsApp hoax → confident ❌ with a real fact-check source link.
- A "forward this to win ₹10,000 / unlock a feature" chain message → ❌ from pattern-matching alone, even with zero fact-check hits.
- A plain, well-established fact → ✅.
- Something genuinely murky or very recent → ⚠️ Unverified — call this out as intentional honesty, not a gap.

## Project files
- `app.py` — Flask webhook that talks to Meta's WhatsApp Cloud API.
- `fact_checker.py` — all the fact-checking logic; the interesting part.
- `test_fact_checker.py`, `test_app.py` — mocked tests, no API keys needed to run them.
- `.env.example` — copy to `.env`.

## Extending it (if you have time left)
- **Images/memes**: Meta sends an `image` message type with a media `id` (no direct URL). You'd
  need an extra Graph API call to fetch the media URL/bytes, then pipe it to a vision-capable model
  (check [console.groq.com/docs/models](https://console.groq.com/docs/models) for what's current) or OCR it first.
- **Rate-limit fallback**: swap Tavily for Serper.dev or Brave Search API if you exhaust the free tier mid-demo.
- **Leaderboard**: log checked claims to SQLite and show a "most-forwarded hoaxes today" view — good demo material.
- **Unofficial alternatives**: `Baileys` (Node) or `whatsapp-web.js` let you use your own number
  without Meta's app-review process — snappier demo, but they're unofficial APIs (against
  WhatsApp's ToS) and can be flakier live, so the Cloud API is the safer default here.

## Notes on the model
`openai/gpt-oss-120b` is OpenAI's open-weight (Apache 2.0) reasoning model, served for free on
Groq's infrastructure — genuinely open-source weights, not a proprietary API. Groq deprecated its
older Llama 3.x models in June 2026, so if you see tutorials referencing `llama-3.3-70b-versatile`,
that's why this code uses `openai/gpt-oss-120b` instead. Swap the `GROQ_MODEL` env var if Groq's
lineup changes again — check the [models page](https://console.groq.com/docs/models) for what's current.
