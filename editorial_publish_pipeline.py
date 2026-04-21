"""
editorial_publish_pipeline.py — Explicit pipeline state and intent-shift logging.
"""

from __future__ import annotations

from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe
from editorial_continuity_coverage import merge_continuity_feedback_flags
from editorial_insertion_layer import merge_insertion_feedback_flags


def build_pipeline_record(
    event: dict,
    *,
    strategy_contract: dict[str, Any] | None,
    tier_routing_log: dict[str, Any] | None,
    copy_contract_log: dict[str, Any] | None,
    publish_guard_result: dict[str, Any] | None,
) -> dict[str, Any]:
    """Single serializable snapshot for archive / debugging."""
    root = {
        "story_id": event.get("story_id"),
        "market_family_id": event.get("market_family_id"),
        "root_status": event.get("_editorial_root_status"),
        "score": round(float(event.get("score") or 0), 4),
    }
    ccov = event.get("continuity_coverage") or {}
    ins = event.get("editorial_insertion") or {}
    return json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "root_summary": root,
            "tier_routing": tier_routing_log or {},
            "strategy_contract": strategy_contract or {},
            "copy_contract": copy_contract_log or {},
            "publish_guard": publish_guard_result or {},
            "continuity_coverage": {
                "eligible": bool(ccov.get("eligible")),
                "state": event.get("continuity_state"),
                "boost": ccov.get("boost"),
                "role_hint": event.get("continuity_role_hint"),
            },
            "editorial_insertion": {
                "active": bool(ins.get("active")),
                "domain": ins.get("domain"),
                "role": ins.get("role"),
                "boost": ins.get("boost"),
            },
        }
    )


def build_feedback_attribution(
    event: dict,
    editorial_context: dict | None,
    copy_contract_log: dict[str, Any] | None,
) -> dict[str, Any]:
    """Explicit attribution for performance learning (bounded, not raw engagement only)."""
    ec = editorial_context or {}
    nar = ec.get("narrative") or {}
    sc = event.get("editorial_strategy_contract") or {}
    root_st = event.get("_editorial_root_status") or {}
    poly = event.get("_poly_native") or {}
    base = {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "tweet_role": "main",
        "value_mode": (ec.get("news_tier") or {}).get("tier"),
        "story_stage": nar.get("stage"),
        "editorial_level": ec.get("depth_tier") or nar.get("depth_tier"),
        "move_type": poly.get("move_type") or event.get("move_type"),
        "move_quality": poly.get("move_quality") or event.get("move_quality"),
        "authority_bucket": (event.get("decision_log") or {}).get("coverage_bucket"),
        "strategy_label": sc.get("strategy_category"),
        "language_contract_status": (copy_contract_log or {}).get("final_status"),
        "copy_repaired": (copy_contract_log or {}).get("final_status") == "repaired",
        "root_overall": root_st.get("overall"),
        "root_degraded": root_st.get("overall") in ("degraded", "partial"),
        "cascade_flag": bool(poly.get("cascade_flag") or event.get("cascade_flag")),
        "bridge_ids": list(poly.get("bridge_market_ids") or []),
    }
    base.update(merge_continuity_feedback_flags(event))
    base.update(merge_insertion_feedback_flags(event))
    return json_safe(base)


def log_pipeline_intent_shift(
    event: dict,
    field: str,
    old: Any,
    new: Any,
    reason: str,
) -> None:
    shifts = event.setdefault("_pipeline_intent_shifts", [])
    shifts.append(
        json_safe(
            {
                "field": field,
                "old": old,
                "new": new,
                "reason": reason,
            }
        )
    )
    event["pipeline_intent_shift"] = json_safe(
        {"schema_version": CONTRACT_SCHEMA_VERSION, "shifts": shifts}
    )
