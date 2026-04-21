"""
Structured publish-flow debug logging (observability only).
All entries are single-line JSON-serializable dicts with a "stage" field.
Gated by config.DEBUG_PUBLISH_FLOW — no logs when False.
"""

from __future__ import annotations

import json
import os
import datetime
from collections import Counter
from typing import Any
from zoneinfo import ZoneInfo

import config as cfg
from logger_config import bot_logger

settings = cfg


def log_publish_debug(payload: dict[str, Any]) -> None:
    p = dict(payload)
    p.setdefault("stage", "unknown")
    if settings.DEBUG_PUBLISH_FLOW:
        try:
            line = json.dumps(p, default=str, ensure_ascii=False)
        except TypeError:
            line = json.dumps(
                {"stage": p.get("stage"), "event_id": p.get("event_id"), "error": "json_serialize_failed"},
                default=str,
                ensure_ascii=False,
            )
        bot_logger.info(line)


def log_final_decision(
    event_id: Any,
    *,
    title: str | None = None,
    category: str | None = None,
    candidate_score: float,
    nw_score: float,
    controller_action: str | None,
    publish_guard_status: str | None,
    guard_result: dict[str, Any] | None = None,
    published: bool,
    suppression_reason: str | None = None,
) -> None:
    _decision = "published" if published else ("suppressed" if suppression_reason else "not_published")
    log_publish_debug(
        {
            "stage": "final_decision",
            "event_id": str(event_id),
            "candidate_id": str(event_id),
            "title": (title or "")[:500],
            "category": category,
            "score": float(candidate_score),
            "nw_score": float(nw_score),
            "guard_result": guard_result,
            "gate_decisions": {
                "controller_action": controller_action,
                "publish_guard_status": publish_guard_status,
            },
            "suppression_reason": suppression_reason,
            "publish_attempt": True,
            "published": published,
            "final_publish_decision": _decision,
        }
    )


def log_loop_iteration(
    loop_index: int,
    *,
    scheduler_trigger: str = "main_loop",
) -> None:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_local = datetime.datetime.now().astimezone()
    log_publish_debug(
        {
            "stage": "loop_iteration",
            "event_id": None,
            "timestamp_local_iso": now_local.isoformat(),
            "timestamp_utc_iso": now_utc.isoformat(),
            "loop_index": int(loop_index),
            "scheduler_trigger": scheduler_trigger,
            "dry_run": bool(getattr(cfg, "DRY_RUN", False)),
            "process_alive": True,
            "pid": os.getpid(),
        }
    )


def _bracket_utc_window(bracket: str) -> dict[str, Any]:
    """Nominal UTC hour bounds for the editorial bracket (for debugging)."""
    if bracket == "transatlantic":
        return {"utc_window_start_hour": 13, "utc_window_end_hour": 22, "wrap": False}
    if bracket == "eu_morning":
        return {"utc_window_start_hour": 6, "utc_window_end_hour": 13, "wrap": False}
    if bracket == "us_evening":
        return {
            "utc_window_segments_utc": [(22, 24), (0, 2)],
            "wrap": True,
        }
    if bracket == "global_night":
        return {"utc_window_start_hour": 2, "utc_window_end_hour": 6, "wrap": False}
    return {"utc_window": "unknown", "wrap": False}


def _publish_window_bounds_iso(bracket: str, now_utc: datetime.datetime) -> dict[str, Any]:
    """Today's nominal UTC window for editorial bracket."""
    d = now_utc.date()
    utc = datetime.timezone.utc
    if bracket == "transatlantic":
        s = datetime.datetime.combine(d, datetime.time(13, 0), tzinfo=utc)
        e = datetime.datetime.combine(d, datetime.time(22, 0), tzinfo=utc)
        return {"start_iso": s.isoformat(), "end_iso": e.isoformat()}
    if bracket == "eu_morning":
        s = datetime.datetime.combine(d, datetime.time(6, 0), tzinfo=utc)
        e = datetime.datetime.combine(d, datetime.time(13, 0), tzinfo=utc)
        return {"start_iso": s.isoformat(), "end_iso": e.isoformat()}
    if bracket == "us_evening":
        s1 = datetime.datetime.combine(d, datetime.time(22, 0), tzinfo=utc)
        e1 = datetime.datetime.combine(d, datetime.time(23, 59, 59), tzinfo=utc)
        s2 = datetime.datetime.combine(d, datetime.time(0, 0), tzinfo=utc)
        e2 = datetime.datetime.combine(d, datetime.time(2, 0), tzinfo=utc)
        return {
            "segments_utc_iso": [
                [s1.isoformat(), e1.isoformat()],
                [s2.isoformat(), e2.isoformat()],
            ],
            "start_iso": s1.isoformat(),
            "end_iso": e2.isoformat(),
            "note": "wraps_midnight_utc",
        }
    if bracket == "global_night":
        s = datetime.datetime.combine(d, datetime.time(2, 0), tzinfo=utc)
        e = datetime.datetime.combine(d, datetime.time(6, 0), tzinfo=utc)
        return {"start_iso": s.isoformat(), "end_iso": e.isoformat()}
    return {"start_iso": None, "end_iso": None}


def log_timezone_publish_window(loop_index: int | None = None) -> None:
    from editorial_engine import get_time_bracket

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    tz_name = getattr(cfg, "PUBLISH_DEBUG_TARGET_TZ", "America/Halifax")
    try:
        tz = ZoneInfo(tz_name)
        now_target = now_utc.astimezone(tz)
    except Exception:
        tz_name = "UTC"
        now_target = now_utc

    bracket = get_time_bracket()
    win = _bracket_utc_window(bracket)
    restricted_night = bracket == "global_night"
    # Polling bracket labels unchanged; publish is never hard-closed by bracket alone.
    # global_night = restricted candidate rules (see global_night_publish.allow_global_night_publish).
    publish_window_open = True
    bounds = _publish_window_bounds_iso(bracket, now_utc)

    log_publish_debug(
        {
            "stage": "timezone_publish_window",
            "event_id": None,
            "loop_index": loop_index,
            "server_time_utc_iso": now_utc.isoformat(),
            "target_timezone": tz_name,
            "server_time_target_iso": now_target.isoformat(),
            "publish_window_start": bounds.get("start_iso"),
            "publish_window_end": bounds.get("end_iso"),
            "publish_window_segments_utc_iso": bounds.get("segments_utc_iso"),
            "polling_bracket": bracket,
            "editorial_bracket": bracket,
            "publish_window_open": publish_window_open,
            "restricted_night_mode": restricted_night,
            "publish_eligibility_note": (
                "restricted_night_candidate_rules"
                if restricted_night
                else "normal_bracket_candidate_rules"
            ),
            "utc_window": win,
        }
    )


def domain_bucket(category: str | None) -> str:
    c = (category or "").lower()
    if c == "sports":
        return "sports"
    if c in ("geopolitics", "world"):
        return "geo"
    if c in ("crypto", "finance", "business"):
        return "finance"
    return "other"


def log_market_fetch_summary(
    events: list[dict[str, Any]],
    *,
    filtered_markets_count: int | None = None,
) -> None:
    n = len(events)
    live_n = sum(1 for e in events if e.get("is_live"))
    dist = Counter(domain_bucket(e.get("category")) for e in events)
    payload: dict[str, Any] = {
        "stage": "market_fetch",
        "event_id": None,
        "markets_fetched_count": n,
        "live_markets_count": live_n,
        "domain_distribution": dict(dist),
    }
    if filtered_markets_count is not None:
        payload["filtered_markets_count"] = int(filtered_markets_count)
    log_publish_debug(payload)


def log_tier_pool_snapshot(
    tier_1a: int,
    tier_1b: int,
    tier_2: int,
    tier_3: int,
    posted_filtered_total: int,
) -> None:
    log_publish_debug(
        {
            "stage": "candidate_pools",
            "event_id": None,
            "tier_1a_count": tier_1a,
            "tier_1b_count": tier_1b,
            "tier_2_count": tier_2,
            "tier_3_count": tier_3,
            "posted_id_filtered_total": posted_filtered_total,
        }
    )


def log_candidate_eligibility(
    event_id: Any,
    event: dict[str, Any],
    *,
    story_type: str,
) -> None:
    cc = event.get("continuity_coverage") or {}
    reasons = event.get("continuity_reason") or []
    log_publish_debug(
        {
            "stage": "candidate_eligibility",
            "event_id": str(event_id),
            "candidate_id": str(event_id),
            "title": str(event.get("market") or "")[:500],
            "category": str(event.get("category") or ""),
            "story_type": story_type,
            "score": float(event.get("score", 0) or 0),
            "continuity_eligible": bool(event.get("continuity_eligible", cc.get("eligible"))),
            "dominant_coverage_active": "suppressed_dominant_coverage_active" in (reasons or []),
            "suppressed_reason": "",
            "domain": domain_bucket(event.get("category")),
            "priority_score": float(event.get("priority", 99) or 99),
            "composite_score": float(event.get("score", 0) or 0),
            "nw_score": float(event.get("nw_score", 0) or 0),
        }
    )


def log_candidate_suppressed(event_id: Any, suppressed_reason: str, **extra: Any) -> None:
    log_publish_debug(
        {
            "stage": "candidate_suppressed",
            "event_id": str(event_id),
            "suppressed_reason": suppressed_reason,
            **extra,
        }
    )


def log_candidate_generation(
    event_id: Any,
    *,
    pool_name: str,
    candidate_count: int,
    el_res: Any,
    fallback_used: bool,
) -> None:
    rejected_semantic = 0
    if el_res is not None:
        try:
            cands = getattr(el_res, "candidates", None) or []
            rejected_semantic = max(0, len(cands) - 1)
        except Exception:
            rejected_semantic = 0
    log_publish_debug(
        {
            "stage": "candidate_generation",
            "event_id": str(event_id),
            "pool_name": pool_name,
            "candidate_count": int(candidate_count),
            "selected_candidate_exists": True,
            "rejected_semantic_count": int(rejected_semantic),
            "editorial_language_mode": getattr(el_res, "output_mode", None) if el_res else None,
            "fallback_used": bool(fallback_used),
        }
    )


def log_guard_evaluation(
    event_id: Any,
    *,
    controller_action: str,
    controller_duplicate_detected: bool,
    publish_guard_status: str | None,
    publish_guard_reject: bool | None,
) -> None:
    _rg = 1 if publish_guard_reject else 0
    log_publish_debug(
        {
            "stage": "guard_evaluation",
            "event_id": str(event_id),
            "controller_action": controller_action,
            "duplicate_detection": controller_duplicate_detected,
            "publish_guard_status": publish_guard_status,
            "publish_guard_hard_reject": publish_guard_reject,
            "rejected_guard_count": _rg,
        }
    )


def log_final_text_pre_publish(
    event_id: Any,
    text: str | None,
    *,
    outcome_emphasis_applied: bool | None,
    continuity_applied: bool,
    reply_text: str | None = None,
    reply_tweet_id: str | None = None,
) -> None:
    t = text or ""
    preview = t[:120] if t else ""
    rt = reply_text or ""
    r_preview = rt[:120] if rt else ""
    payload: dict[str, Any] = {
        "stage": "final_text",
        "event_id": str(event_id),
        "final_text_exists": bool(t.strip()),
        "text_length": len(t),
        "preview_first_120_chars": preview,
        "outcome_emphasis_applied": outcome_emphasis_applied,
        "continuity_applied": continuity_applied,
        "reply_text_exists": bool(rt.strip()),
        "reply_text_length": len(rt),
        "reply_preview_first_120_chars": r_preview if rt else None,
        "reply_tweet_id": str(reply_tweet_id) if reply_tweet_id else None,
    }
    log_publish_debug(payload)


def log_publish_attempt(
    event_id: Any,
    text_length: int,
    *,
    dry_run: bool,
    title: str | None = None,
    category: str | None = None,
    score: float | None = None,
) -> None:
    log_publish_debug(
        {
            "stage": "publish_attempt",
            "event_id": str(event_id),
            "candidate_id": str(event_id),
            "title": (title or "")[:500],
            "category": category,
            "score": score,
            "attempting_publish": True,
            "text_length": int(text_length),
            "dry_run": bool(dry_run),
        }
    )


def log_publish_result_main(
    event_id: Any,
    *,
    success: bool,
    wh_success: Any,
    note: str | None = None,
) -> None:
    log_publish_debug(
        {
            "stage": "publish_result",
            "event_id": str(event_id),
            "success": bool(success),
            "return_type": type(wh_success).__name__,
            "tweet_id_returned": str(wh_success) if isinstance(wh_success, str) else None,
            "note": note,
        }
    )
