"""
editorial_strategy_enforcement.py — Align StrategyContext with root-layer semantics.
"""

from __future__ import annotations

from typing import Any

from content_strategy import (
    ContentCategory,
    OutputStructure,
    StrategyContext,
    _CATEGORY_SPECS,
    _STRUCTURE_DIRECTIVES,
)

from editorial_contracts import json_safe


def _rebuild_ctx(
    base: StrategyContext,
    category: ContentCategory,
    structure: OutputStructure | None = None,
) -> StrategyContext:
    spec = _CATEGORY_SPECS[category]
    struct = structure or base.structure
    if struct == OutputStructure.EVENT_LED:
        pass
    elif struct not in spec.structures:
        struct = spec.structures[0]
    active = spec.narrow_prompt if base.prompt_mode == "narrow" else spec.broad_prompt
    constraints = list(spec.constraints) if base.prompt_mode == "narrow" else []
    return StrategyContext(
        category=category,
        structure=struct,
        time_slot=base.time_slot,
        prompt_mode=base.prompt_mode,
        cluster_label=spec.cluster_label,
        category_directive=spec.directive,
        structure_directive=_STRUCTURE_DIRECTIVES[struct],
        lateral_pivot_market=base.lateral_pivot_market,
        active_question=active,
        constraints=constraints,
        iterative_followup=spec.iterative_followup,
        editorial_routing_mode=base.editorial_routing_mode,
        event_risk_detected=base.event_risk_detected,
        routing_reason=base.routing_reason,
    )


def enforce_strategy_context(
    ctx: StrategyContext,
    event: dict,
    editorial_context: dict,
) -> tuple[StrategyContext, dict[str, Any]]:
    """
    If selected strategy conflicts with root signals, switch to a deterministic fallback.
    """
    poly = event.get("_poly_native") or {}
    stage = (editorial_context.get("narrative") or {}).get("stage", "first_mention")
    casc = bool(poly.get("cascade_flag") or event.get("cascade_flag"))
    mt = (poly.get("move_type") or event.get("move_type") or "").lower()
    band = (poly.get("time_to_resolution_band") or event.get("time_to_resolution_band") or "").lower()
    bridges = poly.get("bridge_market_ids") or event.get("_bridge_market_ids") or []

    new_ctx = ctx
    enforced = False
    reasons: list[str] = []

    # Cascade + first_mention + lateral = wrong; prefer pattern discovery (relational framing)
    if casc and stage == "first_mention" and ctx.category == ContentCategory.LATERAL_DISCOVERY:
        new_ctx = _rebuild_ctx(ctx, ContentCategory.PATTERN_DISCOVERY)
        enforced = True
        reasons.append("cascade_first_mention_rerank_from_lateral")

    # Repricing + quick_pulse hot framing = soften to sentiment narrative
    elif mt == "repricing" and ctx.category == ContentCategory.QUICK_PULSE:
        new_ctx = _rebuild_ctx(ctx, ContentCategory.SENTIMENT_NARRATIVE)
        enforced = True
        reasons.append("repricing_rerank_from_quick_pulse")

    # Developing story + lateral discovery intro = prefer sentiment or pattern
    elif stage in ("follow_up", "ongoing_watch", "developing") and ctx.category == ContentCategory.LATERAL_DISCOVERY:
        new_ctx = _rebuild_ctx(ctx, ContentCategory.SENTIMENT_NARRATIVE)
        enforced = True
        reasons.append("developing_stage_rerank_from_lateral")

    # Near resolution + lateral = allow quick pulse for urgency
    elif band in ("imminent", "near") and ctx.category == ContentCategory.LATERAL_DISCOVERY:
        new_ctx = _rebuild_ctx(ctx, ContentCategory.QUICK_PULSE)
        enforced = True
        reasons.append("near_resolution_rerank_to_quick_pulse")

    # Bridge available + pure capital flow without cascade = slight shift to pattern (connection)
    elif bridges and not casc and ctx.category == ContentCategory.CAPITAL_FLOW:
        new_ctx = _rebuild_ctx(ctx, ContentCategory.PATTERN_DISCOVERY)
        enforced = True
        reasons.append("bridge_available_rerank_from_capital_flow")

    log = json_safe(
        {
            "enforced": enforced,
            "conflict_reason": ";".join(reasons) if reasons else None,
            "final_category": new_ctx.category.value,
            "final_structure": new_ctx.structure.value,
        }
    )
    return new_ctx, log
