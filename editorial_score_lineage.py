"""
editorial_score_lineage.py — Explicit score decomposition (no silent mutation).
"""

from __future__ import annotations

from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe


def build_score_lineage(event: dict) -> dict[str, Any]:
    """Aggregate numeric lineage from decision_log + tier routing (read-only)."""
    dl = event.get("decision_log") or {}
    tr = event.get("tier_routing_log") or {}
    poly = event.get("_poly_native") or {}

    tier_effect = None
    op = tr.get("output_pool")
    if op == "tier_1a":
        tier_effect = "priority_pool_a"
    elif op == "tier_1b":
        tier_effect = "secondary_pool_b"
    elif op in ("tier_2", "tier_3"):
        tier_effect = f"heartbeat_{op}"

    return json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "base_score": dl.get("base_score"),
            "coverage_weight": dl.get("coverage_weight"),
            "authority_score": dl.get("authority_score"),
            "authority_weight": dl.get("authority_weight"),
            "noise_penalty": dl.get("noise_penalty"),
            "poly_mult": dl.get("poly_mult"),
            "story_boost": dl.get("story_boost"),
            "trend_boost": dl.get("trend_boost"),
            "cascade_boost": dl.get("cascade_boost"),
            "bridge_boost": dl.get("bridge_boost"),
            "final_score": dl.get("final_score"),
            "event_score_after_root": round(float(event.get("score") or 0), 4),
            "tier_effect": tier_effect,
            "tier_a_selective_ok": dl.get("tier_a_selective_ok"),
            "strategy_effect": "applied_via_strategy_ctx",
            "guard_effect": "applied_at_publish_pipeline",
            "poly_native_resolution_mult": poly.get("resolution_mult"),
        }
    )
