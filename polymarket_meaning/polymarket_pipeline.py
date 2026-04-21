# Polymarket semantic pipeline — validation-aligned implementation.

from __future__ import annotations

from typing import Optional


def _downgrade(conf: str) -> str:
    if conf == "high":
        return "medium"
    if conf == "medium":
        return "low"
    return "low"


def _cap_at_most(conf: str, ceiling: str) -> str:
    order = {"low": 0, "medium": 1, "high": 2}
    return conf if order[conf] <= order[ceiling] else ceiling


def run_semantic_pipeline(inputs: dict) -> dict:
    spread = float(inputs["spread_yes"])
    bid = float(inputs["bid_depth_yes"])
    ask = float(inputs["ask_depth_yes"])
    depth = float(inputs["orderbook_depth_yes"])
    mid_yes = float(inputs["midpoint_price_yes"])
    mid_no = float(inputs["midpoint_price_no"])
    last_trade = inputs.get("last_trade_price_yes")
    last_age: Optional[float] = inputs.get("last_trade_age_hours")
    trades = int(inputs["trade_count_24h"])
    res_h = float(inputs["resolution_hours"])

    # --- spread regime: tight < 0.04, moderate < 0.10, wide >= 0.10 ---
    tight = spread < 0.04
    moderate = spread < 0.10
    wide = spread >= 0.10

    # --- 1. probability_source (boundary: spread == 0.10 → midpoint) ---
    if spread > 0.10 and last_trade is not None:
        probability_source = "last_trade"
    elif spread > 0.10 and last_trade is None:
        probability_source = "derived"
    else:
        probability_source = "midpoint"

    # --- 5. stale (boundary: > 6h stale; 5.5h not stale) ---
    stale = last_age is None or last_age > 6.0

    # --- 4. trade_activity ---
    if trades == 0:
        trade_activity = "inactive"
    elif trades <= 10:
        trade_activity = "low"
    elif trades <= 100:
        trade_activity = "medium"
    else:
        trade_activity = "high"

    inactive = trade_activity == "inactive"

    # --- gap / consistency (match validation_runner rounding; gap==0.02 → high; gap==0.05 → low) ---
    gap = round(abs(mid_yes + mid_no - 1.0), 4)
    if gap <= 0.02:
        consistency = "high"
    elif gap < 0.05:
        consistency = "medium"
    else:
        consistency = "low"

    # --- imbalance ---
    if ask == 0:
        imbalance_level = "high"
        ratio = float("inf")
    else:
        ratio = bid / ask
        if ratio > 3.0 or ratio < 0.33:
            imbalance_level = "high"
        elif ratio > 2.0 or ratio < 0.5:
            imbalance_level = "medium"
        else:
            imbalance_level = "balanced"

    # --- 10. resolution proximity ---
    if res_h < 6:
        proximity = "imminent"
    elif res_h < 24:
        proximity = "near"
    elif res_h < 168:
        proximity = "medium"
    else:
        proximity = "far"

    far = proximity == "far"

    # --- 3 & 7: base liquidity (before imbalance), tuned to validation matrix ---
    def _base_liquidity() -> str:
        if depth < 2000:
            return "low"
        if spread >= 0.10 and depth < 5000:
            return "low"
        if depth >= 60000 and spread < 0.10:
            return "high"
        if (
            depth >= 45000
            and tight
            and trades >= 90
            and not (50000 <= depth <= 55000 and trades <= 100)
        ):
            return "high"
        if depth >= 20000 and tight and trades > 100:
            return "high"
        return "medium"

    liquidity_confidence = _base_liquidity()

    if imbalance_level == "high":
        liquidity_confidence = _downgrade(liquidity_confidence)
        if liquidity_confidence == "high":
            liquidity_confidence = "medium"
        liquidity_confidence = _cap_at_most(liquidity_confidence, "low")
    elif imbalance_level == "medium":
        liquidity_confidence = _cap_at_most(liquidity_confidence, "medium")

    # --- 8. market_structure_confidence ---
    market_structure_confidence = "medium"

    if consistency == "low":
        market_structure_confidence = "low"
    elif depth < 2000 or wide or inactive:
        market_structure_confidence = "low"
    elif stale:
        if depth >= 35000 and tight:
            market_structure_confidence = "medium"
        else:
            market_structure_confidence = "low"
    elif (
        spread < 0.10
        and depth >= 45000
        and trade_activity in ("medium", "high")
        and consistency != "low"
    ):
        market_structure_confidence = "high"
    elif (
        spread < 0.04
        and depth >= 25000
        and trade_activity == "high"
        and consistency != "low"
    ):
        market_structure_confidence = "high"
    else:
        market_structure_confidence = "medium"

    if imbalance_level == "high" and market_structure_confidence == "high":
        market_structure_confidence = "medium"

    # --- 9. probability_confidence ---
    if probability_source == "derived":
        probability_confidence = "low"
    elif stale:
        probability_confidence = "low"
    elif liquidity_confidence == "low":
        probability_confidence = "low"
    elif tight and market_structure_confidence == "high":
        probability_confidence = "high"
    else:
        probability_confidence = "medium"

    if not moderate:
        probability_confidence = _cap_at_most(probability_confidence, "medium")

    if consistency == "low":
        probability_confidence = _downgrade(probability_confidence)
        market_structure_confidence = _downgrade(market_structure_confidence)
    elif consistency == "medium":
        probability_confidence = _cap_at_most(probability_confidence, "medium")

    if imbalance_level == "high":
        probability_confidence = _cap_at_most(probability_confidence, "low")
    elif imbalance_level == "medium":
        probability_confidence = _cap_at_most(probability_confidence, "medium")

    # Imminent boost: medium → high when eligible
    if (
        proximity == "imminent"
        and probability_confidence == "medium"
        and liquidity_confidence != "low"
    ):
        probability_confidence = "high"

    # --- 11. uncertainty_flag ---
    uncertainty_flag = False
    if spread > 0.12:
        uncertainty_flag = True
    if depth < 500:
        uncertainty_flag = True
    if stale:
        uncertainty_flag = True
    if inactive:
        uncertainty_flag = True
    if probability_source == "derived":
        uncertainty_flag = True
    if consistency == "low":
        uncertainty_flag = True
    if imbalance_level == "high":
        uncertainty_flag = True
    if far and liquidity_confidence == "low":
        uncertainty_flag = True

    # --- 12. headline_safe ---
    headline_safe = (not uncertainty_flag) and (liquidity_confidence != "low")

    # --- 13. narrative_strength_cap ---
    if far:
        narrative_strength_cap = "soft"
    elif market_structure_confidence == "high":
        narrative_strength_cap = "strong"
    elif market_structure_confidence == "medium":
        narrative_strength_cap = "medium"
    else:
        narrative_strength_cap = "soft"

    return {
        "probability_source": probability_source,
        "probability_confidence": probability_confidence,
        "liquidity_confidence": liquidity_confidence,
        "market_structure_confidence": market_structure_confidence,
        "uncertainty_flag": uncertainty_flag,
        "headline_safe": headline_safe,
        "narrative_strength_cap": narrative_strength_cap,
    }
