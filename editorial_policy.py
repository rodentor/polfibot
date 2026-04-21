"""
editorial_policy.py — Governance policy signals (tone constraints, no fabrication).
"""

from __future__ import annotations

from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe


def build_editorial_policy_log(
    event: dict,
    editorial_context: dict | None,
) -> dict[str, Any]:
    """Deterministic policy flags from root + market context."""
    ec = editorial_context or {}
    poly = event.get("_poly_native") or {}
    mt = (poly.get("move_type") or event.get("move_type") or "").lower()
    mq = (poly.get("move_quality") or event.get("move_quality") or "").lower()
    band = (poly.get("time_to_resolution_band") or event.get("time_to_resolution_band") or "").lower()
    tq = float(poly.get("title_quality") or event.get("title_quality") or 0.5)
    vol = float(event.get("volume24h") or 0)
    dup = float(poly.get("duplicate_penalty") or 1.0)
    bridges = list(poly.get("bridge_market_ids") or event.get("_bridge_market_ids") or [])
    casc = bool(poly.get("cascade_flag") or event.get("cascade_flag"))

    flags: list[str] = []
    if mt == "repricing":
        flags.append("repricing_non_alarm")
    if mq in ("thin", "uncertain", "low") or abs(float(event.get("change") or 0)) < 0.03:
        flags.append("thin_move_cautious")
    if tq < 0.42:
        flags.append("ambiguous_title_uncertainty")
    if band in ("imminent", "near"):
        flags.append("resolution_urgency_allowed")
    if dup < 0.95:
        flags.append("duplicate_market_prefer_bridge")
    if vol < 25_000 and event.get("type") not in ("NEW_LISTING", "CATEGORY_ROUNDUP"):
        flags.append("low_liquidity_reduce_confidence")
    if bridges and len(bridges) >= 1:
        flags.append("bridge_context_allowed")
    if casc:
        flags.append("cascade_followup_framing")

    return json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "flags": flags,
            "move_type": mt,
            "move_quality": mq,
            "resolution_band": band,
            "title_quality": round(tq, 4),
        }
    )
