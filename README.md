# polfiBOT

Real-time Polymarket intelligence → X (Twitter) + Telegram.
Fetches prediction market data, converts it to news-style text via template + optional AI polish, and posts.

---

## Quick start

```bash
pip install -r requirements.txt
cp api_key.env.example api_key.env   # fill in your keys
python main.py                        # production loop
```

---

## Running modes

### Preview (development — no API calls, no posting)

```bash
python main.py --preview
```

Loads `fixtures/sample_market.json`, generates 5 text variants
(`hard_news`, `market_pulse`, `urgent`, `neutral`, `whale`), prints them to stdout.
Zero network calls. Zero rate-limit risk.

```bash
# Use a custom fixture
python main.py --preview --fixture fixtures/my_market.json
```

### Publish (production)

```bash
python main.py --publish
# or simply:
python main.py
```

Runs the full pipeline: live Polymarket fetch → template → AI polish → X post + Telegram.

### Status snapshot

```bash
python main.py --status
```

Prints: last post time, tweet ID, total posts, active dedup count,
generation cache size, recent AI calls, API key status, env toggles.
No network calls.

---

## Fixture format

Fixtures are plain JSON files matching the internal `event_data` schema.
Minimum required fields:

```json
{
  "id": "my-market-001",
  "type": "MARKET_SHOCK",
  "market": "Will X happen by date Y?",
  "entity_name": "Entity Name",
  "leading_outcome": "Yes",
  "curr_price": 0.67,
  "new_price": 0.67,
  "old_price": 0.54,
  "change": 0.13,
  "volume24h": 284000,
  "total_volume": 4200000,
  "hours_left": 58,
  "market_type": "BINARY",
  "category": "finance",
  "url": "https://polymarket.com/event/my-event",
  "archetype_data": {}
}
```

Valid `type` values: `MARKET_SHOCK`, `WHALE_ALERT`, `LIVE_SPORTS_SHOCK`, `BREAKING`,
`THRESHOLD_CROSS`, `EXPIRING_SOON`, `NEW_LISTING`, `VOLUME_SURGE`, `MARKET_PULSE`,
`MOMENTUM_SHIFT`, `CATEGORY_ROUNDUP`, `MULTI_MARKET_CORRELATION`

Place fixtures in `fixtures/`. The default is `fixtures/sample_market.json`.

---

## Configuration — environment variables

All keys live in `api_key.env`. Copy from `api_key.env.example` and fill in:

| Variable | Required | Description |
|---|---|---|
| `X_API_KEY` | Yes (publish) | X (Twitter) API key |
| `X_API_SECRET` | Yes (publish) | X API secret |
| `X_ACCESS_TOKEN` | Yes (publish) | X access token |
| `X_ACCESS_SECRET` | Yes (publish) | X access token secret |
| `TELEGRAM_BOT_TOKEN` | Yes (publish) | Telegram bot token |
| `TELEGRAM_CHAT_ID` | Yes (publish) | Telegram monitoring chat |
| `GROQ_API_KEY` | Optional | Primary AI polish (Groq llama-3.3-70b) |
| `GEMINI_API_KEY` | Optional | Secondary AI polish (Gemini 2.0 flash) |
| `LOCAL_MODEL` | Optional | `true` → skip remote AI, use local rewrite only |
| `POLFI_NO_AI` | Optional | `true` → same as `SKIP_AI` flag in code |

**Engagement account list (optional):** `fetch_following_verified.py` can build `engagement_from_following_verified.json`. For a fresh clone you can copy `engagement_from_following_verified.json.example` to that filename, or omit it — `config.py` falls back to a small default list.

### AI cost control

```bash
# Fully offline — no Groq/Gemini calls, template + local rewrite only
LOCAL_MODEL=true python main.py

# Preview mode already sets SKIP_AI internally — no env var needed
python main.py --preview
```

---

## Caching

**Generation cache** (`_GENERATION_CACHE` in `ai_rewriter.py`):
- In-memory dict. Cleared on restart.
- Key: `(market_id, leading_outcome, prob_bucket_5pct, signal_type)`
- Probability is bucketed to 5pp intervals — minor jitter doesn't bust the cache.
- Only template-only signal types are cached (AI-eligible types are always re-polished).

**When the cache helps most:** running `--preview` repeatedly while tweaking fixture data.
The second run for the same market/price/type is instant.

---

## AI call backoff

All remote AI calls (Groq, Gemini) go through `_ai_call_with_backoff()`:

- On HTTP **429** (rate limit): waits and retries with exponential backoff.
- Wait schedule: **1s → 2s → 4s → 8s** (max 4 retries by default).
- Respects the `Retry-After` response header when present.
- Non-429 errors raise immediately (no retry).
- On all retries exhausted: falls back to template output.

---

## Local rewrite layer

Before sending a template draft to remote AI, `_local_rewrite()` applies
deterministic rule-based transformations:

- Removes filler words (`currently`, `basically`, `importantly`, `very`, …)
- Simplifies passive voice constructions (`has been` → `was`, `is expected to` → `is`)
- Enforces full proper names (`Trump` → `Donald Trump`, `Powell` → `Jerome Powell`)
- Cleans up double spaces and orphaned punctuation

This runs on every AI-eligible signal. If `LOCAL_MODEL=true`, the local rewrite
output is published directly — no remote call.

---

## Signal types and AI usage

| Signal | AI polish | Rationale |
|---|---|---|
| `BREAKING` | Yes | High-value editorial, language matters |
| `WHALE_ALERT` | Yes | Investigative voice, worth the call |
| `LIVE_SPORTS_SHOCK` | Yes | Present-tense urgency |
| `MARKET_SHOCK` | Yes | The move IS the story |
| `THRESHOLD_CROSS` | Yes | Tipping-point framing |
| `EXPIRING_SOON` | Yes | Countdown urgency |
| `NEW_LISTING` | No | AI truncates mid-sentence; template is cleaner |
| `VOLUME_SURGE` | No | AI invents "why" context it doesn't know |
| `MOMENTUM_SHIFT` | No | Data-sparse; high hallucination risk |
| `MARKET_PULSE` | No | Heartbeat; AI pads |
| `CATEGORY_ROUNDUP` | No | List format; AI adds filler |
| `MULTI_MARKET_CORRELATION` | No | No per-market data |

---

## Tests

```bash
# Run all tests (no network required)
python -m pytest tests/ -v

# Specific modules
python -m pytest tests/test_template.py -v   # template generation
python -m pytest tests/test_cache.py -v      # cache hit/miss
python -m pytest tests/test_backoff.py -v    # 429 retry logic
python -m pytest tests/test_golden.py -v     # golden output / editorial rules
```

All tests mock external AI calls — safe to run in CI without API keys.

---

## Architecture

```
Polymarket API (gamma-api, data-api)
    ↓
polymarket_fetcher.py  →  signals with NW scores
    ↓
main.py  →  dedup, tier gate, competitive selection
    ↓
ai_rewriter.py:
  _generate_with_template()   ← always runs first (zero hallucination)
  _local_rewrite()            ← deterministic cleanup (zero latency)
  _generate_ai_polish()       ← optional, AI-eligible signals only
  _content_guard()            ← final gate: strips hashtags + emojis
    ↓
x_bot.py   →  OAuth 1.0a POST /2/tweets
telegram_bot.py  →  monitoring + channel
```

**Development vs Production:**

| Concern | Preview (`--preview`) | Production |
|---|---|---|
| Data source | Local fixture JSON | Live Polymarket API |
| AI calls | None (`SKIP_AI=True`) | Groq → Gemini → template |
| Posting | None | X + Telegram |
| Rate limits | N/A | Backoff on 429 |
| Cache | Populated, reused | Populated, reused |
| Speed | Instant | ~5–15 min/cycle |
