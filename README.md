# Forward Fact-Check 🔍

A WhatsApp bot that checks a suspicious forward *before* you share it. Send it text, an image or a voice note, in English or Hindi. It replies with a verdict, a two-sentence reason and the sources behind it.

| Verdict | Meaning |
| --- | --- |
| ✅ Verified True | A source confirms it, or it is settled general knowledge |
| ❌ Likely False / Misleading | A source refutes it, or it follows a known hoax pattern |
| 🔍 Missing Context | Partly true, outdated, or an old event presented as new |
| ⚠️ Unverified | Not enough evidence. This is the default |

Hate speech is flagged separately, because a message can be accurate and still target people.

It runs on open-weight models and free API tiers.

## How it works

1. **Read.** Images and voice notes become text. A small model picks out the main claim and writes a search query, since a long forward pasted into a search box finds nothing.
2. **Search.** [Google's Fact Check database](https://toolbox.google.com/factcheck/explorer) (BOOM, Alt News, AFP and others) in both languages, and the live web, at the same time.
3. **Judge.** `openai/gpt-oss-120b` on Groq weighs the evidence and must say which sources it used.
4. **Enforce.** Code checks the answer. A verdict that cites nothing real becomes "Unverified", except for hoax patterns and general knowledge.

It can still be wrong: a real source can be misread, and new rumours have no coverage. Every reply says so.

## Try it without WhatsApp

```sh
pip install -r requirements.txt
cp .env.example .env          # add GROQ_API_KEY at least
python fact_checker.py "Forward this to 10 people to win a free iPhone"
ENABLE_WEB=1 python app.py    # web page on http://localhost:5000
```

| Key | Used for | Required |
| --- | --- | --- |
| [Groq](https://console.groq.com/keys) | All models | Yes |
| [Google Fact Check Tools](https://console.cloud.google.com) | Existing fact-checks | Strongly recommended |
| [Tavily](https://app.tavily.com) | Live web search | Recommended |

With only the Groq key there are no sources, so most answers will be "Unverified".

## Connect WhatsApp

1. At [developers.facebook.com/apps](https://developers.facebook.com/apps), create a **Business** app and add **WhatsApp**.
2. From **WhatsApp → API Setup**, copy the access token and Phone Number ID into `.env`. The first token lasts 24 hours; create a System User token for longer use.
3. From **App Settings → Basic**, copy the **App Secret** into `WHATSAPP_APP_SECRET`. Without it the bot rejects every message, because it cannot tell Meta from anyone else.
4. Set `WHATSAPP_VERIFY_TOKEN` to any random string.
5. Run `python app.py`, then `ngrok http 5000`.
6. Under **WhatsApp → Configuration**, set the callback URL to `https://<your-ngrok-host>/whatsapp`, enter the same verify token, and subscribe to `messages`.
7. Under **API Setup → To**, add your phone as a test recipient and message the test number.

Development mode allows five test recipients. Going further needs Meta's business verification.

To host it, any service that reads a `Procfile` works. Keep **one worker process**: rate limits live in memory, and without a persistent disk the database resets on each deploy.

## Privacy

Phone numbers and message texts are not stored. The SQLite file holds processed message IDs, plus verdicts keyed by a hash of the message with the one-line claim the model extracted. Messages do go to Groq, and the claim and query go to Google and Tavily.

## Upgrading from the first version

- `WHATSAPP_APP_SECRET` is now required. For local testing only, use `ALLOW_UNSIGNED=1`.
- `WHATSAPP_VERIFY_TOKEN` no longer has a default.
- `python app.py` listens on localhost only and never starts Flask's debugger, which let anyone with the public URL run code.

## Files and tests

`fact_checker.py` is the pipeline, `app.py` the webhook and web page, and `store.py` the SQLite cache. Run `pip install pytest && pytest`; no keys are needed.
