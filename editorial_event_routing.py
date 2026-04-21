"""
Global editorial routing helper — event/risk vs drift/stat (no category overrides).
"""

from __future__ import annotations

import re
from typing import Any

from editorial_engine import TIER_1_BREAKING, TIER_2_DEVELOPING, classify_news_tier

# Outcome / action / timing language in market title (global heuristic)
_EVENT_RISK_TITLE = re.compile(
    r"\b(?:"
    r"will\b|attack|war|strike|election|elect|vote|ballot|referendum|"
    r"ban|approve|reject|pass\b|veto|win|lose|defeat|resign|summit|"
    r"fed\b|fomc|rate\s+cut|rate\s+hike|interest\s+rate|cpi|inflation|gdp|"
    r"earnings|launch|verdict|indict|impeach|ceasefire|sanction|default|"
    r"shutdown|nuclear|invasion|terror|crash|halving|etf|"
    r"super\s+bowl|championship|playoff|inauguration|nominee|confirm|"
    r"decision|deadline|escalat|outbreak|treaty|tariff|"
    r"assassin|coup\b|revolt|protest|riot|earthquake|hurricane"
    r")\b",
    re.I,
)


def _move_type(event: dict) -> str:
    poly = event.get("_poly_native") or {}
    return (poly.get("move_type") or event.get("move_type") or "").lower()


def _title(event: dict) -> str:
    return (event.get("market") or event.get("title") or "").strip()


def is_event_risk_candidate(event: dict) -> tuple[bool, str]:
    """
    True → prefer event-led / risk framing; False → allow stat-led / momentum routing.

    Uses signal type, move_type (post-root), probability change, tier classification,
    and title heuristics (no category-specific rules).
    """
    e_type = (event.get("type") or "").upper()
    title = _title(event)
    t_low = title.lower()
    mt = _move_type(event)
    ch = abs(float(event.get("change") or 0))
    vol = float(event.get("volume24h") or 0)
    surge = float(event.get("surge_ratio") or 0)
    max_ch = abs(float(event.get("max_change") or event.get("change") or 0))

    tier = classify_news_tier(event, "first_mention").get("tier", "")

    # ── Hard positives (always event/risk) ───────────────────────────────
    if e_type in ("MARKET_SHOCK", "WHALE_ALERT"):
        return True, "signal_market_shock_or_whale"

    if tier == TIER_1_BREAKING:
        return True, "editorial_tier_breaking"

    if e_type in (
        "LIVE_SPORTS_SHOCK",
        "THRESHOLD_CROSS",
        "RESOLUTION",
        "BREAKING",
        "EXPIRING_SOON",
    ):
        return True, "signal_discrete_event_type"

    # ── Hard negatives (drift / noise / routine oscillation) ────────────
    if e_type == "CATEGORY_ROUNDUP":
        return False, "aggregate_roundup_no_single_event"

    if mt == "noise" and e_type not in ("WHALE_ALERT", "MARKET_SHOCK"):
        return False, "move_type_noise_weak_activity"

    if e_type == "MARKET_PULSE" and ch < 0.02 and mt == "repricing":
        return False, "pulse_weak_repricing_oscillation"

    if (
        e_type in ("MOMENTUM_SHIFT", "MARKET_PULSE", "VOLUME_SURGE")
        and mt == "repricing"
        and ch < 0.035
    ):
        return False, "gradual_repricing_small_move"

    # ── Title / question shape (real-world stake) ───────────────────────
    if t_low.startswith("will "):
        return True, "binary_will_question"

    if _EVENT_RISK_TITLE.search(title):
        return True, "title_event_or_decision_language"

    # ── Discrete probability shift (not micro-drift) ────────────────────
    if ch >= 0.05:
        return True, "discrete_probability_shift"

    if mt == "news":
        return True, "move_type_news_event_descriptive"

    if tier == TIER_2_DEVELOPING and ch >= 0.04 and vol >= 20_000:
        return True, "tier_developing_material_move"

    if surge >= 3.0 and ch >= 0.03 and vol >= 25_000:
        return True, "repricing_with_volume_spike"

    if e_type == "MULTI_MARKET_CORRELATION" and max_ch >= 0.04:
        return True, "correlation_discrete_move"

    if e_type == "NEW_LISTING" and vol >= 50_000:
        return True, "new_listing_high_participation"

    return False, "default_behavior_or_weak_signal"


def routing_log_fields(event_risk: bool, reason: str) -> dict[str, Any]:
    return {
        "editorial_routing_mode": "event_led" if event_risk else "stat_led",
        "event_risk_detected": bool(event_risk),
        "routing_reason": reason,
    }
