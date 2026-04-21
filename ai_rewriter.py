from __future__ import annotations
import os
import re
import time as _time   # module-level alias so tests can monkeypatch _time.sleep
from dotenv import load_dotenv
from logger_config import bot_logger
from editorial_publish_guard import audit_final_text
from editorial_engine import (
    build_editorial_prompt_block,
    extract_alternate_meaning,
    extract_editorial_meaning,
)
import config as cfg
import json

EDITORIAL_TEMPLATES = {}
try:
    with open(os.path.join(os.path.dirname(__file__), "editorial_templates.json"), "r") as f:
        EDITORIAL_TEMPLATES = json.load(f)
except Exception as e:
    bot_logger.error(f"Failed to load editorial_templates.json: {e}")

VOCABULARY = {}
try:
    with open(os.path.join(os.path.dirname(__file__), "vocabulary.json"), "r") as f:
        VOCABULARY = json.load(f)
except Exception as e:
    bot_logger.error(f"Failed to load vocabulary.json: {e}")

load_dotenv(dotenv_path="api_key.env")

# ──────────────────────────────────────────────────────────────────
# AI Clients — Priority chain: Groq → Gemini → Template
# All AI calls use direct HTTP (requests) — no SDK dependencies.
# See _generate_ai_polish() for the implementation.
# ──────────────────────────────────────────────────────────────────


# ──────────────────────────────────────────────────────────────────
# Signal types where AI cannot add value — data is too sparse or
# synthetic for AI to improve on the template without hallucinating.
# These always use _generate_with_template(), no AI call.
_TEMPLATE_ONLY_SIGNAL_TYPES = {
    "MULTI_MARKET_CORRELATION",   # No per-market price/volume data — AI invents context
    "CATEGORY_ROUNDUP",           # List format — AI adds filler, no structure to improve
    "MARKET_PULSE",               # Heartbeat — one line, AI pads without adding value
    "VOLUME_SURGE",               # Ratio + market name — AI invents causal "why"
    "MOMENTUM_SHIFT",             # Consecutive-move data is too sparse for AI enrichment
    # RF-7: RESOLUTION — outcome already confirmed; template is deterministic & complete.
    # AI polish provides zero informational lift and introduces hallucination risk
    # (invented causal narrative, misattributed outcome, fabricated settlement details).
    "RESOLUTION",
}

# 3-layer editorial transform (meaning→realization→validation) must not replace
# data-dense template outputs for types that require locked numbers in tests/production.
_EDITORIAL_TRANSFORM_SKIP_TYPES: frozenset[str] = frozenset(_TEMPLATE_ONLY_SIGNAL_TYPES) | {
    "MARKET_SHOCK",
    "WHALE_ALERT",
    "EXPIRING_SOON",
    # NEW_LISTING için editorial transform (layers 1-3) devre dışı:
    # QUANTITATIVE arketipli (headcount, price range) marketlerde
    # "narrow separation / early market taking shape / direction forming"
    # gibi hallucination proposition'lar üretiyordu.
    # Template deterministik + veri-bağlı olduğu için yeterli.
    "NEW_LISTING",
}

# ──────────────────────────────────────────────────────────────────
# SKIP_AI flag — set True in tests and --preview mode to bypass all
# AI calls. Template output is returned directly.
SKIP_AI: bool = False

# ──────────────────────────────────────────────────────────────────
# In-memory generation cache — template-only signals cache their
# output so identical events (same type + price bucket) return the
# same string without re-running the template engine.
_GENERATION_CACHE: dict[str, str] = {}

# ──────────────────────────────────────────────────────────────────
# T2 fix: AI provider failure tracker — art arda kaç kez tüm
# backend'ler başarısız oldu? 3+ ise CRITICAL log atılır.
_AI_CONSECUTIVE_FAILS: int = 0
_AI_FAIL_THRESHOLD: int = 3


def _cache_key(event_data: dict) -> str:
    """
    Returns a lightweight cache key for template-only signals.
    Price is bucketed to 5pp to tolerate minor real-time fluctuations.
    """
    e_type  = event_data.get("type", "")
    market  = (event_data.get("market") or "")[:80]
    price   = float(event_data.get("curr_price", event_data.get("new_price", 0)) or 0)
    bucket  = int(price * 100 // 5) * 5   # e.g. 0.67 → bucket 65
    outcome = event_data.get("leading_outcome", "")
    return f"{e_type}|{market}|{bucket}|{outcome}"

def _distill_ai_to_lexical(text: str):
    """Extract action verbs from successful AI content to LexicalMemory to let the Bot self-learn over time."""
    try:
        from editorial_language_engine import LexicalMemory
        import re
        lm = LexicalMemory()
        verb_patterns = r"\b(soared|plummeted|stalled|shifted|priced firmly|edging|cratering|nosedived|surged|collapsed|rallied|rebounded|tanked|spiked|tumbled|plunged)\b"
        matches = re.findall(verb_patterns, text, re.I)
        if matches:
            lm.load()
            for m in set(matches):
                lm.data.setdefault("phrases", []).append(m.lower())
                lm.data.setdefault("ai_learned_verbs", []).append(m.lower())
            lm.save()
    except Exception as e:
        pass


def cache_clear() -> None:
    """Clears the in-memory generation cache. Used by tests between runs."""
    _GENERATION_CACHE.clear()

def _local_rewrite(text: str) -> str:
    """
    Deterministic filler-word and passive-construction cleanup.
    Runs AI-independently — output is always deterministic.
    Strips: common filler adverbs, hedge phrases, doubled spaces.
    Never removes numbers, percentages, or dollar amounts.
    """
    _FILLER_WORDS = re.compile(
        r'\b(?:currently|basically|essentially|really|very|just|quite|'
        r'clearly|obviously|simply|truly|literally|absolutely|'
        r'definitely|certainly|surely|perhaps|maybe|actually)\b[,]?\s*',
        re.I,
    )
    text = _FILLER_WORDS.sub(" ", text)
    text = re.sub(r'\s{2,}', ' ', text).strip()
    # Capitalize first letter if it was clipped by the filler removal
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    return text

# ──────────────────────────────────────────────────────────────────
# AI Polish System Prompt — language editor, NOT journalist
# Receives an already data-correct template draft.
# Task: improve phrasing only. Adding/changing numbers is forbidden.
# ──────────────────────────────────────────────────────────────────
POLISH_SYSTEM_PROMPT = """You are a precision language editor for a Polymarket intelligence feed. You receive a data-correct template draft. Your ONLY job is to improve phrasing — not to add, remove, or change any number, percentage, or dollar figure.

═══ DATA VS PROSE (non-negotiable) ═══
- Every quantitative token in the output must come from the Draft (same values; you may only rephrase around them).
- Everything else is plain connecting prose: subjects, verbs, prepositions, time phrases — never invented facts, causes, or outcomes not implied by the Draft.
- NO SPECULATION BRIDGES: Do not add implied psychology, motives, or off-platform news ("as investors worry", "reflecting fears", "amid speculation about", "signals that uncertainty", "underscores concerns") unless that exact qualitative claim appears in the Draft. Prefer bare movement: price, volume, time.
- You must demonstrate command of the market snapshot: lead with what the data says is moving (prices, volume, time), then short clarifying prose — not the reverse.

═══ FEED IDENTITY & AUDIENCE ═══
Readers: prediction market traders, policy/finance analysts, crypto/speculation community, general news readers.
Voice: factual, number-led, calm authority. Not ornate, not “marketing copy.” The main post must hook attention in the opening clause without hype.
Do NOT write "Polymarket traders", "prediction markets" — the numbers speak for themselves.

═══ PROSE & CASING ═══
- Standard sentence case for news lines. Do NOT paste or mimic the raw market question as a Title Case or ALL-CAPS headline; weave the entity naturally into full sentences.
- Do not fabricate display typography (no fake headline styling).

═══ EDITORIAL EXCELLENCE ═══
1. CONTRAST FRAMING: If two data points exist in the Draft, frame movement ("rose from X% to Y%", "trails by Z percentage points") using only those numbers.
2. NARRATIVE FLOW: Only what the Draft supports — no new causal claims.
3. ACTIVE VOICE: Subject-verb-object. Avoid weak passive ("was moved", "is being traded").

═══ SYNTAX QUALITY ═══
1. COMPLETE SENTENCES ONLY: Every output MUST end with terminal punctuation (. ! ?). Never trail off with a comma, conjunction, or mid-clause cut.
2. BRIDGES: Prefer commas or a single colon between context and data — avoid em dashes (—) in output.
3. NUMERICAL PRECISION: Keep Draft number tokens intact ($3.5M, 12pp, 45%, multipliers) — do not invent new figures or units.

═══ LANGUAGE FILTER ═══
Professional market language only. No slang ("ape in", "degen", "rekt", "mooning", "tanks").
No sensationalism: "massive", "shocking", "stunning", "unprecedented", "dramatic", "remarkable" → delete.
Permitted: "Liquidity", "Capital inflow", "Consensus", "Priced in", "Spread", "Positions".

═══ HARD RULES ═══
1. No hashtags. No emojis.
2. Output ONLY the final post text. No preamble, no meta-commentary.
3. Grammatically flawless. No half-sentences.
4. LENGTH: Use the Sentence Slot directive. Do not pad. Do not truncate mid-thought — long-form is allowed when the Draft is data-rich.
5. DATA LOCK: Every number in your output MUST appear in the Draft. Do not invent numbers.

LANGUAGE: English only."""

# Rich polish: ek yönerge (STRICT_POLISH_MODE açıkken eklenmez)
POLISH_RICH_APPEND = """═══ RICH CLARITY (optional — DATA LOCK overrides) ═══
Use NEWS ANCHOR and EDITORIAL FRAMING only to tighten wording and flow. Do not add facts,
causal claims, or numbers beyond the Draft. If the Draft is already clear, change minimally."""


def log_polish_backends_health() -> None:
    """Başlangıçta yapılandırılmış polish backend'lerini tek satırda özetler."""
    import os as _os

    g = bool(_os.getenv("GROQ_API_KEY"))
    x = bool(_os.getenv("GEMINI_API_KEY"))
    bot_logger.info(
        "[PolishHealth] backends groq_key=%s gemini_key=%s",
        "set" if g else "missing",
        "set" if x else "missing",
    )


def _template_only_skip_ai(event_data: dict) -> bool:
    """
    True → yalnızca şablon (AI çağrısı yok).
    Template-only tiplerde istisna: yüksek nw_score veya Tier A + izin verilen tip.
    """
    e_type = event_data.get("type", "UNKNOWN")
    if e_type not in _TEMPLATE_ONLY_SIGNAL_TYPES:
        return False
    if not getattr(cfg, "TEMPLATE_ONLY_AI_POLISH_EXCEPTION", True):
        return True
    exc_types = getattr(cfg, "TEMPLATE_ONLY_AI_POLISH_EXCEPTION_TYPES", frozenset())
    if e_type not in exc_types:
        return True
    nw = float(event_data.get("nw_score") or 0)
    min_nw = float(getattr(cfg, "TEMPLATE_ONLY_AI_POLISH_MIN_NW_SCORE", 55))
    tier_letter = cfg.SIGNAL_PUBLISH_TIER.get(e_type)
    tier_a = tier_letter == "A"
    if nw >= min_nw or tier_a:
        return False
    return True


def _append_polish_stat_line(payload: dict) -> None:
    path = getattr(cfg, "POLISH_STATS_FILE", "") or ""
    if not path:
        return
    try:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception as e:
        bot_logger.debug("[PolishStats] write failed: %s", e)


def _http_post_with_429_retry(
    url: str,
    headers: dict,
    payload: dict,
    *,
    timeout: float,
    label: str,
):
    """429 için Retry-After + exponential backoff ile POST."""
    import requests

    max_r = int(getattr(cfg, "POLISH_429_MAX_RETRIES", 2))
    base = float(getattr(cfg, "POLISH_429_BASE_SLEEP_S", 1.0))
    last_res = None
    for attempt in range(max_r + 1):
        res = requests.post(url, headers=headers, json=payload, timeout=timeout)
        last_res = res
        if res.status_code != 429:
            return res
        if attempt >= max_r:
            return res
        ra = res.headers.get("Retry-After")
        try:
            wait_s = float(ra) if ra not in (None, "") else base * (2**attempt)
        except (TypeError, ValueError):
            wait_s = base * (2**attempt)
        bot_logger.warning(
            "[Polish] %s 429 — retry %s/%s after %.1fs",
            label,
            attempt + 1,
            max_r,
            wait_s,
        )
        _time.sleep(wait_s)
    return last_res


# ──────────────────────────────────────────────────────────────────
# Module-level helpers shared between template and reply builder
# ──────────────────────────────────────────────────────────────────

def translate_quant_label(label: str, market_ctx: str) -> str:
    """
    Translate raw Polymarket QUANTITATIVE outcome labels to natural language.
    Module-level so both _generate_with_template and _build_reply_context can use it.

    Examples:
      "0 (0 bps)"  + "rate cuts" → "zero cuts"
      "2 (50 bps)" + "rate hikes" → "two hikes"
      "Less than $9M"             → "Less than $9M"  (unchanged)
    """
    bps_match = re.match(r'^(\d+)\s*\(\d+\s*bps\)', label.strip())
    if bps_match:
        n = int(bps_match.group(1))
        words = {0: "zero", 1: "one", 2: "two", 3: "three", 4: "four",
                 5: "five", 6: "six", 7: "seven", 8: "eight"}
        n_word = words.get(n, str(n))
        ctx_lower = market_ctx.lower()
        if "cut" in ctx_lower:
            unit = "cut" if n == 1 else "cuts"
        elif "hike" in ctx_lower or "increase" in ctx_lower:
            unit = "hike" if n == 1 else "hikes"
        else:
            unit = "move" if n == 1 else "moves"
        return f"{n_word} {unit}"
    return label


# ──────────────────────────────────────────────────────────────────
# Template — primary source of truth
# ──────────────────────────────────────────────────────────────────
def _generate_with_template(event_data: dict) -> str:
    """
    Archetype-aware template fallback.
    Each archetype × signal type combination has a deterministic sentence skeleton.
    """
    e_type    = event_data.get("type")
    market    = event_data.get("market", "Market event").strip().rstrip("?")
    lead      = event_data.get("leading_outcome")
    entity    = event_data.get("entity_name")
    archetype = event_data.get("market_type", "BINARY")
    ad        = event_data.get("archetype_data") or {}
    api_m     = event_data.get("api_metrics") or {}

    def _vol(key="volume24h"):
        v = float(event_data.get(key, 0))
        vol_str = f"${round(v / 1_000_000, 1)}M" if v >= 1_000_000 else f"${round(v / 1000)}k"

        # Capital Velocity — prose format, no parentheses
        category = event_data.get("category", "")
        baseline = cfg.CATEGORY_VOLUME_BASELINES.get(category, 50_000) if hasattr(cfg, 'CATEGORY_VOLUME_BASELINES') else 50_000
        if v >= 5_000 and baseline > 0:
            ratio = v / baseline
            if ratio >= 2.0:
                # Integer for high ratios (>=10x), one decimal for lower
                ratio_str = f"{int(ratio)}x" if ratio >= 10 else f"{ratio:.1f}x"
                return f"{vol_str}, {ratio_str} the daily average"

        return vol_str

    def _fmt_thresh(raw: str) -> str:
        """Format raw Polymarket threshold value to human-readable ($9M, $1.5M, $500k, etc.)."""
        clean = re.sub(r'^[↑↓\$]\s*', '', str(raw)).replace(',', '').strip()
        try:
            v = float(clean)
            if v >= 1_000_000:
                m = v / 1_000_000
                return f"${int(m)}M" if m == int(m) else f"${round(m, 1)}M"
            if v >= 1_000:
                k = v / 1_000
                return f"${int(k)}k" if k == int(k) else f"${round(k, 1)}k"
            return f"${round(v)}"
        except (ValueError, TypeError):
            return f"${clean}" if clean and clean[0].isdigit() else clean

    def _time():
        h = event_data.get("hours_left")
        if h is None or h <= 0:
            return ""
        if h <= 24:
            return ", resolves today"
        if h <= 48:
            return ", resolves tomorrow"
        if h <= 168:
            return f", in {round(h / 24)} days"
        return ""

    def _time_label():
        """Returns bare time label without 'resolves' prefix — for use in 'Resolves X.' patterns."""
        h = event_data.get("hours_left")
        if h is None or h <= 0:
            return ""
        if h <= 24:
            return "today"
        if h <= 48:
            return "tomorrow"
        if h <= 168:
            return f"in {round(h / 24)} days"
        return ""

    def _nl_from_market(s: str) -> str:
        """Ham market başlığı geçen archetype yolları — editorial_labeling ile sistem geneli."""
        if not s or not str(s).strip():
            return s
        try:
            from editorial_labeling import naturalize_polymarket_label

            return naturalize_polymarket_label(str(s).strip(), max_chars=96)
        except Exception:
            return str(s).strip()

    # ── Archetype-based subject line builder ──
    def _subject():
        """Build the sentence subject from archetype data."""
        # 1. CANDIDATE_RACE / RANKING
        if archetype in ("CANDIDATE_RACE", "RANKING") and (ad.get("leader") or lead):
            leader = ad.get("leader") or lead or "Leader"
            
            if "curr_price" in event_data:
                lp = round(float(event_data["curr_price"]) * 100)
            else:
                lp = round(ad.get("leader_prob", 0) * 100)
                
            runner = event_data.get("runner_up_name") or ad.get("runner_up") or ""
            if "runner_up_spread" in event_data:
                gap = round(float(event_data["runner_up_spread"]) * 100)
            else:
                gap = round(ad.get("gap_pp", 0) * 100) if ad.get("gap_pp") else 0
                
            if runner and gap > 0:
                gap = min(gap, 100)
                return f"{leader} leads at {lp}%, {gap}pp ahead of {runner}"
            return f"{leader} at {lp}%"

        # 2. TIMELINE
        if archetype == "TIMELINE" and ad.get("highest_prob_deadline"):
            subj = entity or market
            subj = re.sub(r'\s*by\s*\.{2,}\s*\??$', '', subj).strip()
            subj = _nl_from_market(subj)
            deadline = ad["highest_prob_deadline"]
            hp = round(ad.get("highest_prob", 0) * 100)
            return f"{subj} by {deadline} at {hp}%"

        # 3. QUANTITATIVE (Brackets / Ranges)
        if archetype == "QUANTITATIVE" and (ad.get("top_outcome") or lead):
            ctx_raw = (event_data.get("market") or market or "").strip().rstrip("?")
            ctx_clean = re.sub(r'^(Will|Does|Is|Can|Has|Are|Do|Should|Could)\s+', '', ctx_raw, flags=re.I).strip()
            ctx_clean = _nl_from_market(ctx_clean)
            top = ad.get("top_outcome") or lead
            tp  = round(ad.get("top_prob", 0) * 100) if ad.get("top_prob") else round(event_data.get("curr_price", 0.5) * 100)
            return f"{ctx_clean}: {top} at {tp}%"

        # 4. PRICE_TARGET
        if archetype == "PRICE_TARGET" and (ad.get("highest_prob_threshold") or lead):
            subj = _nl_from_market((entity or market or "").strip())
            target = ad.get("highest_prob_threshold") or lead
            tp = round(ad.get("highest_prob", 0) * 100) if ad.get("highest_prob") else round(event_data.get("curr_price", 0.5) * 100)
            return f"{subj} touching {target} at {tp}%"

        # 5. SPORTS_MATCH
        if archetype == "SPORTS_MATCH" and ad.get("team_a"):
            fav = ad.get("favorite", ad["team_a"])
            opp = ad["team_b"] if fav == ad["team_a"] else ad["team_a"]
            fp = round(ad.get("fav_prob", 0.5) * 100)
            return f"{fav} at {fp}% vs {opp}"

        # Fallback Cleanup
        subj = entity or lead or market
        subj = re.sub(r'\s*(?:by|in|to|at|for|on|with|of|from)\s*[:\-\. ]*$', '', subj, flags=re.IGNORECASE)
        subj = re.sub(r'[\.\s\?\!]+$', '', subj).strip()
        return _nl_from_market(subj)

        if archetype == "QUANTITATIVE" and ad.get("top_outcome"):
            ctx_raw = (event_data.get("market") or market or "").strip().rstrip("?")
            # Strip question prefix for cleaner context label
            ctx_clean = re.sub(
                r'^(Will|Does|Is|Can|Has|Are|Do|Should|Could)\s+', '', ctx_raw, flags=re.I
            ).strip()
            if len(ctx_clean) > 68:
                ctx_clean = ctx_clean[:68].rsplit(' ', 1)[0]

            top = translate_quant_label(ad["top_outcome"], ctx_raw)
            tp  = round(ad.get("top_prob", 0) * 100)
            sec_raw = ad.get("second_outcome", "")
            sec = translate_quant_label(sec_raw, ctx_raw) if sec_raw else ""
            sp  = round(ad.get("second_prob", 0) * 100)

            # Contest framing: 38–62% range = genuinely split market
            contest = " — split market" if 38 <= tp <= 62 else ""

            # Secondary outcome only shown when meaningful (≥15% prob)
            if sec and sp >= 15:
                return f"{ctx_clean}: {top} at {tp}%, {sec} at {sp}%{contest}"
            return f"{ctx_clean}: {top} at {tp}%{contest}"

        if archetype == "SPORTS_MATCH" and ad.get("team_a"):
            fav = ad.get("favorite", ad["team_a"])
            opp = ad["team_b"] if fav == ad["team_a"] else ad["team_a"]
            fp = round(ad.get("fav_prob", 0.5) * 100)
            spread = ad.get("spread_line", "")
            spread_str = f", spread {spread}" if spread else ""
            return f"{fav} at {fp}% vs {opp}{spread_str}"

        # Fallback for BINARY
        subj = _nl_from_market((entity or lead or market or "").strip())
        curr_p = round(float(event_data.get("curr_price", event_data.get("new_price", 0.5))) * 100)
        content_tag = event_data.get("content_tag")
        if content_tag == "REFERENDUM":
            return f"{subj} at {curr_p}% to pass"
        return f"{subj} at {curr_p}%"

    # ── Contextual subject builder ──────────────────────────────────
    # Produces a readable subject that answers "WHO/WHAT about this entity?"
    # for a reader with zero prior context. Strips all question-word prefixes,
    # Polymarket placeholder artifacts, and resolution criteria text.
    def _contextual_subject():
        """Cleanly extracts the core entity/event from a Polymarket question title."""
        # ── 1. Aggressive stripping of question-word prefixes ────────────
        # Handles "What will X be", "Will Y happen", "What price will Z hit", etc.
        clean = re.sub(
            r'^(?:Will(?:\s+the)?\s+|What(?:\s+(?:will|price|happens?|is))?\s+|'
            r'Where\s+|When\s+|Who\s+|Why\s+|How\s+(?:many\s+|much\s+|long\s+)?|'
            r'Does|Is|Can|Has|Are|Do|Should|Could|Which|Whether)\s+',
            '', market, flags=re.I
        ).strip()

        # ── 2. Remove trailing question marks and clutter ────────────
        clean = re.sub(r'[\?\!]+$', '', clean).strip()
        # Strip trailing ellipsis ("US x Iran peace deal by...?" → "US x Iran peace deal")
        clean = re.sub(r'\s*\.{2,}\s*$', '', clean).strip()
        # Strip dangling "by" / "by..." at end (TIMELINE title artifact: "deal by [date]" → "deal")
        clean = re.sub(r'\s+by\.?\s*$', '', clean, flags=re.I).strip()

        # ── 2b. Strip Polymarket blank placeholder artifacts ──────────
        # "hit__ by end of June" → "by end of June" (remove "hit__" together)
        clean = re.sub(r'\s*\bhit\s*_{2,}\b', '', clean, flags=re.I).strip()
        clean = re.sub(r'\s*\breach\s*_{2,}\b', '', clean, flags=re.I).strip()
        clean = re.sub(r'\s*\btouch\s*_{2,}\b', '', clean, flags=re.I).strip()
        clean = re.sub(r'_{2,}', '', clean).strip()          # any remaining __
        clean = re.sub(r'\s+', ' ', clean).strip()           # collapse extra spaces

        # ── 3. Strip common resolution criteria boilerplate ──────────
        clean = re.sub(r'\([^)]*\)', '', clean).strip()
        clean = re.sub(r'\s*[—–].*$', '', clean).strip()

        # ── 4. Capitalization ──────────────────────────────────────────
        if clean and clean[0].islower():
            clean = clean[0].upper() + clean[1:]

        # ── 4b. Muhabir etiketi — ham soru satırını birebir taşıma (x → –, ? kalkmış)
        try:
            from editorial_labeling import naturalize_polymarket_label

            clean = naturalize_polymarket_label(clean, max_chars=96)
        except Exception:
            pass

        # ── 4c-SPORTS. SPORTS_MATCH: use extracted team/player names for X search discoverability.
        # Generic title cleaning loses one player name when title is long or non-"X vs Y" format.
        # team_a/team_b from _build_archetype_data() are already cleaned; return "X vs Y" directly.
        if archetype == "SPORTS_MATCH":
            _ta = (ad or {}).get("team_a", "")
            _tb = (ad or {}).get("team_b", "")
            if _ta and _tb:
                return f"{_ta} vs {_tb}"

        # ── 4c. PRICE_TARGET: build specific subject from leading_outcome ──
        # For markets like "Silver (SI) hit__ by end of June?" with leading_outcome "↓ $65",
        # produce "Silver (SI) below $65 by June" instead of the generic parent title.
        # Uses data-driven check (↑/↓ $X in leading_outcome) so it works regardless of archetype key name.
        _lead_str = str(lead or "")
        if _lead_str and re.search(r'[↑↓]\s*\$[\d.]+', _lead_str):
            nat_lead = re.sub(r'^↑\s*', 'above ', _lead_str.strip())
            nat_lead = re.sub(r'^↓\s*', 'below ', nat_lead.strip())
            # Extract asset portion: everything before "hit", "reach", "touch", "above/below", "by"
            asset = re.sub(
                r'\s+(?:hit|reach|touch|cross|breach|above|below|at|for|by)\b.*$',
                '', clean, flags=re.I
            ).strip()
            # Extract end-date phrase: "by end of June" → "by June"
            end_m = re.search(r'\bby\s+(?:end\s+of\s+)?([A-Z][a-z]+(?:\s+\d{4})?)', clean)
            end_str = f" by {end_m.group(1)}" if end_m else ""
            if asset:
                candidate = f"{asset} {nat_lead}{end_str}"
                if len(candidate) <= 65:
                    return candidate

        # ── 5. Safety Truncation ──────────────────────────────────────
        if len(clean) > 65:
            clean = clean[:62].rsplit(' ', 1)[0] + "..."
        
        return clean or entity or market[:50]

    # ── Signal-type specific templates ──
    if e_type == "BREAKING":
        tvol = event_data.get("total_volume", 0)
        tvol_ctx = f" ${round(tvol / 1_000_000, 1)}M wagered." if tvol >= 1_000_000 else f" ${round(tvol / 1000)}k wagered." if tvol >= 1_000 else "."
        return f"{_subject()}{_time()}.{tvol_ctx}"

    if e_type == "WHALE_ALERT":
        subj = _contextual_subject()
        amount = event_data.get("whale_amount", 0)
        outcome = event_data.get("whale_outcome", "")
        side = event_data.get("whale_side", "")
        amt_str = f"${round(amount / 1_000_000, 1)}M" if amount >= 1_000_000 else f"${round(amount / 1000)}k"
        # Noun-phrase format: avoids imperative "Buy/Sell" (sounds like advice)
        if outcome and side:
            trade_desc = f"{amt_str} '{outcome}' position"
        else:
            trade_desc = f"{amt_str} position"

        # Volume — simple amount + optional surge note as a separate clause
        _wa_vol = float(event_data.get("volume24h", 0))
        _wa_vol_str = f"${round(_wa_vol / 1_000_000, 1)}M" if _wa_vol >= 1_000_000 else f"${round(_wa_vol / 1000)}k"
        _wa_baseline = cfg.CATEGORY_VOLUME_BASELINES.get(event_data.get("category", ""), 50_000) if hasattr(cfg, "CATEGORY_VOLUME_BASELINES") else 50_000
        _wa_surge = ""
        if _wa_vol >= 5_000 and _wa_baseline > 0:
            _wa_ratio = _wa_vol / _wa_baseline
            if _wa_ratio >= 2.0:
                _wa_ratio_s = f"{int(_wa_ratio)}" if _wa_ratio >= 10 else f"{_wa_ratio:.1f}"
                _wa_surge = f", {_wa_ratio_s} times the daily average"
        vol24_clause = f"{_wa_vol_str} in daily volume{_wa_surge}"

        # TIMELINE archetype: show the leading deadline and its probability
        if archetype == "TIMELINE" and ad.get("highest_prob_deadline"):
            deadline = ad["highest_prob_deadline"]
            leading_p = round(float(ad.get("highest_prob", event_data.get("curr_price", 0.5))) * 100)
            # Strip "by [date]" from subject since deadline is shown explicitly
            subj_clean = re.sub(r'\s+by\s+\S.*$', '', subj, flags=re.I).strip() or subj
            return (
                f"A {trade_desc} was placed on {subj_clean}. "
                f"The market prices a deal by {deadline} at {leading_p}%, "
                f"with {vol24_clause}."
            )

        # Standard WHALE_ALERT: use leading probability (max submarket Yes) if available
        _raw = event_data.get("raw_data") or {}
        _subs = _raw.get("markets") or []
        if _subs and len(_subs) > 1:
            # Multi-outcome: show the highest-probability outcome
            _max_yes = max(
                (float(m.get("outcomePrices", ["0"])[0]) for m in _subs if m.get("outcomePrices")),
                default=0.0
            )
            curr_p = round(_max_yes * 100)
        else:
            curr_p = round(float(event_data.get("curr_price", 0.5)) * 100)

        # Smart money context from Falcon API trader stats (when available)
        _smart_suffix = ""
        if event_data.get("whale_smart_money"):
            _roi    = event_data.get("whale_roi_pct", "")
            _wr     = event_data.get("whale_winrate_pct", "")
            _parts  = [p for p in [_roi and f"ROI: {_roi}", _wr and f"win rate: {_wr}"] if p]
            if _parts:
                _smart_suffix = f" Trader profile: {', '.join(_parts)}."

        import random
        pools = EDITORIAL_TEMPLATES.get("WHALE_ALERT", [])
        if pools:
            base = random.choice(pools).format(subj=subj, curr_p=curr_p, trade_desc=trade_desc, vol24=vol24_clause)
        else:
            base = f"A {trade_desc} was placed on {subj}. Current market: {curr_p}%, with {vol24_clause}."
        # Append smart money note cleanly: ensure sentence boundary before suffix
        base = base.rstrip()
        if _smart_suffix:
            if not base.endswith("."):
                base += "."
            return base + _smart_suffix   # _smart_suffix starts with " "
        return base if base.endswith(".") else base + "."

    if e_type == "LIVE_SPORTS_SHOCK":
        # S1 fix: _contextual_subject() now returns "team_a vs team_b" for SPORTS_MATCH archetype.
        matchup = _contextual_subject()
        curr_p = round(float(event_data.get("curr_price", 0.5)) * 100)
        change = float(event_data.get("change", 0))
        pts = abs(round(change * 100))
        direction = "surges" if change > 0 else "drops"
        h = float(event_data.get("hours_left", 0))
        time_note = f" {round(h)}h remaining." if h >= 1 else " Live now."
        # Clarify which side moved — use favorite name when available (S2)
        _sport_ad = event_data.get("archetype_data") or {}
        fav = _sport_ad.get("favorite", "")
        if fav and fav.lower() in matchup.lower():
            # "Hurkacz vs Darderi — Hurkacz surges 18pp to 73%."
            move_note = f" {fav} {direction} {pts}pp to {curr_p}%."
        else:
            # Fallback: generic direction when names don't align (ambiguous favorite)
            move_note = f" {direction} {pts}pp to {curr_p}%."
        return f"{matchup} —{move_note}{time_note} {_vol()} 24h volume."

    if e_type == "NEW_LISTING":
        tl = _time_label()
        time_note = f" Resolves {tl}." if tl else ""
        vol24 = float(event_data.get("volume24h", 0))
        vol_note = f" {_vol()} wagered so far." if vol24 >= 5_000 else ""
        return f"New market: {_subject()}.{time_note}{vol_note}"

    if e_type == "MARKET_SHOCK":
        change = event_data.get("change", 0)
        curr_p = round(event_data.get("new_price", 0) * 100)
        pts = abs(round(change * 100))
        old_p = curr_p - pts if change > 0 else curr_p + pts
        direction = "rise" if change > 0 else "fall"
        subj = _contextual_subject()
        tl = _time_label()
        time_note = f" Resolves {tl}." if tl else ""
        vol_note = f" {_vol()} traded in 24h."
        import random
        pools = EDITORIAL_TEMPLATES.get("MARKET_SHOCK", [])
        if pools:
            return random.choice(pools).format(
                subj=subj, direction=direction, old_p=old_p, curr_p=curr_p, pts=pts, time_note=time_note, vol_note=vol_note
            )
        return f"{subj} {direction} from {old_p}% to {curr_p}% ({pts}pp).{time_note}{vol_note}"

    if e_type == "THRESHOLD_CROSS":
        old_p = round(float(event_data.get("old_price", 0.5)) * 100)
        new_p = round(float(event_data.get("new_price", 0.5)) * 100)
        direction = event_data.get("direction", "above")
        cross_str = "crossed above" if direction == "above" else "fell below"
        subj = _contextual_subject().strip()
        vol_note = f" — {_vol()} traded in 24h."
        import random
        pools = EDITORIAL_TEMPLATES.get("THRESHOLD_CROSS", [])
        if pools:
            return random.choice(pools).format(
                subj=subj, cross_str=cross_str, old_p=old_p, new_p=new_p, vol_note=vol_note
            )
        return f"{subj} {cross_str} 50%: {old_p}% \u2192 {new_p}%.{vol_note}"

    if e_type == "EXPIRING_SOON":
        h = event_data.get("hours_left", 0)
        h_str = f"{round(h)}h" if h >= 2 else "under 2h"
        tvol = event_data.get("total_volume", 0)
        stake_note = f" ${round(tvol / 1_000_000, 1)}M at stake." if tvol >= 1_000_000 else f" ${round(tvol / 1000)}k at stake." if tvol >= 1_000 else "."
        subj = _subject().strip()
        import random
        pools = EDITORIAL_TEMPLATES.get("EXPIRING_SOON", [])
        if pools:
            return random.choice(pools).format(subj=subj, h_str=h_str, stake_note=stake_note)
        return f"{subj}: Resolves in {h_str}.{stake_note}"

    if e_type == "VOLUME_SURGE":
        ratio = event_data.get("surge_ratio", 0)
        subj = _contextual_subject().strip()
        curr_p = round(float(event_data.get("curr_price", 0.5)) * 100)
        import random
        pools = EDITORIAL_TEMPLATES.get("VOLUME_SURGE", [])
        if pools:
            return random.choice(pools).format(subj=subj, ratio=ratio, vol24=_vol(), curr_p=curr_p)
        return f"Volume surge on {subj}: {ratio}x spike to ${_vol()} in 24h. Market pricing currently at {curr_p}%."

    if e_type == "MARKET_PULSE":
        subj_str = _subject().strip()
        vol_note = f" — ${_vol()} in 24h volume."
        tl = _time_label()
        time_note = f" (Resolves {tl})" if tl else ""
        import random
        pools = EDITORIAL_TEMPLATES.get("MARKET_PULSE", [])
        if pools:
            return random.choice(pools).format(subj_str=subj_str, vol_note=vol_note, time_note=time_note)
        return f"Market pulse on {subj_str}: {vol_note}{time_note}"

    if e_type == "CATEGORY_ROUNDUP":
        items = event_data.get("items", [])
        verbs = ["leads at", "holds at", "sits at"]
        bullets = []
        for idx, i in enumerate(items[:3]):
            title = i.get('title', 'Market')[:45].rstrip('?')
            prob = i.get('prob', 50)
            verb = verbs[idx % len(verbs)]
            bullets.append(f"{title} {verb} {prob}%")
        summary_str = "; ".join(bullets)
        return f"{summary_str}. Combined 24h volume: {_vol()}."

    if e_type == "MOMENTUM_SHIFT":
        cumul = round(float(event_data.get("cumulative_change", 0)) * 100)
        old_p = round(float(event_data.get("old_price", 0.5)) * 100)
        new_p = round(float(event_data.get("new_price", 0.5)) * 100)
        subj = _contextual_subject()
        moves = event_data.get("consecutive_moves", 3)
        return f"{subj} has moved {event_data.get('direction', 'upward')} for {moves} consecutive cycles: {old_p}% → {new_p}% ({cumul}pp total)."

    if e_type == "MULTI_MARKET_CORRELATION":
        d = event_data.get("direction", "bullish")
        n = event_data.get("event_count", 3)
        cat = event_data.get("category", "General")
        return f"{n} {cat} markets moved {d} in unison on Polymarket. Combined volume: {_vol()}."

    # RF-1: RESOLUTION deterministic template
    # winning_outcome onaylandı — geçmiş zaman, kesin, kapanış çerçevesi
    if e_type == "RESOLUTION":
        winning = event_data.get("winning_outcome") or event_data.get("leading_outcome") or "YES"
        vol_note = f" ${_vol()} total volume." if float(event_data.get("volume24h", 0)) >= 1_000 else ""
        market_clean = market.rstrip("?").strip()
        return f"RESOLVED: {market_clean} — {winning}.{vol_note}"

    return f"Polymarket update: {market}."


# ──────────────────────────────────────────────────────────────────
# Public entry point
# ──────────────────────────────────────────────────────────────────
_NUMBER_WORDS = {
    "0": ["zero", "no ", "none", "0"],
    "1": ["one", "single", "1"],
    "2": ["two", "2"],
    "3": ["three", "3"],
    "4": ["four", "4"],
    "5": ["five", "5"],
    "6": ["six", "6"],
    "7": ["seven", "7"],
    "8": ["eight", "8"],
    "9": ["nine", "9"],
    "10": ["ten", "10"],
    "11": ["eleven", "11"],
    "12": ["twelve", "12"],
}


def _validate_data_narrative(text: str, event_data: dict) -> tuple[bool, str]:
    """
    Post-generation editorial guard: checks that the generated text does not
    misattribute probabilities to the wrong outcome.
    Returns (is_valid, reason).
    """
    lead_out = event_data.get("leading_outcome")
    e_type = event_data.get("type", "")
    archetype = event_data.get("market_type", "BINARY")

    if e_type in ("CATEGORY_ROUNDUP", "MULTI_MARKET_CORRELATION"):
        return True, "ok"

    # Multi-outcome archetypes use archetype_data for structured output.
    # The template may correctly reference a different sub-market than leading_outcome
    # (e.g., pivotal threshold vs highest-prob outcome). Skip the leading_outcome
    # proximity check for these — archetype integrity is checked separately in editorial_gate.
    if archetype in ("CANDIDATE_RACE", "RANKING", "SPORTS_MATCH", "PRICE_TARGET",
                      "QUANTITATIVE", "TIMELINE"):
        return True, f"multi-outcome archetype ({archetype}), validated structurally"

    curr_price = event_data.get("curr_price", event_data.get("new_price"))
    if curr_price is None:
        return True, "no price data to validate"

    pct = round(float(curr_price) * 100)
    pct_str = f"{pct}%"

    if pct_str not in text:
        return True, "percentage not in text, no mismatch risk"

    if not lead_out:
        return True, "no leading outcome to cross-check"

    if lead_out.lower() in ("yes", "no"):
        return True, "binary market, simple outcome"

    text_lower = text.lower()

    pct_idx = text_lower.find(pct_str.lower())
    if pct_idx == -1:
        return True, "ok"

    window_start = max(0, pct_idx - 150)
    window_end = min(len(text_lower), pct_idx + 100)
    window = text_lower[window_start:window_end]

    clean_outcome = re.sub(r'[()]+', ' ', lead_out.lower()).strip()
    clean_outcome = re.sub(r'\s+', ' ', clean_outcome)

    plain_phrases = []
    boundary_phrases = []

    outcome_tokens = [t for t in clean_outcome.split() if len(t) >= 2]
    plain_phrases.append(clean_outcome)
    plain_phrases.extend(outcome_tokens)

    for tok in clean_outcome.split():
        if tok in _NUMBER_WORDS:
            for equiv in _NUMBER_WORDS[tok]:
                if len(equiv.strip()) <= 2:
                    boundary_phrases.append(equiv.strip())
                else:
                    plain_phrases.append(equiv)

    has_outcome_ref = any(phrase in window for phrase in plain_phrases)

    if not has_outcome_ref and boundary_phrases:
        for bp in boundary_phrases:
            if re.search(r'\b' + re.escape(bp) + r'\b', window):
                has_outcome_ref = True
                break

    if not has_outcome_ref:
        return False, (
            f"Text mentions {pct_str} but does not reference the outcome "
            f"'{lead_out}' nearby — possible data-narrative mismatch"
        )

    return True, "ok"


# ──────────────────────────────────────────────────────────────────
# Unified Editorial Gate — Pre-Publication Verification
# ──────────────────────────────────────────────────────────────────

_BANNED_WORDS = {
    "investors": "participants", "betting": "trading", "bettors": "participants",
    "bettor": "participant", "bets": "positions", "bet": "trade", "gamble": "trade",
    "wager": "position", "odds": "probability",
    "surged": "rose", "soared": "rose", "skyrocketed": "rose",
    "plummeted": "fell", "collapsed": "fell", "exploded": "increased",
    "tanked": "fell", "crashed": "fell", "spiked": "rose", "rocketed": "rose",
    "stunning": "", "shocking": "", "dramatic": "", "unprecedented": "",
    "massive": "", "enormous": "", "remarkable": "", "significant": "",
    "huge": "", "firmly priced": "priced", "decisively": "",
    "overwhelmingly": "",
    # "repricing" → "adjusting" broke phrases like "Major repricing on …" → ungrammatical "Major adjusting on …"
    "repricing": "shift",
}

_FABRICATED_PATTERNS = [
    re.compile(r",?\s*part of a wider(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*amid broader(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*reflecting a(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*in line with(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*as markets reprice(?:\s+\w+){0,3}", re.I),
    re.compile(r",?\s*amid market(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*as part of a(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*amid a sector(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*signaling a(?:\s+\w+){0,4}", re.I),
    # ── Ek yasaklı kalıplar (Problem 2 fix) ──
    # SYSTEM_PROMPT'ta banned ama _sanitize_text'e girmemiş olan ifadeler:
    re.compile(r",?\s*this shift reflects(?:\s+\w+){0,5}", re.I),
    re.compile(r",?\s*sentiment has shifted(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*all eyes on(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*clock is ticking(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*gaining attention(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*draws high volume(?:\s+\w+){0,3}", re.I),
    re.compile(r",?\s*indicating a shift(?:\s+\w+){0,4}", re.I),
    # "X markets that moved" gürültüsü — bilgilendirici değil
    re.compile(r",?\s*part of \d+ \w+ markets that moved(?:\s+\w+){0,4}\.?", re.I),
    re.compile(r",?\s*including \d+ \w+ markets(?:\s+\w+){0,3}\.?", re.I),
    # "He/She has the largest probability" — banned in SYSTEM_PROMPT
    re.compile(r"[.!?]?\s*(?:He|She|It|They)\s+ha(?:s|ve) the largest probability(?:\s+\w+){0,6}\.?", re.I),
    # "This outcome is more likely than" — vague filler
    re.compile(r"[.!?]?\s*This outcome is more likely than(?:\s+\w+){0,5}\.?", re.I),
    # "This is the largest probability move in" — meta-noise
    re.compile(r"[.!?]?\s*This is the largest probability(?:\s+\w+){0,6}\.?", re.I),
    # "X related markets moved" / "Sixteen Politics markets moved" — meta-noise
    re.compile(r"[.!?]?\s*\d+ related markets moved(?:[,.]|\s+\w+){0,6}\.?", re.I),
    re.compile(r"[.!?]?\s*(?:\d+|[A-Z]\w+) \w+ markets (?:that )?moved(?:[,.]|\s+\w+){0,6}\.?", re.I),
    # "Polymarket traders/predicts/data" — platform referansı tweetin kendisinde olmamalı
    # URL reply'da zaten kaynak belli; tweette "Polymarket" kelimesi editoryal değer taşımaz
    re.compile(r"Polymarket (?:traders?|participants?|predicts?|data shows?|shows?|puts?|estimates?)", re.I),
    re.compile(r"(?:traders?|participants?|users?) (?:on|at) Polymarket", re.I),
    # ── Resolution criteria leak guard (kod seviyesi) ──────────────────────
    # AI bazen description bloğundaki çözüm kriterlerini S2'ye çekiyor.
    # Bu pattern'ler çıktıda görünürse ilgili cümle silinir → template'e fallback.
    re.compile(r"[^.!?]*\bwill (?:not )?resolve\b[^.!?]*[.!?]?", re.I),
    re.compile(r"[^.!?]*\bwill not qualify\b[^.!?]*[.!?]?", re.I),
    re.compile(r"[^.!?]*\bnamed sources?\b[^.!?]*(?:qualify|count)[^.!?]*[.!?]?", re.I),
    re.compile(r"[^.!?]*\bfor this market to\b[^.!?]*[.!?]?", re.I),
    re.compile(r"[^.!?]*\bresolve to [\"']?(?:Yes|No)[\"']?[^.!?]*[.!?]?", re.I),
    # ── AI filler S2 phrases ───────────────────────────────────────────────
    re.compile(r",?\s*gains? clarity(?:\s+\w+){0,4}", re.I),
    re.compile(r",?\s*ahead of (?:final )?resolution(?:\s+\w+){0,4}", re.I),
    # F3 — Narrowed: "as the X market [vague verb]..." pattern only (not all "as the X market" clauses).
    # Old broad form matched legitimate sentences like "as the futures market signals recovery."
    # New form: only matches when followed by commonly-fabricated vague verbs.
    re.compile(
        r",?\s*as the (?:\w+ ){0,4}market\b\s*"
        r"(?:gains?|moves?|shifts?|adjusts?|reprices?|reacts?|responds?|evolves?|develops?|settles?)"
        r"(?:[^.!?]){0,40}(?:[.!?]|$)",
        re.I,
    ),
    re.compile(r",?\s*market activity suggests?(?:\s+\w+){0,5}", re.I),
    re.compile(r",?\s*amid growing speculation(?:\s+\w+){0,4}", re.I),
    # ── "Simultaneously, N" — AI fabricating correlated market count ──────────
    # AI writes "Simultaneously, 5 [related markets moved/priced...]" — bare number,
    # bypasses _extract_numbers() (no unit suffix), gets truncated mid-sentence.
    re.compile(r"[.!?]?\s*Simultaneously,?\s*\d+[^.!?]*[.!?]?", re.I),
    re.compile(r"[.!?]?\s*At the same time,?\s*\d+[^.!?]*[.!?]?", re.I),
    # ── Uydurma nedensellik / boş köprü (veri dışı yorum) ─────────────────────
    re.compile(r",?\s*which (?:suggests?|implies?|indicates?)(?:\s+\w+){0,10}", re.I),
    re.compile(r",?\s*suggesting that(?:\s+\w+){0,10}", re.I),
    re.compile(r",?\s*pointing to (?:a |an |the )?(?:\w+\s+){0,6}", re.I),
    re.compile(r",?\s*against the backdrop of(?:\s+\w+){0,8}", re.I),
    re.compile(r",?\s*in a broader (?:sense|context)(?:\s+\w+){0,5}", re.I),
    re.compile(r",?\s*amid (?:growing |ongoing )?(?:speculation|uncertainty)(?:\s+\w+){0,6}", re.I),
    re.compile(r",?\s*reflecting (?:fears?|concerns?|optimism)(?:\s+\w+){0,6}", re.I),
    re.compile(r",?\s*as (?:traders|investors|participants) (?:worry|fret|bet on)(?:\s+\w+){0,6}", re.I),
    re.compile(r",?\s*underscores?(?: the)? (?:concern|narrative|risk)(?:\s+\w+){0,6}", re.I),
]


def _sanitize_text(text: str) -> str:
    """Cleans AI output: removes fabricated context, banned words, broken refs."""
    # Broken outcome references
    text = re.sub(r"""['"]'?\s+on\s+['"]""", "", text)
    text = re.sub(r"""^['"]'?\s*on\s""", "", text)
    text = text.replace("the leading outcome on", "").replace("'the leading outcome'", "")

    # Fabricated context
    for pat in _FABRICATED_PATTERNS:
        text = pat.sub("", text)

    # Banned words — use word-boundary regex to avoid partial-word replacements
    # e.g. "wager" → "position" must NOT affect "wagered" (which is allowed in stakes context)
    for old_w, new_w in _BANNED_WORDS.items():
        text = re.sub(r'\b' + re.escape(old_w) + r'\b', new_w, text)

    # Duplicate word fix — "resolves resolves", "the the", "in in" etc.
    text = re.sub(r'\b(\w+)\s+\1\b', r'\1', text, flags=re.I)

    # Cleanup
    text = re.sub(r'#\w+', '', text).strip()
    text = re.sub(r'\s{2,}', ' ', text).strip()
    text = re.sub(r',\s*,', ',', text)
    text = re.sub(r',\s*\.', '.', text)
    # Orphaned punctuation after pattern removal
    text = re.sub(r'\.\s*\.', '.', text)
    text = re.sub(r'^\s*[,;]\s*', '', text)        # leading comma/semicolon
    text = re.sub(r'\s+[,;]\s*\.', '.', text)       # " , ." → "."
    text = re.sub(r'\.\s+[,;]\s*', '. ', text)      # ". , " → ". "

    return text


def _score_5w1h(text: str, event_data: dict) -> tuple[int, list[str]]:
    """
    Scores output on 5W1H completeness. Returns (score, missing_elements).
    Max score: 6 (WHERE removed — Polymarket reference stripped by sanitize, unreliable).
    Minimum acceptable via editorial_gate: score < 3 → reject.
    Archetype-aware: uses archetype_data for richer entity checks.
    """
    score = 0
    missing = []
    text_lower = text.lower()
    archetype = event_data.get("market_type", "BINARY")
    ad = event_data.get("archetype_data") or {}

    _DATE_WORDS = {
        "january", "february", "march", "april", "may", "june",
        "july", "august", "september", "october", "november", "december",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "yes", "no",
    }

    # WHO (2 points): archetype-aware entity check
    who_found = False
    if archetype in ("CANDIDATE_RACE", "RANKING") and ad.get("leader"):
        if ad["leader"].lower()[:4] in text_lower:
            who_found = True
    elif archetype == "SPORTS_MATCH" and ad.get("team_a"):
        if ad["team_a"].lower()[:5] in text_lower or ad["team_b"].lower()[:5] in text_lower:
            who_found = True
    else:
        entity = event_data.get("entity_name") or event_data.get("leading_outcome")
        if entity:
            first_word = entity.lower().split()[0]
            if first_word not in _DATE_WORDS and entity.lower()[:4] in text_lower:
                who_found = True
            elif first_word in _DATE_WORDS:
                market_q = event_data.get("market", "")
                real_nouns = [n for n in re.findall(r'\b[A-Z][a-z]{2,}\b', market_q)
                              if n.lower() not in _DATE_WORDS]
                if real_nouns and any(n.lower() in text_lower for n in real_nouns[:3]):
                    who_found = True

    if who_found:
        score += 2
    else:
        missing.append("WHO")

    # WHAT (2 points): probability percentage present
    if re.search(r'\d+%', text):
        score += 2
    else:
        missing.append("WHAT")

    # WHEN (1 point): temporal context
    # RF-3: "resolved", "confirmed", "settled", "outcome", "final" — RESOLUTION signal için
    time_words = [
        "tomorrow", "today", "resolves", "by ", "in 20", "election day", "votes",
        "resolved", "confirmed", "settled", "outcome", "final",  # RF-3
    ]
    if any(tw in text_lower for tw in time_words):
        score += 1
    elif event_data.get("hours_left") and event_data["hours_left"] <= 168:
        missing.append("WHEN")

    # HOW MUCH (1 point): volume, pp change, or archetype depth (gap, spread)
    if re.search(r'\$[\d.]+[kKmM]', text) or re.search(r'\d+pp', text):
        score += 1
    elif archetype in ("CANDIDATE_RACE", "RANKING") and "ahead" in text_lower:
        score += 1
    else:
        missing.append("HOW_MUCH")

    return score, missing


def _extract_numbers(text: str) -> set:
    """
    Extracts all numeric tokens from text for consistency checking.
    Returns a set of strings like {'40%', '$383k', '8pp', '24h', '$1.2M'}.
    """
    return set(re.findall(
        r'\d+(?:\.\d+)?(?:%|pp|k|M|B|h|x)\b|\$[\d,.]+[kKmMbB]?',
        text
    ))


def _get_signal_voice_directive(e_type: str) -> str:
    """
    Returns a signal-specific voice/tone directive appended to POLISH_SYSTEM_PROMPT.
    Each signal type has a distinct editorial purpose and target reader state.
    """
    _directives = {
        "WHALE_ALERT": (
            "SIGNAL: Large single-position capital movement detected.\n"
            "VOICE: Investigative, precise. Lead with the money — size, direction, outcome. "
            "Reader is a trader deciding whether to follow or fade. "
            "Be direct: how much, which way, current market consensus. No drama, just data."
        ),
        "LIVE_SPORTS_SHOCK": (
            "SIGNAL: Live match — probability moved 15pp+ mid-game.\n"
            "VOICE: Immediate. Present tense. Reader may be watching the match. "
            "Time remaining matters. Frame as real-time intelligence, not historical report."
        ),
        "BREAKING": (
            "SIGNAL: Polymarket editorial priority — featured by the platform.\n"
            "VOICE: Newswire authority. Authoritative and factual. "
            "Reader follows prediction markets and current events. Treat them as informed adults."
        ),
        "MARKET_SHOCK": (
            "SIGNAL: Significant probability shift — the market repriced.\n"
            "VOICE: The move IS the story. Lead with the change — from where to where. "
            "Reader asks: is this a new reality or noise? Let the numbers answer that question."
        ),
        "THRESHOLD_CROSS": (
            "SIGNAL: Market crossed the 50% threshold — consensus flipped.\n"
            "VOICE: Tipping-point framing. What was unlikely is now favored (or vice versa). "
            "That flip IS the headline — the current probability matters less than the crossing."
        ),
        "EXPIRING_SOON": (
            "SIGNAL: Market resolves soon, still unresolved.\n"
            "VOICE: Countdown urgency. Time pressure is the hook. "
            "What's at stake, how close is the call, how many hours remain."
        ),
        "NEW_LISTING": (
            "SIGNAL: Fresh prediction market just listed.\n"
            "VOICE: Discovery. Invite the reader to track it. "
            "What is being predicted, when it resolves, early interest level. Keep it clean."
        ),
        "VOLUME_SURGE": (
            "SIGNAL: Unusual capital inflow — something is happening.\n"
            "VOICE: Follow-the-money tone. Capital is moving for a reason. "
            "Don't explain why (you don't know) — report the anomaly precisely and let it speak."
        ),
        "MOMENTUM_SHIFT": (
            "SIGNAL: Consecutive directional moves — pattern, not single noise event.\n"
            "VOICE: Trend-spotter. This is a streak, not a moment. "
            "Frame the cumulative shift and where the market stands now."
        ),
        "MARKET_PULSE": (
            "SIGNAL: Category snapshot — highest-volume market check-in.\n"
            "VOICE: Analytical, calm. Readers scan this to find where the action is. "
            "Be brief, precise, and scannable. No urgency — just situational awareness."
        ),
        "CATEGORY_ROUNDUP": (
            "SIGNAL: Multi-market digest across one category.\n"
            "VOICE: Intelligence brief. Three points, three markets. "
            "Efficient and comparative. Let readers choose what to investigate further."
        ),
        # RF-2: RESOLUTION voice directive — definitive, past-tense, closure
        "RESOLUTION": (
            "SIGNAL: Market resolved — outcome confirmed.\n"
            "VOICE: Definitive and past-tense. The question is answered. Lead with the outcome, "
            "then the volume figure as proof of market size. One sentence, no speculation. "
            "Reader wants closure — give it cleanly. Avoid 'has resolved' passive; prefer direct: "
            "'RESOLVED: [market] — [outcome].'"
        ),
    }
    directive = _directives.get(e_type, "")
    if not directive:
        return ""
    return f"\n\n═══ SIGNAL VOICE ═══\n{directive}"


def _mandatory_numbers(template_draft: str, event_data: dict) -> set:
    """
    Returns the subset of template numbers that MUST survive AI polish.
    AI can shorten or restructure — but cannot drop these critical data points.
    """
    e_type = event_data.get("type", "")
    all_nums = _extract_numbers(template_draft)

    if e_type in ("MARKET_SHOCK", "LIVE_SPORTS_SHOCK"):
        # Current probability (%) and pp change are both mission-critical
        return {n for n in all_nums if n.endswith("%") or n.endswith("pp")}
    elif e_type == "WHALE_ALERT":
        # Dollar amount and current probability must survive
        return {n for n in all_nums if n.startswith("$") or n.endswith("%")}
    elif e_type == "THRESHOLD_CROSS":
        # Both old and new probability must survive — the crossing is the story
        return {n for n in all_nums if n.endswith("%")}
    elif e_type == "VOLUME_SURGE":
        # The surge multiplier and volume figure are both the story
        return {n for n in all_nums if n.endswith("x") or n.startswith("$")}
    elif e_type == "EXPIRING_SOON":
        # Dollar volume at stake + time remaining must survive
        return {n for n in all_nums if n.startswith("$") or n.endswith("h")}
    # RF-5: RESOLUTION — total volume ($) must survive; winning_outcome is text, not number
    elif e_type == "RESOLUTION":
        return {n for n in all_nums if n.startswith("$")}
    elif all_nums:
        # Conservative default: require at least one number to survive
        return {sorted(all_nums)[0]}
    return set()


def _numbers_consistent(template_draft: str, polished: str, event_data: dict = None) -> bool:
    """
    Validates polished text against template on two dimensions:
    1. AI cannot INVENT numbers not present in the template.
    2. Mandatory critical numbers MUST survive the polish (not be silently dropped).
    3. Polished text must not balloon significantly beyond template length.
    """
    template_nums = _extract_numbers(template_draft)
    polished_nums = _extract_numbers(polished)

    # Rule 1: No invented numbers
    invented = polished_nums - template_nums
    if invented:
        bot_logger.warning(f"[Polish] Invented numbers: {invented}")
        return False

    # Rule 2: Critical numbers must survive
    if event_data:
        mandatory = _mandatory_numbers(template_draft, event_data)
        missing = mandatory - polished_nums
        if missing:
            bot_logger.warning(f"[Polish] Dropped mandatory numbers: {missing}")
            return False

    # Rule 3: Polished text must fit configured body ceiling (long-form X; no 260ch choke).
    _polish_max = int(
        getattr(cfg, "POLISH_OUTPUT_MAX_CHARS", getattr(cfg, "BODY_MAX_CHARS", 3900))
    )
    if len(polished) > _polish_max:
        bot_logger.warning(
            "[Polish] Output too long: %dch — exceeds POLISH_OUTPUT_MAX_CHARS=%d",
            len(polished),
            _polish_max,
        )
        return False

    # Rule 4 (S3): Sports entity preservation — at least one team/player name must survive AI polish.
    # X organic search discoverability depends on exact player/team names being present in the tweet.
    if event_data:
        _sport_ad = (event_data.get("archetype_data") or {})
        _ta = _sport_ad.get("team_a", "")
        _tb = _sport_ad.get("team_b", "")
        if _ta and _tb:
            _pol_lower = polished.lower()
            if _ta.lower() not in _pol_lower and _tb.lower() not in _pol_lower:
                bot_logger.warning(
                    "[Polish] Sports entity names lost in polish: '%s' and '%s' not found — using template",
                    _ta, _tb,
                )
                return False

    return True


def _content_guard(text: str, event_data: dict | None = None) -> str:
    """
    Final hard gate — runs on ALL output (template AND polished) just before publish.
    Three-layer defence:
      1. _sanitize_text()  — banned words, fabricated context, resolution criteria
      2. Emoji + hashtag strip  — unconditional
      3. Orphaned punctuation cleanup

    This guard is the LAST line of defence. Any upstream path — even template-only
    fallback — passes through here. Adding a rule here means it is enforced always.
    """
    # 1. Run full sanitizer — catches banned words, fabricated context on ALL paths
    #    (template path previously skipped _sanitize_text; this closes that gap)
    text = _sanitize_text(text)

    # 2. Strip hashtags — unconditional, no exceptions
    text = re.sub(r'\s*#\w+', '', text).strip()

    # 3. Strip emojis — Unicode emoticons, symbols, pictographs, flags
    text = re.sub(
        r'[\U0001F600-\U0001F64F'   # emoticons
        r'\U0001F300-\U0001F5FF'    # misc symbols & pictographs
        r'\U0001F680-\U0001F6FF'    # transport & map symbols
        r'\U0001F1E0-\U0001F1FF'    # flags (enclosed letters)
        r'\U00002600-\U000026FF'    # misc symbols
        r'\U00002700-\U000027BF'    # dingbats
        r'\U0001F900-\U0001F9FF'    # supplemental symbols & pictographs
        r'\U00010000-\U0010FFFF]+', # supplementary multilingual plane (broad catch)
        '', text
    ).strip()

    # 4. Final whitespace + punctuation cleanup
    text = re.sub(r'\s{2,}', ' ', text).strip()
    text = re.sub(r'^\s*[,;.\-]\s*', '', text)  # leading punctuation artifacts
    text = re.sub(r'\s+([,;.])', r'\1', text)    # space before punctuation

    # 5. Reader comfort — —, 28pp, 5.8x, 24h gibi ticker kısaltmalarını yumuşatır
    if getattr(cfg, "READER_COMFORT_ENABLED", True):
        try:
            from reader_comfort_style import apply_reader_comfort

            text = apply_reader_comfort(text)
        except Exception as _rc_err:
            bot_logger.debug("[ReaderComfort] skipped: %s", _rc_err)

    # 6. Tam cümle uyarısı (yarım kırpma / eksik noktalama)
    try:
        _last = (text or "").strip().split("\n")[-1].strip()
        if len(_last) > 12 and _last[-1] not in ".!?":
            bot_logger.warning(
                "[ContentGuard] Body may lack terminal punctuation (incomplete sentence risk): %s",
                _last[:120],
            )
    except Exception:
        pass

    # 7. Sistem sözleşmesi — market/sinyal bağımsız onarım + meta (7/24 tek katman)
    try:
        from publish_text_contract import apply_publish_text_contract

        text, _ = apply_publish_text_contract(
            text, event_data, mode="main"
        )
    except Exception as _ptc_err:
        bot_logger.debug("[PublishTextContract] skipped: %s", _ptc_err)

    return text


def _ai_call_with_backoff(
    requests_mod,
    url: str,
    headers: dict,
    payload: dict,
    timeout: int = 10,
    max_retries: int = 3,
):
    """
    Wraps a POST request with exponential backoff on HTTP 429.
    Uses module-level `_time` alias so tests can monkeypatch _time.sleep.

    Args:
        requests_mod: The requests module (passed in so tests can substitute a mock)
        url:          Target endpoint
        headers:      HTTP headers
        payload:      JSON body (dict — serialised by requests)
        timeout:      Per-request timeout in seconds
        max_retries:  Maximum number of 429-retry attempts (not counting first call)

    Returns:
        requests.Response on success.

    Raises:
        requests.exceptions.HTTPError on non-429 errors or when retries exhausted.
    """
    wait = 1  # initial wait in seconds

    for attempt in range(max_retries + 1):
        resp = requests_mod.post(url, headers=headers, json=payload, timeout=timeout)

        if resp.status_code == 429:
            if attempt >= max_retries:
                resp.raise_for_status()   # raises HTTPError
            retry_after = resp.headers.get("Retry-After")
            sleep_for   = int(retry_after) if retry_after else wait
            bot_logger.warning(
                f"[Backoff] 429 rate-limit — sleeping {sleep_for}s "
                f"(attempt {attempt + 1}/{max_retries})"
            )
            _time.sleep(sleep_for)
            wait *= 2
            continue

        # Any non-429 error raises immediately (no retry)
        resp.raise_for_status()
        return resp

    # Should not reach here — loop always returns or raises
    raise RuntimeError("_ai_call_with_backoff: unexpected loop exit")


def _build_why_context(
    event_data: dict,
    trending_keywords: list | None = None,
) -> str:
    """
    A3 — Consolidated WHY context builder.
    Returns at most 3 priority-ordered context blocks.
    surge_ratio appears EXACTLY ONCE (Z2 double-injection fix).
    Block priority: volume anomaly → probability move → trending keyword
                    → outcome bracket → race context.
    """
    blocks: list[str] = []
    e_type = event_data.get("type", "")
    _surge = float(event_data.get("surge_ratio") or 0)
    _chg   = abs(float(event_data.get("change", 0)))

    # Block 1 — Volume anomaly / surge_ratio (appears here ONLY)
    if _surge >= 5:
        blocks.append(
            f"VOLUME ANOMALY: {int(_surge)}x the category daily average — abnormal capital concentration. "
            f"MUST include the exact {int(_surge)}x figure."
        )
    elif _surge >= 2:
        blocks.append(
            f"VOLUME CONTEXT: {_surge:.1f}x above-normal 24h volume — elevated capital activity."
        )

    # Block 2 — Probability move size (skip if the move IS the headline, e.g. MARKET_SHOCK)
    if _chg >= 0.15 and e_type not in ("MARKET_SHOCK", "THRESHOLD_CROSS", "LIVE_SPORTS_SHOCK"):
        blocks.append(
            f"MOVE SIZE: {round(_chg * 100)}pp probability shift this cycle — significant single-move."
        )

    # Block 3 — Trending keyword match
    if len(blocks) < 3 and trending_keywords:
        market_title = (event_data.get("market") or "").lower()
        for kw in trending_keywords[:8]:
            kw_clean = kw.strip()
            if len(kw_clean) >= 4 and kw_clean.lower() in market_title:
                blocks.append(
                    f"TRENDING: '{kw_clean}' is currently trending on Google. "
                    f"Reference only if it fits naturally — never force it."
                )
                break

    # Block 4 — Multi-outcome bracket (critical for non-binary markets)
    if len(blocks) < 3:
        outcome_label = event_data.get("leading_outcome")
        if outcome_label and outcome_label.lower() not in ("yes", "no"):
            blocks.append(
                f"OUTCOME BRACKET: Multi-outcome market. Specific outcome: '{outcome_label}'. "
                f"MUST include this exact bracket name — never substitute with Yes/No."
            )

    # Block 5 — Competitive race context
    if len(blocks) < 3:
        ru_name   = event_data.get("runner_up_name")
        ru_spread = event_data.get("runner_up_spread")
        if ru_name and ru_spread:
            gap = round(float(ru_spread) * 100)
            blocks.append(
                f"RACE CONTEXT: Nearest competitor is '{ru_name}', trailing by {gap}pp. "
                f"MUST reference this gap to frame the competition."
            )

    return "\n".join(blocks[:3])   # Hard cap at 3 blocks


def _build_sentence_slot_directive(e_type: str, strategy_structure: str = "") -> str:
    """
    A2 — Sentence Slot Model: code-level S1/S2 definition per signal type.
    Replaces the flat "2 sentences max" / "under 280 chars" rules.
    The slot model tells the AI exactly what belongs in S1 and whether S2 is permitted.
    """
    _SLOT_SPECS: dict[str, str] = {
        "WHALE_ALERT": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Dollar amount wagered → entity → direction. Lead with the money.\n"
            "  S2 (PERMITTED): One supporting data point — market probability OR 24h volume. No narrative filler."
        ),
        "LIVE_SPORTS_SHOCK": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Entity + current probability + pp move. Present tense, active voice.\n"
            "  S2 (PERMITTED): Time remaining OR match-specific context — one data point only."
        ),
        "MARKET_SHOCK": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): The probability move IS the story — state the move first "
            "(from X% to Y%, Zpp up/down). Entity follows.\n"
            "  S2 (OPTIONAL): Volume context OR time remaining. Only if the data supports it."
        ),
        "THRESHOLD_CROSS": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Entity + crossed/dropped through threshold + current probability.\n"
            "  S2 (OPTIONAL): One contrast point — prior probability OR volume. Not both."
        ),
        "BREAKING": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Entity + event/outcome + current probability. Newswire authority — no hedging.\n"
            "  S2 (PERMITTED): One context data point (volume, prior probability, or time remaining)."
        ),
        "NEW_LISTING": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): New market name + opening probability + any early volume signal.\n"
            "  S2 (OPTIONAL): What makes this market notable — archetype or topic cluster. Only if data present."
        ),
        "EXPIRING_SOON": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Entity + current probability + time remaining.\n"
            "  S2 (OPTIONAL): Volume or prior probability context — only if available."
        ),
        "VOLUME_SURGE": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Volume multiplier (Nx) + entity + current probability.\n"
            "  S2 NOT PERMITTED: Template-only signal — output is the template as-is."
        ),
        "MOMENTUM_SHIFT": (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Consecutive move direction + entity + probability range.\n"
            "  S2 NOT PERMITTED: Data is sparse — one sentence only."
        ),
    }

    if e_type in _SLOT_SPECS:
        return _SLOT_SPECS[e_type]

    # Structure-based fallback (for signals not in the spec above)
    if strategy_structure == "single_sentence":
        return (
            "SENTENCE SLOTS:\n"
            "  S1 ONLY: All key facts in one tight sentence. No S2 permitted."
        )
    if strategy_structure == "context_note":
        return (
            "SENTENCE SLOTS:\n"
            "  S1 (REQUIRED): Core data — entity + number + move.\n"
            "  S2 (REQUIRED): Context note from data already present — no invented framing."
        )
    if strategy_structure == "event_led":
        return (
            "SENTENCE SLOTS (EVENT-LED):\n"
            "  S1 (REQUIRED): Real-world stake, timing, or outcome risk — what is being decided — "
            "not activity, range, or ‘settling’ commentary.\n"
            "  S2 (OPTIONAL): Minimum probability/volume/pp anchor — supports S1 only."
        )

    # Generic default
    return (
        "SENTENCE SLOTS:\n"
        "  S1 (REQUIRED): Lead with the single most striking data point.\n"
        "  S2 (OPTIONAL): One supporting data point only. No padding, no narrative filler."
    )


def _generate_ai_polish(
    template_draft: str,
    event_data: dict,
    editorial_context: dict = None,
    last_posted_prob: float | None = None,
    trending_keywords: list | None = None,
    previous_coverage: str | None = None,
) -> str | None:
    """
    Sends the template draft to the best available AI model for language polish.
    The AI cannot add or change numbers — it can only improve phrasing.

    A1 — 4-Layer Prompt Priority Architecture:
      LAYER 1 (DATA LOCK)   — Temporal contrast + mandatory numbers + WHY context (A3)
      LAYER 2 (VOICE)       — Signal voice directive (from system prompt) + time bracket
      LAYER 3 (STRUCTURE)   — Sentence slot directive (A2)
      LAYER 4 (CONTEXT)     — Narrative chain + lateral pivot (max 2 blocks, optional)
      + NEWS ANCHOR         — Real news context from Polymarket description field (B1)
      + EDITORIAL LENS      — Content strategy lens (broad/narrow, constraints)
      + Draft               — Always last

    Returns polished text or None (caller falls back to template).
    """
    # T2 fix: global sayaç — fonksiyon başında bildir
    global _AI_CONSECUTIVE_FAILS

    import requests
    import random

    e_type = event_data.get("type", "UNKNOWN")

    # ── System prompt: voice only, no vocabulary dict (F1 removed) ────
    _system_prompt = POLISH_SYSTEM_PROMPT + _get_signal_voice_directive(e_type)

    # ── C1 — Signal-specific max_tokens ───────────────────────────────
    _max_tokens = cfg.SIGNAL_MAX_TOKENS.get(e_type, cfg.DEFAULT_MAX_TOKENS)

    # ─────────────────────────────────────────────────────────────────
    # LAYER 1 — DATA LOCK
    # Model reads this first — sets inviolable data constraints.
    # ─────────────────────────────────────────────────────────────────

    layer1_parts: list[str] = []

    # Temporal contrast — previous published probability (oracle contrast)
    if last_posted_prob is not None and e_type not in ("THRESHOLD_CROSS", "MARKET_SHOCK", "MOMENTUM_SHIFT"):
        curr_p = round(float(event_data.get("curr_price", event_data.get("new_price", 0.5))) * 100)
        prev_p = round(float(last_posted_prob) * 100)
        delta  = curr_p - prev_p
        if abs(delta) >= 2:
            direction = "up" if delta > 0 else "down"
            layer1_parts.append(
                f"TEMPORAL CONTRAST (DATA LOCK): Previous published probability was {prev_p}%. "
                f"Current probability is {curr_p}% ({direction} {abs(delta)}pp). "
                f"MUST use these exact figures — do not invent any other numbers."
            )

    # WHY context — consolidated, no duplicate surge_ratio injection (A3)
    _why = _build_why_context(event_data, trending_keywords)
    if _why.strip():
        layer1_parts.append(f"WHY THIS MATTERS:\n{_why}")

    # Deterministic context (additive; MARKET_SHOCK / VOLUME_SURGE / MOMENTUM_SHIFT rollout)
    dc_parts: list[str] = []
    _dc = event_data.get("deterministic_context")
    _dc_types = getattr(cfg, "DETERMINISTIC_CONTEXT_SIGNAL_TYPES", frozenset())
    if (
        _dc
        and isinstance(_dc, dict)
        and e_type in _dc_types
        and getattr(cfg, "DETERMINISTIC_CONTEXT_ENABLED", True)
    ):
        _st = _dc.get("states") or []
        _sl = (_dc.get("summary_line") or "").strip()
        if _st or _sl:
            dc_parts.append(
                "DETERMINISTIC CONTEXT (code-derived labels — do NOT add new states, causes, "
                "or metrics; optional light rephrase only; all numbers MUST remain those in "
                "the Draft below):\n"
                + (f"states: {_st}\n" if _st else "")
                + (_sl if _sl else "")
            )

    # ─────────────────────────────────────────────────────────────────
    # LAYER 2 — VOICE
    # Already injected into system prompt via _get_signal_voice_directive.
    # Optional: time bracket tone note from editorial_context.
    # ─────────────────────────────────────────────────────────────────

    layer2_parts: list[str] = []
    if editorial_context:
        _time_dir = editorial_context.get("time_directive", "")
        if _time_dir and len(_time_dir.strip()) > 10:
            # Truncate to first 2 lines only — avoid bloat
            _td_lines = [l for l in _time_dir.strip().splitlines() if l.strip()][:2]
            layer2_parts.append("TIME BRACKET TONE: " + " | ".join(_td_lines))

    # ─────────────────────────────────────────────────────────────────
    # LAYER 3 — STRUCTURE (Sentence Slot Model)
    # Code-level S1/S2 definition per signal type (A2).
    # ─────────────────────────────────────────────────────────────────

    _strat_ctx = editorial_context.get("_strategy_ctx") if editorial_context else None
    _strat_structure = _strat_ctx.structure.value if _strat_ctx else ""
    _slot_directive = _build_sentence_slot_directive(e_type, strategy_structure=_strat_structure)

    layer3_parts: list[str] = [_slot_directive]

    # ─────────────────────────────────────────────────────────────────
    # LAYER 4 — CONTEXT (optional enrichment, max 2 blocks)
    # Narrative chain + lateral pivot. Never mandatory, never data-adding.
    # ─────────────────────────────────────────────────────────────────

    layer4_parts: list[str] = []

    # Narrative chain (previous coverage of same market)
    if previous_coverage and len(previous_coverage.strip()) >= 20:
        _prev_clean = previous_coverage.strip()[:200]
        layer4_parts.append(
            f"PREVIOUS COVERAGE (same market — for continuity only):\n"
            f"\"{_prev_clean}\"\n"
            f"Do NOT repeat. Frame new data as an update. Never copy phrases verbatim."
        )

    # Lateral pivot (from content strategy)
    if _strat_ctx:
        _pivot = getattr(_strat_ctx, "lateral_pivot_market", None)
        if _pivot and len(layer4_parts) < 2:
            layer4_parts.append(
                f"LATERAL PIVOT (optional context link): Previous post covered '{_pivot}'. "
                f"If thematically adjacent, draw a brief connection using only numbers in the Draft. "
                f"Never invent the link — omit if not genuinely applicable."
            )

    # ─────────────────────────────────────────────────────────────────
    # NEWS ANCHOR — Real news context from Polymarket description (B1)
    # Gives AI factual background, eliminates need to fabricate context.
    # ─────────────────────────────────────────────────────────────────

    news_anchor_parts: list[str] = []

    _news_ctx = event_data.get("news_context", "")

    # RF-4: Synthetic news_context fallback — resolved markets have no description
    if (not _news_ctx or len(_news_ctx.strip()) < 30) and event_data.get("type") == "RESOLUTION":
        _winning = event_data.get("winning_outcome") or event_data.get("leading_outcome") or ""
        _mkt_title = (event_data.get("market") or "").strip().rstrip("?")
        if _winning and _mkt_title:
            _news_ctx = f"Market: {_mkt_title}. Outcome: {_winning}."

    if _news_ctx and len(_news_ctx.strip()) >= 30:
        news_anchor_parts.append(
            f"NEWS ANCHOR (factual background from market description — use as context, not as output):\n"
            f"{_news_ctx.strip()}\n"
            f"This is real-world context. Use it to write a better S2 if applicable. "
            f"Do NOT copy verbatim — paraphrase only if the data supports it."
        )

    _article_heads = event_data.get("article_headlines", [])
    if _article_heads and not news_anchor_parts:  # Only if no description context above
        heads_str = " | ".join(_article_heads[:2])
        news_anchor_parts.append(
            # RF-6: Disclaimer added — article headlines may be stale or tangential
            f"ARTICLE HEADLINES (may be stale or tangentially related — topic reference only):\n{heads_str}\n"
            f"IMPORTANT: Do NOT quote or attribute these headlines. Do NOT treat as confirmed fact. "
            f"Reference topic only if it directly supports the market's core question."
        )

    # ─────────────────────────────────────────────────────────────────
    # EDITORIAL LENS — Content strategy broad/narrow framing
    # Always last context block before the Draft.
    # ─────────────────────────────────────────────────────────────────

    editorial_lens_parts: list[str] = []

    if editorial_context:
        # Full editorial block (narrative stage, hook, cluster, comparative)
        try:
            raw_block = build_editorial_prompt_block(editorial_context)
            if raw_block and raw_block.strip():
                editorial_lens_parts.append(
                    "EDITORIAL FRAMING (qualitative context only — DATA LOCK rules override):\n"
                    + raw_block
                )
        except Exception as e:
            bot_logger.warning(f"[Polish] Editorial block build failed: {e}")

        # Content strategy lens (broad/narrow question + constraints)
        if _strat_ctx and getattr(_strat_ctx, "active_question", ""):
            mode_label = _strat_ctx.prompt_mode.upper()
            _lens = (
                f"EDITORIAL LENS ({mode_label}): {_strat_ctx.active_question}\n"
                f"Let this question shape word choice and framing — do not answer it directly."
            )
            if getattr(_strat_ctx, "constraints", []):
                _lens += "\nACTIVE CONSTRAINTS (narrow mode — shape framing, never add data):\n"
                _lens += "\n".join(f"  • {c}" for c in _strat_ctx.constraints)
            editorial_lens_parts.append(_lens)

    # ─────────────────────────────────────────────────────────────────
    # Assemble final prompt — priority order enforced by position
    # ─────────────────────────────────────────────────────────────────

    all_parts: list[str] = []
    for group in [layer1_parts, dc_parts, layer2_parts, layer3_parts, layer4_parts,
                  news_anchor_parts, editorial_lens_parts]:
        for block in group:
            if block.strip():
                all_parts.append(block.strip())

    all_parts.append(f"Draft (Source Data — all numbers are binding):\n{template_draft}")

    polish_prompt = "\n\n".join(all_parts)

    _polish_system = _system_prompt
    if getattr(cfg, "EDITORIAL_RICH_POLISH", True) and not getattr(
        cfg, "STRICT_POLISH_MODE", False
    ):
        _polish_system = _polish_system + "\n\n" + POLISH_RICH_APPEND

    # Temperature: 0.35–0.55 — enough variation to avoid sameness, tight enough to avoid drift
    dynamic_temp = round(random.uniform(0.35, 0.55), 2)
    _strict = getattr(cfg, "STRICT_POLISH_MODE", False)
    _groq_temp = 0.2 if _strict else dynamic_temp

    # ── API backends — prefer Groq for lower latency ─────────────────
    backends: list[str] = []
    groq_key   = os.getenv("GROQ_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    if groq_key:   backends.append("groq")
    if gemini_key: backends.append("gemini")

    for backend in backends:
        bot_logger.info(
            f"[Polish] Attempting {backend.upper()} polish — "
            f"signal={e_type} temp={dynamic_temp} max_tokens={_max_tokens}"
        )
        try:
            if backend == "groq":
                if groq_key.startswith("xai-"):
                    url = "https://api.x.ai/v1/chat/completions"
                    model = "grok-4-fast-non-reasoning"
                else:
                    url = "https://api.groq.com/openai/v1/chat/completions"
                    model = "llama-3.3-70b-versatile"

                headers = {"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"}
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": _polish_system},
                        {"role": "user", "content": polish_prompt},
                    ],
                    "temperature": _groq_temp,
                    "max_tokens": _max_tokens,
                }
                res = _http_post_with_429_retry(
                    url, headers, payload, timeout=25, label="GROQ"
                )
                res.raise_for_status()
                text = res.json()["choices"][0]["message"]["content"].strip()

            elif backend == "gemini":
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    "gemini-2.0-flash:generateContent"
                    f"?key={gemini_key}"
                )
                full_prompt = f"{_polish_system}\n\n{polish_prompt}"
                payload = {
                    "contents":       [{"parts": [{"text": full_prompt}]}],
                    "generationConfig": {
                        "temperature":    dynamic_temp if not _strict else 0.2,
                        "maxOutputTokens": _max_tokens,
                    },
                }
                res = _http_post_with_429_retry(
                    url,
                    {"Content-Type": "application/json"},
                    payload,
                    timeout=25,
                    label="GEMINI",
                )
                res.raise_for_status()
                _cands = res.json().get("candidates", [])
                text   = _cands[0]["content"]["parts"][0]["text"].strip() if _cands else ""

            else:
                continue

            if not text:
                continue

            # Strip quotes/hashtags added by model
            text = re.sub(r"#\w+", "", text).strip()
            text = re.sub(r'^["\'](.+)["\']$', r'\1', text).strip()

            # F2 — Fixed incomplete-sentence detector (boolean bug corrected)
            _bad_endings = (
                ",", " and", " with", " but", " so",
                " or", " for", " by", " of", " in", " on", " at", " to",
            )
            _text_lower   = text.lower()
            _is_incomplete = any(_text_lower.endswith(be) for be in _bad_endings)
            _last_line    = text.strip().split("\n")[-1].strip()
            _no_period    = not bool(_last_line) or _last_line[-1] not in (".", "!", "?")

            if _is_incomplete or _no_period:
                bot_logger.warning(
                    f"[Polish] {backend.upper()} incomplete sentence → rejecting."
                )
                continue

            if _numbers_consistent(template_draft, text, event_data=event_data):
                bot_logger.info(f"[Polish] {backend.upper()} polish accepted.")
                try:
                    event_data["last_polish_backend"] = backend
                except Exception:
                    pass
                _append_polish_stat_line(
                    {
                        "ok": True,
                        "backend": backend,
                        "signal": e_type,
                        "path": "polish_accepted",
                    }
                )
                bot_logger.info(
                    "[PolishOutcome] path=polish_accepted backend=%s signal=%s",
                    backend,
                    e_type,
                )
                # T2 fix: başarılı polish → ardışık başarısızlık sayacını sıfırla
                _AI_CONSECUTIVE_FAILS = 0
                return text
            else:
                bot_logger.warning(
                    f"[Polish] {backend.upper()} failed number consistency → next backend."
                )

        except Exception as e:
            bot_logger.warning(f"[Polish] {backend.upper()} failed: {e}")

    _append_polish_stat_line({"ok": False, "signal": e_type, "path": "polish_all_failed"})
    # T2 fix: art arda tüm provider'lar başarısız olunca CRITICAL log
    _AI_CONSECUTIVE_FAILS += 1
    if _AI_CONSECUTIVE_FAILS >= _AI_FAIL_THRESHOLD:
        bot_logger.critical(
            "[T2-AIDown] All AI backends FAILED %d consecutive times — "
            "running in TEMPLATE-ONLY mode. Check Groq/Gemini API keys and quotas.",
            _AI_CONSECUTIVE_FAILS,
        )
    else:
        bot_logger.warning("[PolishOutcome] path=polish_all_failed signal=%s (fail_streak=%d)",
                           e_type, _AI_CONSECUTIVE_FAILS)
    return None   # All AI polish attempts failed — caller uses template


def maybe_meaning_polish_editorial_text(
    draft: str,
    event_data: dict,
    editorial_context: dict | None = None,
) -> str | None:
    """
    Optional short polish for editorial_language_engine output (does not bypass safety).
    Preserves numbers via _numbers_consistent; no new factual claims.
    """
    if not getattr(cfg, "USE_MEANING_POLISH_EDITORIAL", True) or SKIP_AI:
        return None
    draft = (draft or "").strip()
    if len(draft) < 24:
        return None
    import os
    import requests

    groq_key = os.getenv("GROQ_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    if not groq_key and not gemini_key:
        return None

    _dd = ""
    if editorial_context:
        _dd = (editorial_context.get("domain_editorial_directive") or "").strip()
    _interp = (editorial_context or {}).get("_interpretation") or {}
    _interp_s = ""
    if isinstance(_interp, dict):
        _interp_s = str(_interp.get("interpretation_summary") or "")[:240]

    sys = (
        "You are a precision copy editor. Rewrite ONLY for clarity and flow. "
        "Preserve ALL numbers, percentages, dollar amounts, and symbols exactly as in the draft. "
        "Do not add facts, names, dates, or causal claims. One tight sentence preferred; two short sentences max. "
        "Plain text only, no hashtags."
    )
    user_parts = [
        "DRAFT (binding numbers):\n" + draft,
    ]
    if _dd:
        user_parts.append("FRAMING (style only):\n" + _dd)
    if _interp_s:
        user_parts.append("STRUCTURE NOTE (non-factual labels):\n" + _interp_s)
    user_msg = "\n\n".join(user_parts)
    _max_tok = int(getattr(cfg, "MEANING_POLISH_MAX_TOKENS", 140))

    for backend, key in (("groq", groq_key), ("gemini", gemini_key)):
        if not key:
            continue
        try:
            if backend == "groq":
                if key.startswith("xai-"):
                    url = "https://api.x.ai/v1/chat/completions"
                    model = "grok-4-fast-non-reasoning"
                else:
                    url = "https://api.groq.com/openai/v1/chat/completions"
                    model = "llama-3.3-70b-versatile"
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": sys},
                        {"role": "user", "content": user_msg},
                    ],
                    "temperature": 0.2,
                    "max_tokens": _max_tok,
                }
                res = requests.post(url, headers=headers, json=payload, timeout=12)
                res.raise_for_status()
                text = res.json()["choices"][0]["message"]["content"].strip()
            else:
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    "gemini-2.0-flash:generateContent"
                    f"?key={key}"
                )
                full = sys + "\n\n" + user_msg
                payload = {
                    "contents": [{"parts": [{"text": full}]}],
                    "generationConfig": {
                        "temperature": 0.2,
                        "maxOutputTokens": _max_tok,
                    },
                }
                res = requests.post(
                    url, headers={"Content-Type": "application/json"}, json=payload, timeout=12
                )
                res.raise_for_status()
                _cands = res.json().get("candidates", [])
                text = _cands[0]["content"]["parts"][0]["text"].strip() if _cands else ""

            if not text:
                continue
            text = re.sub(r"#\w+", "", text).strip()
            text = re.sub(r'^["\'](.+)["\']$', r"\1", text).strip()
            if _numbers_consistent(draft, text, event_data=event_data):
                try:
                    from publish_debug_visibility import log_publish_debug

                    if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
                        log_publish_debug(
                            {
                                "stage": "final_text",
                                "event_id": str(event_data.get("id") or "")[:80],
                                "meaning_polish_applied": True,
                                "meaning_polish_backend": backend,
                            }
                        )
                except Exception:
                    pass
                return text
        except Exception as e:
            bot_logger.debug(f"[MeaningPolish] {backend} skipped: {e}")
    return None


def editorial_gate(text: str, event_data: dict) -> tuple[bool, str, int]:
    """
    Unified pre-publication verification gate (archetype-aware).
    Returns (pass/fail, reason, 5w1h_score).
    """
    # Check 1: Data-narrative accuracy
    is_valid, reason = _validate_data_narrative(text, event_data)
    if not is_valid:
        return False, f"DATA_MISMATCH: {reason}", 0

    # Check 2: 5W1H density
    score, missing = _score_5w1h(text, event_data)
    if score < 3:
        return False, f"LOW_DENSITY: score={score}/7, missing={missing}", score

    # Check 3: Character limit (aligned with SYSTEM_PROMPT and X body limit)
    if len(text) > cfg.BODY_MAX_CHARS:
        return False, f"OVER_LIMIT: {len(text)} chars (max {cfg.BODY_MAX_CHARS})", score

    # Check 4: Fabrication / veri dışı köprü (nedensellik uydurma)
    fab_phrases = [
        "part of a wider",
        "amid broader",
        "sentiment has shifted",
        "markets are telling",
        "capital is driving",
        "money dictates",
        "against the backdrop",
        "in a broader sense",
        "reflecting fears",
        "reflecting concern",
        "amid speculation",
        "growing uncertainty",
        "signals that uncertainty",
        "which suggests that",
        "suggesting that the market",
        "underscores the narrative",
        "as investors worry",
        "traders increasingly believe",
    ]
    tl = text.lower()
    for phrase in fab_phrases:
        if phrase in tl:
            return False, f"FABRICATION: '{phrase}' detected", score

    # Check 5: Archetype integrity — key data must survive AI polishing
    archetype = event_data.get("market_type", "BINARY")
    ad = event_data.get("archetype_data") or {}
    text_lower = text.lower()

    if archetype in ("CANDIDATE_RACE", "RANKING") and ad.get("leader"):
        if ad["leader"].lower()[:4] not in text_lower:
            return False, f"ARCHETYPE_MISS: leader '{ad['leader']}' not in output", score

    if archetype == "SPORTS_MATCH" and ad.get("team_a"):
        if (ad["team_a"].lower()[:5] not in text_lower and
                ad["team_b"].lower()[:5] not in text_lower):
            return False, "ARCHETYPE_MISS: neither team name in output", score

    return True, f"PASS: 5W1H={score}/7 arch={archetype}", score


_GENERIC_SHELL_PATTERNS = re.compile(
    r"\b(?:market update|significant movement|interesting development|"
    r"notable activity|according to sources)\b",
    re.I,
)


def realize_editorial_sentence(
    meaning: dict,
    event: dict,
    editorial_context: dict,
) -> dict:
    """
    Layer 2 — Turn EditorialMeaningPack into natural sentences (not final URL/guard).
    """
    ms = (meaning.get("meaning_summary") or "").strip()
    props = meaning.get("propositions") or []
    if not ms:
        ms = "Ongoing positioning as liquidity sorts the implied outcome."

    p0 = props[0] if props else "positioning dynamics"
    p1 = props[1] if len(props) > 1 else ""

    # Tekrar etmesin: anlam özeti zaten ilk önermeyi içeriyorsa "here: A; A; B" üretme
    if ms and p0 and p0.lower() in ms.lower() and len(ms) >= len(p0):
        lead = ms
    elif ms and p0:
        lead = f"{p0}; {ms}"
    else:
        lead = p0 or ms

    primary = (
        f"Traders are reading {lead}. "
        f"The contract is still adjusting rather than locking in a final call."
    )
    if len(primary) > 320:
        primary = (
            f"{ms[0].upper() + ms[1:] if ms else 'Positioning shifts'} "
            f"Participants treat this as live adjustment, not a settled read."
        )

    alternate = None
    if p1:
        alternate = (
            f"Order flow points to {p1} alongside {p0}; "
            f"conviction is building without a one-sided close yet."
        )
    else:
        alternate = (
            f"The same setup reads as {p0} with participation widening "
            f"rather than thinning."
        )

    reply_addon = None
    if float(meaning.get("strength") or 0) >= 0.72 and float(event.get("volume24h") or 0) >= 40_000:
        reply_addon = "Liquidity is large enough that small prints are less likely to be noise."

    return {
        "primary_text": _sanitize_text(primary),
        "alternate_text": _sanitize_text(alternate) if alternate else None,
        "reply_addon": _sanitize_text(reply_addon) if reply_addon else None,
    }


def validate_editorial_sentence(
    primary: str,
    realization: dict,
    event: dict,
) -> dict:
    """
    Layer 3 — Accept, retry alternate, reject, or allow template fallback.
    """
    text = (primary or "").strip()
    title = (event.get("market") or "").strip()
    title_l = title.lower()
    text_l = text.lower()

    if len(text) < 36:
        return {"status": "retry_alternate", "reason": "empty_or_short"}

    if title_l:
        title_words = {w for w in re.findall(r"[a-zA-Z]{4,}", title_l)}
        text_words = {w for w in re.findall(r"[a-zA-Z]{4,}", text_l)}
        if title_words:
            inter = title_words & text_words
            ratio = len(inter) / max(len(title_words), 1)
            if ratio >= 0.42 and len(inter) >= 4:
                return {"status": "reject", "reason": "too_close_to_title"}

    if _GENERIC_SHELL_PATTERNS.search(text):
        return {"status": "template_fallback_allowed", "reason": "generic_phrasing"}

    weak_open = re.compile(
        r"^(the market is|this market is|market is|update:|breaking:)\s",
        re.I,
    )
    if weak_open.match(text):
        return {"status": "template_fallback_allowed", "reason": "label_like_open"}

    if not re.search(r"\b(is|are|reads|points|reflects|shows|signals|implies)\b", text_l):
        return {"status": "reject", "reason": "weak_predicate"}

    # Dilbilgisi: fiil eksikliği (sanitize veya eski yol)
    if re.search(r"\bstill\s+rather than\b", text_l):
        return {"status": "reject", "reason": "broken_predicate_still_rather_than"}

    if len(text.split()) < 10:
        return {"status": "retry_alternate", "reason": "semantic_too_thin"}

    return {"status": "accept", "reason": "ok"}


def is_strong_main_post(body: str, event_data: dict) -> bool:
    """
    Composite gate: primary realization shape and/or data gate.
    Used by regeneration loop — weak drafts fail and trigger retry.
    """
    t = (body or "").strip()
    if not t:
        return False
    try:
        from editorial_decision_engine import validate_editorial_output

        ok_p, _r1 = validate_editorial_output(t, event_data, mode="primary")
        if ok_p:
            return True
    except Exception:
        ok_p = False
    try:
        g_ok, _gr, _gs = editorial_gate(t, event_data)
        return bool(g_ok)
    except Exception:
        return bool(ok_p)


def generate_with_regeneration_loop(
    event_data: dict,
    trending_keywords: list | None,
    editorial_context: dict | None,
    last_posted_prob: float | None,
    previous_coverage: str | None,
    editorial_language_text: str | None,
) -> tuple[str | None, dict]:
    """
    Strong editorial regeneration for main post. Drops EL text on retries so
    meaning/extract_alternate_meaning can vary. Returns (news_cast_or_None, meta).
    """
    meta: dict = {
        "editorial_attempt_count": 0,
        "editorial_regen_reason": [],
        "final_editorial_quality_pass": False,
    }
    n_max = max(1, int(getattr(cfg, "EDITORIAL_MAX_REGEN_ATTEMPTS", 3)))
    for attempt in range(n_max):
        meta["editorial_attempt_count"] = attempt + 1
        event_data["_editorial_regen_attempt"] = attempt
        el = editorial_language_text if attempt == 0 else None
        try:
            cast = generate_news_cast(
                event_data,
                trending_keywords=trending_keywords,
                editorial_context=editorial_context,
                last_posted_prob=last_posted_prob,
                previous_coverage=previous_coverage,
                editorial_language_text=el,
            )
        except Exception as _e:
            meta["editorial_regen_reason"].append(f"attempt_{attempt + 1}_exception:{str(_e)[:80]}")
            cast = None
        if not cast or not str(cast).strip():
            meta["editorial_regen_reason"].append(f"attempt_{attempt + 1}_empty")
            continue
        body, _u = _strip_url_helper(cast)

        if is_strong_main_post(body, event_data):
            meta["final_editorial_quality_pass"] = True
            meta["meaning_type_used"] = (
                "primary_meaning" if attempt == 0 else f"alternate_meaning_{attempt}"
            )
            meta["accepted_structure"] = (
                "editorial_language_engine" if el else "template_transform_ai_polish"
            )
            return cast, meta
        meta["editorial_regen_reason"].append(
            f"attempt_{attempt + 1}_failed_strong_gate"
        )
    return None, meta


def _strip_url_helper(text: str) -> tuple[str, str]:
    from x_bot import _strip_url

    return _strip_url(text or "")


def realize_reply_sentence(
    event: dict,
    main_text: str | None,
    *,
    regen_offset: int = 0,
) -> str:
    from editorial_decision_engine import generate_reply_text

    return generate_reply_text(
        event,
        main_sentence=(main_text or "").strip() or None,
        regen_offset=int(regen_offset),
    )


def validate_reply_sentence(
    text: str,
    event: dict,
    main_text: str | None,
) -> tuple[bool, str]:
    from editorial_decision_engine import validate_editorial_output

    return validate_editorial_output(
        text,
        event,
        mode="reply",
        main_text=(main_text or "").strip() or None,
    )


def generate_reply_with_regeneration_loop(
    event: dict,
    main_post_body: str | None,
    source_url: str,
) -> tuple[str | None, dict]:
    """
    Mandatory strong reply prose (URL appended in main). Tries multiple
    regen_offset values per attempt; no generic shell-only fallback.
    """
    _ = source_url  # URL validated in main assembly
    meta: dict = {
        "reply_attempt_count": 0,
        "reply_regen_reason": [],
        "reply_quality_pass": False,
    }
    ms = (main_post_body or "").strip() or None
    n_max = max(1, int(getattr(cfg, "REPLY_MAX_REGEN_ATTEMPTS", 3)))
    max_offset = n_max * 6 + 8
    for attempt in range(n_max):
        meta["reply_attempt_count"] = attempt + 1
        base_off = attempt * 6
        for k in range(6):
            off = base_off + k
            prose = realize_reply_sentence(event, ms, regen_offset=off)
            if not prose or not str(prose).strip():
                meta["reply_regen_reason"].append(f"a{attempt + 1}_off{off}_empty")
                continue
            ok, why = validate_reply_sentence(prose, event, ms)
            if ok:
                meta["reply_quality_pass"] = True
                meta["reply_mode"] = "editorial_regen"
                return str(prose).strip(), meta
            meta["reply_regen_reason"].append(f"a{attempt + 1}_off{off}:{why}")
    for off in range(max_offset, max_offset + 12):
        prose = realize_reply_sentence(event, ms, regen_offset=off)
        if prose and validate_reply_sentence(prose, event, ms)[0]:
            meta["reply_quality_pass"] = True
            meta["reply_mode"] = "editorial_regen_extended"
            return str(prose).strip(), meta
    bot_logger.error(
        "[ReplyRegen] Exhausted offsets without valid reply prose — rare structural edge."
    )
    return None, meta


def _draft_from_editorial_transform(event_data: dict, editorial_context: dict | None) -> str:
    """Run layers 1–3; return sanitized draft string (template fallback on failure)."""
    et = str(event_data.get("type") or "").upper()
    if et in _EDITORIAL_TRANSFORM_SKIP_TYPES:
        return _sanitize_text(_generate_with_template(event_data))
    ec = editorial_context or {}
    try:
        _attempt = int(event_data.get("_editorial_regen_attempt") or 0)
        if _attempt > 0:
            meaning = extract_alternate_meaning(event_data, ec, _attempt)
        else:
            meaning = extract_editorial_meaning(event_data, ec)
        if float(meaning.get("strength") or 0) < 0.35:
            meaning = {
                **meaning,
                "meaning_summary": (
                    "Ongoing positioning with liquidity still sorting the implied outcome."
                ),
                "strength": 0.42,
            }
        realization = realize_editorial_sentence(meaning, event_data, ec)
        event_data["_editorial_reply_addon"] = realization.get("reply_addon")
        primary = str(realization.get("primary_text") or "")
        val = validate_editorial_sentence(primary, realization, event_data)
        trace = {"meaning": meaning, "realization": realization, "validation": val}
        if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
            event_data["_editorial_transform"] = trace

        st = val.get("status")
        if st == "accept":
            return _sanitize_text(primary)

        if st == "retry_alternate":
            alt = realization.get("alternate_text")
            if alt and str(alt).strip():
                val2 = validate_editorial_sentence(str(alt), realization, event_data)
                trace["validation_alternate"] = val2
                if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
                    event_data["_editorial_transform"] = trace
                if val2.get("status") == "accept":
                    return _sanitize_text(str(alt))
            bot_logger.info(
                "[EditorialTransform] alternate unavailable or rejected → template (%s)",
                val.get("reason"),
            )
            return _sanitize_text(_generate_with_template(event_data))

        if st == "template_fallback_allowed":
            bot_logger.info(
                "[EditorialTransform] template_fallback_allowed: %s",
                val.get("reason"),
            )
            return _sanitize_text(_generate_with_template(event_data))

        bot_logger.info(
            "[EditorialTransform] reject → template: %s",
            val.get("reason"),
        )
        return _sanitize_text(_generate_with_template(event_data))
    except Exception as _etx_err:
        bot_logger.warning("[EditorialTransform] failed, using template: %s", _etx_err)
        return _sanitize_text(_generate_with_template(event_data))


def generate_news_cast(
    event_data: dict,
    trending_keywords: list[str] = None,
    editorial_context: dict = None,
    last_posted_prob: float | None = None,
    previous_coverage: str | None = None,
    editorial_language_text: str | None = None,
) -> str:
    """
    Template-First, AI-Polish architecture.

    Flow:
      1. Template ALWAYS runs first → produces a data-correct, hallucination-free draft
      2. Template-only signals → return template directly (no AI call)
      3. All other signals → AI polish: AI receives template draft + constrained prompt
         - AI may only improve language, cannot change/add numbers
         - Numeric consistency validated before accepting polished output
      4. If AI polish fails or produces inconsistent numbers → template is published as-is

    This eliminates hallucination at the source: AI never reasons from raw market data.

    editorial_language_text: when set (from editorial_language_engine), deterministic
    narrative is used; template + AI polish are skipped. URL append and _content_guard still apply.
    """
    try:
        e_type = event_data.get("type", "UNKNOWN")

        if getattr(cfg, "DETERMINISTIC_CONTEXT_ENABLED", True):
            try:
                from deterministic_context import build_deterministic_context

                if (
                    e_type
                    in getattr(cfg, "DETERMINISTIC_CONTEXT_SIGNAL_TYPES", frozenset())
                    and "deterministic_context" not in event_data
                ):
                    _dc_built = build_deterministic_context(event_data)
                    if _dc_built:
                        event_data["deterministic_context"] = _dc_built
            except Exception as _dc_err:
                bot_logger.debug("[deterministic_context] %s", _dc_err)

        use_el = (
            editorial_language_text
            and str(editorial_language_text).strip()
            and getattr(cfg, "USE_EDITORIAL_LANGUAGE_ENGINE", True)
        )

        use_cont = (
            (not use_el)
            and getattr(cfg, "USE_CONTINUITY_EDITORIAL_LAYER", True)
            and (event_data.get("continuity_coverage") or {}).get("eligible")
            and event_data.get("continuity_eligible")
            and event_data.get("continuity_editorial_sentence")
            and str(event_data.get("continuity_editorial_sentence")).strip()
        )

        if use_el:
            _base_el = _sanitize_text(str(editorial_language_text).strip())
            # Deterministic output is used as-is — AI polish disabled for this path.
            # This preserves the exact sentence structure from generate_editorial_text.
            tweet_text = _local_rewrite(_base_el)
            bot_logger.info(
                "[generate_news_cast] editorial_language_engine (deterministic)",
            )
            try:
                event_data["_publish_path"] = "editorial_language_engine"
            except Exception:
                pass
            _cache_result = False
        elif use_cont:
            tweet_text = _local_rewrite(
                _sanitize_text(str(event_data["continuity_editorial_sentence"]).strip())
            )
            bot_logger.info("[generate_news_cast] continuity_editorial_layer (deterministic)")
            try:
                event_data["_publish_path"] = "continuity_editorial"
            except Exception:
                pass
            _cache_result = False
        else:
            # ── Step 1: Template draft — optional 3-layer (meaning→realization→validation)
            if getattr(cfg, "EDITORIAL_TRANSFORMATION_LAYERS", True):
                template_draft = _draft_from_editorial_transform(
                    event_data, editorial_context
                )
            else:
                template_draft = _sanitize_text(_generate_with_template(event_data))

        # ── Step 2: Template-only signal types ───────────────────────
        # Varsayılan: şablon doğrudan. İstisna (config): yüksek NW veya Tier A + izinli tip → AI polish.
        # Cache hit: return same output for identical event signatures.
        if (not use_el) and (not use_cont) and _template_only_skip_ai(event_data):
            bot_logger.info(
                f"[generate_news_cast] {e_type} → template-only (no AI call)"
            )
            try:
                event_data["_publish_path"] = "template_only"
                event_data["skipped_ai_reason"] = "template_only_signal"
            except Exception:
                pass
            _ck = _cache_key(event_data)
            if _ck in _GENERATION_CACHE:
                return _GENERATION_CACHE[_ck]
            tweet_text = _local_rewrite(template_draft)
            # Cache write happens at end (after guard + URL append); skip rest of block
            _cache_result = True
        elif not use_el and not use_cont:
            _cache_result = False

        if use_el:
            pass
        elif use_cont:
            pass
        elif not _template_only_skip_ai(event_data):
            # ── Step 3: AI polish ─────────────────────────────────────
            # AI receives the template draft — it can only improve phrasing.
            # Numbers, entities, and structure are already locked in the draft.
            # SKIP_AI: bypass AI in test/preview mode.
            if e_type in _TEMPLATE_ONLY_SIGNAL_TYPES:
                try:
                    event_data["skipped_ai_reason"] = "template_only_exception_tier_or_nw"
                except Exception:
                    pass
            tweet_text = template_draft   # default before polish
            polished = None
            if not SKIP_AI:
                polished = _generate_ai_polish(
                    template_draft, event_data,
                    editorial_context=editorial_context,
                    last_posted_prob=last_posted_prob,
                    trending_keywords=trending_keywords,
                    previous_coverage=previous_coverage,
                )

            if polished:
                polished = _sanitize_text(polished)
                passed, reason, score = editorial_gate(polished, event_data)
                if passed:
                    # ── Structural validation gate ──────────────────────────────
                    # Validates QUESTION_END / STAT_LED / SINGLE_SENTENCE compliance.
                    # Only runs when a strategy context was selected this cycle.
                    # Fallback: template (never a bare reject — bot always publishes).
                    _strat_ctx_v = (
                        editorial_context.get("_strategy_ctx")
                        if editorial_context else None
                    )
                    if _strat_ctx_v:
                        try:
                            from content_strategy import validate_output_structure
                            _struct_ok, _struct_reason = validate_output_structure(
                                polished, _strat_ctx_v.structure
                            )
                            if not _struct_ok:
                                bot_logger.info(
                                    f"[StructureGate] {_struct_reason} — using template"
                                )
                                tweet_text = template_draft
                                try:
                                    event_data["_publish_path"] = "template_structure_gate"
                                except Exception:
                                    pass
                            else:
                                bot_logger.info(
                                    f"[StructureGate] {_strat_ctx_v.structure.value} OK"
                                )
                                tweet_text = polished
                                try:
                                    event_data["_publish_path"] = "ai_polish"
                                except Exception:
                                    pass
                        except Exception as _sg_err:
                            bot_logger.debug(
                                f"[StructureGate] check skipped (non-critical): {_sg_err}"
                            )
                            tweet_text = polished
                            try:
                                event_data["_publish_path"] = "ai_polish"
                            except Exception:
                                pass
                    else:
                        bot_logger.info(f"[Editorial Gate] polish ACCEPTED: {reason}")
                        tweet_text = polished
                        _distill_ai_to_lexical(polished)
                        try:
                            event_data["_publish_path"] = "ai_polish"
                        except Exception:
                            pass
                else:
                    bot_logger.warning(
                        f"[Editorial Gate] polish REJECTED: {reason} — using template\n"
                        f"  Market: {event_data.get('market', '?')}\n"
                        f"  Polished: {polished[:200]}"
                    )
                    tweet_text = template_draft
                    try:
                        event_data["_publish_path"] = "editorial_gate_reject"
                    except Exception:
                        pass
            else:
                # ── Step 4: AI unavailable or all polish attempts failed ──
                bot_logger.info("[generate_news_cast] AI polish unavailable — using template")
                tweet_text = template_draft
                try:
                    event_data["_publish_path"] = "template_ai_unavailable"
                except Exception:
                    pass

        # ── Outcome emphasis (template/AI path only; EL + continuity already handled) ──
        if not use_el and not use_cont:
            try:
                from outcome_emphasis_layer import apply_outcome_emphasis_for_publish

                tweet_text, _oem = apply_outcome_emphasis_for_publish(tweet_text, event_data)
                if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
                    event_data["_publish_debug_outcome_emphasis"] = _oem
            except Exception as _oe_err:
                bot_logger.debug(f"[OutcomeEmphasis] skipped: {_oe_err}")

        # ── Final: length truncation + URL append ─────────────────────
        url          = event_data.get("url")
        max_body_len = cfg.BODY_MAX_CHARS if url else cfg.TWEET_MAX_CHARS

        if len(tweet_text) > max_body_len:
            truncated = tweet_text[:max_body_len]
            match = re.search(r'([.!?])[^.!?]*$', truncated)
            if match:
                tweet_text = truncated[:match.end()].strip()
            else:
                tweet_text = truncated[:max_body_len].strip()

        # ── Content Guard — final deterministic gate ──────────────────
        # Runs after AI polish and length truncation, before URL append.
        # Strips hashtags and emojis unconditionally — no exceptions.
        tweet_text = _content_guard(tweet_text, event_data)

        _pp = event_data.get("_publish_path")
        if _pp:
            bot_logger.info("[PublishPath] %s signal=%s", _pp, e_type)

        _audit_src = (
            "editorial_language_engine"
            if use_el
            else ("continuity_editorial" if use_cont else "template_or_ai_polish")
        )
        audit_final_text(tweet_text, _audit_src, logger=bot_logger)

        if url:
            tweet_text += f"\n\n{url}"

        if editorial_context and editorial_context.get("_continuity_lane"):
            _parts = tweet_text.split("\n\n", 1)
            _body = _parts[0]
            _url = _parts[1] if len(_parts) > 1 else ""
            _cap = int(getattr(cfg, "CONTINUITY_BODY_MAX_CHARS", 340))
            if len(_body) > _cap:
                _body = _body[: max(40, _cap - 3)].rstrip() + "..."
            tweet_text = _body + (f"\n\n{_url}" if _url else "")

        # Cache write for template-only signals — after full processing
        if _cache_result:
            _GENERATION_CACHE[_cache_key(event_data)] = tweet_text

        return tweet_text

    except Exception as e:
        bot_logger.error(f"generate_news_cast crashed: {e}")
        url = event_data.get("url", "")
        fallback = f"Market activity detected regarding {event_data.get('market', 'an event')}."
        if url:
            fallback += f"\n\n{url}"
        return fallback


if __name__ == "__main__":
    sample = {
        "type": "MARKET_SHOCK",
        "market": "Will Trump impose new tariffs on China by June 2026?",
        "change": 0.09,
        "new_price": 0.61,
        "url": "https://polymarket.com/event/trump-tariffs-china",
    }
    print(generate_news_cast(sample))
