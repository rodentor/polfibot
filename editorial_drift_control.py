"""
editorial_drift_control.py — Lightweight drift metrics in journalism state (bounded).
"""

from __future__ import annotations

from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe


def record_publish_for_drift(
    j_state: dict[str, Any],
    *,
    category: str,
    strategy_category: str | None,
    copy_repaired: bool,
    bridge: bool,
    authority_bucket: str | None,
) -> None:
    dd = j_state.setdefault("_drift_counters", {})
    dd["publish_n"] = int(dd.get("publish_n", 0)) + 1
    cat = (category or "").lower() or "unknown"
    dd.setdefault("by_category", {})
    dd["by_category"][cat] = int(dd["by_category"].get(cat, 0)) + 1
    sc = (strategy_category or "unknown").lower()
    dd.setdefault("by_strategy_cat", {})
    dd["by_strategy_cat"][sc] = int(dd["by_strategy_cat"].get(sc, 0)) + 1
    if copy_repaired:
        dd["repair_count"] = int(dd.get("repair_count", 0)) + 1
    if bridge:
        dd["bridge_count"] = int(dd.get("bridge_count", 0)) + 1
    if authority_bucket:
        dd.setdefault("by_authority", {})
        dd["by_authority"][authority_bucket] = int(dd["by_authority"].get(authority_bucket, 0)) + 1


def build_editorial_drift_report(j_state: dict[str, Any]) -> dict[str, Any]:
    dd = j_state.get("_drift_counters") or {}
    n = max(int(dd.get("publish_n", 0)), 1)
    repair_rate = float(dd.get("repair_count", 0)) / n
    by_cat = dd.get("by_category") or {}
    dom_cat = max(by_cat.items(), key=lambda x: x[1])[0] if by_cat else ""
    cat_conc = (max(by_cat.values()) / n) if by_cat else 0.0

    flags: list[str] = []
    if repair_rate > 0.35:
        flags.append("high_repair_rate")
    if cat_conc > 0.45:
        flags.append("category_concentration")

    balancing_hint = None
    if flags:
        balancing_hint = "prefer_rotation_diverse_category_and_lower_alarm_framing"

    return json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "sample_publish_n": n,
            "repair_rate": round(repair_rate, 4),
            "dominant_category": dom_cat,
            "category_concentration": round(cat_conc, 4),
            "flags": flags,
            "balancing_hint": balancing_hint,
        }
    )


def maybe_emit_drift_report(
    j_state: dict[str, Any],
    logger: Any,
    every_n: int = 12,
) -> None:
    dd = j_state.get("_drift_counters") or {}
    n = int(dd.get("publish_n", 0))
    if n <= 0 or n % every_n != 0:
        return
    rep = build_editorial_drift_report(j_state)
    j_state["editorial_drift_report"] = rep
    if logger:
        logger.info(f"[EditorialDrift] {rep}")
