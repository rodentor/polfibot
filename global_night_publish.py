"""
global_night_publish.py — Restricted publishing during 02:00–06:00 UTC (global_night bracket).

UTC-first: no timezone conversion. During global_night, publishing is selective and
signal-first: category/vertical alone never rejects. Default remains conservative deny.
"""

from __future__ import annotations

import json
from typing import Any

import config as cfg


def _authority_from_event(ev: dict[str, Any]) -> float | None:
    dl = ev.get("decision_log")
    if not isinstance(dl, dict):
        return None
    a = dl.get("authority_score")
    if a is None:
        return None
    try:
        return float(a)
    except (TypeError, ValueError):
        return None


def _abs_change_pp(ev: dict[str, Any]) -> float:
    """Absolute price move as fraction (e.g. 0.05 = 5pp)."""
    try:
        return abs(float(ev.get("change") or 0))
    except (TypeError, ValueError):
        return 0.0


def _output_pool(ev: dict[str, Any]) -> str:
    tr = ev.get("tier_routing_log")
    if not isinstance(tr, dict):
        return ""
    return str(tr.get("output_pool") or "")


def _event_text_lower(ev: dict[str, Any]) -> str:
    return " ".join(
        [
            str(ev.get("market") or ""),
            str(ev.get("description") or ""),
            str(ev.get("category") or ""),
        ]
    ).lower()


def allow_global_night_publish(
    event: dict[str, Any],
) -> tuple[bool, str | None, str | None]:
    """
    global_night-only publish gate. Outside that bracket: (True, None, None).

    Returns (allowed, block_reason, allow_reason).
    block_reason is set only when allowed is False; allow_reason only when True.
    Reasons are signal-first (never category-as-sole-blocker).
    """
    from editorial_engine import get_time_bracket

    if get_time_bracket() != "global_night":
        return True, None, None

    e_type = str(event.get("type") or "UNKNOWN").strip()
    nw = float(event.get("nw_score") or 0)
    sc = float(event.get("score") or 0)
    vol = float(event.get("volume24h") or 0)
    pr = int(event.get("priority") or 99)
    text = _event_text_lower(event)
    auth = _authority_from_event(event)
    mv = _abs_change_pp(event)
    pool = _output_pool(event)

    # ── A. Hard allow (strong overrides) ─────────────────────────────
    if e_type in ("MARKET_SHOCK", "WHALE_ALERT"):
        return True, None, "strong_signal_override"

    if e_type in (
        "LIVE_SPORTS_SHOCK",
        "BREAKING",
        "THRESHOLD_CROSS",
        "VOLUME_SURGE",
        "MULTI_MARKET_CORRELATION",
        "NEW_LISTING",
        "EXPIRING_SOON",
        "MOMENTUM_SHIFT",
    ):
        return True, None, "strong_signal_override"

    if auth is not None and auth >= float(cfg.ROOT_LAYER_HIGH_AUTHORITY_SCORE) and nw >= 50:
        return True, None, "high_authority_night_override"

    if mv >= 0.10 and vol >= 75_000:
        return True, None, "strong_repricing_signal"

    if pool in ("tier_1a", "tier_1b") and nw >= 52:
        return True, None, "tier_pool_night_override"

    if nw >= 70:
        return True, None, "high_newsworthiness_night"

    if any(kw.lower() in text for kw in cfg.AP_PEAK_TOPICS):
        return True, None, "ap_relevance_signal"

    if any(kw in text for kw in cfg.ALWAYS_RELEVANT_TOPICS) and nw >= 52:
        return True, None, "breaking_global_relevance"

    if pr <= 2 and (nw >= 54 or sc >= 48):
        return True, None, "priority_tier_signal"

    # ── B. Soft allow (composite quality, still conservative) ─────────
    if auth is not None and auth >= 0.55 and nw >= 46 and (mv >= 0.035 or sc >= 48):
        return True, None, "soft_allow_composite_quality"

    if nw >= 50 and sc >= 48 and vol >= 55_000 and mv >= 0.03:
        return True, None, "soft_allow_composite_quality"

    if auth is not None and auth >= 0.50 and nw >= 48 and vol >= 70_000:
        return True, None, "soft_allow_composite_quality"

    # ── C. Block (composite, signal-first wording) ────────────────────
    routine = e_type in ("MARKET_PULSE", "CATEGORY_ROUNDUP")
    weak_pulse = routine and nw < 58 and vol < 180_000 and mv < 0.025

    low_auth = auth is not None and auth < 0.42
    weak_move = mv < 0.018 and vol < 45_000
    weak_scores = nw < 40 and sc < 40

    if weak_pulse:
        return False, "weak_signal_and_routine_story", None

    if low_auth and nw < 46 and mv < 0.03:
        return False, "insufficient_authority_and_move_quality", None

    if weak_scores and (auth is None or auth < 0.48):
        return False, "weak_signal_and_routine_story", None

    if weak_move and nw < 44 and (auth is None or auth < 0.50):
        return False, "insufficient_authority_and_move_quality", None

    # Residual conservative deny — composite, not vertical
    return False, "weak_signal_and_routine_story", None


def log_global_night_publish_eligibility(
    event_id: Any,
    *,
    editorial_bracket: str,
    allowed: bool,
    block_reason: str | None,
    allow_reason: str | None,
    logger: Any,
) -> None:
    """Structured INFO on deny; full allow/deny when DEBUG_PUBLISH_FLOW (avoid log spam)."""
    payload = {
        "stage": "publish_eligibility_global_night",
        "event_id": str(event_id),
        "polling_bracket": editorial_bracket,
        "publish_eligibility_open": True,
        "restricted_night_rules_applied": editorial_bracket == "global_night",
        "global_night_candidate_allowed": allowed,
        "allow_reason": allow_reason,
        "block_reason": block_reason,
    }
    line = json.dumps(payload, default=str, ensure_ascii=False)
    if not allowed:
        logger.info(line)
    elif getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
        logger.info(line)
