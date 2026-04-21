from __future__ import annotations
import time
import json
import os
import sys
import fcntl
import random
import datetime
import requests
from polymarket_fetcher import fetch_polymarket_intelligence, domain_signal_allowed
from ai_rewriter import (
    generate_reply_with_regeneration_loop,
    generate_with_regeneration_loop,
)
from content_strategy import select_strategy, record_strategy_used, build_strategy_directive
from telegram_bot import post_telegram
from x_bot import (
    post_x,
    post_reply,
    post_x_with_status,
    post_reply_with_status,
    resolve_market_source_url,
    _strip_url,
)
from editorial_reply_language import build_editorial_reply_note
from trending_fetcher import get_trending_keywords, match_trending_to_event
from newsworthiness import calculate_score as nw_calculate_score
from performance_tracker import collect_performance, get_signal_weights
from x_engagement import run_engagement_cycle, run_like_cycle, run_follow_cycle
from intelligence_fetcher import enrich_event_context
from editorial_engine import (
    analyze as editorial_analyze,
    record_published as editorial_record,
    get_time_bracket,
    detect_contrarian,
    build_editorial_output,
)
from logger_config import bot_logger
from editorial_publish_guard import audit_final_text
from editorial_root_layers import (
    apply_root_editorial_layers,
    editorial_cooldown_multiplier,
    get_feedback_weights,
    load_story_state,
    note_story_published,
)
from editorial_tier_routing import assign_publish_pool
from editorial_strategy_contract import (
    build_editorial_strategy_contract,
    detect_strategy_misalignment,
    merge_strategy_alignment_warning,
)
from editorial_copy_contract import build_copy_contract
from editorial_publish_pipeline import build_feedback_attribution, build_pipeline_record
from editorial_publish_guard import evaluate_publish_guard_structured
from editorial_policy import build_editorial_policy_log
from editorial_strategy_enforcement import enforce_strategy_context
from editorial_score_lineage import build_score_lineage
from editorial_copy_staged import run_staged_copy_pipeline
from editorial_observability import (
    OUTCOME_HELD,
    OUTCOME_LOW_QUALITY,
    OUTCOME_PUBLISHED,
    attach_event_trace,
    build_publish_trace,
)
from editorial_drift_control import maybe_emit_drift_report, record_publish_for_drift
from tweet_controller import tweet_controller
from dotenv import load_dotenv
import config as cfg
from global_night_publish import (
    allow_global_night_publish,
    log_global_night_publish_eligibility,
)

# Publish-flow debug loggers: must never take down the bot if import fails.
# Implementations in publish_debug_visibility are no-ops when DEBUG_PUBLISH_FLOW is False.
def _noop_publish_debug_log(*args, **kwargs):
    return


try:
    from publish_debug_visibility import (
        log_loop_iteration,
        log_timezone_publish_window,
        log_market_fetch_summary,
        log_tier_pool_snapshot,
        log_candidate_eligibility,
        log_candidate_suppressed as _pdv_log_candidate_suppressed_impl,
        log_candidate_generation,
        log_guard_evaluation,
        log_final_text_pre_publish,
        log_publish_attempt,
        log_publish_result_main,
        log_final_decision,
        log_publish_debug,
    )
except Exception as _pdv_import_err:
    bot_logger.warning(
        "publish_debug_visibility unavailable (non-fatal): %s", _pdv_import_err
    )
    log_loop_iteration = _noop_publish_debug_log
    log_timezone_publish_window = _noop_publish_debug_log
    log_market_fetch_summary = _noop_publish_debug_log
    log_tier_pool_snapshot = _noop_publish_debug_log
    log_candidate_eligibility = _noop_publish_debug_log
    _pdv_log_candidate_suppressed_impl = _noop_publish_debug_log
    log_candidate_generation = _noop_publish_debug_log
    log_guard_evaluation = _noop_publish_debug_log
    log_final_text_pre_publish = _noop_publish_debug_log
    log_publish_attempt = _noop_publish_debug_log
    log_publish_result_main = _noop_publish_debug_log
    log_final_decision = _noop_publish_debug_log
    log_publish_debug = _noop_publish_debug_log

load_dotenv(dotenv_path="api_key.env")

X_WEBHOOK_TYPES       = cfg.X_WEBHOOK_TYPES
STATE_FILE            = cfg.POSTED_EVENTS_FILE
ARCHIVE_FILE          = cfg.ARCHIVE_FILE
JOURNALISM_STATE_FILE = cfg.JOURNALISM_STATE_FILE

# Breaking News types are EXEMPT from cooldown — they always flow.
# Routine News types get a market-based cooldown to prevent spam.
_BREAKING_TYPES = {
    "LIVE_SPORTS_SHOCK",  # Canlı maç hareketi — her zaman akış
    "BREAKING", "MARKET_SHOCK", "THRESHOLD_CROSS", "VOLUME_SURGE",
    "WHALE_ALERT", "MOMENTUM_SHIFT", "MULTI_MARKET_CORRELATION",
    "NEW_LISTING", "EXPIRING_SOON",
    "RESOLUTION",  # W2 fix: market çözümü cooldown'dan muaf — deterministik ID zaten garantisiz tekrar engeller
}
_ROUTINE_TYPES = {
    "MARKET_PULSE", "CATEGORY_ROUNDUP",
}
ROUTINE_COOLDOWN_HOURS = cfg.JOURNALISM_COOLDOWN_HOURS  # 0.5h for routine signals

# Tier frequency daily caps (UTC gün sıfırı)
# Tier-B limited: MOMENTUM_SHIFT + NEW_LISTING — max 6/gün
# Tier-C: MARKET_PULSE + CATEGORY_ROUNDUP     — max 3/gün
# EXPIRING_SOON bu limitlerin dışında (her zaman akış)
_TIER_B_LIMITED  = {"MOMENTUM_SHIFT", "NEW_LISTING"}
_TIER_C_TYPES    = {"MARKET_PULSE", "CATEGORY_ROUNDUP"}
_DAILY_TIER_B_MAX = 15      # Up from 6 — allows for more quality new listings/momentum
_DAILY_TIER_C_MAX = 15      # Up from 3 — allows for more quality pulses throughout the day


# ── Health Check ──────────────────────────────────────────────
HEALTH_INTERVAL_CYCLES = 12   # send health ping every ~12 cycles (~2h)
_health_counter = {"cycles": 0, "published": 0, "errors": 0, "start": None}
_last_fetched_events: list = []   # engagement modülüne en güncel market listesi iletmek için

# ── Performance Feedback Loop ──────────────────────────────────
# Her PERF_COLLECT_EVERY_N döngüde bir tweet metrikleri çekilir.
# signal_weights NW scoring'e aktarılır (yüksek etkileşim → skor bonusu).
PERF_COLLECT_EVERY_N = 25     # FIX-8: ~2-3 saatte bir (↑ 50 → 25, viral trendlerde hız kazandı)
_perf_counter        = {"cycles": 0}
_signal_weights      = get_signal_weights()   # Başlangıçta mevcut ağırlıkları yükle


def ensure_single_instance():
    """Prevents multiple instances of the bot from running simultaneously."""
    lock_file = "/tmp/polfibot.lock"
    try:
        f = open(lock_file, "w")
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except (IOError, OSError):
        print("\n[CRITICAL] ANOTHER INSTANCE OF POLFIBOT IS ALREADY RUNNING.")
        print("Please stop the existing process before starting a new one.\n")
        sys.exit(1)


# ── Input Validator ───────────────────────────────────────────
# Guards the AI prompt gate. Catches structural data problems
# BEFORE they reach generate_news_cast, preventing AI hallucination
# on incomplete inputs (blank placeholders, None critical fields).

import re as _re

_PLACEHOLDER_PATTERNS = _re.compile(
    r"(\b___+\b|__\w*__|"           # ___, __placeholder__
    r"\[\.{3}\]|\[\s*\]|"          # [...], []
    r"\bTBD\b|\bN/A\b|"            # TBD, N/A as raw market title fragment
    r"<[^>]+>)",                    # <blank>, <value>
    _re.IGNORECASE,
)

def _validate_event_input(event: dict) -> tuple[bool, str]:
    """
    Validates event data before AI prompt generation.
    Returns (is_valid, reason). If invalid, the event is skipped.

    Checks:
    1. Market title contains placeholder patterns → skip
    2. curr_price / new_price both None → skip (no data to report)
    """
    e_type = event.get("type", "")
    market = event.get("market") or ""

    # 1. Placeholder detection in market title
    if _PLACEHOLDER_PATTERNS.search(market):
        return False, f"Placeholder in market title: '{market[:60]}'"

    # 2. Price field missing entirely (template would output 0% or garbage)
    price = event.get("curr_price") or event.get("new_price")
    if price is None and e_type not in (
        "CATEGORY_ROUNDUP", "MULTI_MARKET_CORRELATION",
    ):
        return False, f"No price data for [{e_type}] '{market[:60]}'"

    return True, "ok"


# ── Root-fix: domain defensive gate, marketability, shape fingerprint, monetization nudge ─

def compute_market_shape_fingerprint(event: dict) -> str:
    e_type = event.get("type", "UNKNOWN")
    mt = event.get("market_type", "BINARY")
    poly = event.get("_poly_native") or {}
    mov = str(poly.get("move_type") or event.get("move_type") or "")
    cp = float(event.get("curr_price") or event.get("new_price") or 0.5)
    bucket = int(round(cp * 100 / 10)) * 10
    return f"{e_type}|{mt}|{mov}|{bucket}"


def apply_shape_fingerprint_penalty(events: list, j_state: dict) -> None:
    ring = j_state.get("_shape_fingerprint_ring") or []
    if not isinstance(ring, list):
        ring = []
    recent = set(ring[-24:])
    mult = float(getattr(cfg, "SHAPE_REPEAT_SCORE_MULTIPLIER", 0.72))
    for ev in events:
        fp = compute_market_shape_fingerprint(ev)
        if fp in recent:
            ev["score"] = float(ev.get("score") or 0) * mult
            ev["_shape_penalty_applied"] = True


def apply_monetization_score_nudge(events: list) -> None:
    if not getattr(cfg, "MONETIZATION_NUDGE_ENABLED", True):
        return
    max_n = float(getattr(cfg, "MONETIZATION_MAX_NUDGE", 6.0))
    ath = float(getattr(cfg, "MONETIZATION_AUTH_THRESHOLD", 35.0))
    story_b = float(getattr(cfg, "MONETIZATION_STORY_BONUS", 2.0))
    for ev in events:
        dlog = ev.get("decision_log") or {}
        try:
            auth = float(dlog.get("authority_score") or 0)
        except (TypeError, ValueError):
            auth = 0.0
        cov = (dlog.get("coverage_bucket") or "").lower()
        bonus = 0.0
        if cov in ("high", "medium") and auth >= ath:
            bonus += min(max_n, auth * 0.05)
        if ev.get("story_active"):
            bonus += story_b
        if bonus > 0:
            ev["score"] = float(ev.get("score") or 0) + bonus
            ev["_monetization_nudge"] = round(bonus, 3)


def narrative_exception_score(event: dict) -> tuple[int, dict[str, int]]:
    """
    Lightweight narrative salience: actor_hits + keyword_hits (word-boundary safe).
    Used only after volume gate failure — does NOT bypass editorial quality.
    """
    text = " ".join(
        [
            str(event.get("market") or ""),
            str(event.get("description") or ""),
        ]
    ).lower()
    actors = (
        "trump",
        "biden",
        "iran",
        "israel",
        "nato",
        "fed",
        "ecb",
        "china",
    )
    keywords = (
        "strike",
        "sanctions",
        "sanction",
        "ceasefire",
        "escalation",
        "invasion",
        "military",
        "operation",
        "announcement",
        "decision",
        "tariffs",
        "tariff",
        "vote",
        "election",
        "announces",
        "confirm",
        "confirms",
        "signals",
        "declares",
        "rate decision",
        "rate hike",
        "rate cut",
    )
    actor_hits = 0
    for a in actors:
        if _re.search(rf"\b{_re.escape(a)}\b", text, _re.I):
            actor_hits += 1
    keyword_hits = 0
    for k in keywords:
        if k in text:
            keyword_hits += 1
    score = actor_hits + keyword_hits
    return score, {"actor_hits": actor_hits, "keyword_hits": keyword_hits}


def passes_editorial_marketability(event: dict) -> tuple[bool, str]:
    e_type = (event.get("type") or "").upper()
    poly = event.get("_poly_native") or {}
    try:
        tq = float(poly.get("title_quality") or event.get("title_quality") or 0.5)
    except (TypeError, ValueError):
        tq = 0.5
    if tq < cfg.EDITORIAL_MARKETABILITY_MIN_TITLE_QUALITY:
        return False, "low_title_quality"
    dlog = event.get("decision_log") or {}
    try:
        auth = float(dlog.get("authority_score") or 0)
    except (TypeError, ValueError):
        auth = 0.0
    cov = (dlog.get("coverage_bucket") or "").lower()
    mt = (poly.get("move_type") or event.get("move_type") or "").lower()
    vol = float(event.get("volume24h") or 0)
    nw = float(event.get("nw_score") or 0)
    title = (event.get("market") or "").strip()
    if len(title) < cfg.EDITORIAL_MARKETABILITY_MIN_TITLE_LEN:
        return False, "unclear_title_short"
    if mt == "noise" and vol < cfg.EDITORIAL_MARKETABILITY_MIN_VOL_NOISE:
        return False, "noise_move_low_vol"
    if e_type == "MARKET_PULSE" and nw < cfg.EDITORIAL_MARKETABILITY_MIN_NW_PULSE:
        return False, "weak_pulse"
    if (
        cov == "low"
        and auth < cfg.EDITORIAL_MARKETABILITY_MIN_AUTH_SCORE_LOW_BUCKET
        and vol < cfg.EDITORIAL_MARKETABILITY_MIN_AUTH_LOW_CONTEXT
    ):
        return False, "low_authority_low_context"
    if mt == "noise" and nw < 15.0 and vol < 30_000:
        return False, "noise_low_nw"
    return True, "ok"


def _send_health_ping(reason: str = "periodic"):
    """Sends a health-check message to Telegram admin chat."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return
    h = _health_counter
    uptime_s = int(time.time() - h["start"]) if h["start"] else 0
    uptime_h = uptime_s // 3600
    uptime_m = (uptime_s % 3600) // 60
    msg = (
        f"\U0001f916 <b>Bot Health ({reason})</b>\n"
        f"Uptime: {uptime_h}h {uptime_m}m\n"
        f"Cycles: {h['cycles']} | Published: {h['published']} | Errors: {h['errors']}\n"
        f"Time: {cfg.now().strftime('%H:%M %Z')}"
    )
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": msg, "parse_mode": "HTML"},
            timeout=10,
        )
    except Exception:
        pass


def _get_display_prob(event: dict) -> int:
    """
    Returns the canonical display probability (%) for an event — the same
    value the hook template shows. Avoids PRICE_TARGET / QUANTITATIVE mismatch
    where curr_price (overall YES) differs from archetype_data sub-market prob.

    Signal-type awareness: some templates use _contextual_subject() + curr_price
    directly (MARKET_SHOCK, VOLUME_SURGE, MOMENTUM_SHIFT). These bypass archetype
    data even for PRICE_TARGET/QUANTITATIVE markets. Reply must match hook's source.

    All numbers sourced directly from Polymarket API fields — no fabrication.
    """
    e_type    = event.get("type", "")
    archetype = event.get("market_type", "BINARY")
    ad        = event.get("archetype_data") or {}

    # These signal templates use _contextual_subject() + curr_price/new_price directly.
    # Archetype probability is NOT used in the hook for these — reply must match.
    if e_type == "MARKET_SHOCK":
        # Template uses new_price explicitly
        p = event.get("new_price", event.get("curr_price", 0.5))
        return round(float(p) * 100)
    if e_type in ("VOLUME_SURGE", "MOMENTUM_SHIFT", "LIVE_SPORTS_SHOCK"):
        p = event.get("curr_price", event.get("new_price", 0.5))
        return round(float(p) * 100)

    # For signals using _subject() (BREAKING, MARKET_PULSE, NEW_LISTING, etc.):
    # use archetype-aware probability — this is what _subject() shows.
    if archetype == "PRICE_TARGET" and ad.get("nearest_prob") is not None:
        return round(float(ad["nearest_prob"]) * 100)
    if archetype == "QUANTITATIVE" and ad.get("top_prob") is not None:
        return round(float(ad["top_prob"]) * 100)
    if archetype in ("CANDIDATE_RACE", "RANKING") and ad.get("leader_prob") is not None:
        return round(float(ad["leader_prob"]) * 100)
    if archetype == "SPORTS_MATCH" and ad.get("fav_prob") is not None:
        return round(float(ad["fav_prob"]) * 100)
    if archetype == "TIMELINE" and ad.get("highest_prob") is not None:
        return round(float(ad["highest_prob"]) * 100)
    # BINARY / fallback
    return round(float(event.get("curr_price", event.get("new_price", 0.5))) * 100)


def _build_reply_context(
    event: dict,
    main_post_body: str | None = None,
    reply_seed: int = 0,
) -> tuple[str, str]:
    """
    Thread reply: editorial continuation (complements main post), not ticker metadata.
    When main_post_body is set, pairs angle via editorial_reply_language (structure/activity/range).

    Returns (prose_lines, mode) where mode is editorial | legacy_note | fallback.
    Product contract: prose is never empty — Stage B uses build_safe_url_reply.
    """
    from editorial_decision_engine import build_safe_url_reply, generate_reply_text

    # Stage A — editorial reply (may be "")
    try:
        out = generate_reply_text(event, main_sentence=(main_post_body or "").strip() or None)
    except Exception as _re:
        bot_logger.debug(
            f"[ReplyLanguage] editorial_reply_err seed={reply_seed} err={_re}"
        )
        out = ""
    if out and str(out).strip():
        return str(out).strip(), "editorial"

    # Legacy note (exception path from older behavior; complements empty editorial)
    try:
        body_in = (main_post_body or "").strip()
        line, strat = build_editorial_reply_note(
            event,
            body_in if body_in else " ",
            seed=reply_seed,
        )
        if line and str(line).strip():
            bot_logger.debug(f"[ReplyLanguage] legacy_note strategy={strat} seed={reply_seed}")
            return str(line).strip(), "legacy_note"
    except Exception as _le:
        bot_logger.debug(f"[ReplyLanguage] legacy_note_err seed={reply_seed} err={_le}")

    # Stage B — mandatory safe fallback (never skip reply when main succeeded + URL exists)
    fb = build_safe_url_reply(event, seed=reply_seed)
    bot_logger.info(
        f"[ReplyThread] reply_mode=fallback seed={reply_seed} prose_len={len(fb)}"
    )
    return fb, "fallback"


def validate_api_keys():
    """Checks critical API keys at startup."""
    required = {
        "GROQ_API_KEY":       "AI text generation (primary)",
        "TELEGRAM_BOT_TOKEN": "Telegram publishing",
        "TELEGRAM_CHAT_ID":   "Telegram target channel",
    }
    optional = {
        "X_API_KEY":          "X/Twitter direkt API (birincil)",
        "GEMINI_API_KEY":     "Gemini AI fallback",
        "ANTHROPIC_API_KEY":  "Claude AI fallback",
        "OPENAI_API_KEY":     "GPT AI fallback",
    }
    missing_req = []
    for key, desc in required.items():
        if not os.getenv(key):
            missing_req.append(f"  {key} — {desc}")

    if missing_req:
        bot_logger.critical("Missing required API keys:\n" + "\n".join(missing_req))
        sys.exit(1)

    for key, desc in optional.items():
        if not os.getenv(key):
            bot_logger.warning(f"Optional key missing: {key} — {desc}")


def archive_news(
    event_id, news_text, status="archived", tweet_id=None, signal_type=None,
    strategy_category=None, strategy_structure=None, strategy_mode=None,
    market_id=None,   # FIX-11: semantic duplicate kontrolü için
    category=None,
    story_id=None,
    reply_text=None,
    reply_tweet_id=None,
    decision_log=None,
    editorial_root_status=None,
    editorial_root_health=None,
    tier_routing_log=None,
    pipeline_record=None,
    copy_contract_log=None,
    editorial_strategy_contract=None,
    publish_guard_result=None,
    feedback_attribution=None,
    continuity_snapshot=None,
    insertion_snapshot=None,
    market_family_id=None,
    routed_tier=None,
    score_lineage=None,
    copy_pipeline_log=None,
    editorial_policy_log=None,
    strategy_enforced=None,
    quality_audit=None,
    editorial_framing=None,
    editorial_perspective=None,
):
    """Saves every generated news to a local archive for history/recovery and feedback loop."""
    try:
        data = cfg.safe_json_load(ARCHIVE_FILE, default=list)
        if not isinstance(data, list):
            data = []

        entry = {
            "id": event_id,
            "timestamp": cfg.now().strftime("%Y-%m-%d %H:%M:%S"),
            "text": news_text,
            "status": status,
        }
        # Feedback loop fields — tweet_id enables metrics fetching via X API
        if tweet_id:
            entry["tweet_id"] = tweet_id
        if reply_text:
            entry["reply_text"] = reply_text
        if reply_tweet_id:
            entry["reply_tweet_id"] = reply_tweet_id
        if signal_type:
            entry["signal_type"] = signal_type
        # Strategy tracing — category, structure, mode for editorial analytics
        if strategy_category:
            entry["strategy_category"] = strategy_category
        if strategy_structure:
            entry["strategy_structure"] = strategy_structure
        if strategy_mode:
            entry["strategy_mode"] = strategy_mode
        # FIX-11: market_id → tweet_controller semantic duplicate check
        if market_id:
            entry["market_id"] = market_id
        if category:
            entry["category"] = category
        if story_id:
            entry["story_id"] = story_id
        if editorial_framing:
            entry["editorial_framing"] = str(editorial_framing).replace("FramingMode.", "")
        if editorial_perspective:
            entry["editorial_perspective"] = str(editorial_perspective).replace("PerspectiveMode.", "")
            entry["story_id"] = story_id
        if decision_log is not None:
            entry["decision_log"] = decision_log
        if editorial_root_status is not None:
            entry["editorial_root_status"] = editorial_root_status
        if editorial_root_health is not None:
            entry["editorial_root_health"] = editorial_root_health
        if tier_routing_log is not None:
            entry["tier_routing_log"] = tier_routing_log
        if pipeline_record is not None:
            entry["pipeline_record"] = pipeline_record
        if copy_contract_log is not None:
            entry["copy_contract_log"] = copy_contract_log
        if editorial_strategy_contract is not None:
            entry["editorial_strategy_contract"] = editorial_strategy_contract
        if publish_guard_result is not None:
            entry["publish_guard_result"] = publish_guard_result
        if feedback_attribution is not None:
            entry["feedback_attribution"] = feedback_attribution
        if continuity_snapshot is not None:
            entry["continuity_snapshot"] = continuity_snapshot
        if insertion_snapshot is not None:
            entry["insertion_snapshot"] = insertion_snapshot
        if market_family_id is not None:
            entry["market_family_id"] = market_family_id
        if routed_tier is not None:
            entry["routed_tier"] = routed_tier
        if score_lineage is not None:
            entry["score_lineage"] = score_lineage
        if copy_pipeline_log is not None:
            entry["copy_pipeline_log"] = copy_pipeline_log
        if editorial_policy_log is not None:
            entry["editorial_policy_log"] = editorial_policy_log
        if strategy_enforced is not None:
            entry["strategy_enforced"] = strategy_enforced
        if quality_audit is not None:
            entry["quality_audit"] = quality_audit

        data.append(entry)
        data = data[-1000:]
        cfg.atomic_json_write(ARCHIVE_FILE, data)
    except Exception as e:
        bot_logger.error(f"Archive error: {e}")


def lookup_previous_coverage(market_id: str, lookback_hours: int = 48) -> str | None:
    """
    Returns the most recent published tweet text for the same market_id from news_archive.json.
    Used to provide narrative continuity context to the AI polish layer.
    Only returns 'published_x' entries (not skipped/held) from the last `lookback_hours`.
    Returns None if no prior coverage found.
    """
    try:
        data = cfg.safe_json_load(ARCHIVE_FILE, default=list)
        if not isinstance(data, list):
            return None
        cutoff_ts = time.time() - lookback_hours * 3600
        # Iterate in reverse (newest first); match by market_id prefix in entry id
        for entry in reversed(data):
            if entry.get("status") != "published_x":
                continue
            entry_id = entry.get("id", "")
            # event_id format: "{market_id}_SIGNAL_TYPE_..." — prefix match
            if not str(entry_id).startswith(str(market_id)):
                continue
            # Parse timestamp
            try:
                import datetime as _dt
                ts_str = entry.get("timestamp", "")
                entry_ts = _dt.datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").timestamp()
            except Exception:
                continue
            if entry_ts < cutoff_ts:
                break  # archive is append-order; older than cutoff, stop
            text = entry.get("text", "").strip()
            if text:
                return text
    except Exception as e:
        bot_logger.debug(f"[NarrativeChain] lookup failed: {e}")
    return None


# ── Self-Audit Loop ───────────────────────────────────────────
# Scans news_archive.json periodically for recurring quality issues.
# Runs every _AUDIT_EVERY_N published tweets (not cycles).
# Flags are written to quality_issues.log AND sent via Telegram.
# No human intervention required — bot self-monitors its own output.

_AUDIT_EVERY_N    = 20        # audit after every 20 published tweets
_AUDIT_LOG_FILE   = "quality_issues.log"
_audit_pub_count  = {"n": 0}  # in-process counter

_AUDIT_PATTERNS = [
    # Placeholder leaked into published text
    (
        _re.compile(r"\b___+\b|__\w*__|<[^>]{1,30}>", _re.I),
        "PLACEHOLDER_LEAKED",
        "Market title placeholder reached published tweet",
    ),
    # AI fabrication: conditional/interpretive sentence
    (
        _re.compile(
            r"indicating it will|if (?:the|this|it) (?:reaches?|meets?|resolves?)|"
            r"should (?:the|this) (?:market|contract|outcome)\b",
            _re.I,
        ),
        "AI_FABRICATION_CONDITIONAL",
        "AI generated conditional interpretation not grounded in data",
    ),
    # Banned Polymarket attribution pattern still slipping through
    (
        _re.compile(
            r"Polymarket (?:traders?|participants?|predicts?|data shows?|shows?|puts?)",
            _re.I,
        ),
        "POLYMARKET_ATTRIBUTION",
        "Banned 'Polymarket traders/data' attribution in published text",
    ),
    # Bet/gamble language still present
    (
        _re.compile(r"\bbet\b|\bbets\b|\bbettors?\b|\bgamble\b", _re.I),
        "BET_LANGUAGE",
        "Banned bet/gamble language in published text",
    ),
    # Tweet too short to be informative (< 40 chars)
    (
        None,   # length check handled separately below
        "TOO_SHORT",
        "Published tweet under 40 characters — likely a template failure",
    ),
]


def _run_self_audit():
    """
    Scans the last 100 published archive entries for quality issues.
    Writes findings to quality_issues.log and sends a Telegram flag.
    Called automatically every _AUDIT_EVERY_N published tweets.
    """
    try:
        data = cfg.safe_json_load(ARCHIVE_FILE, default=list)
        if not isinstance(data, list) or not data:
            return

        published = [e for e in data if e.get("status") == "published_x"][-100:]
        if not published:
            return

        findings = []
        for entry in published:
            text = entry.get("text", "")
            ts   = entry.get("timestamp", "?")
            eid  = entry.get("id", "?")

            for pattern, code, description in _AUDIT_PATTERNS:
                if code == "TOO_SHORT":
                    clean = text.replace("\n", " ").strip()
                    url_free = _re.sub(r"https?://\S+", "", clean).strip()
                    if url_free and len(url_free) < 40:
                        findings.append(f"[{code}] {ts} id={eid[:40]}: {description}\n  > '{text[:80]}'")
                elif pattern and pattern.search(text):
                    findings.append(f"[{code}] {ts} id={eid[:40]}: {description}\n  > '{text[:100]}'")

        if not findings:
            bot_logger.info(f"[SelfAudit] {len(published)} entries scanned — no issues found.")
            return

        # Write to log
        log_lines = (
            f"\n{'='*60}\n"
            f"SELF-AUDIT — {cfg.now().strftime('%Y-%m-%d %H:%M')} "
            f"({len(findings)} issue(s) in last {len(published)} published)\n"
            + "\n".join(findings) + "\n"
        )
        try:
            with open(_AUDIT_LOG_FILE, "a", encoding="utf-8") as lf:
                lf.write(log_lines)
        except Exception as log_err:
            bot_logger.warning(f"[SelfAudit] Log write error: {log_err}")

        bot_logger.warning(f"[SelfAudit] {len(findings)} quality issue(s) flagged — see {_AUDIT_LOG_FILE}")

        # Telegram notification
        token   = os.getenv("TELEGRAM_BOT_TOKEN")
        chat_id = os.getenv("TELEGRAM_CHAT_ID")
        if token and chat_id:
            tg_lines = "\n".join(f"• {f.split(chr(10))[0]}" for f in findings[:8])
            tg_msg = (
                f"⚠️ <b>polfiBOT Quality Audit</b>\n"
                f"{len(findings)} issue(s) in last {len(published)} published tweets:\n\n"
                f"{tg_lines}"
            )
            try:
                requests.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    data={"chat_id": chat_id, "text": tg_msg, "parse_mode": "HTML"},
                    timeout=10,
                )
            except Exception:
                pass

    except Exception as e:
        bot_logger.error(f"[SelfAudit] Unexpected error: {e}")


def is_connected():
    """Checks if internet connection is available.
    O-7: Google yerine gerçekten kullanılan API endpoint ping'leniyor (W-8 fix).
    Kurumsal firewall / bölgesel kısıtlamalarda google.com erişilemese bile
    Polymarket API çalışıyorsa bot döngüsünü atlamaz.
    """
    try:
        requests.head("https://gamma-api.polymarket.com", timeout=5)
        return True
    except Exception:
        return False


def load_posted_events():
    try:
        data = cfg.safe_json_load(STATE_FILE, default=list)
        return set(data) if isinstance(data, list) else set()
    except Exception as e:
        bot_logger.error(f"Error loading {STATE_FILE}: {e}. Starting fresh.")
        return set()


def save_posted_events(posted_ids):
    try:
        trimmed = list(posted_ids)[-cfg.STATE_MAX_ENTRIES:]
        cfg.atomic_json_write(STATE_FILE, trimmed, indent=0)
    except Exception as e:
        bot_logger.error(f"Error saving {STATE_FILE}: {e}")


def load_journalism_state() -> dict:
    try:
        return cfg.safe_json_load(JOURNALISM_STATE_FILE, default=dict)
    except Exception as e:
        bot_logger.error(f"Error loading {JOURNALISM_STATE_FILE}: {e}")
        return {}


def save_journalism_state(state: dict):
    try:
        # Stale key cleanup (genişletilmiş — O-2 / O-10 / T-1 fix):
        # routine:*, last_pulse:*, market_pub:* → 7 günden eskiyse sil
        # daily_tier_*  → bugünkü tarih değilse sil
        # story_pub:*   → 2 saatten eski kayıtlar sil (O-2: j_state şişmesi engelleniyor)
        # session_cat_count:* → UTC günü değişmişse sıfırla (O-10: günlük kota yenileme)
        _now = time.time()
        _today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        _cutoff_7d   = _now - 7 * 86400
        _cutoff_2h   = _now - 7200          # story_pub temizleme penceresi
        keys_to_delete = []
        for k, v in state.items():
            if k.startswith(("routine:", "last_pulse:", "market_pub:")):
                if isinstance(v, (int, float)) and v < _cutoff_7d:
                    keys_to_delete.append(k)
            elif k.startswith("daily_tier_"):
                date_part = k.split("_")[-1]
                if date_part != _today and date_part.isdigit() and len(date_part) == 8:
                    keys_to_delete.append(k)
            elif k.startswith("story_pub:"):
                # O-2: story dedup anahtarları 2 saatliktir; eski olanları temizle
                ts_val = float(v.get("ts", 0)) if isinstance(v, dict) else 0.0
                if ts_val < _cutoff_2h:
                    keys_to_delete.append(k)
            elif k.startswith("session_cat_count:"):
                # O-10: yeni UTC günü başladıysa oturum sayaçlarını sıfırla
                if state.get("_session_cat_date", "") != _today:
                    keys_to_delete.append(k)
        for k in keys_to_delete:
            del state[k]
        # O-10: günlük tarihi kaydet (sonraki save'de karşılaştırma için)
        state["_session_cat_date"] = _today
        if keys_to_delete:
            bot_logger.debug(
                "[JournalismState] Cleaned %d stale keys (story_pub/session_cat/routine/tier).",
                len(keys_to_delete),
            )
        cfg.atomic_json_write(JOURNALISM_STATE_FILE, state)
    except Exception as e:
        bot_logger.error(f"Error saving {JOURNALISM_STATE_FILE}: {e}")


def make_event_id(event: dict) -> str:
    """
    Returns a deduplication key for an event.

    HOT NEWS → SHORT windows: new developments must flow freely.
    ROUTINE NEWS → LONG windows: prevent spamming static reports.
    """
    raw_id = (
        event.get("id")
        or event.get("raw_data", {}).get("id", "unknown")
    )
    e_type = event.get("type", "UNKNOWN")

    # ── HOT NEWS — short windows ─────────────────────────────────
    if e_type == "LIVE_SPORTS_SHOCK":
        # Canlı maç: 2h pencere — aynı maçta 2 saatte bir yeni büyük hareket yayınlanabilir
        window = int(time.time()) // 7200
        return f"{raw_id}_LIVE_SHOCK_{window}"
    if e_type == "BREAKING":
        # Başlık D: 6h zaman penceresi — gerçek hareket yaşanırsa tekrar BREAKING olabilir
        # Katman 1 (market_states.json) 15pp bypass ile koordineli çalışır
        window = int(time.time()) // (6 * 3600)
        return f"{raw_id}_BREAKING_{window}"
    if e_type in ("MARKET_SHOCK", "VOLUME_SURGE", "THRESHOLD_CROSS"):
        # 15pp BYPASS: If the move is >= 15%, it bypasses the window to ensure critical updates flow.
        change = abs(float(event.get("change", 0)))
        if e_type == "MARKET_SHOCK" and change >= 0.15:
            price_block = int(float(event.get("new_price", 0)) * 100) // 15
            return f"{raw_id}_{e_type}_BYPASS_{price_block}"
            
        # Dynamic Cooldown Window (Tier 1 / High Vol = 1h, General = 3h)
        cat_slug = event.get("category", "general").lower()
        is_tier_1 = cat_slug in cfg.TIER_1_CATEGORIES
        is_high_vol = float(event.get("volume24h", 0)) >= 500_000
        cooldown_h = 1.0 if (is_tier_1 or is_high_vol) else 3.0

        window = int(time.time()) // (cooldown_h * 3600)
        return f"{raw_id}_{e_type}_{window}"
    if e_type == "WHALE_ALERT":
        # 4h window — aynı market için 4 saatte bir yeni whale alert yayınlanabilir
        window = int(time.time()) // (4 * 3600)
        return f"{raw_id}_WHALE_ALERT_{window}"
    if e_type in ("MARKET_PULSE", "CATEGORY_ROUNDUP"):
        # Heartbeats (PULSE/ROUNDUP) are repeatable every 24h
        window = int(time.time()) // (24 * 3600)
        return f"{raw_id}_{e_type}_{window}"
    if e_type == "RESOLUTION":
        # O-4: Deterministik sabit ID — bir market yalnızca bir kez çözüme kavuşur (W-6 fix)
        return f"{raw_id}_RESOLUTION"
    if e_type == "NEW_LISTING":
        return f"{raw_id}_NEW_LISTING"
    if e_type == "EXPIRING_SOON":
        window = int(time.time()) // 3600
        return f"{raw_id}_EXPIRING_{window}"
    if e_type == "MOMENTUM_SHIFT":
        window = int(time.time()) // 7200
        return f"{raw_id}_MOMENTUM_{window}"
    if e_type == "MULTI_MARKET_CORRELATION":
        window = int(time.time()) // 14400
        return f"{raw_id}_CORRELATION_{window}"
    return f"{raw_id}_{e_type}_{time.strftime('%Y%j%H')}"


def run_job(loop_index: int | None = None):
    """
    Executes one cycle of fetching and reporting.
    FIX-10: Transatlantik/US_evening bracket'larında, kota izin veriyorsa
    2. bir Tier A sinyali yayınlanabilir (nw_score >= 55 koşulu).
    Diğer bracket'larda hedef: 1 yüksek değerli post.

    Returns: status + publish_lane:
      success + primary | continuity | (legacy: success without publish_lane)
      no_news + skip
      no_connection / publish_error unchanged
    """
    bot_logger.info("Cycle started...")

    if not is_connected():
        bot_logger.error("No internet connection. Skipping this cycle.")
        return {"status": "no_connection"}

    try:
        if getattr(cfg, "X_PUBLISH_RISK_ENABLED", True):
            from x_bot import _load_credentials as _x_load_creds
            from x_publish_risk import process_reply_queue

            _xc = _x_load_creds()
            if _xc:
                _dr = process_reply_queue(_xc)
                if sum(_dr.values()) > 0:
                    bot_logger.info("[XReplyQueue] drain summary=%s", _dr)
    except Exception as _xrq:
        bot_logger.debug("X reply queue drain: %s", _xrq)

    log_timezone_publish_window(loop_index)

    # ── 1. Collect all events ─────────────────────────────────────
    # T1 fix: API tamamen down → cached son başarılı döngü verisi fallback.
    # Yeni sinyal üretilmez ama bot 30+ dakika tamamen sessiz kalmaz.
    _FETCH_CACHE_FILE = "fetch_cache_last_good.json"
    _fetch_from_cache = False
    events = []
    try:
        _fresh = fetch_polymarket_intelligence()
        if _fresh:
            events.extend(_fresh)
            # Başarılı fetch → cache'i güncelle (sadece temel alanlar, boyut kısıtı)
            try:
                _cache_snapshot = [
                    {k: v for k, v in e.items() if k not in ("raw_data", "_semantic_pipeline_input")}
                    for e in _fresh[:40]
                ]
                cfg.atomic_json_write(_FETCH_CACHE_FILE, {
                    "ts": time.time(), "events": _cache_snapshot
                })
            except Exception:
                pass
    except Exception as e:
        bot_logger.critical(
            "[T1-Fallback] fetch_polymarket_intelligence FAILED: %s — trying cache", e
        )
        try:
            _cache = cfg.safe_json_load(_FETCH_CACHE_FILE, default=dict)
            _cache_age_min = (time.time() - float(_cache.get("ts", 0))) / 60
            if _cache.get("events") and _cache_age_min < 90:
                events.extend(_cache["events"])
                _fetch_from_cache = True
                bot_logger.warning(
                    "[T1-Fallback] Using cached events (%d) from %.0f min ago — NO new signals",
                    len(events), _cache_age_min,
                )
            else:
                bot_logger.critical(
                    "[T1-Fallback] Cache too old (%.0f min) or empty — bot is BLIND", _cache_age_min
                )
        except Exception as _ce:
            bot_logger.critical("[T1-Fallback] Cache load also failed: %s", _ce)

    # Engagement modülü için global cache güncelle
    global _last_fetched_events
    if events:
        _last_fetched_events = events

    if not events:
        bot_logger.info("No events returned from any fetcher.")
        log_market_fetch_summary([], filtered_markets_count=0)
        try:
            from editorial_continuity_coverage import increment_no_publish_streak

            _js = load_journalism_state()
            increment_no_publish_streak(_js)
            save_journalism_state(_js)
        except Exception as _np_err:
            bot_logger.debug(f"[ContinuityEngine] streak: {_np_err}")
        return {"status": "no_news", "publish_lane": "skip"}

    # ── 1a. Domain narrowing — defensive gate (same rules as fetcher) ─────
    _n_before_domain = len(events)
    events = [e for e in events if domain_signal_allowed(e)[0]]
    _domain_def_drop = _n_before_domain - len(events)
    if _domain_def_drop > 0:
        bot_logger.info("[DomainNarrowing] main_defensive_dropped=%s", _domain_def_drop)
    try:
        if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
            log_publish_debug(
                {
                    "stage": "market_fetch",
                    "event_id": None,
                    "domain_defensive_dropped_count": int(_domain_def_drop),
                    "markets_after_domain_defensive": len(events),
                }
            )
    except Exception:
        pass
    if not events:
        bot_logger.info("No events after domain defensive gate.")
        log_market_fetch_summary([], filtered_markets_count=0)
        return {"status": "no_news", "publish_lane": "skip"}

    # ── 1a2. Semantic safety layer (fetch → semantic → editorial → publish) ──
    try:
        from semantic_layer_adapter import attach_semantic_layer_to_events

        attach_semantic_layer_to_events(events)
    except Exception as _sem_e:
        bot_logger.warning("[SemanticLayer] batch attach skipped: %s", _sem_e)

    # ── 1b. Newsworthiness Score (Başlık 4) ──────────────────────
    # Her event için bileşik haber değeri skoru hesaplanır ve mevcut
    # score'a eklenir. Rekabet: en yüksek skor yayınlanır.
    try:
        from polymarket_fetcher import _load_state as _load_mkt_states, _save_state as _save_mkt_states
        _mkt_states = _load_mkt_states()
    except Exception as _mkt_load_err:
        _mkt_states = {}
        _save_mkt_states = None
        # O-8: Sessiz geçme yerine görünür kritik uyarı (W-9 fix)
        # Layer 1 dedup (market_states.json 6h cooldown) artık devre dışı.
        bot_logger.critical(
            "[MktStates] Import failed — Layer 1 dedup DEGRADED: %s", _mkt_load_err
        )
    # Trending keywords'ü NW scoring öncesinde çek — trend_match ağırlığı (%10) aktive olsun
    _nw_trending = get_trending_keywords()

    # ── Performance feedback: periyodik metrik toplama ────────────
    global _signal_weights
    _perf_counter["cycles"] += 1
    if _perf_counter["cycles"] >= PERF_COLLECT_EVERY_N:
        _perf_counter["cycles"] = 0
        try:
            _signal_weights = collect_performance()
            bot_logger.info("[Perf] Performance collection cycle complete.")
        except Exception as _pe:
            bot_logger.warning(f"[Perf] Collection failed (non-critical): {_pe}")

    # ── NW score (feedback-aware) ─────────────────────────────────
    for _ev in events:
        _ns = nw_calculate_score(
            _ev,
            market_states=_mkt_states,
            trending_keywords=_nw_trending,
            signal_weights=_signal_weights,
        )
        _ev["score"] = _ev.get("score", 0) + _ns
        _ev["nw_score"] = _ns

    # ── 2. Weekend Sports Boost ───────────────────────────────────
    # Applied BEFORE topic boost so the 1.5x multiplier acts on NW score only.
    # Topic boost (+20 flat) is added next — order matters for clean sıralama.
    today = cfg.now().weekday()
    is_weekend = today in (5, 6)

    if is_weekend:
        for event in events:
            cat = (event.get("category") or "").lower()
            if cat == "sports":
                old_score = event.get("score", 0)
                event["score"] = old_score * 1.5
                bot_logger.debug(f"Weekend boost: Sports score {old_score:.1f} → {event['score']:.1f}")

    # ── Topic relevance boost ─────────────────────────────────────
    # Globally relevant subjects (trump, fed, bitcoin...) get a flat +20 lift.
    # Applied after sports boost so boost is additive, not multiplicative.
    _utc_hour = cfg.now().hour
    # US peak: 12:00–02:00 UTC (ET sabah + akşam). Gece yarısını geçtiği için 2 koşul:
    _is_us_peak = (_utc_hour >= cfg.US_PEAK_START_UTC or _utc_hour < cfg.US_PEAK_END_UTC)
    # EU peak: 05:00–17:00 UTC (CET sabah-öğleden sonra). Gece yarısı geçmiyor:
    _is_eu_peak = (cfg.EU_PEAK_START_UTC <= _utc_hour < cfg.EU_PEAK_END_UTC)

    for _ev in events:
        _title_desc = " ".join([
            (_ev.get("market") or ""),
            (_ev.get("description") or ""),
        ]).lower()

        # FIX-12: Kademeli alaka boost — vol_24h'a göre (küçük market büyük rakibi bastırmasın)
        if any(kw in _title_desc for kw in cfg.ALWAYS_RELEVANT_TOPICS):
            _topic_vol = float(_ev.get("volume24h") or 0)
            _topic_boost = cfg.TOPIC_RELEVANCE_SCORE_BOOST   # varsayılan +20
            for _vol_threshold, _boost_val in sorted(cfg.TOPIC_RELEVANCE_SCORE_TIERS.items(), reverse=True):
                if _topic_vol >= _vol_threshold:
                    _topic_boost = _boost_val
                    break
            _ev["score"] = _ev.get("score", 0) + _topic_boost

        # FIX-5: Dinamik trending keyword boost (+10, statik listeden daha hafif)
        # Google Trends'den gelen anlık kelimelerle eşleşen marketler ekstra öne çıkar.
        # Statik ALWAYS_RELEVANT_TOPICS zaten +5/+12/+20 aldığı için burada +10 yeterli.
        if _nw_trending:
            for _dyn_kw in _nw_trending:
                if _dyn_kw.lower() in _title_desc:
                    _ev["score"] = _ev.get("score", 0) + 10.0
                    bot_logger.debug(
                        f"[DynTrend] +10 boost: '{_dyn_kw}' eşleşti '{_ev.get('market','')[:50]}'"
                    )
                    break  # Tek boost — çoklu eşleşme stacking'i önle

        # Narrative / policy / conflict prioritization (volume secondary to story salience)
        if getattr(cfg, "NARRATIVE_PRIORITY_ENABLED", True):
            _nkw = getattr(cfg, "NARRATIVE_PRIORITY_KEYWORDS", frozenset())
            _nboost = float(getattr(cfg, "NARRATIVE_PRIORITY_SCORE_BOOST", 14.0))
            if _nkw and any(k in _title_desc for k in _nkw):
                _ev["score"] = _ev.get("score", 0) + _nboost
                _ev["_narrative_priority_hit"] = True
                bot_logger.debug(
                    f"[NarrativePriority] +{_nboost} '{_ev.get('market','')[:50]}'"
                )

        # US peak boost — US saatlerinde US konuları ekstra öne çıkar
        if _is_us_peak and any(kw in _title_desc for kw in cfg.US_PEAK_TOPICS):
            _ev["score"] = _ev.get("score", 0) + cfg.US_PEAK_SCORE_BOOST

        # EU peak boost — EU saatlerinde Avrupa konuları ekstra öne çıkar
        if _is_eu_peak and any(kw in _title_desc for kw in cfg.EU_PEAK_TOPICS):
            _ev["score"] = _ev.get("score", 0) + cfg.EU_PEAK_SCORE_BOOST

        # ── Contrarian Signal Boost ───────────────────────────────────
        # Inflated consensus (yüksek prob / düşük hacim) veya underdog surge
        # (düşük prob / yüksek hacim) → rakip botların gözden kaçırdığı anomali.
        # +15 skor ile öne çıkar; tweet_controller'da cooldown yarıya inecek.
        _contrarian = detect_contrarian(_ev)
        if _contrarian:
            _ev["score"] = _ev.get("score", 0) + 15.0
            _ev["_contrarian"] = _contrarian  # cache for tweet_controller
            bot_logger.debug(
                f"[Contrarian] +15 boost: [{_contrarian['type']}] '{_ev.get('market', '')[:50]}'"
            )

    # ── 2b. Root editorial layers (bileşen bazlı; tek istisna tüm katmanı yutmaz) ─
    _story_state = load_story_state()
    _cat_w, _mkt_w = get_feedback_weights()
    apply_root_editorial_layers(events, _story_state, _cat_w, _mkt_w, archive_slice=None)

    # ── 2c. Editorial calibration (post-root, pre-tier): soft score nudges only ──
    j_state = load_journalism_state()
    try:
        from editorial_calibration import apply_editorial_calibration_batch

        apply_editorial_calibration_batch(
            events,
            j_state,
            cfg.safe_json_load(ARCHIVE_FILE, default=[]),
        )
        try:
            from editorial_coverage_engine import apply_coverage_layer_batch

            apply_coverage_layer_batch(events, j_state)
        except Exception as _cov_err:
            bot_logger.warning(f"[CoverageEngine] non-critical: {_cov_err}")
        try:
            from editorial_continuity_coverage import apply_continuity_coverage_batch

            apply_continuity_coverage_batch(events, j_state)
        except Exception as _cont_err:
            bot_logger.warning(f"[ContinuityEngine] non-critical: {_cont_err}")
        try:
            from editorial_insertion_layer import apply_editorial_insertion_layer

            apply_editorial_insertion_layer(events, j_state)
        except Exception as _ins_err:
            bot_logger.warning(f"[InsertionLayer] non-critical: {_ins_err}")
        cfg.atomic_json_write(JOURNALISM_STATE_FILE, j_state)
    except Exception as _cal_err:
        bot_logger.warning(f"[EditorialCalibration] non-critical: {_cal_err}")

    # ── 3. Cooldown: Breaking = exempt, Routine = market-based ──
    now_ts = time.time()

    # ── Market tekrar penaltısı (j_state + now_ts hazır olduktan sonra) ───
    # Aynı market_id son X saatte yayınlandıysa skora ağır penaltı.
    _MARKET_REPEAT_DECAY = {
        2 * 3600: -60,
        6 * 3600: -35,
        12 * 3600: -15,
    }
    _BREAKING_SIGNAL_TYPES_RP = {
        "MARKET_SHOCK", "WHALE_ALERT", "LIVE_SPORTS_SHOCK", "THRESHOLD_CROSS", "BREAKING",
    }
    for _ev in events:
        _ev_mid = str(_ev.get("id") or _ev.get("raw_data", {}).get("id", ""))
        if not _ev_mid:
            continue
        _last_pub = j_state.get(f"market_pub:{_ev_mid}", 0)
        if not _last_pub:
            continue
        _age = now_ts - _last_pub
        for _threshold, _penalty in sorted(_MARKET_REPEAT_DECAY.items()):
            if _age < _threshold:
                _ev_type = str(_ev.get("type", "")).upper()
                _final_penalty = _penalty // 2 if _ev_type in _BREAKING_SIGNAL_TYPES_RP else _penalty
                _ev["score"] = _ev.get("score", 0) + _final_penalty
                _ev["nw_score"] = _ev.get("nw_score", 0) + _final_penalty
                _ev["_market_repeat_penalty"] = _final_penalty
                bot_logger.debug(
                    "[RepeatPenalty] %s mid=%s age=%.0fmin penalty=%d",
                    _ev_type, _ev_mid, _age / 60, _final_penalty,
                )
                break

    for event in events:
        e_type = event.get("type", "UNKNOWN")

        if e_type in _BREAKING_TYPES:
            continue

        if e_type in _ROUTINE_TYPES:
            market_key = (event.get("market") or "")[:60].lower()
            last_ts = j_state.get(f"routine:{market_key}", 0)
            hours_since = (now_ts - last_ts) / 3600
            if hours_since < ROUTINE_COOLDOWN_HOURS:
                old_score = event.get("score", 0)
                event["score"] = old_score * 0.2
                bot_logger.debug(
                    f"Routine cooldown: {e_type} '{market_key[:40]}' "
                    f"Score {old_score:.1f} -> {event['score']:.1f}"
                )

    # ── 3b. Shape repetition penalty + monetization nudge (pre-tier) ─────
    apply_shape_fingerprint_penalty(events, j_state)
    apply_monetization_score_nudge(events)

    # ── 4. Categorize into Tiers & filter already-posted ───────────────────
    posted_ids = load_posted_events()

    tier_1a_candidates = []  # Tier A — Always publish (MARKET_SHOCK, WHALE_ALERT, etc.)
    tier_1b_candidates = []  # Tier B — Only if Tier A is empty (BREAKING, EXPIRING_SOON, etc.)
    tier_2_candidates  = []  # MARKET_PULSE (Heartbeat)
    tier_3_candidates  = []  # CATEGORY_ROUNDUP (Guarantor)

    for event in events:
        eid = make_event_id(event)
        if eid in posted_ids:
            continue

        _ok_mkt, _mkt_reason = passes_editorial_marketability(event)
        if not _ok_mkt:
            try:
                if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
                    log_publish_debug(
                        {
                            "stage": "candidate_eligibility",
                            "event_id": str(eid),
                            "candidate_id": str(eid),
                            "title": str(event.get("market") or "")[:500],
                            "category": str(event.get("category") or ""),
                            "story_type": event.get("type", "UNKNOWN"),
                            "score": float(event.get("score", 0) or 0),
                            "nw_score": float(event.get("nw_score", 0) or 0),
                            "editorial_marketability_pass": False,
                            "marketability_reason": _mkt_reason,
                        }
                    )
            except Exception:
                pass
            continue

        e_type = event.get("type", "UNKNOWN")

        # EF-5: Candidate audit log — sıfır çıktı veren sinyal tiplerini izle
        _audit_types = getattr(cfg, "CANDIDATE_DEBUG_TYPES", set())
        if e_type in _audit_types:
            bot_logger.debug(
                f"[CandidateAudit] {e_type} market='{(event.get('market',''))[:50]}' "
                f"score={event.get('score',0):.1f} vol={float(event.get('volume24h',0)):,.0f}"
            )

        pool, tr_log = assign_publish_pool(event, e_type)
        event["tier_routing_log"] = tr_log
        if pool == "tier_2":
            tier_2_candidates.append((event, eid))
        elif pool == "tier_3":
            tier_3_candidates.append((event, eid))
        elif pool == "tier_1a":
            tier_1a_candidates.append((event, eid))
        else:
            tier_1b_candidates.append((event, eid))

    _posted_filtered = sum(1 for e in events if make_event_id(e) in posted_ids)
    log_market_fetch_summary(events, filtered_markets_count=_posted_filtered)
    log_tier_pool_snapshot(
        len(tier_1a_candidates),
        len(tier_1b_candidates),
        len(tier_2_candidates),
        len(tier_3_candidates),
        _posted_filtered,
    )
    try:
        if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
            log_publish_debug(
                {
                    "stage": "candidate_pools",
                    "event_id": None,
                    "shape_penalty_applied_count": sum(
                        1 for e in events if e.get("_shape_penalty_applied")
                    ),
                }
            )
    except Exception:
        pass

    # ── 5. Trending keywords (NW scoring'de zaten çekildi, yeniden kullan) ─
    trending_keywords = _nw_trending

    # ── 6. Hierarchy Execution ─────────────────────────────────────
    # FIX-10: Transatlantik/US_evening bracket'larında, kota uygunsa
    # Tier A'dan 2. bir yayın yapılabilir (nw_score >= 55).

    # PHASE 1a: Tier A — Always-publish signals (sorted by NW score)
    tier_1a_candidates.sort(key=lambda x: x[0].get("score", 0), reverse=True)

    # PHASE 1b: Tier B — Only-if-A-empty signals (sorted by NW score)
    tier_1b_candidates.sort(key=lambda x: x[0].get("score", 0), reverse=True)

    # PHASE 2: Tier 2 - Market Pulse (Sorted by Category Recency)
    # We pick the category that hasn't been pulsed for the longest time
    def _pulse_recency(item):
        ev, _ = item
        cat_slug = (ev.get("cat_slug") or ev.get("category", "general")).lower()
        return j_state.get(f"last_pulse:{cat_slug}", 0)
    tier_2_candidates.sort(key=_pulse_recency)

    # PHASE 3: Tier 3 - Category Roundup (Already prioritized in fetcher)
    # No extra sort needed, usually 0 or 1 candidate.

    # FIX-10: Peak saatte Tier A için dual publish kotası
    # transatlantic (6/h) veya us_evening (4/h) → son 1 saatte yayın sayısı
    # bracket_limit - 1 altındaysa 2. Tier A yayınına izin verilir.
    _current_bracket  = get_time_bracket()
    _bracket_limits   = {
        "transatlantic": cfg.MAX_POSTS_TRANSATLANTIC,
        "eu_morning":    cfg.MAX_POSTS_EU_MORNING,
        "us_evening":    cfg.MAX_POSTS_US_EVENING,
        "global_night":  cfg.MAX_POSTS_GLOBAL_NIGHT,
    }
    _bracket_limit    = _bracket_limits.get(_current_bracket, cfg.MAX_POSTS_PER_HOUR)
    _posts_last_hour  = tweet_controller._count_posts_last_hour()
    _dual_publish_ok  = (
        _current_bracket in ("transatlantic", "us_evening")
        and _posts_last_hour < (_bracket_limit - 1)
    )
    _tier_a_published = 0   # Bu döngüde Tier A'dan yapılan yayın sayısı

    # Tier B only runs when Tier A produces no publishable post
    all_pools = [
        ("Tier-A (Öncelikli)",  tier_1a_candidates),
        ("Tier-B (İkincil)",    tier_1b_candidates),
        ("Tier-2 (Pulse)",      tier_2_candidates),
        ("Tier-3 (Roundup)",    tier_3_candidates),
    ]

    # ── Lane-based cycle decision log (PRIMARY → CONTINUITY → SKIP) ──────────
    _cycle_decision = {
        "primary_candidate_count": int(sum(len(x[1]) for x in all_pools)),
        "continuity_candidate_count": 0,
        "primary_selected": False,
        "continuity_attempted": False,
        "final_publish_lane": "skip",  # primary | continuity | skip
        "final_decision_reason": None,
        "primary_candidate_id": None,
        "primary_block_reason": None,
        "continuity_candidate_id": None,
        "continuity_story_id": None,
        "continuity_topic": None,
        "continuity_selection_reason": None,
        "continuity_block_reason": None,
        "continuity_quota_state": None,
        "continuity_topic_cooldown_state": None,
        "continuity_trigger": None,
        "empty_cycle_agenda_attempted": False,
        "empty_cycle_agenda_selected_id": None,
    }

    # Observability: suppression reason frequency by lane (this cycle)
    _primary_block_counts: dict[str, int] = {}
    _continuity_block_counts: dict[str, int] = {}

    def _log_cycle_publish_decision() -> None:
        try:
            from editorial_contracts import json_safe as _json_safe
            bot_logger.info(
                "[CyclePublishDecision] %s",
                json.dumps(_json_safe(_cycle_decision), ensure_ascii=False),
            )
        except Exception:
            pass

    def is_continuity_publish_eligible(event: dict) -> tuple[bool, str]:
        """Dedicated continuity eligibility (separate from primary)."""
        e_type = (event.get("type") or "").upper()
        if e_type == "CATEGORY_ROUNDUP":
            return False, "roundup_not_continuity"
        poly = event.get("_poly_native") or {}
        mt = (poly.get("move_type") or event.get("move_type") or "").lower()
        if mt == "noise":
            return False, "noise"
        tq = float(poly.get("title_quality") or event.get("title_quality") or 0.5)
        if tq < 0.38:
            return False, "low_title_quality"
        vol = float(event.get("volume24h") or 0.0)
        min_vol = 5_000 if e_type == "NEW_LISTING" else 15_000
        if vol < min_vol:
            return False, "low_volume"
        # Marketability: moderate movement OR authority bucket OR trending match
        ch_pp = abs(float(event.get("change") or 0.0)) * 100.0
        auth = ((event.get("decision_log") or {}).get("coverage_bucket") or "").lower()
        if ch_pp < 2.0 and auth in ("", "low"):
            if not match_trending_to_event(event, trending_keywords):
                return False, "not_marketable"
        return True, "ok"


    def _attempt_publish(
        event,
        event_id,
        pool_name,
        *,
        continuity_lane: bool = False,
        empty_cycle_agenda_lane: bool = False,
    ) -> str:
        # _dual_publish_ok O-6'da yeniden atanır; nonlocal yoksa Python bunu yerel sayar ve
        # ilk okumada UnboundLocalError: cannot access local variable '_dual_publish_ok'...
        nonlocal posted_ids, _tier_a_published, j_state, _mkt_states, _dual_publish_ok
        # O-5: now_ts closure'dan değil, her çağrıda taze yakalanıyor (W-3 / T-3 fix).
        # Uzun API çağrılarından sonra proximity dedup stale timestamp okumasın.
        now_ts = time.time()  # noqa: F841 — story_dedup/proximity_dedup bu yerel değeri kullanır
        for _nk in (
            "_narrative_volume_override_candidate",
            "_narrative_exception_score",
            "_narrative_exception_detail",
        ):
            event.pop(_nk, None)
        if continuity_lane:
            event.setdefault('_continuity_lane', True)
        if empty_cycle_agenda_lane:
            event.setdefault("_empty_cycle_agenda_lane", True)
        e_type = event.get("type", "UNKNOWN")

        # Wrap suppression logger to collect block reasons without editing every return path.
        # Use module-level impl alias — inner `def log_candidate_suppressed` must not shadow
        # the imported name on the RHS (UnboundLocalError).
        _orig_log_candidate_suppressed = _pdv_log_candidate_suppressed_impl

        def log_candidate_suppressed(event_id, suppressed_reason: str, **extra):  # type: ignore
            try:
                r = str(suppressed_reason or "")
                if r:
                    if continuity_lane:
                        _continuity_block_counts[r] = _continuity_block_counts.get(r, 0) + 1
                    else:
                        _primary_block_counts[r] = _primary_block_counts.get(r, 0) + 1
            except Exception:
                pass
            return _orig_log_candidate_suppressed(event_id, suppressed_reason, **extra)

        log_candidate_eligibility(event_id, event, story_type=e_type)
        # Consecutive Roundup Guard: don't post Tier 3 if the previous post was also Tier 3.
        if e_type == "CATEGORY_ROUNDUP" and j_state.get("_last_published_type") == "CATEGORY_ROUNDUP":
            bot_logger.info("Consecutive Roundup Guard: skipping Tier 3 to maintain heartbeat variety.")
            log_candidate_suppressed(event_id, "consecutive_roundup_guard")
            return "skip"
        
        # ── Global night (02–06 UTC): restricted publish, not hard-close ─────
        _bypass_gn = empty_cycle_agenda_lane and getattr(
            cfg, "GUARANTEED_CYCLE_BYPASS_GLOBAL_NIGHT", True
        )
        _bracket_now = get_time_bracket()
        if _bracket_now == "global_night" and not _bypass_gn:
            _gn_allowed, _gn_block, _gn_allow = allow_global_night_publish(event)
            log_global_night_publish_eligibility(
                event_id,
                editorial_bracket=_bracket_now,
                allowed=_gn_allowed,
                block_reason=_gn_block,
                allow_reason=_gn_allow,
                logger=bot_logger,
            )
            if not _gn_allowed:
                log_candidate_suppressed(
                    event_id,
                    "global_night_restricted",
                    reason=_gn_block,
                )
                return "skip"

        # ── Category Rotation Guard ──────────────────────────────────────────
        # Aynı kategoriden ard arda 2 post engellensin.
        # Muafiyetler: LIVE_SPORTS_SHOCK, hafta sonu sporu, crypto, popüler market, yüksek skor
        _ev_cat    = (event.get("category") or "").lower()
        _last_cat  = j_state.get("_last_published_category", "")
        _ev_score  = event.get("score", 0)
        _ev_title  = (event.get("market") or "").lower()
        _is_popular_rot = any(kw in _ev_title for kw in cfg.ALWAYS_RELEVANT_TOPICS)
        _rot_exempt = (
            e_type == "LIVE_SPORTS_SHOCK"
            or e_type == "MARKET_PULSE"     # PF-4: heartbeat sinyali rotation'dan muaf — kendi dedup'ı var
            or bool(event.get("_empty_cycle_agenda_lane"))
            or (is_weekend and _ev_cat == "sports")
            or _ev_cat == "crypto"
            or _is_popular_rot
            or _ev_score >= 55
        )
        if not _rot_exempt and _ev_cat and _ev_cat == _last_cat:
            bot_logger.info(
                f"[CategoryRotation] Skipping [{e_type}] '{event['market'][:50]}' "
                f"— same category '{_ev_cat}' as last post. Rotating."
            )
            log_candidate_suppressed(event_id, "category_rotation_guard", last_category=_last_cat)
            return "skip"

        # EF-2/PF-6: Session category cap — tek kategoriden maksimum yayın
        # Run log: Sports 7/16 (%44). Cap=4 ile Sports teorik max %25.
        # Tier A bypass: istisnai yüksek değerli sinyal (score >= 70 veya WHALE_ALERT)
        _session_cap = getattr(cfg, "SESSION_CATEGORY_CAP", 4)
        _sess_cat_count = j_state.get(f"session_cat_count:{_ev_cat}", 0)
        _cap_exempt = (
            e_type in ("WHALE_ALERT", "LIVE_SPORTS_SHOCK", "BREAKING")
            or _ev_score >= 70
            or (
                bool(event.get("_empty_cycle_agenda_lane"))
                and getattr(cfg, "EMPTY_CYCLE_AGENDA_BYPASS_SESSION_CAP", False)
            )
        )
        if not _cap_exempt and _ev_cat and _sess_cat_count >= _session_cap:
            bot_logger.info(
                f"[CategoryCap] Skipping [{e_type}] '{event['market'][:50]}' "
                f"— category '{_ev_cat}' cap reached ({_sess_cat_count}/{_session_cap})."
            )
            log_candidate_suppressed(event_id, "session_category_cap",
                                     category=_ev_cat, count=_sess_cat_count, cap=_session_cap)
            return "skip"

        # ── Story-level dedup (EF-1) ───────────────────────────────
        # Aynı story (kategori + anahtar kelime) 2 saat içinde tekrar yayınlanmasın.
        # Run log: EPL Winner 09:36 + 10:42 (farklı sinyal tipi), BTC 13:55 + 14:42 (farklı market ID).
        # Muafiyetler: LIVE_SPORTS_SHOCK (gerçek zamanlı), WHALE_ALERT (para hareketi her zaman yeni).
        # WHALE_ALERT: para hareketi her zaman yeni — story dedup'tan muaf (W-5 fix)
        _bypass_story_dedup = empty_cycle_agenda_lane and getattr(
            cfg, "GUARANTEED_CYCLE_BYPASS_STORY_DEDUP", True
        )
        _story_exempt_types = {"LIVE_SPORTS_SHOCK", "WHALE_ALERT"}
        if not _bypass_story_dedup and e_type not in _story_exempt_types:
            _story_title_words = set(
                w for w in _re.sub(r'[^\w\s]', '', (event.get("market") or "").lower()).split()
                if len(w) >= 4 and w not in {
                    "will", "what", "when", "that", "this", "from", "with", "have", "been",
                    "does", "before", "after", "their", "which", "market", "price", "2026", "2027"
                }
            )
            _story_cat = _ev_cat
            # Son 2 saatteki yayınlarda benzer story var mı?
            _story_window = 7200  # 2 saat
            _story_match = False
            for _sk, _sv in list(j_state.items()):
                if not _sk.startswith("story_pub:"):
                    continue
                _sk_ts = float(_sv.get("ts", 0))
                if (now_ts - _sk_ts) > _story_window:
                    continue
                _prev_words = set(_sv.get("words", []))
                _prev_cat   = _sv.get("cat", "")
                # Aynı kategori + en az 2 ortak kelime → aynı story
                if _prev_cat == _story_cat and len(_story_title_words.intersection(_prev_words)) >= 2:
                    _story_match = True
                    bot_logger.info(
                        f"[StoryDedup] Skipping [{e_type}] '{event['market'][:50]}' "
                        f"— same story published {round((now_ts - _sk_ts)/60)}min ago."
                    )
                    log_candidate_suppressed(event_id, "story_level_dedup",
                                             minutes_since=round((now_ts - _sk_ts)/60))
                    break
            if _story_match:
                return "skip"

        # ── Market-level proximity dedup (Problem 4 fix) ──────────
        # Aynı market_id son N saat içinde yayınlandıysa tekrar yayınlama.
        # PF-3: Tier A sinyalleri (WHALE_ALERT, MARKET_SHOCK) için 2 saatlik pencere.
        # Run log: EPL Winner 09:36 → 10:42 (66dk), 1h pencereden geçti.
        _market_id = str(event.get("id") or event.get("raw_data", {}).get("id", ""))
        _bypass_prox = empty_cycle_agenda_lane and getattr(
            cfg, "GUARANTEED_CYCLE_BYPASS_PROXIMITY_DEDUP", True
        )
        if _market_id and not _bypass_prox:
            _last_pub = j_state.get(f"market_pub:{_market_id}", 0)
            # Sinyal tipine göre kademeli per-market cooldown:
            # WHALE_ALERT / MARKET_SHOCK / LIVE_SPORTS_SHOCK → 2 saat (yüksek öncelik, gerçek haber)
            # BREAKING / THRESHOLD_CROSS / VOLUME_SURGE → 3 saat
            # MARKET_PULSE / diğerleri → 4 saat (heartbeat sinyali, tekrar çok sık basılıyordu)
            if e_type in {"WHALE_ALERT", "MARKET_SHOCK", "LIVE_SPORTS_SHOCK"}:
                _prox_secs = 2 * 3600
            elif e_type in {"BREAKING", "THRESHOLD_CROSS", "VOLUME_SURGE"}:
                _prox_secs = 3 * 3600
            else:
                _prox_secs = 4 * 3600  # MARKET_PULSE, MOMENTUM_SHIFT, EXPIRING_SOON, vb.
            if (now_ts - _last_pub) < _prox_secs:
                bot_logger.info(
                    f"[ProximityDedup] Skipping [{e_type}] '{event['market'][:50]}' "
                    f"— same market published {round((now_ts - _last_pub) / 60)}min ago."
                )
                log_candidate_suppressed(
                    event_id,
                    "market_proximity_dedup",
                    minutes_since_publish=round((now_ts - _last_pub) / 60),
                )
                return "skip"

        # ── Absolute minimum volume gate ──────────────────────────
        # Güvenilir kaynak standardı: düşük volume = topluluk davranışı yok = haber değeri yok.
        # NEW_LISTING hariç (yeni marketlerin başlangıç hacmi doğal olarak düşüktür).
        # CATEGORY_ROUNDUP muaf (volume gereksinimi yok).
        # Optional lower gates when FORCE_DEBUG_PUBLISH is True (diagnostics only)
        if getattr(cfg, "FORCE_DEBUG_PUBLISH", False):
            _mv = getattr(cfg, "MIN_VOLUME", 0)
            _MIN_PUBLISH_VOL = _mv
            _MIN_PUBLISH_VOL_NEW = _mv
        elif empty_cycle_agenda_lane:
            _MIN_PUBLISH_VOL = int(getattr(cfg, "GUARANTEED_CYCLE_MIN_VOLUME_24H", 5_000))
            _MIN_PUBLISH_VOL_NEW = int(getattr(cfg, "GUARANTEED_CYCLE_MIN_VOLUME_24H", 5_000))
        else:
            # Primary lane stays strict; continuity lane may use a lower local gate
            _MIN_PUBLISH_VOL = 15_000 if continuity_lane else 25_000
            _MIN_PUBLISH_VOL_NEW = 5_000
        _vol24 = float(event.get("volume24h", 0))
        _effective_min = _MIN_PUBLISH_VOL_NEW if e_type == "NEW_LISTING" else _MIN_PUBLISH_VOL
        if e_type not in ("CATEGORY_ROUNDUP",) and _vol24 < _effective_min:
            _nev = getattr(cfg, "ENABLE_NARRATIVE_EXCEPTION", True)
            _min_n = int(getattr(cfg, "NARRATIVE_EXCEPTION_MIN_SCORE", 2))
            _allowed_dom = getattr(cfg, "NARRATIVE_EXCEPTION_ALLOWED_DOMAINS", frozenset())
            _cat_dom = (event.get("category") or "").lower()
            _ns, _nd = narrative_exception_score(event)
            _narrative_exception_eligible = (
                _nev
                and _cat_dom in _allowed_dom
                and _ns >= _min_n
            )
            if _narrative_exception_eligible:
                event["_narrative_volume_override_candidate"] = True
                event["_narrative_exception_score"] = _ns
                event["_narrative_exception_detail"] = _nd
                bot_logger.info(
                    "[NarrativeException] narrative_exception_candidate=true narrative_score=%s "
                    "volume_gate_failed=true volume24h=%s effective_min=%s category=%s "
                    "actor_hits=%s keyword_hits=%s — deferring; override only if strong main+reply+URL",
                    _ns,
                    round(_vol24),
                    _effective_min,
                    _cat_dom,
                    _nd.get("actor_hits"),
                    _nd.get("keyword_hits"),
                )
            else:
                bot_logger.info(
                    f"[VolumeGate] Skipping [{e_type}] '{event['market'][:50]}' "
                    f"— volume ${round(_vol24):,} below ${_effective_min:,} minimum."
                )
                log_candidate_suppressed(
                    event_id,
                    "volume_gate",
                    volume24h=round(_vol24),
                    effective_min=_effective_min,
                )
                return "skip"

        # ── MARKET_PULSE high-volume + Quality gate ──────
        # PF-1: pulse_gate $150k → $60k (US-Iran, Russia-Ukraine, Nobel artık geçer)
        # PF-2: quality_gate sinyal tipine göre — MARKET_PULSE için 35 (eskiden 65)
        if e_type == "MARKET_PULSE":
            if getattr(cfg, "FORCE_DEBUG_PUBLISH", False):
                _pulse_min = getattr(cfg, "PULSE_THRESHOLD", 0)
                _qh = getattr(cfg, "QUALITY_HURDLE", 10)
            elif empty_cycle_agenda_lane:
                _pulse_min = int(
                    getattr(cfg, "EMPTY_CYCLE_AGENDA_MARKET_PULSE_MIN_VOL", 45_000)
                )
                _qh = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_PULSE_QUALITY_GATE", 38.0))
            else:
                _pulse_min = cfg.MARKET_PULSE_MIN_VOLUME_PUBLISH   # PF-1: artık $60k
                # PF-2: sinyal-özel quality eşiği
                _quality_gates = getattr(cfg, "QUALITY_GATE_BY_TYPE", {})
                _qh = 50 if continuity_lane else _quality_gates.get(e_type, 65)
            if _pulse_min > 0 and _vol24 < _pulse_min:
                bot_logger.info(
                    f"[PulseGate] Skipping MARKET_PULSE '{event['market'][:50]}' "
                    f"— volume ${round(_vol24):,} below ${_pulse_min:,} pulse threshold."
                )
                log_candidate_suppressed(event_id, "pulse_volume_gate", volume24h=round(_vol24))
                return "skip"

            # Quality Hurdle: sinyal tipine göre eşik (PF-2)
            _score = event.get("nw_score", 0)
            if _score < _qh:
                bot_logger.info(
                    f"[QualityGate] Skipping {e_type} '{event['market'][:50]}' "
                    f"— news score {_score:.1f} below {_qh} quality hurdle."
                )
                log_candidate_suppressed(event_id, "pulse_quality_gate", nw_score=float(_score))
                return "skip"

            # Horizon gate: çok uzak vadeli marketler güncel haber değeri taşımaz
            # "Presidential Election Winner 2028" (730 gün) gibi içerikler engellenir.
            _hours_left = float(event.get("hours_left") or 0)
            _max_horizon_h = float(getattr(cfg, "MARKET_PULSE_MAX_HORIZON_HOURS", 60 * 24))
            _horizon_bypass = float(getattr(cfg, "MARKET_PULSE_HORIZON_BYPASS_SCORE", 55))
            if _hours_left > _max_horizon_h and _score < _horizon_bypass:
                bot_logger.info(
                    f"[HorizonGate] Skipping MARKET_PULSE '{event['market'][:50]}' "
                    f"— {int(_hours_left / 24)}d out, score={_score:.1f} "
                    f"(max_horizon={int(_max_horizon_h / 24)}d, bypass_score={_horizon_bypass})."
                )
                log_candidate_suppressed(
                    event_id, "pulse_horizon_gate",
                    days_out=int(_hours_left / 24),
                    nw_score=float(_score),
                )
                return "skip"

        # ── Tier frequency daily caps (UTC gün sıfırı) ────────────
        _today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        if e_type in _TIER_C_TYPES:
            _tier_c_today = j_state.get(f"daily_tier_c_{_today}", 0)
            if _tier_c_today >= _DAILY_TIER_C_MAX:
                bot_logger.info(
                    f"[TierCap] Tier-C daily limit reached ({_tier_c_today}/{_DAILY_TIER_C_MAX}). "
                    f"Skipping [{e_type}]."
                )
                log_candidate_suppressed(
                    event_id,
                    "tier_c_daily_cap",
                    tier_c_today=_tier_c_today,
                    cap=_DAILY_TIER_C_MAX,
                )
                return "skip"
        elif e_type in _TIER_B_LIMITED:
            _tier_b_today = j_state.get(f"daily_tier_b_{_today}", 0)
            if _tier_b_today >= _DAILY_TIER_B_MAX:
                bot_logger.info(
                    f"[TierCap] Tier-B daily limit reached ({_tier_b_today}/{_DAILY_TIER_B_MAX}). "
                    f"Skipping [{e_type}]."
                )
                log_candidate_suppressed(
                    event_id,
                    "tier_b_daily_cap",
                    tier_b_today=_tier_b_today,
                    cap=_DAILY_TIER_B_MAX,
                )
                return "skip"

        # ── Input Validation Gate ──────────────────────────────────
        _iv_ok, _iv_reason = _validate_event_input(event)
        if not _iv_ok:
            bot_logger.warning(f"[InputValidator] Skipping [{e_type}]: {_iv_reason}")
            log_candidate_suppressed(event_id, "input_validation", detail=str(_iv_reason))
            return "skip"

        bot_logger.info(f"Processing candidate: [{e_type}] {event['market'][:80]}")

        matched_trending = match_trending_to_event(event, trending_keywords)

        # ── Content Strategy — category, structure, style selection ──────────
        # Run BEFORE editorial_analyze so strategy_category can bias hook selection (D2).
        # Selects time-of-day category (QUICK_PULSE, SENTIMENT_NARRATIVE, etc.)
        # and output structure (single sentence, stat-led, question-end, …).
        # Directive is injected into editorial_context and flows into AI prompt.
        _strategy_ctx      = None
        _strategy_cat_val  = None   # ContentCategory.value string for D2
        try:
            _strategy_ctx     = select_strategy(
                event,
                all_events=events,
                signal_type=e_type,          # D1: signal natural category bias
            )
            _strategy_cat_val = _strategy_ctx.category.value if _strategy_ctx else None
        except Exception as _se:
            bot_logger.warning(f"[Strategy] Selection failed (non-critical): {_se}")

        editorial_context = editorial_analyze(
            event,
            all_events=events,
            strategy_category=_strategy_cat_val,   # D2: hook-strategy bridge
        )
        if continuity_lane:
            editorial_context["_continuity_lane"] = True

        _poly_ctx = event.get("_poly_native")
        if _poly_ctx:
            editorial_context["_poly_native"] = _poly_ctx

        try:
            event["editorial_policy_log"] = build_editorial_policy_log(event, editorial_context)
        except Exception as _pol_e:
            bot_logger.warning(f"[Policy] build failed (non-critical): {_pol_e}")

        if _strategy_ctx is not None:
            try:
                _strategy_ctx, _enf = enforce_strategy_context(
                    _strategy_ctx, event, editorial_context
                )
                event["strategy_enforced"] = _enf.get("enforced", False)
                event["strategy_conflict_reason"] = _enf.get("conflict_reason")
            except Exception as _enf_e:
                bot_logger.warning(f"[StrategyEnforcement] {_enf_e}")

        # Attach strategy directive and ctx to editorial_context for downstream use
        if _strategy_ctx is not None:
            try:
                editorial_context["_strategy_directive"] = build_strategy_directive(_strategy_ctx)
                editorial_context["_strategy_ctx"]       = _strategy_ctx
                editorial_context["editorial_routing_mode"] = _strategy_ctx.editorial_routing_mode
                editorial_context["event_risk_detected"] = _strategy_ctx.event_risk_detected
                editorial_context["routing_reason"] = _strategy_ctx.routing_reason
            except Exception as _sd_err:
                bot_logger.warning(f"[Strategy] Directive build failed (non-critical): {_sd_err}")

        # Editorial tier → tweet_controller'a aktar (Editorial-Aware Cooldown için)
        event["_editorial_tier"] = editorial_context.get("news_tier", {}).get("tier", "TIER_4")

        try:
            _pool_key = (event.get("tier_routing_log") or {}).get("output_pool", "")
            _strat_contract = build_editorial_strategy_contract(
                event,
                editorial_context,
                strategy_ctx=_strategy_ctx,
                routed_pool=_pool_key,
            )
            event["editorial_strategy_contract"] = _strat_contract
            merge_strategy_alignment_warning(
                event,
                detect_strategy_misalignment(_strat_contract),
            )
        except Exception as _sce:
            bot_logger.warning(f"[StrategyContract] non-critical: {_sce}")

        try:
            event["score_lineage"] = build_score_lineage(event)
        except Exception as _sl_e:
            bot_logger.debug(f"[ScoreLineage] {_sl_e}")

        try:
            if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
                _interp = editorial_context.get("_interpretation")
                if _interp:
                    log_publish_debug(
                        {
                            "stage": "candidate_generation",
                            "event_id": str(event_id),
                            "interpretation_summary": (
                                _interp.get("interpretation_summary")
                                if isinstance(_interp, dict)
                                else None
                            ),
                            "domain_directive_injected": bool(
                                editorial_context.get("domain_editorial_directive")
                            ),
                        }
                    )
        except Exception:
            pass

        # ── Temporal contrast: read previously published probability ──
        # Enables oracle contrast framing: "was X%, now Y%" in S2.
        # Reads from market_states (set at publish time below).
        _lpp_mid = str(event.get("id") or event.get("raw_data", {}).get("id", ""))
        _last_posted_prob = None
        if _lpp_mid and _mkt_states is not None:
            _last_posted_prob = _mkt_states.get(_lpp_mid, {}).get("last_posted_prob")

        # ── Narrative Continuity Block ───────────────────────────────────────
        # Aynı market için follow_up / ongoing_watch: gerçek delta yoksa hold.
        # LIVE_SPORTS_SHOCK ve _BREAKING_TYPES muaf — canlı haber akışı kesilmez.
        _narrative_stage = editorial_context.get("narrative", {}).get("stage", "first_mention")
        if (
            not empty_cycle_agenda_lane
            and _narrative_stage in ("follow_up", "ongoing_watch")
            and e_type not in _BREAKING_TYPES
        ):
            _change_pp = abs(float(event.get("change") or 0)) * 100
            _vol24     = float(event.get("volume24h") or 0)
            _prev_vol  = float(event.get("prev_vol24") or 0)
            _vol_ratio = (_vol24 / _prev_vol) if _prev_vol > 0 else 0
            _has_delta = (_change_pp >= 5.0) or (_vol_ratio >= 1.4)
            if not _has_delta:
                bot_logger.info(
                    f"[NarrativeContinuity] HOLD [{e_type}] '{event['market'][:50]}' "
                    f"— {_narrative_stage}, change={_change_pp:.1f}pp, vol_ratio={_vol_ratio:.2f} "
                    f"(need ≥5pp or ≥40% vol increase)"
                )
                log_candidate_suppressed(
                    event_id,
                    "narrative_continuity_no_delta",
                    narrative_stage=_narrative_stage,
                    change_pp=round(_change_pp, 2),
                    vol_ratio=round(_vol_ratio, 3),
                )
                return "skip"

        # ── Dış kaynak zenginleştirme (GDELT + Fear&Greed + CoinGecko) ───
        try:
            enrich_event_context(event)
        except Exception as _enrich_err:
            bot_logger.debug("[Intelligence] Zenginleştirme hatası: %s", _enrich_err)

        # ── Narrative chain lookup ────────────────────────────────────────
        # Find previous published tweet for this market (last 48h) so AI
        # can frame the new post as a continuation, not a repeat.
        _nc_market_id = str(event.get("id") or event.get("raw_data", {}).get("id", ""))
        _previous_coverage = lookup_previous_coverage(_nc_market_id) if _nc_market_id else None

        if (event.get("editorial_insertion") or {}).get("active"):
            editorial_context["_macro_insertion"] = event.get("editorial_insertion")

        _el_text = None
        _el_res = None
        try:
            _el_res = build_editorial_output(event, editorial_context)
            if _el_res is not None:
                _el_text = _el_res.primary_text
                event["_editorial_framing"] = _el_res.framing
                event["_editorial_perspective"] = _el_res.perspective
                bot_logger.info(
                    f"[EditorialLanguage] mode={_el_res.output_mode} "
                    f"frame={_el_res.framing} score={_el_res.best_score:.2f}"
                )
        except Exception as _el_ex:
            # Hard realization contract: do not fall back to template/AI if
            # editorial realization fails validation.
            try:
                from editorial_decision_engine import RealizationFailure

                if isinstance(_el_ex, RealizationFailure):
                    bot_logger.warning(f"[EditorialRealization] invalid_output_failure: {_el_ex}")
                    log_candidate_suppressed(
                        event_id,
                        "invalid_output_failure",
                        detail=str(_el_ex)[:240],
                    )
                    attach_event_trace(
                        event,
                        build_publish_trace(
                            signal_type=e_type,
                            event_id=str(event_id),
                            outcome=OUTCOME_LOW_QUALITY,
                            reason="invalid_output_failure",
                        ),
                    )
                    return "skip"
            except Exception:
                pass
            bot_logger.debug(f"[EditorialLanguage] skipped: {_el_ex}")

        news_cast, _regen_main_meta = generate_with_regeneration_loop(
            event,
            trending_keywords=matched_trending,
            editorial_context=editorial_context,
            last_posted_prob=_last_posted_prob,
            previous_coverage=_previous_coverage,
            editorial_language_text=_el_text,
        )
        event["_editorial_regen_meta"] = _regen_main_meta
        try:
            bot_logger.info(
                "[EditorialRegen] attempts=%s pass=%s reasons=%s",
                _regen_main_meta.get("editorial_attempt_count"),
                _regen_main_meta.get("final_editorial_quality_pass"),
                _regen_main_meta.get("editorial_regen_reason"),
            )
        except Exception:
            pass

        if not news_cast:
            if event.get("_narrative_volume_override_candidate"):
                bot_logger.info(
                    "[NarrativeException] narrative_score=%s volume_gate_failed=true "
                    "editorial_override_allowed=false override_reason=main_regen_failed",
                    event.get("_narrative_exception_score"),
                )
            bot_logger.warning(
                "Cast generation returned empty after regeneration loop. Trying next candidate."
            )
            log_candidate_suppressed(
                event_id,
                "empty_news_cast_or_regen_failed",
                detail=str(_regen_main_meta.get("editorial_regen_reason"))[:300],
            )
            log_candidate_generation(
                event_id,
                pool_name=pool_name,
                candidate_count=len(candidates),
                el_res=_el_res,
                fallback_used=_el_res is None,
            )
            attach_event_trace(
                event,
                build_publish_trace(
                    signal_type=e_type,
                    event_id=str(event_id),
                    outcome=OUTCOME_LOW_QUALITY,
                    reason="empty_news_cast",
                ),
            )
            return "skip"

        _sc_dict = event.get("editorial_strategy_contract")
        if not isinstance(_sc_dict, dict):
            _sc_dict = {}
        _copy_contract_obj = build_copy_contract(event, _sc_dict)
        news_cast, _staged_log = run_staged_copy_pipeline(
            news_cast,
            event,
            editorial_context,
            _sc_dict,
            event.get("editorial_policy_log"),
            _copy_contract_obj,
            role="main",
        )
        event["copy_pipeline_log"] = _staged_log
        event["copy_contract_log"] = _staged_log.get("repair_log") or {}

        log_candidate_generation(
            event_id,
            pool_name=pool_name,
            candidate_count=len(candidates),
            el_res=_el_res,
            fallback_used=_el_res is None,
        )

        # ── Publish ───────────────────────────────────────────────
        event["_editorial_cooldown_mult"] = editorial_cooldown_multiplier(event)
        # Evaluate with tweet_controller BEFORE posting anywhere (blocks duplicate/bad content)
        evaluation = tweet_controller.evaluate(news_cast, context=event)
        action = evaluation.get("action")
        bot_logger.info(
            f"Controller: {action} — "
            + ", ".join(evaluation.get("reasoning_summary", []))
        )
        _rsum = evaluation.get("reasoning_summary") or []
        _dup_ctrl = any(
            "semantic dedup" in str(x).lower() or "duplicate" in str(x).lower()
            for x in _rsum
        )

        if action == "HOLD":
            bot_logger.info(f"Controller HOLD on [{e_type}] '{event['market'][:50]}'")
            log_guard_evaluation(
                event_id,
                controller_action=action,
                controller_duplicate_detected=_dup_ctrl,
                publish_guard_status=None,
                publish_guard_reject=None,
            )
            log_candidate_suppressed(
                event_id,
                "tweet_controller_hold",
                reasoning_summary=_rsum,
            )
            log_final_decision(
                event_id,
                title=str(event.get("market") or "")[:500],
                category=str(event.get("category") or ""),
                candidate_score=float(event.get("score", 0) or 0),
                nw_score=float(event.get("nw_score", 0) or 0),
                controller_action=action,
                publish_guard_status=None,
                guard_result=None,
                published=False,
                suppression_reason="tweet_controller_hold",
            )
            attach_event_trace(
                event,
                build_publish_trace(
                    signal_type=e_type,
                    event_id=str(event_id),
                    outcome=OUTCOME_HELD,
                    reason="tweet_controller_hold",
                ),
            )
            archive_news(event_id, news_cast, status="skipped_hold")
            return "skip"

        if action in ("REWRITE", "POST"):
            news_cast = evaluation.get("final_text", news_cast)

        event["publish_guard_result"] = evaluate_publish_guard_structured(
            news_cast,
            copy_repair_applied=(event.get("copy_contract_log") or {}).get("final_status")
            == "repaired",
        )
        _pgr = event["publish_guard_result"]
        _rg_hard = bool(_pgr.get("style_guard_reject"))
        log_guard_evaluation(
            event_id,
            controller_action=action,
            controller_duplicate_detected=_dup_ctrl,
            publish_guard_status=str(_pgr.get("status", "")),
            publish_guard_reject=_rg_hard,
        )

        audit_final_text(
            news_cast,
            "pre_publish_main_post",
            logger=bot_logger,
        )

        # Resolve market URL (multi-step — thread contract)
        source_url, _url_resolution_source = resolve_market_source_url(event, news_cast)
        event["_url_resolution_source"] = _url_resolution_source
        _body_preflight, _u_pref = _strip_url(news_cast)
        _preflight_reply_prose: str | None = None
        _preflight_reply_meta: dict = {}
        _reply_url_only = bool(getattr(cfg, "REPLY_THREAD_URL_ONLY", True))
        if not source_url:
            if event.get("_narrative_volume_override_candidate"):
                bot_logger.info(
                    "[NarrativeException] narrative_exception_candidate=true narrative_score=%s "
                    "volume_gate_failed=true editorial_override_allowed=false "
                    "override_reason=url_resolution_failed url_resolution_source=%s",
                    event.get("_narrative_exception_score"),
                    _url_resolution_source,
                )
            bot_logger.warning(
                "[Publish] url_unresolved — aborting publish (thread contract). source=%s",
                _url_resolution_source,
            )
            archive_news(event_id, news_cast, status="skipped_hold")
            log_candidate_suppressed(
                event_id,
                "url_resolution_failed",
                detail=_url_resolution_source,
            )
            attach_event_trace(
                event,
                build_publish_trace(
                    signal_type=e_type,
                    event_id=str(event_id),
                    outcome=OUTCOME_LOW_QUALITY,
                    reason="url_resolution_failed",
                ),
            )
            return "skip"

        if _reply_url_only:
            _preflight_reply_meta = {
                "reply_mode": "url_only",
                "reply_quality_pass": True,
                "reply_attempt_count": 0,
                "reply_regen_reason": [],
            }
            _preflight_reply_prose = source_url.strip()
        else:
            _preflight_reply_prose, _preflight_reply_meta = generate_reply_with_regeneration_loop(
                event,
                _body_preflight,
                source_url,
            )
            if _preflight_reply_prose and getattr(cfg, "READER_COMFORT_ENABLED", True):
                try:
                    from reader_comfort_style import apply_reader_comfort

                    _preflight_reply_prose = apply_reader_comfort(_preflight_reply_prose)
                except Exception as _rc_r:
                    bot_logger.debug("[ReaderComfort] reply skipped: %s", _rc_r)
            if _preflight_reply_prose and getattr(cfg, "PUBLISH_TEXT_CONTRACT_ENABLED", True):
                try:
                    from publish_text_contract import apply_publish_text_contract

                    _preflight_reply_prose, _ = apply_publish_text_contract(
                        _preflight_reply_prose, event, mode="reply"
                    )
                except Exception as _ptc_r:
                    bot_logger.debug("[PublishTextContract] reply skipped: %s", _ptc_r)
        event["_reply_regen_meta"] = _preflight_reply_meta
        try:
            bot_logger.info(
                "[EditorialObs] main_regen_attempt_count=%s reply_regen_attempt_count=%s "
                "url_resolution_source=%s reply_preflight_failed=%s "
                "meaning_type_used=%s accepted_structure=%s "
                "validation_failure_reason=%s",
                (event.get("_editorial_regen_meta") or {}).get("editorial_attempt_count"),
                _preflight_reply_meta.get("reply_attempt_count"),
                _url_resolution_source,
                not bool(_preflight_reply_prose) and not _reply_url_only,
                (event.get("_editorial_regen_meta") or {}).get("meaning_type_used"),
                (event.get("_editorial_regen_meta") or {}).get("accepted_structure"),
                str(_preflight_reply_meta.get("reply_regen_reason"))[:200],
            )
        except Exception:
            pass
        try:
            bot_logger.info(
                "[ReplyRegen] attempts=%s pass=%s reasons=%s",
                _preflight_reply_meta.get("reply_attempt_count"),
                _preflight_reply_meta.get("reply_quality_pass"),
                _preflight_reply_meta.get("reply_regen_reason"),
            )
        except Exception:
            pass
        if not _reply_url_only and not _preflight_reply_prose:
            if event.get("_narrative_volume_override_candidate"):
                bot_logger.info(
                    "[NarrativeException] narrative_exception_candidate=true narrative_score=%s "
                    "volume_gate_failed=true editorial_override_allowed=false "
                    "override_reason=reply_preflight_failed",
                    event.get("_narrative_exception_score"),
                )
            bot_logger.warning(
                "[Publish] Strong reply prose unavailable after regeneration — "
                "aborting main publish (thread contract)."
            )
            archive_news(event_id, news_cast, status="skipped_hold")
            log_candidate_suppressed(
                event_id,
                "reply_regen_preflight_failed",
                detail=str(_preflight_reply_meta.get("reply_regen_reason"))[:400],
            )
            attach_event_trace(
                event,
                build_publish_trace(
                    signal_type=e_type,
                    event_id=str(event_id),
                    outcome=OUTCOME_LOW_QUALITY,
                    reason="reply_regen_preflight_failed",
                ),
            )
            return "skip"

        _oem_dbg = event.get("_publish_debug_outcome_emphasis")
        _oe_applied = None
        if isinstance(_oem_dbg, dict):
            _oe_applied = bool(_oem_dbg.get("applied"))
        log_publish_attempt(
            event_id,
            len(news_cast or ""),
            dry_run=bool(getattr(cfg, "DRY_RUN", False)),
            title=str(event.get("market") or "")[:500],
            category=str(event.get("category") or ""),
            score=float(event.get("score", 0) or 0),
        )

        if event.get("_narrative_volume_override_candidate"):
            bot_logger.info(
                "[NarrativeException] editorial_override_allowed=true volume_gate_failed=true "
                "narrative_score=%s url_resolution_source=%s reply_contains_url=true "
                "override_reason=strong_main_and_reply_precheck "
                "final_publish_via=narrative_exception",
                event.get("_narrative_exception_score"),
                _url_resolution_source,
            )

        _pf_main = None
        _cluster_pf = None
        _body_pf = None
        wh_success: str | bool | None = False
        http_st = None

        if getattr(cfg, "X_PUBLISH_RISK_ENABLED", True):
            from x_publish_risk import (
                classify_403_cause,
                derive_cluster_id,
                load_state,
                main_post_body_for_preflight,
                record_403_event,
                record_successful_publish,
                run_preflight,
            )

            _body_pf = main_post_body_for_preflight(news_cast)
            _cluster_pf = derive_cluster_id(event)
            _pf_main = run_preflight(
                action_type="post",
                body_text=_body_pf or news_cast,
                cluster_id=_cluster_pf,
                target_author_id=None,
                target_tweet_id=None,
                state=load_state(),
            )
            if _pf_main.decision != "allow":
                bot_logger.warning(
                    "[Publish] X preflight blocked main post: %s",
                    _pf_main.skip_reason,
                )
                wh_success = False
                http_st = None
            else:
                wh_success, http_st = post_x_with_status(news_cast, context=event)
                if wh_success and _body_pf is not None:
                    record_successful_publish(
                        action_type="post",
                        body_text=_body_pf,
                        cluster_id=_cluster_pf,
                        target_author_id=None,
                        target_tweet_id=None,
                        queue_origin=None,
                    )
                elif not wh_success and http_st == 403:
                    record_403_event(
                        action_type="post",
                        target_author_id=None,
                        target_tweet_id=None,
                        cluster_id=_cluster_pf,
                        preflight=_pf_main,
                        likely_cause=classify_403_cause(_pf_main),
                    )
        else:
            wh_success = post_x(news_cast, context=event)
            http_st = None

        _supp_reason = None if wh_success else "post_failed"
        if (
            getattr(cfg, "X_PUBLISH_RISK_ENABLED", True)
            and _pf_main is not None
            and _pf_main.decision != "allow"
        ):
            _supp_reason = "x_preflight_skip"

        log_publish_result_main(
            event_id,
            success=bool(wh_success),
            wh_success=wh_success,
            note=None,
        )
        _pgr_log = dict(_pgr) if isinstance(_pgr, dict) else {}
        log_final_decision(
            event_id,
            title=str(event.get("market") or "")[:500],
            category=str(event.get("category") or ""),
            candidate_score=float(event.get("score", 0) or 0),
            nw_score=float(event.get("nw_score", 0) or 0),
            controller_action=action,
            publish_guard_status=str(_pgr.get("status", "")),
            guard_result=_pgr_log,
            published=bool(wh_success),
            suppression_reason=_supp_reason,
        )

        if wh_success is None:
            # T-4 fix: post_x() None dönüşü iki farklı nedenden kaynaklanabilir:
            #   a) tweet_controller HOLD (kalite/cooldown kararı) → "skipped_hold"
            #   b) Ağ hatası / API timeout / credential eksikliği → "publish_error"
            # İkisini aynı status kodu ile arşivlemek self_audit verisini kirletiyor.
            # post_x() credentials kontrolü None döndürmeden önce warning loguyor;
            # ağ/timeout hataları False döndürüyor — gerçekte None yalnızca HOLD oluyor.
            # Bunu yine de açık biçimde logla; yanlış sınıflandırma ihtimaline karşı
            # caller context'e bakarak ayrım yap.
            _hold_context = "tweet_controller_hold"  # default: controller kararı
            _post_x_hold_status = "skipped_hold"
            bot_logger.info(
                f"[PostX] None result on [{e_type}] '{event['market'][:50]}' "
                f"— interpreted as: {_hold_context}"
            )
            archive_news(event_id, news_cast, status=_post_x_hold_status)
            return "skip"

        if wh_success:
            posted_ids.add(event_id)
            save_posted_events(posted_ids)
            event["_reply_text"] = None
            event["_reply_tweet_id"] = None

            # Link→Reply: varsayılan — yalnızca Polymarket market URL’si (REPLY_THREAD_URL_ONLY).
            # Eski mod: reply metni + URL (REPLY_THREAD_URL_ONLY=false).
            # wh_success str ise direkt API'den tweet_id döndü
            if source_url and isinstance(wh_success, str) and _preflight_reply_prose:
                _reply_mode = str(
                    (_preflight_reply_meta or {}).get("reply_mode") or "editorial_regen"
                )
                event["_reply_thread_mode"] = _reply_mode
                if _reply_url_only:
                    _reply_body = source_url.strip()
                else:
                    _reply_body = f"{_preflight_reply_prose}\n\n{source_url}"
                audit_final_text(_reply_body, "reply_thread_assembly", logger=bot_logger)
                if getattr(cfg, "X_PUBLISH_RISK_ENABLED", True):
                    from x_bot import _load_credentials as _x_load_creds_reply
                    from x_publish_risk import (
                        classify_403_cause,
                        derive_cluster_id as _derive_cid_reply,
                        ensure_self_author_id,
                        load_state,
                        record_403_event,
                        record_successful_publish,
                        run_preflight,
                    )

                    _rc_r = _x_load_creds_reply()
                    _self_uid = ensure_self_author_id(_rc_r)
                    _cid_r = (
                        _cluster_pf
                        if _cluster_pf is not None
                        else _derive_cid_reply(event)
                    )
                    _pf_r = run_preflight(
                        action_type="reply",
                        body_text=_reply_body,
                        cluster_id=_cid_r,
                        target_author_id=_self_uid,
                        target_tweet_id=str(wh_success),
                        state=load_state(),
                    )
                    if _pf_r.decision != "allow":
                        bot_logger.warning(
                            "[ReplyThread] X preflight blocked reply: %s",
                            _pf_r.skip_reason,
                        )
                        event["_reply_text"] = None
                        event["_reply_tweet_id"] = None
                    else:
                        _reply_res, _reply_st = post_reply_with_status(
                            wh_success, _reply_body
                        )
                        if isinstance(_reply_res, str):
                            record_successful_publish(
                                action_type="reply",
                                body_text=_reply_body,
                                cluster_id=_cid_r,
                                target_author_id=_self_uid,
                                target_tweet_id=str(wh_success),
                                queue_origin=None,
                            )
                            event["_reply_text"] = _reply_body
                            event["_reply_tweet_id"] = _reply_res
                        else:
                            if _reply_st == 403:
                                record_403_event(
                                    action_type="reply",
                                    target_author_id=_self_uid,
                                    target_tweet_id=str(wh_success),
                                    cluster_id=_cid_r,
                                    preflight=_pf_r,
                                    likely_cause=classify_403_cause(_pf_r),
                                )
                            bot_logger.warning(
                                "[ReplyThread] post_reply failed after main success; "
                                "reply_tweet_id unset mode=%s",
                                _reply_mode,
                            )
                            event["_reply_text"] = None
                            event["_reply_tweet_id"] = None
                else:
                    _reply_res = post_reply(wh_success, _reply_body)
                    if isinstance(_reply_res, str):
                        event["_reply_text"] = _reply_body
                        event["_reply_tweet_id"] = _reply_res
                    else:
                        bot_logger.warning(
                            "[ReplyThread] post_reply failed after main success; "
                            "reply_tweet_id unset mode=%s",
                            _reply_mode,
                        )
                        event["_reply_text"] = None
                        event["_reply_tweet_id"] = None

            try:
                log_final_text_pre_publish(
                    event_id,
                    news_cast,
                    outcome_emphasis_applied=_oe_applied,
                    continuity_applied=bool(event.get("continuity_editorial_sentence")),
                    reply_text=event.get("_reply_text"),
                    reply_tweet_id=(
                        str(event.get("_reply_tweet_id"))
                        if event.get("_reply_tweet_id")
                        else None
                    ),
                )
            except Exception as _ft_log_err:
                bot_logger.debug(f"[PublishDebug] final_text log: {_ft_log_err}")

            # Telegram: X ile eşzamanlı yayın (elçi ikinci kanala da ulaşır)
            try:
                post_telegram(news_cast, context=event)
            except Exception as _tg_err:
                bot_logger.warning(f"Telegram post failed (non-critical): {_tg_err}")

            # Record global last posted time, type, and category
            j_state["_last_published_ts"]       = time.time()
            j_state["_last_published_type"]     = e_type
            _pub_cat_key = (event.get("category") or "").lower()
            j_state["_last_published_category"] = _pub_cat_key

            if empty_cycle_agenda_lane:
                j_state["_last_empty_cycle_agenda_ts"] = time.time()
                _ag_sid = event.get("story_id") or event.get("canonical_story_id") or ""
                _ag_title = (event.get("market") or "")[:56].lower().strip()
                j_state["_last_empty_cycle_agenda_topic_key"] = (
                    f"{_pub_cat_key}|{_ag_sid}|{_ag_title}"
                )
                j_state["_last_empty_cycle_agenda_topic_ts"] = time.time()

            # EF-2/PF-6: Session category cap — oturum sayacını güncelle
            _sess_cap_key = f"session_cat_count:{_pub_cat_key}"
            j_state[_sess_cap_key] = j_state.get(_sess_cap_key, 0) + 1

            # Strategy rotation — record what was used for round-robin avoidance
            try:
                _pub_market_title = (event.get("market") or "")[:120]
                _pub_event_cat    = (event.get("category") or "").lower()
                _strat_ctx = editorial_context.get("_strategy_ctx")
                if _strat_ctx:
                    record_strategy_used(
                        _strat_ctx,
                        published_market=_pub_market_title,
                        published_category=_pub_event_cat,  # E3 semantic pivot
                    )
            except Exception as _sr_err:
                bot_logger.debug(f"[Strategy] Record failed (non-critical): {_sr_err}")

            # Market-level proximity dedup — record publish timestamp
            _pub_mid = str(event.get("id") or event.get("raw_data", {}).get("id", ""))
            if _pub_mid:
                j_state[f"market_pub:{_pub_mid}"] = time.time()

            # Repetition root-fix: rolling shape fingerprint ring
            _sfp = compute_market_shape_fingerprint(event)
            _ring = j_state.setdefault("_shape_fingerprint_ring", [])
            if not isinstance(_ring, list):
                _ring = []
            _ring.append(_sfp)
            _max_ring = int(getattr(cfg, "SHAPE_FINGERPRINT_RING_MAX", 24))
            j_state["_shape_fingerprint_ring"] = _ring[-_max_ring:]

            # EF-1: Story-level dedup — story fingerprint kaydet
            _pub_story_cat   = (event.get("category") or "").lower()
            _pub_story_title = (event.get("market") or "").lower()
            _pub_story_words = list(set(
                w for w in _re.sub(r'[^\w\s]', '', _pub_story_title).split()
                if len(w) >= 4 and w not in {
                    "will", "what", "when", "that", "this", "from", "with", "have", "been",
                    "does", "before", "after", "their", "which", "market", "price", "2026", "2027"
                }
            ))
            if _pub_story_words and _pub_story_cat:
                _story_key = f"story_pub:{_pub_mid or _pub_story_cat}:{int(time.time())}"
                j_state[_story_key] = {
                    "ts":    time.time(),
                    "cat":   _pub_story_cat,
                    "words": _pub_story_words[:15],  # max 15 kelime sakla
                    "type":  e_type,
                }

            # UPDATE MARKET_STATES FOR LAYER 1 COORDINATION
            m_id = str(event.get("id") or event.get("raw_data", {}).get("id", ""))
            if m_id and _mkt_states is not None and _save_mkt_states:
                if m_id not in _mkt_states:
                    _mkt_states[m_id] = {}
                _mkt_states[m_id]["last_posted_ts"] = time.time()
                # Store published probability for temporal contrast on next signal
                _pub_price = event.get("curr_price") or event.get("new_price")
                if _pub_price is not None:
                    _mkt_states[m_id]["last_posted_prob"] = float(_pub_price)
                _save_mkt_states(_mkt_states)

            # Special variety tracking for Routine News
            if e_type in _ROUTINE_TYPES:
                market_key = (event.get("market") or "")[:60].lower()
                j_state[f"routine:{market_key}"] = time.time()

            # Special variety tracking for Pulse (Tier 2)
            if e_type == "MARKET_PULSE":
                cat_slug = (event.get("cat_slug") or event.get("category", "general")).lower()
                j_state[f"last_pulse:{cat_slug}"] = time.time()

            # Tier frequency daily counter increment
            _today_key = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
            if e_type in _TIER_C_TYPES:
                j_state[f"daily_tier_c_{_today_key}"] = j_state.get(f"daily_tier_c_{_today_key}", 0) + 1
            elif e_type in _TIER_B_LIMITED:
                j_state[f"daily_tier_b_{_today_key}"] = j_state.get(f"daily_tier_b_{_today_key}", 0) + 1

            try:
                from editorial_coverage_engine import record_coverage_publish
                from editorial_continuity_coverage import (
                    record_continuity_publish,
                    reset_no_publish_streak,
                )
                from editorial_insertion_layer import record_insertion_publish
                from insertion_guardrail_layer import record_publish_for_insertion_eval

                record_coverage_publish(j_state, event)
                reset_no_publish_streak(j_state)
                record_continuity_publish(j_state, event)
                record_publish_for_insertion_eval(
                    j_state,
                    insertion=bool(
                        (event.get("editorial_insertion") or {}).get("active")
                    ),
                    continuity=bool(
                        (event.get("continuity_coverage") or {}).get("eligible")
                        and event.get("continuity_eligible")
                    ),
                )
                record_insertion_publish(j_state, event)
            except Exception as _cov_pub_err:
                bot_logger.debug(f"[CoverageEngine] publish_record: {_cov_pub_err}")

            save_journalism_state(j_state)

            cat = event.get("category", "")
            emoji = event.get("cat_emoji", "")
            _strat_cat  = _strategy_ctx.category.value  if _strategy_ctx else None
            _strat_str  = _strategy_ctx.structure.value if _strategy_ctx else None
            _strat_mode = _strategy_ctx.prompt_mode     if _strategy_ctx else None
            _arc_mid = str(event.get("id") or event.get("raw_data", {}).get("id", ""))
            _fb_attr = build_feedback_attribution(
                event,
                editorial_context,
                event.get("copy_contract_log"),
            )
            event["feedback_attribution"] = _fb_attr
            try:
                from editorial_contracts import json_safe as _json_safe_cc

                _ccov = event.get("continuity_coverage") or {}
                event["continuity_archive_snapshot"] = _json_safe_cc(
                    {
                        "continuity_eligible": event.get("continuity_eligible"),
                        "continuity_state": event.get("continuity_state"),
                        "continuity_role_hint": event.get("continuity_role_hint"),
                        "continuity_reason": event.get("continuity_reason"),
                        "continuity_boost": _ccov.get("boost"),
                        "weak_trend_score": _ccov.get("weak_trend_score"),
                        "no_publish_streak": _ccov.get("no_publish_streak"),
                        "continuity_weight_bucket": _fb_attr.get(
                            "continuity_weight_bucket"
                        ),
                        "continuity_feedback_flag": _fb_attr.get(
                            "continuity_feedback_flag"
                        ),
                        "coverage_kind": _fb_attr.get("coverage_kind"),
                    }
                )
            except Exception:
                event["continuity_archive_snapshot"] = None
            try:
                from editorial_contracts import json_safe as _json_safe_ins

                _insd = event.get("editorial_insertion") or {}
                event["insertion_archive_snapshot"] = _json_safe_ins(
                    {
                        "editorial_insertion": _insd,
                        "insertion_flag": bool(_insd.get("active")),
                        "insertion_reason": _insd.get("reason"),
                        "insertion_domain": _insd.get("domain"),
                        "insertion_boost": _insd.get("boost"),
                        "insertion_role": _insd.get("role"),
                        "insertion_feedback_flag": _fb_attr.get(
                            "insertion_feedback_flag"
                        ),
                        "insertion_guardrail_state": event.get("insertion_guardrail"),
                        "insertion_budget_state": event.get("insertion_budget_state"),
                        "insertion_eval_snapshot": event.get("insertion_eval_snapshot"),
                    }
                )
            except Exception:
                event["insertion_archive_snapshot"] = None
            try:
                record_publish_for_drift(
                    j_state,
                    category=(event.get("category") or "").lower(),
                    strategy_category=_strat_cat,
                    copy_repaired=(event.get("copy_contract_log") or {}).get("final_status")
                    == "repaired",
                    bridge=bool((event.get("_poly_native") or {}).get("bridge_market_ids")),
                    authority_bucket=(event.get("decision_log") or {}).get("coverage_bucket"),
                )
                maybe_emit_drift_report(j_state, bot_logger, every_n=12)
            except Exception as _dr_e:
                bot_logger.debug(f"[Drift] {_dr_e}")
            attach_event_trace(
                event,
                build_publish_trace(
                    signal_type=e_type,
                    event_id=str(event_id),
                    outcome=OUTCOME_PUBLISHED,
                    reason="x_post_ok",
                ),
            )
            _pipe_rec = build_pipeline_record(
                event,
                strategy_contract=event.get("editorial_strategy_contract"),
                tier_routing_log=event.get("tier_routing_log"),
                copy_contract_log=event.get("copy_contract_log"),
                publish_guard_result=event.get("publish_guard_result"),
            )
            event["pipeline_record"] = _pipe_rec
            _quality_audit = None
            if getattr(cfg, "PUBLISH_QUALITY_AUDIT_ENABLED", True):
                try:
                    from publish_quality_audit import compute_publish_quality_audit

                    _quality_audit = compute_publish_quality_audit(event, news_cast)
                    _qsl = (_quality_audit or {}).get("summary_line") or ""
                    if _qsl:
                        bot_logger.info("[PublishAudit] %s", _qsl)
                except Exception as _qa_e:
                    bot_logger.debug("[PublishAudit] skipped: %s", _qa_e)

            archive_news(
                event_id, news_cast, status="published_x",
                tweet_id=wh_success if isinstance(wh_success, str) else None,
                reply_text=event.get("_reply_text"),
                reply_tweet_id=event.get("_reply_tweet_id"),
                signal_type=e_type,
                strategy_category=_strat_cat,
                strategy_structure=_strat_str,
                strategy_mode=_strat_mode,
                market_id=_arc_mid or None,   # FIX-11
                category=(event.get("category") or "").lower() or None,
                story_id=event.get("story_id"),
                decision_log=event.get("decision_log"),
                editorial_root_status=event.get("_editorial_root_status"),
                editorial_root_health=event.get("_editorial_root_health"),
                tier_routing_log=event.get("tier_routing_log"),
                pipeline_record=_pipe_rec,
                copy_contract_log=event.get("copy_contract_log"),
                editorial_strategy_contract=event.get("editorial_strategy_contract"),
                publish_guard_result=event.get("publish_guard_result"),
                feedback_attribution=_fb_attr,
                market_family_id=event.get("market_family_id"),
                routed_tier=(event.get("tier_routing_log") or {}).get("routed_tier_letter"),
                score_lineage=event.get("score_lineage"),
                copy_pipeline_log=event.get("copy_pipeline_log"),
                editorial_policy_log=event.get("editorial_policy_log"),
                strategy_enforced=event.get("strategy_enforced"),
                continuity_snapshot=event.get("continuity_archive_snapshot"),
                insertion_snapshot=event.get("insertion_archive_snapshot"),
                quality_audit=_quality_audit,
            )
            try:
                note_story_published(event.get("story_id"))
            except Exception:
                pass
            editorial_record(event, editorial_context)

            # ── Self-Audit trigger ─────────────────────────────────
            _audit_pub_count["n"] += 1
            if _audit_pub_count["n"] % _AUDIT_EVERY_N == 0:
                _run_self_audit()

            reply_info = " + reply URL" if (source_url and isinstance(wh_success, str)) else ""
            _ers = event.get("_editorial_root_status") or {}
            if _ers:
                bot_logger.info(
                    f"[EditorialRootStatus] publish overall={_ers.get('overall')} "
                    f"failed={','.join(_ers.get('failed_components') or []) or 'none'}"
                )
            bot_logger.info(
                f"Cycle complete. Published [{e_type}] {emoji} {cat} | "
                f"{event['market'][:60]} → [X]{reply_info}"
            )

            # FIX-10: Tier A dual publish — peak saatte 2. yayın izni
            # Tier A ise, peak bracket'taysak, kota uygunsa ve 2. aday nw_score >= 55 ise devam et
            if pool_name == "Tier-A (Öncelikli)":
                _tier_a_published += 1
                if _dual_publish_ok and _tier_a_published < 2:
                    # O-6: 1. Tier A yayını tamamlandı → _posts_last_hour'u tazele (W-4 fix).
                    # API çağrısı sırasında geçen süre göz ardı ediliyordu; kota tükenmiş olabilir.
                    _fresh_posts_last_hour = tweet_controller._count_posts_last_hour()
                    _dual_publish_ok = (
                        _current_bracket in ("transatlantic", "us_evening")
                        and _fresh_posts_last_hour < (_bracket_limit - 1)
                    )
                    # 2. adayın kalite eşiği: nw_score >= 55 (düşük kaliteli ikinci yayın önlenir)
                    _next_candidates = [
                        (ev, eid) for ev, eid in tier_1a_candidates
                        if eid not in posted_ids and ev.get("nw_score", 0) >= 55
                    ]
                    if _dual_publish_ok and _next_candidates:
                        bot_logger.info(
                            f"[DualPublish] Peak bracket '{_current_bracket}' — "
                            f"2. Tier A yayını için devam ediliyor (posts_last_hour={_fresh_posts_last_hour}, "
                            f"aday_sayısı={len(_next_candidates)})"
                        )
                        return "dual_continue"
                    else:
                        bot_logger.debug(
                            "[DualPublish] 2. aday yok veya kota doldu "
                            f"(posts={_fresh_posts_last_hour}, aday={len(_next_candidates)}) — tek yayınla yetiniliyor."
                        )

            return "published"

        else:
            bot_logger.warning("Failed to publish candidate. Continuing hierarchy...")
            return "skip"

    for pool_name, candidates in all_pools:
        if not candidates:
            continue

        # FIX-10: 1 Tier A yayınlandı ama dual publish limit doldu → alt tier'lara geçme
        # Tier A çalıştı ve 1 başarılı yayın yaptı ancak ikinci Tier A adayı bulunamadıysa
        # (döngü bitti ve Tier B'ye geçmek üzereyiz): Tier A yayını sayılır, success döner.
        if pool_name != "Tier-A (Öncelikli)" and _tier_a_published >= 1:
            bot_logger.info(
                f"[DualPublish] Tier A {_tier_a_published} yayın tamamladı. "
                f"Alt tier'lara ({pool_name}) geçilmiyor — döngü başarılı."
            )
            _cycle_decision.update(
                {
                    "primary_selected": True,
                    "final_publish_lane": "primary",
                    "final_decision_reason": "PRIMARY_PUBLISH",
                }
            )
            _log_cycle_publish_decision()
            return {
                "status": "success",
                "publish_lane": "primary",
                "decision_reason": "PRIMARY_PUBLISH",
                "primary_candidate_id": None,
                "continuity_candidate_id": None,
                "continuity_trigger": None,
            }

        bot_logger.info(f"Checking {pool_name} candidates ({len(candidates)})...")

        for event, event_id in candidates:
            _pub_res = _attempt_publish(event, event_id, pool_name, continuity_lane=False)
            if _pub_res == "published":
                _cycle_decision.update(
                    {
                        "primary_selected": True,
                        "final_publish_lane": "primary",
                        "final_decision_reason": "PRIMARY_PUBLISH",
                        "primary_candidate_id": str(event_id),
                    }
                )
                _log_cycle_publish_decision()
                return {
                    "status": "success",
                    "publish_lane": "primary",
                    "decision_reason": "PRIMARY_PUBLISH",
                    "primary_candidate_id": str(event_id),
                    "continuity_candidate_id": None,
                    "continuity_trigger": None,
                }
            if _pub_res == "dual_continue":
                continue

    # ── Garanti gündem şeridi (Google Trends + başlık/narrative/featured; her döngüde dene) ─
    # Birincil tier başarısız olunca — iç saatlik kota isteğe bağlı baypas (config).
    if (
        getattr(cfg, "EMPTY_CYCLE_AGENDA_ENABLED", True)
        and getattr(cfg, "GUARANTEED_CYCLE_PUBLISH_ENABLED", True)
        and not _cycle_decision.get("primary_selected")
    ):
        try:
            from empty_cycle_agenda import (
                empty_cycle_agenda_cooldown_ok,
                empty_cycle_agenda_quota_allows,
                select_empty_cycle_agenda_candidate,
            )

            _eca_ready = empty_cycle_agenda_quota_allows(
                tweet_controller
            ) and empty_cycle_agenda_cooldown_ok(j_state)
            if _eca_ready:
                _cycle_decision["empty_cycle_agenda_attempted"] = True
                _ag_sel = select_empty_cycle_agenda_candidate(
                    events,
                    posted_ids=posted_ids,
                    make_event_id=make_event_id,
                    j_state=j_state,
                    trending_keywords=trending_keywords,
                )
                if _ag_sel is not None:
                    _ev_a, _eid_a = _ag_sel
                    _cycle_decision["empty_cycle_agenda_selected_id"] = str(_eid_a)
                    bot_logger.info(
                        "[GuaranteedCycle] attempting publish id=%s",
                        str(_eid_a)[:120],
                    )
                    _pub_ag = _attempt_publish(
                        _ev_a,
                        _eid_a,
                        "GuaranteedCycle (trends+title)",
                        continuity_lane=False,
                        empty_cycle_agenda_lane=True,
                    )
                    if _pub_ag == "published":
                        _cycle_decision.update(
                            {
                                "primary_selected": True,
                                "final_publish_lane": "primary",
                                "final_decision_reason": "EMPTY_CYCLE_AGENDA_PUBLISH",
                                "primary_candidate_id": str(_eid_a),
                            }
                        )
                        _log_cycle_publish_decision()
                        return {
                            "status": "success",
                            "publish_lane": "primary",
                            "decision_reason": "EMPTY_CYCLE_AGENDA_PUBLISH",
                            "primary_candidate_id": str(_eid_a),
                            "continuity_candidate_id": None,
                            "continuity_trigger": None,
                        }
        except Exception as _eca_err:
            bot_logger.warning("[EmptyCycleAgenda] non-critical: %s", _eca_err)

    # ── Continuity publish lane (no primary publish this cycle) ────────────
    try:
        from continuity_publish_lane import (
            select_continuity_candidate,
            should_attempt_continuity,
        )
        from editorial_contracts import json_safe as _json_safe_cont

        _cont_ok, _cont_skip = should_attempt_continuity(
            j_state=j_state, tweet_controller=tweet_controller
        )
        _cont_sel = None
        if _cont_ok:
            _cont_sel = select_continuity_candidate(
                events,
                j_state=j_state,
                trending_keywords=trending_keywords,
                posted_ids=posted_ids,
                make_event_id=make_event_id,
                archive_path=ARCHIVE_FILE,
            )
        if _cont_ok and _cont_sel is not None:
            _ev_c, _eid_c, _creason, _ctopic = _cont_sel
            _cycle_decision.update(
                {
                    "continuity_candidate_count": 1,
                    "continuity_attempted": True,
                    "continuity_candidate_id": str(_eid_c),
                    "continuity_story_id": _ev_c.get("story_id"),
                    "continuity_topic": _ctopic,
                    "continuity_selection_reason": _creason,
                    "continuity_trigger": "no_primary_publish",
                }
            )

            _ok_cont, _why_cont = is_continuity_publish_eligible(_ev_c)
            if not _ok_cont:
                _cycle_decision.update(
                    {
                        "final_publish_lane": "skip",
                        "final_decision_reason": "SKIP_CONTINUITY_NOT_ELIGIBLE",
                        "continuity_block_reason": _why_cont,
                    }
                )
                _log_cycle_publish_decision()
                return {
                    "status": "skip",
                    "publish_lane": "skip",
                    "decision_reason": "SKIP_CONTINUITY_NOT_ELIGIBLE",
                    "primary_candidate_id": None,
                    "continuity_candidate_id": str(_eid_c),
                    "continuity_trigger": "no_primary_publish",
                }
            _ev_c["continuity_publish_meta"] = _json_safe_cont(
                {
                    "continuity_mode": True,
                    "continuity_trigger": "no_primary_publish",
                    "continuity_candidate_id": str(_eid_c)[:200],
                    "continuity_topic": _ctopic[:200],
                    "continuity_reason": _creason,
                }
            )
            bot_logger.info(
                "[ContinuityLane] %s",
                json.dumps(_ev_c["continuity_publish_meta"], ensure_ascii=False),
            )
            _cr = _attempt_publish(_ev_c, _eid_c, "Continuity", continuity_lane=True)
            if _cr == "published":
                j_state["_last_continuity_lane_ts"] = time.time()
                j_state["_last_continuity_topic_key"] = _ctopic
                j_state["_last_continuity_topic_ts"] = time.time()
                save_journalism_state(j_state)
                _cycle_decision.update(
                    {
                        "final_publish_lane": "continuity",
                        "final_decision_reason": "CONTINUITY_PUBLISH",
                    }
                )
                _log_cycle_publish_decision()
                return {
                    "status": "success",
                    "publish_lane": "continuity",
                    "decision_reason": "CONTINUITY_PUBLISH",
                    "primary_candidate_id": None,
                    "continuity_candidate_id": str(_eid_c),
                    "continuity_trigger": "no_primary_publish",
                }
            else:
                _cycle_decision.update(
                    {
                        "final_publish_lane": "skip",
                        "final_decision_reason": "SKIP_NO_MARKETABLE_CONTINUITY",
                        "continuity_block_reason": "continuity_publish_failed_or_held",
                    }
                )
                _log_cycle_publish_decision()
        elif not _cont_ok:
            _cycle_decision.update(
                {
                    "continuity_attempted": False,
                    "continuity_quota_state": _cont_skip,
                    "continuity_trigger": "no_primary_publish",
                }
            )
            if _cont_skip == "hourly_quota":
                _cycle_decision["final_decision_reason"] = "SKIP_QUOTA_BLOCKED"
            elif _cont_skip == "continuity_lane_cooldown":
                _cycle_decision["final_decision_reason"] = "SKIP_TOPIC_COOLDOWN"
            else:
                _cycle_decision["final_decision_reason"] = "SKIP_CONTINUITY_NOT_ELIGIBLE"
            _log_cycle_publish_decision()
            return {
                "status": "skip",
                "publish_lane": "skip",
                "decision_reason": str(_cycle_decision["final_decision_reason"]),
                "primary_candidate_id": None,
                "continuity_candidate_id": None,
                "continuity_trigger": "no_primary_publish",
            }
    except Exception as _cont_exc:
        bot_logger.warning("[ContinuityLane] non-critical: %s", _cont_exc)

    # Final explicit SKIP reason (lane-based)
    # If no primary publish occurred, attach the most common primary suppression reason.
    try:
        if not _cycle_decision.get("primary_selected") and _primary_block_counts:
            _top = max(_primary_block_counts.items(), key=lambda kv: kv[1])
            _cycle_decision["primary_block_reason"] = str(_top[0])
    except Exception:
        pass
    if _cycle_decision.get("primary_candidate_count", 0) <= 0:
        _cycle_decision["final_decision_reason"] = "SKIP_NO_PRIMARY_CANDIDATE"
    else:
        _cycle_decision["final_decision_reason"] = (
            _cycle_decision.get("final_decision_reason") or "SKIP_NO_MARKETABLE_CONTINUITY"
        )
    _log_cycle_publish_decision()
    bot_logger.info("No publish this cycle (lane decision).")
    try:
        from editorial_continuity_coverage import increment_no_publish_streak

        increment_no_publish_streak(j_state)
        save_journalism_state(j_state)
    except Exception as _np_err:
        bot_logger.debug(f"[ContinuityEngine] streak: {_np_err}")
    return {
        "status": "no_news",
        "publish_lane": "skip",
        "decision_reason": str(_cycle_decision.get("final_decision_reason") or "SKIP_NO_MARKETABLE_CONTINUITY"),
        "primary_candidate_id": None,
        "continuity_candidate_id": None,
        "continuity_trigger": "no_primary_publish",
    }



if __name__ == "__main__":
    # PID Lock to prevent duplicate processes
    _lock = ensure_single_instance()
    validate_api_keys()
    try:
        from ai_rewriter import log_polish_backends_health

        if getattr(cfg, "LOG_POLISH_BACKEND_HEALTH", True):
            log_polish_backends_health()
    except Exception as _ph_err:
        bot_logger.debug("Polish backend health log skipped: %s", _ph_err)
    bot_logger.info("==== Polymarket OSINT Bot Started ====")

    _health_counter["start"] = time.time()
    _send_health_ping("startup")

    cb_consecutive_errors = 0

    def _get_poll_interval() -> int:
        """Returns a polling interval based on UTC global activity windows."""
        n = cfg.now()
        hour = n.hour
        weekday = n.weekday()

        if weekday in (5, 6) and 12 <= hour < 23:
            lo, hi = cfg.POLL_WEEKEND_SPORTS
        elif 13 <= hour < 22:
            lo, hi = cfg.POLL_TRANSATLANTIC
        elif 6 <= hour < 13:
            lo, hi = cfg.POLL_EU_MORNING
        elif hour >= 22 or hour < 2:
            lo, hi = cfg.POLL_US_EVENING
        else:
            lo, hi = cfg.POLL_GLOBAL_NIGHT

        return random.randint(lo, hi)

    while True:
        try:
            _health_counter["cycles"] += 1
            log_loop_iteration(_health_counter["cycles"])

            if is_connected():
                result = run_job(loop_index=_health_counter["cycles"])
                status = result.get("status") if isinstance(result, dict) else "unknown"

                if status == "success":
                    _health_counter["published"] += 1

                if status == "publish_error":
                    cb_consecutive_errors += 1
                    _health_counter["errors"] += 1
                    if cb_consecutive_errors >= cfg.CB_OPEN_THRESHOLD:
                        backoff = min(
                            cfg.CB_BASE_BACKOFF * (2 ** (cb_consecutive_errors - cfg.CB_OPEN_THRESHOLD)),
                            cfg.CB_MAX_BACKOFF,
                        )
                        bot_logger.warning(
                            f"[Circuit Breaker OPEN] {cb_consecutive_errors} consecutive "
                            f"publish errors. Backing off {backoff // 60} min."
                        )
                        _send_health_ping("circuit_breaker")
                        time.sleep(backoff)
                        continue
                else:
                    if cb_consecutive_errors > 0:
                        bot_logger.info(
                            f"[Circuit Breaker CLOSED] Recovered after "
                            f"{cb_consecutive_errors} error(s). Normal cadence."
                        )
                    cb_consecutive_errors = 0
            else:
                bot_logger.warning("No internet connection. Skipping cycle.")

            # ── Engagement: REPLY — takip edilen hesaplara Polymarket context ──
            _eng_every = getattr(cfg, "ENGAGEMENT_EVERY_N_CYCLES", 5)
            if getattr(cfg, "ENGAGEMENT_ENABLED", False) and _health_counter["cycles"] % _eng_every == 0:
                try:
                    _eng_markets = _last_fetched_events if isinstance(_last_fetched_events, list) else []
                    _eng_result = run_engagement_cycle(_eng_markets)
                    if _eng_result.get("replied", 0) > 0:
                        bot_logger.info(
                            "[MainLoop] Engagement Reply: %d hesap kontrol, %d reply.",
                            _eng_result.get("checked", 0), _eng_result["replied"],
                        )
                except Exception as _eng_err:
                    bot_logger.warning("[MainLoop] Engagement Reply hatası: %s", _eng_err)

            # ── Engagement: LIKE — prediction market tweetleri beğen ──
            _like_every = getattr(cfg, "ENGAGEMENT_LIKE_EVERY_N_CYCLES", 3)
            if getattr(cfg, "ENGAGEMENT_ENABLED", False) and _health_counter["cycles"] % _like_every == 0:
                try:
                    _like_markets = _last_fetched_events if isinstance(_last_fetched_events, list) else []
                    _like_result = run_like_cycle(_like_markets)
                    if _like_result.get("liked", 0) > 0:
                        bot_logger.info(
                            "[MainLoop] Engagement Like: %d tweet tarandı, %d beğenildi.",
                            _like_result.get("checked", 0), _like_result["liked"],
                        )
                except Exception as _like_err:
                    bot_logger.warning("[MainLoop] Engagement Like hatası: %s", _like_err)

            # ── Engagement: FOLLOW — curated hesap listesini takip et ──
            _follow_every = getattr(cfg, "ENGAGEMENT_FOLLOW_EVERY_N_CYCLES", 15)
            if getattr(cfg, "ENGAGEMENT_ENABLED", False) and _health_counter["cycles"] % _follow_every == 0:
                try:
                    _follow_result = run_follow_cycle()
                    if _follow_result.get("followed", 0) > 0:
                        bot_logger.info(
                            "[MainLoop] Engagement Follow: %d hesap takip edildi.",
                            _follow_result["followed"],
                        )
                except Exception as _follow_err:
                    bot_logger.warning("[MainLoop] Engagement Follow hatası: %s", _follow_err)

            if _health_counter["cycles"] % HEALTH_INTERVAL_CYCLES == 0:
                _send_health_ping("periodic")

            poll_s = _get_poll_interval()
            h = cfg.now().hour
            if 13 <= h < 22:
                bracket_label = "transatlantic"
            elif 6 <= h < 13:
                bracket_label = "eu_morning"
            elif h >= 22 or h < 2:
                bracket_label = "us_evening"
            else:
                bracket_label = "night"
            bot_logger.info(f"Next cycle in {poll_s}s ({bracket_label})...")
            time.sleep(poll_s)

        except KeyboardInterrupt:
            bot_logger.info("Bot stopped by user.")
            _send_health_ping("shutdown")
            break
        except Exception as e:
            bot_logger.critical(f"UNEXPECTED SYSTEM CRASH: {e}")
            _health_counter["errors"] += 1
            _send_health_ping("crash")
            time.sleep(600)
