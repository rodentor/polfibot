"""
editorial_tier_routing.py — Deterministic tier pool routing with inspectable logs.

Business rules mirror main.py SIGNAL_PUBLISH_TIER + BREAKING volume + selective Tier-A.
Same inputs → same routed pool and log (no randomness).
"""

from __future__ import annotations

from typing import Any

import config as cfg
from logger_config import bot_logger

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe


def _root_degraded(event: dict) -> bool:
    st = event.get("_editorial_root_status") or {}
    return st.get("overall") in ("degraded", "partial")


def _fallback_components(event: dict) -> list[str]:
    poly = event.get("_poly_native") or {}
    ff = poly.get("fallback_flags") or {}
    if not isinstance(ff, dict):
        return []
    return sorted(k for k, v in ff.items() if v)


def compute_tier_routing(
    event: dict,
    *,
    e_type: str,
    signal_config_tier: str,
    routed_pool: str,
) -> dict[str, Any]:
    """
    Build tier_routing_log after pool assignment (caller passes routed_pool).

    routed_pool: tier_1a | tier_1b | tier_2 | tier_3
    signal_config_tier: A | B | C from SIGNAL_PUBLISH_TIER
    """
    tier_ok = bool(event.get("_tier_a_selective_ok", True))
    auth_s = float((event.get("decision_log") or {}).get("authority_score") or 0.0)
    final_s = float(event.get("score") or 0.0)
    story_active = bool(event.get("story_active"))
    root_st = event.get("_editorial_root_status") or {}
    root_overall = root_st.get("overall", "unknown")

    reasons: list[str] = []
    if routed_pool == "tier_1b" and signal_config_tier == "A" and not tier_ok:
        reasons.append("tier_a_selective_failed")
    if e_type == "BREAKING" and float(event.get("volume24h") or 0) < 50_000:
        reasons.append("breaking_low_volume_tier_b_pool")
    if e_type == "MARKET_PULSE":
        reasons.append("signal_market_pulse_pool")
    elif e_type == "CATEGORY_ROUNDUP":
        reasons.append("signal_category_roundup_pool")

    fb = _fallback_components(event)
    if fb:
        reasons.append("poly_fallback_components:" + ",".join(fb[:12]))

    routed_letter = (
        "A"
        if routed_pool == "tier_1a"
        else ("B" if routed_pool == "tier_1b" else "C")
    )
    out = {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "input_signal_tier": signal_config_tier,
        "output_pool": routed_pool,
        "routed_tier_letter": routed_letter,
        "tier_a_selective_ok": tier_ok,
        "reasons": reasons,
        "used_root_status": json_safe(root_overall),
        "used_fallback_components": fb,
        "inputs": {
            "final_score": round(final_s, 4),
            "authority_score": round(auth_s, 4),
            "story_active": story_active,
            "root_degraded": _root_degraded(event),
        },
    }
    return out


def assign_publish_pool(
    event: dict,
    e_type: str,
) -> tuple[str, dict[str, Any]]:
    """
    Deterministic pool assignment (must match main.py categorization).
    Returns (pool_key, tier_routing_log).
    """
    _pub_tier = cfg.SIGNAL_PUBLISH_TIER.get(e_type, "B")
    pool = "tier_1b"
    if e_type == "MARKET_PULSE":
        pool = "tier_2"
    elif e_type == "CATEGORY_ROUNDUP":
        pool = "tier_3"
    elif _pub_tier == "A":
        if not event.get("_tier_a_selective_ok", True):
            pool = "tier_1b"
        else:
            pool = "tier_1a"
    elif e_type == "BREAKING":
        _brk_vol = float(event.get("volume24h", 0))
        if _brk_vol >= 50_000:
            if not event.get("_tier_a_selective_ok", True):
                pool = "tier_1b"
            else:
                pool = "tier_1a"
        else:
            pool = "tier_1b"
    else:
        pool = "tier_1b"

    log = compute_tier_routing(
        event,
        e_type=e_type,
        signal_config_tier=_pub_tier,
        routed_pool=pool,
    )
    if (
        pool == "tier_1b"
        and _pub_tier == "A"
        and not event.get("_tier_a_selective_ok", True)
    ):
        bot_logger.debug(
            "[TierA-Selective] Tier A→B downgrade: "
            f"'{(event.get('market') or '')[:50]}'"
        )
    if e_type == "BREAKING" and pool == "tier_1a":
        _brk_vol = float(event.get("volume24h", 0))
        if _brk_vol >= 50_000:
            bot_logger.debug(
                f"[FIX-1] BREAKING Tier A terfi: vol=${_brk_vol:,.0f} "
                f"'{event.get('market', '')[:50]}'"
            )
    return pool, log
