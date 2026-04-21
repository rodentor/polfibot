"""
Boş döngü gündem hattı — tier havuzları boşken veya tüm adaylar elendiğinde.

Öncelik: Google Trends + başlık/narrative eşleşmesi, featured; hacim ikincil.
Her tarama döngüsünde (konfig ile) en az bir aday seçmeye çalışır.
"""

from __future__ import annotations

import time
from typing import Callable

import config as cfg
from logger_config import bot_logger
from trending_fetcher import match_trending_to_event


def empty_cycle_agenda_quota_allows(tweet_controller) -> bool:
    """Saatlik kota — GUARANTEED_CYCLE_IGNORE_HOURLY_QUOTA True ise baypas."""
    if getattr(cfg, "GUARANTEED_CYCLE_IGNORE_HOURLY_QUOTA", False):
        return True
    from continuity_publish_lane import continuity_hourly_quota_allows

    return continuity_hourly_quota_allows(tweet_controller)


def empty_cycle_agenda_cooldown_ok(j_state: dict, now_ts: float | None = None) -> bool:
    if getattr(cfg, "GUARANTEED_CYCLE_ALWAYS", False):
        return True
    gap = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_HOURS_BETWEEN", 3.0)) * 3600.0
    now_ts = now_ts or time.time()
    last = float(j_state.get("_last_empty_cycle_agenda_ts") or 0)
    if gap <= 0:
        return True
    if last and (now_ts - last) < gap:
        return False
    return True


def _agenda_topic_key(ev: dict) -> str:
    sid = ev.get("story_id") or ev.get("canonical_story_id") or ""
    cat = (ev.get("category") or "").lower()
    title = (ev.get("market") or "")[:56].lower().strip()
    return f"{cat}|{sid}|{title}"


def _agenda_topic_repeat_blocked(ev: dict, j_state: dict, now_ts: float) -> bool:
    win_h = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_TOPIC_COOLDOWN_H", 1.5))
    if win_h <= 0:
        return False
    last_key = j_state.get("_last_empty_cycle_agenda_topic_key") or ""
    if not last_key:
        return False
    last_ts = float(j_state.get("_last_empty_cycle_agenda_topic_ts") or 0)
    win = win_h * 3600.0
    if last_ts and (now_ts - last_ts) > win:
        return False
    return _agenda_topic_key(ev) == last_key


def _event_is_featured(ev: dict) -> bool:
    if ev.get("featured"):
        return True
    raw = ev.get("raw_data") or {}
    if isinstance(raw, dict) and raw.get("featured"):
        return True
    return False


def agenda_relevance_score(ev: dict, trending_keywords: list[str] | None) -> float:
    """Gündem/popülarite hizası — yüksek = Trends + başlık + featured (hacim değil)."""
    tw = trending_keywords or []
    s = 0.0
    matches = match_trending_to_event(ev, tw) if tw else []
    s += 120.0 * float(len(matches))
    for m in matches[:5]:
        s += 8.0 * float(len((m or "").split()))
    if tw and match_trending_to_event(ev, tw):
        s += 25.0
    blob = ((ev.get("market") or "") + " " + (ev.get("description") or "")).lower()
    for k in cfg.NARRATIVE_PRIORITY_KEYWORDS:
        if k in blob:
            s += 35.0
            break
    if _event_is_featured(ev):
        s += 50.0
    cat = (ev.get("category") or "").lower()
    if (
        cat == "sports"
        and getattr(cfg, "EMPTY_CYCLE_AGENDA_SPORTS_TOPIC_USE_ALLOWLIST", True)
    ):
        for k in cfg.SPORTS_ALLOWLIST_KEYWORDS:
            if k in blob:
                s += 22.0
                break
    s += float(ev.get("nw_score") or 0) * 0.12
    s += float(ev.get("score") or 0) * 0.06
    return s


def agenda_topic_match(ev: dict, trending_keywords: list[str] | None) -> bool:
    tw = trending_keywords or []
    if tw and match_trending_to_event(ev, tw):
        return True
    blob = ((ev.get("market") or "") + " " + (ev.get("description") or "")).lower()
    for k in cfg.NARRATIVE_PRIORITY_KEYWORDS:
        if k in blob:
            return True
    cat = (ev.get("category") or "").lower()
    if (
        cat == "sports"
        and getattr(cfg, "EMPTY_CYCLE_AGENDA_SPORTS_TOPIC_USE_ALLOWLIST", True)
    ):
        for k in cfg.SPORTS_ALLOWLIST_KEYWORDS:
            if k in blob:
                return True
    return False


def _passes_base_filters(
    ev: dict,
    *,
    min_vol: float,
    min_nw: float,
    min_tq: float,
    pulse_floor: int,
) -> bool:
    e_type = (ev.get("type") or "").upper()
    if e_type == "CATEGORY_ROUNDUP":
        return False
    v = float(ev.get("volume24h") or 0)
    eff_min = max(min_vol, pulse_floor if e_type == "MARKET_PULSE" else 0)
    if v < eff_min:
        return False
    poly = ev.get("_poly_native") or {}
    tq = float(poly.get("title_quality") or ev.get("title_quality") or 0.5)
    if tq < min_tq:
        return False
    nw = float(ev.get("nw_score") or 0)
    if nw < min_nw:
        return False
    mt = (poly.get("move_type") or ev.get("move_type") or "").lower()
    if mt == "noise" and v < float(
        getattr(cfg, "EDITORIAL_MARKETABILITY_MIN_VOL_NOISE", 25_000)
    ):
        return False
    return True


def select_guaranteed_fallback_candidate(
    events: list[dict],
    *,
    posted_ids: set,
    make_event_id: Callable[[dict], str],
    j_state: dict,
    trending_keywords: list[str] | None,
    now_ts: float | None = None,
) -> tuple[dict, str] | None:
    """Son çare: izinli kategorilerde gündem skoru veya NW ile tek aday."""
    if not getattr(cfg, "GUARANTEED_CYCLE_FALLBACK_ENABLED", True):
        return None
    now_ts = now_ts or time.time()
    cats = getattr(cfg, "EMPTY_CYCLE_AGENDA_CATEGORIES", frozenset())
    min_vol = float(getattr(cfg, "GUARANTEED_CYCLE_MIN_VOLUME_24H", 5_000))
    min_tq = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_TITLE_QUALITY", 0.38)) - 0.02
    min_nw = 12.0
    pulse_floor = int(getattr(cfg, "EMPTY_CYCLE_AGENDA_MARKET_PULSE_MIN_VOL", 5_000))

    scored: list[tuple[dict, str, float]] = []
    for ev in events:
        eid = make_event_id(ev)
        if eid in posted_ids:
            continue
        cat = (ev.get("category") or "").lower()
        if cat not in cats:
            continue
        if not _passes_base_filters(
            ev,
            min_vol=min_vol,
            min_nw=min_nw,
            min_tq=min_tq,
            pulse_floor=pulse_floor,
        ):
            continue
        if _agenda_topic_repeat_blocked(ev, j_state, now_ts):
            continue
        ar = agenda_relevance_score(ev, trending_keywords)
        nw = float(ev.get("nw_score") or 0)
        tie = ar + (1.0 if _event_is_featured(ev) else 0.0) + nw * 0.01
        scored.append((ev, eid, tie))

    if not scored:
        return None
    scored.sort(key=lambda x: x[2], reverse=True)
    ev, eid, _ = scored[0]
    bot_logger.info(
        "[GuaranteedCycle] fallback type=%s id=%s relevance=%.1f nw=%.1f vol=%.0f",
        ev.get("type"),
        str(eid)[:80],
        agenda_relevance_score(ev, trending_keywords),
        float(ev.get("nw_score") or 0),
        float(ev.get("volume24h") or 0),
    )
    return ev, eid


def select_empty_cycle_agenda_candidate(
    events: list[dict],
    *,
    posted_ids: set,
    make_event_id: Callable[[dict], str],
    j_state: dict,
    trending_keywords: list[str] | None,
    now_ts: float | None = None,
) -> tuple[dict, str] | None:
    if not getattr(cfg, "EMPTY_CYCLE_AGENDA_ENABLED", True):
        return None
    if not getattr(cfg, "GUARANTEED_CYCLE_PUBLISH_ENABLED", True):
        return None
    now_ts = now_ts or time.time()
    cats = getattr(cfg, "EMPTY_CYCLE_AGENDA_CATEGORIES", frozenset())
    min_vol = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_VOLUME_24H", 5_000))
    min_nw = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_NW_SCORE", 18.0))
    min_tq = float(getattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_TITLE_QUALITY", 0.38))
    pulse_floor = int(getattr(cfg, "EMPTY_CYCLE_AGENDA_MARKET_PULSE_MIN_VOL", 5_000))
    req_topic = getattr(cfg, "EMPTY_CYCLE_AGENDA_REQUIRE_TOPIC", False)

    pool: list[tuple[dict, str, float]] = []
    for ev in events:
        e_type = (ev.get("type") or "").upper()
        if e_type == "CATEGORY_ROUNDUP":
            continue
        eid = make_event_id(ev)
        if eid in posted_ids:
            continue
        cat = (ev.get("category") or "").lower()
        if cat not in cats:
            continue
        if not _passes_base_filters(
            ev,
            min_vol=min_vol,
            min_nw=min_nw,
            min_tq=min_tq,
            pulse_floor=pulse_floor,
        ):
            continue
        if req_topic and not agenda_topic_match(ev, trending_keywords):
            continue
        if _agenda_topic_repeat_blocked(ev, j_state, now_ts):
            continue
        ar = agenda_relevance_score(ev, trending_keywords)
        pool.append((ev, eid, ar))

    if not pool:
        return select_guaranteed_fallback_candidate(
            events,
            posted_ids=posted_ids,
            make_event_id=make_event_id,
            j_state=j_state,
            trending_keywords=trending_keywords,
            now_ts=now_ts,
        )

    pool.sort(key=lambda x: x[2], reverse=True)
    ev, eid, ar = pool[0]
    bot_logger.info(
        "[GuaranteedCycle] selected type=%s id=%s agenda_score=%.1f nw=%.1f vol=%.0f",
        ev.get("type"),
        str(eid)[:80],
        ar,
        float(ev.get("nw_score") or 0),
        float(ev.get("volume24h") or 0),
    )
    return ev, eid
