"""
editorial_strategy_contract.py — Align content_strategy with root-layer semantics.
"""

from __future__ import annotations

import re
from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe

def build_editorial_strategy_contract(
    event: dict,
    editorial_context: dict | None,
    *,
    strategy_ctx: Any | None,
    routed_pool: str | None,
) -> dict[str, Any]:
    """Normalized strategy contract for downstream copy + logging."""
    ec = editorial_context or {}
    nar = ec.get("narrative") or {}
    poly = event.get("_poly_native") or {}
    nt = ec.get("news_tier") or {}

    sc = strategy_ctx
    cat_val = sc.category.value if sc is not None else None
    struct_val = sc.structure.value if sc is not None else None
    mode_val = sc.prompt_mode if sc is not None else None

    ccov = event.get("continuity_coverage") or {}
    return {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "signal_type": event.get("type", ""),
        "routed_pool": routed_pool or "",
        "story_id": event.get("story_id"),
        "story_stage": nar.get("stage", "first_mention"),
        "tweet_role": "main",
        "value_mode": nt.get("tier", "TIER_4"),
        "editorial_level": ec.get("depth_tier") or nar.get("depth_tier"),
        "move_type": poly.get("move_type") or event.get("move_type"),
        "move_quality": poly.get("move_quality") or event.get("move_quality"),
        "cascade_flag": bool(poly.get("cascade_flag") or event.get("cascade_flag")),
        "bridge_market_ids": list(poly.get("bridge_market_ids") or []),
        "time_to_resolution_band": poly.get("time_to_resolution_band")
        or event.get("time_to_resolution_band"),
        "authority_bucket": (event.get("decision_log") or {}).get("coverage_bucket"),
        "root_overall": (event.get("_editorial_root_status") or {}).get("overall"),
        "strategy_category": cat_val,
        "strategy_structure": struct_val,
        "strategy_prompt_mode": mode_val,
        "continuity_eligible": bool(ccov.get("eligible")),
        "continuity_state": event.get("continuity_state"),
        "continuity_role_hint": event.get("continuity_role_hint"),
        "weak_trend_score": ccov.get("weak_trend_score"),
        "editorial_insertion_active": bool((event.get("editorial_insertion") or {}).get("active")),
        "insertion_domain": (event.get("editorial_insertion") or {}).get("domain"),
        "insertion_role": (event.get("editorial_insertion") or {}).get("role"),
    }


def detect_strategy_misalignment(
    contract: dict[str, Any],
) -> list[str]:
    """Human-readable conflict tags for logging (not blocking)."""
    warnings: list[str] = []
    stage = (contract.get("story_stage") or "").lower()
    cat = contract.get("strategy_category")
    mt = (contract.get("move_type") or "").lower()
    casc = contract.get("cascade_flag")
    band = (contract.get("time_to_resolution_band") or "").lower()
    bridges = contract.get("bridge_market_ids") or []

    if casc and stage == "first_mention":
        warnings.append("cascade_with_first_mention_framing")
    if band in ("imminent", "near") and cat == "lateral_discovery":
        warnings.append("resolution_near_with_lateral_discovery")
    if mt == "repricing" and cat == "quick_pulse":
        warnings.append("repricing_with_quick_pulse_may_be_hot")
    if bridges and stage == "first_mention" and not casc:
        warnings.append("bridge_ready_without_cascade_first_mention")

    return warnings


def merge_strategy_alignment_warning(
    event: dict,
    warnings: list[str],
) -> None:
    if not warnings:
        return
    event["strategy_alignment_warning"] = json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "warnings": warnings,
        }
    )
