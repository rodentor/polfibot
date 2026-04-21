"""
editorial_calibration.py — Multi-dimensional soft behavior calibration (post-root, pre-tier).

Deterministic, bounded nudges to event["score"] only. Does not mutate decision_log.final_score,
tier assignment rules, or strategy contracts. Reversible via logged multipliers.
"""

from __future__ import annotations

import time
from typing import Any

import config as cfg
from content_strategy import ContentCategory, _SIGNAL_NATURAL_CATEGORY
from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe
from logger_config import bot_logger

CALIBRATION_STATE_KEY = "_editorial_calibration_state"
CALIBRATION_REPORT_EVERY = 18

# Soft bounds — product of per-dimension weights clamped globally
_DIM_WEIGHT_MIN = 0.97
_DIM_WEIGHT_MAX = 1.03
_COMBINED_MIN = 0.90
_COMBINED_MAX = 1.10

_ARCHIVE_LOOKBACK = 120


def _published_slice(archive_data: list[Any] | None) -> list[dict[str, Any]]:
    if not isinstance(archive_data, list):
        return []
    out: list[dict[str, Any]] = []
    for e in reversed(archive_data):
        if isinstance(e, dict) and e.get("status") == "published_x":
            out.append(e)
        if len(out) >= _ARCHIVE_LOOKBACK:
            break
    return out


def _safe_float(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _aggregate_archive(entries: list[dict[str, Any]]) -> dict[str, Any]:
    n = max(len(entries), 1)
    casc = 0
    dup_low = 0
    thin = 0
    auth_hi = 0
    repricing = 0
    repair = 0
    bridge = 0
    near_res = 0
    low_liq = 0
    strat_cat: dict[str, int] = {}

    for ent in entries:
        fa = ent.get("feedback_attribution") or {}
        if fa.get("cascade_flag"):
            casc += 1
        dl = ent.get("decision_log") or {}
        if _safe_float(dl.get("duplicate_penalty"), 1.0) < 0.92:
            dup_low += 1
        sc = ent.get("editorial_strategy_contract") or {}
        mt = (sc.get("move_type") or "").lower()
        if mt == "repricing":
            repricing += 1
        pol = ent.get("editorial_policy_log") or {}
        flags = pol.get("flags") or []
        if "thin_move_cautious" in flags:
            thin += 1
        if "low_liquidity_reduce_confidence" in flags:
            low_liq += 1
        ab = (fa.get("authority_bucket") or sc.get("authority_bucket") or "").lower()
        if ab in ("macro", "crypto_major", "politics"):
            auth_hi += 1
        if fa.get("bridge_ids"):
            bridge += 1
        band = (sc.get("time_to_resolution_band") or "").lower()
        if band in ("imminent", "near"):
            near_res += 1
        ccl = ent.get("copy_contract_log") or {}
        if ccl.get("final_status") == "repaired":
            repair += 1
        cat = (sc.get("strategy_category") or "unknown").lower()
        strat_cat[cat] = strat_cat.get(cat, 0) + 1

    return {
        "n": n,
        "cascade_rate": casc / n,
        "duplicate_low_rate": dup_low / n,
        "thin_move_rate": thin / n,
        "authority_dense_rate": auth_hi / n,
        "repricing_rate": repricing / n,
        "repair_rate": repair / n,
        "bridge_rate": bridge / n,
        "resolution_near_rate": near_res / n,
        "low_liquidity_rate": low_liq / n,
        "strat_cat_counts": strat_cat,
    }


def _learning_stats() -> dict[str, Any]:
    perf = cfg.safe_json_load("tweet_performance.json", default=dict)
    if not isinstance(perf, dict):
        return {"variance": 0.0, "n_weights": 0}
    sw = perf.get("signal_weights") or {}
    if not isinstance(sw, dict) or len(sw) < 2:
        return {"variance": 0.0, "n_weights": len(sw) if isinstance(sw, dict) else 0}
    vals = [float(v) for v in sw.values()]
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    return {"variance": var, "n_weights": len(vals)}


def _temporal_from_state(j_state: dict[str, Any] | None) -> dict[str, float]:
    js = j_state or {}
    last_ts = float(js.get("_last_published_ts") or 0)
    now = time.time()
    burst = 1.0 if (now - last_ts) < 120 else 0.0
    # story repeat: count duplicate story_id keys in recent market_pub (heuristic)
    story_keys = [k for k in js if isinstance(k, str) and k.startswith("market_pub:")]
    repeat_hint = min(len(story_keys) / 80.0, 1.0)
    return {"burst_hint": burst, "story_key_density": repeat_hint}


def _dim_status(weight: float, adjusted: bool, reason: str) -> dict[str, Any]:
    return json_safe(
        {
            "status": "adjusted" if adjusted else "ok",
            "weight": round(weight, 5),
            "reason": reason,
        }
    )


def calibrate_decision_dimension(
    event: dict[str, Any],
    agg: dict[str, Any],
) -> tuple[float, dict[str, Any]]:
    """Soft nudge based on population rates vs this event's signals."""
    poly = event.get("_poly_native") or {}
    w = 1.0
    reasons: list[str] = []
    cr = float(agg.get("cascade_rate") or 0)
    dr = float(agg.get("duplicate_low_rate") or 0)
    ar = float(agg.get("authority_dense_rate") or 0)
    rr = float(agg.get("repricing_rate") or 0)

    if cr > 0.38 and (poly.get("cascade_flag") or event.get("cascade_flag")):
        w *= 0.985
        reasons.append("high_cascade_population_penalty")
    if dr > 0.35 and _safe_float((event.get("decision_log") or {}).get("duplicate_penalty"), 1.0) < 0.9:
        w *= 1.012
        reasons.append("duplicate_suppression_relief")
    if ar > 0.45:
        cov = _norm_cov(event)
        if cov in ("macro", "crypto_major", "politics"):
            w *= 0.988
            reasons.append("authority_concentration_trim")
    if rr > 0.42 and (poly.get("move_type") or event.get("move_type")) == "repricing":
        w *= 0.992
        reasons.append("repricing_saturation_soft")

    w = max(_DIM_WEIGHT_MIN, min(_DIM_WEIGHT_MAX, w))
    return w, _dim_status(w, bool(reasons), ";".join(reasons) or "neutral")


def _norm_cov(event: dict[str, Any]) -> str:
    return (
        (event.get("decision_log") or {}).get("coverage_bucket")
        or (event.get("_poly_native") or {}).get("coverage_bucket")
        or ""
    ).lower()


def calibrate_temporal_dimension(
    event: dict[str, Any],
    agg: dict[str, Any],
    j_state: dict[str, Any] | None,
) -> tuple[float, dict[str, Any]]:
    tp = _temporal_from_state(j_state)
    w = 1.0
    reasons: list[str] = []
    # Near-resolution publish density → slight smoothing on new near-res events
    if float(agg.get("resolution_near_rate") or 0) > 0.4:
        band = (event.get("time_to_resolution_band") or "").lower()
        if not band:
            band = (event.get("_poly_native") or {}).get("time_to_resolution_band") or ""
            band = str(band).lower()
        if band in ("imminent", "near"):
            w *= 0.99
            reasons.append("resolution_near_density_smooth")

    if tp["burst_hint"] > 0.5 and (event.get("cascade_flag") or (event.get("_poly_native") or {}).get("cascade_flag")):
        w *= 0.987
        reasons.append("cascade_burst_smooth")

    if tp["story_key_density"] > 0.55:
        w *= 0.993
        reasons.append("story_overcoverage_hint")

    w = max(_DIM_WEIGHT_MIN, min(_DIM_WEIGHT_MAX, w))
    return w, _dim_status(w, bool(reasons), ";".join(reasons) or "neutral")


def calibrate_structure_dimension(event: dict[str, Any], agg: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    """Bias toward underrepresented structure classes (archive vs signal natural category)."""
    counts = agg.get("strat_cat_counts") or {}
    n = max(sum(counts.values()), 1)
    w = 1.0
    reasons: list[str] = []
    sig = event.get("type") or ""
    nat = _SIGNAL_NATURAL_CATEGORY.get(sig, ContentCategory.QUICK_PULSE)
    sc = nat.value

    alertish = (counts.get("quick_pulse", 0) + counts.get("capital_flow", 0)) / n
    lateral = counts.get("lateral_discovery", 0) / n
    pattern = counts.get("pattern_discovery", 0) / n

    if alertish > 0.42:
        if sc in ("sentiment_narrative", "pattern_discovery", "lateral_discovery"):
            w *= 1.015
            reasons.append("alert_heavy_boost_context_family")
    if lateral + pattern < 0.12 and n > 15:
        if sc in ("lateral_discovery", "pattern_discovery"):
            w *= 1.02
            reasons.append("bridge_structure_boost")

    w = max(_DIM_WEIGHT_MIN, min(_DIM_WEIGHT_MAX, w))
    return w, _dim_status(w, bool(reasons), ";".join(reasons) or "neutral")


def calibrate_market_dimension(
    event: dict[str, Any],
    agg: dict[str, Any],
) -> tuple[float, dict[str, Any]]:
    poly = event.get("_poly_native") or {}
    w = 1.0
    reasons: list[str] = []
    tr = float(agg.get("thin_move_rate") or 0)
    lr = float(agg.get("low_liquidity_rate") or 0)
    rr = float(agg.get("repricing_rate") or 0)

    mq = (poly.get("move_quality") or event.get("move_quality") or "").lower()
    if tr > 0.35 and mq in ("thin", "uncertain", "low"):
        w *= 0.988
        reasons.append("thin_market_saturation")
    if lr > 0.3 and float(event.get("volume24h") or 0) < 40_000:
        w *= 0.99
        reasons.append("low_liquidity_trim")
    if rr > 0.4 and (poly.get("move_type") or event.get("move_type")) == "repricing":
        w *= 0.991
        reasons.append("repricing_coverage_trim")
    if (poly.get("cascade_flag") or event.get("cascade_flag")) and tr < 0.2:
        w *= 1.012
        reasons.append("cascade_family_support")

    w = max(_DIM_WEIGHT_MIN, min(_DIM_WEIGHT_MAX, w))
    return w, _dim_status(w, bool(reasons), ";".join(reasons) or "neutral")


def calibrate_language_dimension(
    event: dict[str, Any],
    agg: dict[str, Any],
) -> tuple[float, dict[str, Any]]:
    w = 1.0
    reasons: list[str] = []
    rep_r = float(agg.get("repair_rate") or 0)
    try:
        from editorial_policy import build_editorial_policy_log

        pol = build_editorial_policy_log(event, {}) or {}
    except Exception:
        pol = event.get("editorial_policy_log") or {}
    flags = pol.get("flags") or []

    if rep_r > 0.32:
        w *= 0.992
        reasons.append("high_repair_rate_tone_dampen")
    if "repricing_non_alarm" in flags and rep_r < 0.15:
        w *= 1.01
        reasons.append("caution_tone_room")

    w = max(_DIM_WEIGHT_MIN, min(_DIM_WEIGHT_MAX, w))
    return w, _dim_status(w, bool(reasons), ";".join(reasons) or "neutral")


def calibrate_learning_dimension(
    _agg: dict[str, Any],
    ls: dict[str, Any],
) -> tuple[float, dict[str, Any]]:
    w = 1.0
    reasons: list[str] = []
    var = float(ls.get("variance") or 0)
    if var > 0.08 and ls.get("n_weights", 0) >= 4:
        w *= 0.993
        reasons.append("feedback_variance_dampen")
    w = max(_DIM_WEIGHT_MIN, min(_DIM_WEIGHT_MAX, w))
    return w, _dim_status(w, bool(reasons), ";".join(reasons) or "neutral")


def apply_editorial_calibration_batch(
    events: list[dict[str, Any]],
    j_state: dict[str, Any] | None,
    archive_data: list[Any] | None,
) -> None:
    """
    Mutates event["score"] with bounded product multiplier; attaches editorial_calibration.
    """
    if not events:
        return

    entries = _published_slice(archive_data)
    agg = _aggregate_archive(entries)
    ls = _learning_stats()

    cycle_n = int((j_state or {}).get(CALIBRATION_STATE_KEY, {}).get("cycle_n", 0)) + 1
    if j_state is not None:
        st = j_state.setdefault(CALIBRATION_STATE_KEY, {})
        st["cycle_n"] = cycle_n
        st["last_agg_snapshot"] = json_safe(
            {k: agg[k] for k in ("cascade_rate", "repair_rate", "n") if k in agg}
        )

    for event in events:
        wd, dlog = calibrate_decision_dimension(event, agg)
        wt, tlog = calibrate_temporal_dimension(event, agg, j_state)
        ws, slog = calibrate_structure_dimension(event, agg)
        wm, mlog = calibrate_market_dimension(event, agg)
        wl, llog = calibrate_language_dimension(event, agg)
        wlr, lrlog = calibrate_learning_dimension(agg, ls)

        combined = wd * wt * ws * wm * wl * wlr
        combined = max(_COMBINED_MIN, min(_COMBINED_MAX, combined))

        old_score = _safe_float(event.get("score"), 0.0)
        event["score"] = old_score * combined
        event["_calibration_score_multiplier"] = round(combined, 6)

        event["editorial_calibration"] = json_safe(
            {
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "decision": dlog,
                "temporal": tlog,
                "structure": slog,
                "market": mlog,
                "language": llog,
                "learning": lrlog,
                "combined_multiplier": round(combined, 6),
                "calibration_decision": dlog,
                "calibration_temporal": tlog,
                "calibration_structure": slog,
                "calibration_market": mlog,
                "calibration_language": llog,
                "calibration_learning": lrlog,
            }
        )
        event["editorial_calibration_log"] = json_safe(
            {
                "weights": {
                    "decision": wd,
                    "temporal": wt,
                    "structure": ws,
                    "market": wm,
                    "language": wl,
                    "learning": wlr,
                },
                "population_snapshot": {
                    "archive_n": agg.get("n"),
                    "cascade_rate": round(float(agg.get("cascade_rate") or 0), 4),
                    "repair_rate": round(float(agg.get("repair_rate") or 0), 4),
                },
            }
        )

    if j_state is not None and cycle_n % CALIBRATION_REPORT_EVERY == 0:
        j_state["calibration_report"] = json_safe(
            {
                "cycle": cycle_n,
                "dimensions": "decision,temporal,structure,market,language,learning",
                "imbalance_hints": _imbalance_hints(agg),
                "learning_variance": round(ls.get("variance", 0), 6),
            }
        )
        bot_logger.info(f"[EditorialCalibration] report cycle={cycle_n} agg_n={agg.get('n')}")


def _imbalance_hints(agg: dict[str, Any]) -> list[str]:
    hints: list[str] = []
    if float(agg.get("cascade_rate") or 0) > 0.38:
        hints.append("high_cascade_share")
    if float(agg.get("repair_rate") or 0) > 0.3:
        hints.append("high_copy_repair_share")
    sc = agg.get("strat_cat_counts") or {}
    n = max(sum(sc.values()), 1)
    if (sc.get("quick_pulse", 0) + sc.get("capital_flow", 0)) / n > 0.45:
        hints.append("alert_structure_domination")
    return hints
