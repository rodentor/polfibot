"""
Continuity publish lane — secondary fallback when a cycle yields no primary publish.

Does not relax primary thresholds; selection uses already-fetched events + archive hints.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import config as cfg
from editorial_contracts import json_safe
from editorial_engine import (
    classify_news_tier,
    TIER_1_BREAKING,
    TIER_2_DEVELOPING,
    TIER_3_SIGNAL,
)
from logger_config import bot_logger
from trending_fetcher import match_trending_to_event


def load_last_published_hints(archive_path: str) -> dict[str, Any]:
    """Most recent published_x entry for story/family/topic continuation."""
    data = cfg.safe_json_load(archive_path, default=[])
    if not isinstance(data, list):
        return {}
    for entry in reversed(data[-120:]):
        if entry.get("status") != "published_x":
            continue
        return {
            "story_id": entry.get("story_id"),
            "market_id": entry.get("market_id"),
            "market_family_id": entry.get("market_family_id"),
            "category": (entry.get("category") or "").lower(),
            "timestamp": entry.get("timestamp"),
            "signal_type": entry.get("signal_type"),
        }
    return {}


def continuity_hourly_quota_allows(tweet_controller) -> bool:
    """Same hourly cap as TweetController.evaluate (bracket-aware)."""
    from editorial_engine import get_time_bracket

    bracket = get_time_bracket()
    limits = {
        "transatlantic": cfg.MAX_POSTS_TRANSATLANTIC,
        "eu_morning": cfg.MAX_POSTS_EU_MORNING,
        "us_evening": cfg.MAX_POSTS_US_EVENING,
        "global_night": cfg.MAX_POSTS_GLOBAL_NIGHT,
        "ap_morning": cfg.AP_MORNING_RATE_LIMIT,
    }
    lim = limits.get(bracket, cfg.MAX_POSTS_PER_HOUR)
    n = tweet_controller._count_posts_last_hour()
    return n < lim


def continuity_lane_cooldown_ok(j_state: dict, now_ts: float) -> bool:
    """Minimum spacing between continuity-only publishes (topic spam guard)."""
    gap = float(getattr(cfg, "CONTINUITY_MIN_HOURS_BETWEEN", 3.0)) * 3600.0
    last = float(j_state.get("_last_continuity_lane_ts") or 0)
    if last and (now_ts - last) < gap:
        return False
    return True


def _topic_key(ev: dict) -> str:
    sid = ev.get("story_id") or ev.get("canonical_story_id") or ""
    cat = (ev.get("category") or "").lower()
    title = (ev.get("market") or "")[:56].lower().strip()
    return f"{cat}|{sid}|{title}"


def _is_noise_blocked(ev: dict) -> bool:
    poly = ev.get("_poly_native") or {}
    mt = (poly.get("move_type") or ev.get("move_type") or "").lower()
    return mt == "noise"


def _has_authority_shift_or_topical(ev: dict, trending: list[str] | None) -> bool:
    nw = float(ev.get("nw_score") or 0)
    ch = abs(float(ev.get("change") or 0))
    dl = ev.get("decision_log") or {}
    bucket = (dl.get("coverage_bucket") or "").lower()
    moderate_auth = bucket in ("high", "medium", "elevated", "confirmed")
    if nw >= 42.0 or ch >= 0.03 or moderate_auth:
        return True
    if trending and match_trending_to_event(ev, trending):
        return True
    return False


def _cluster_or_trend_relevant(
    ev: dict,
    hints: dict[str, Any],
    trending: list[str] | None,
) -> bool:
    if trending and match_trending_to_event(ev, trending):
        return True
    sid = ev.get("story_id") or ev.get("canonical_story_id")
    if sid and hints.get("story_id") and sid == hints.get("story_id"):
        return True
    fid = ev.get("market_family_id")
    if fid and hints.get("market_family_id") and fid == hints.get("market_family_id"):
        return True
    cat = (ev.get("category") or "").lower()
    if cat and hints.get("category") and cat == hints.get("category"):
        return True
    return False


def _non_trivial_volume(ev: dict) -> bool:
    e_type = ev.get("type", "")
    v = float(ev.get("volume24h") or 0)
    if e_type == "NEW_LISTING":
        return v >= 5_000
    if e_type == "CATEGORY_ROUNDUP":
        return False
    return v >= 25_000


def _pulse_volume_publishable(ev: dict) -> bool:
    """main.py PulseGate ile aynı — continuity ölü MARKET_PULSE seçmesin."""
    if (ev.get("type") or "").upper() != "MARKET_PULSE":
        return True
    v = float(ev.get("volume24h") or 0)
    return v >= float(getattr(cfg, "MARKET_PULSE_MIN_VOLUME_PUBLISH", 60_000))


def _market_proximity_blocks(ev: dict, j_state: dict, now_ts: float) -> bool:
    """
    main.py ProximityDedup ile aynı pencere — continuity aynı marketi seçip
    burada tekrar düşmesin (ölü seçim önleme).
    """
    mid = str(ev.get("id") or (ev.get("raw_data") or {}).get("id", ""))
    if not mid:
        return False
    last = float(j_state.get(f"market_pub:{mid}", 0) or 0)
    if not last:
        return False
    e_type = (ev.get("type") or "").upper()
    tier_a = {
        "WHALE_ALERT",
        "MARKET_SHOCK",
        "THRESHOLD_CROSS",
        "LIVE_SPORTS_SHOCK",
        "VOLUME_SURGE",
    }
    prox_min = float(
        getattr(cfg, "PROXIMITY_DEDUP_MINUTES_TIER_A", 120)
        if e_type in tier_a
        else 60
    )
    return (now_ts - last) < (prox_min * 60.0)


def _topic_repeat_blocked(ev: dict, j_state: dict, hints: dict[str, Any], now_ts: float) -> bool:
    """Block raw repeat of same topic key soon after last publish (not continuation paths)."""
    last_key = j_state.get("_last_continuity_topic_key") or ""
    if not last_key:
        return False
    last_ts = float(j_state.get("_last_continuity_topic_ts") or 0)
    win = float(getattr(cfg, "CONTINUITY_TOPIC_COOLDOWN_H", 1.5)) * 3600.0
    if last_ts and (now_ts - last_ts) > win:
        return False
    return _topic_key(ev) == last_key


def _priority_tuple(
    ev: dict,
    hints: dict[str, Any],
    trending: list[str] | None,
) -> tuple[int, int, float]:
    """
    Lower is better for sort.
    tier: 1 same story, 2 same family, 3 trending, 4 mid editorial score fallback.
    """
    sid = ev.get("story_id") or ev.get("canonical_story_id")
    fid = ev.get("market_family_id")
    tier = 4
    if sid and hints.get("story_id") and sid == hints.get("story_id"):
        tier = 1
    elif fid and hints.get("market_family_id") and fid == hints.get("market_family_id"):
        tier = 2
    elif trending and match_trending_to_event(ev, trending):
        tier = 3
    nt = classify_news_tier(ev, "first_mention").get("tier", "")
    mid_score = float(ev.get("nw_score") or 0)
    if nt == TIER_2_DEVELOPING:
        mid_score += 8.0
    elif nt == TIER_1_BREAKING:
        mid_score += 12.0
    topical = 1 if (trending and match_trending_to_event(ev, trending)) else 0
    return (tier, -topical, -mid_score)


def select_continuity_candidate(
    events: list[dict],
    *,
    j_state: dict,
    trending_keywords: list[str] | None,
    posted_ids: set,
    make_event_id: Callable[[dict], str],
    archive_path: str,
    now_ts: float | None = None,
) -> tuple[dict, str, str, str] | None:
    """
    Returns (event, event_id, selection_reason, topic_label) or None.
    """
    if not events:
        return None
    now_ts = now_ts or time.time()
    hints = load_last_published_hints(archive_path)
    trending = trending_keywords or []

    pool: list[tuple[dict, str, str, str]] = []
    for ev in events:
        eid = make_event_id(ev)
        if eid in posted_ids:
            continue
        if _market_proximity_blocks(ev, j_state, now_ts):
            continue
        e_type = ev.get("type", "")
        if e_type == "CATEGORY_ROUNDUP":
            continue
        if _is_noise_blocked(ev):
            continue
        if not _non_trivial_volume(ev):
            continue
        if not _pulse_volume_publishable(ev):
            continue
        poly = ev.get("_poly_native") or {}
        tq = float(poly.get("title_quality") or ev.get("title_quality") or 0.5)
        if tq < 0.38:
            continue
        if not _has_authority_shift_or_topical(ev, trending):
            continue
        nt = classify_news_tier(ev, "first_mention").get("tier", "")
        _mid_fallback = float(ev.get("nw_score") or 0) >= 48.0 and nt in (
            TIER_2_DEVELOPING,
            TIER_3_SIGNAL,
        )
        if not _cluster_or_trend_relevant(ev, hints, trending) and not _mid_fallback:
            continue
        if _topic_repeat_blocked(ev, j_state, hints, now_ts):
            continue

        reason = "mid_tier_score"
        sid = ev.get("story_id") or ev.get("canonical_story_id")
        fid = ev.get("market_family_id")
        if sid and hints.get("story_id") and sid == hints.get("story_id"):
            reason = "same_story_continuation"
        elif fid and hints.get("market_family_id") and fid == hints.get("market_family_id"):
            reason = "sub_market_family"
        elif trending and match_trending_to_event(ev, trending):
            reason = "topical_relevance"
        elif _mid_fallback:
            reason = "mid_tier_editorial_fallback"

        topic = _topic_key(ev)
        pool.append((ev, eid, reason, topic))

    if not pool:
        return None

    pool.sort(key=lambda row: _priority_tuple(row[0], hints, trending))
    ev, eid, reason, topic = pool[0]
    bot_logger.info(
        "[ContinuityLane] selected candidate: %s",
        json_safe(
            {
                "continuity_candidate_id": str(eid)[:120],
                "continuity_topic": topic[:120],
                "continuity_reason": reason,
            }
        ),
    )
    return ev, eid, reason, topic


def should_attempt_continuity(
    *,
    j_state: dict,
    tweet_controller,
    now_ts: float | None = None,
) -> tuple[bool, str]:
    """(ok, skip_reason_if_false)"""
    now_ts = now_ts or time.time()
    if not continuity_hourly_quota_allows(tweet_controller):
        return False, "hourly_quota"
    if not continuity_lane_cooldown_ok(j_state, now_ts):
        return False, "continuity_lane_cooldown"
    return True, ""
