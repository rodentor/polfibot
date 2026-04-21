"""
editorial_continuity_coverage.py — Low-intensity continuity coverage (post–gündem coverage).

Soft multipliers + metadata only. Does not replace editorial_coverage_engine, tier routing,
strategy contracts, or publish guard.
"""

from __future__ import annotations

import time
from typing import Any

import config as cfg
from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe
from logger_config import bot_logger

CONTINUITY_KEY = "_continuity_coverage"
ENGINE_VERSION = 1

_CONTINUITY_BOOST: dict[str, float] = {
    "state_update": 1.01,
    "context": 1.015,
    "slow_developing": 1.02,
    "bridge_light": 1.015,
    "low_resolution_watch": 1.025,
}

_CONTINUITY_ROLE_HINT: dict[str, str] = {
    "state_update": "STATE_UPDATE",
    "context": "CONTEXT",
    "slow_developing": "SLOW_DEVELOPING",
    "bridge_light": "CONTEXT_LINK_LIGHT",
    "low_resolution_watch": "STATE_WATCH_LIGHT",
}

_MULT_MIN = 0.98
_MULT_MAX = 1.05

# Streak thresholds (deterministic nudges)
_STREAK_SOFT = 3
_STREAK_STRONG = 7
_STREAK_BOOST_SOFT = 1.008
_STREAK_BOOST_STRONG = 1.015

# Decay
_DECAY_PER_STALE_CYCLE = 0.04
_MAX_STALE_WITHOUT_IMPROVE = 8


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _gundem_story(j_state: dict[str, Any] | None, sid: str) -> dict[str, Any]:
    if not j_state or not sid:
        return {}
    gc = j_state.get("_gundem_coverage") or {}
    return (gc.get("stories") or {}).get(sid) or {}


def _cc_story(cc: dict[str, Any], sid: str) -> dict[str, Any]:
    st = cc.setdefault("stories", {})
    return st.setdefault(sid, {})


def _is_dominant_strong(ev: dict[str, Any]) -> bool:
    """True when gündem engine already treats this event as strong coverage."""
    cs = (ev.get("coverage_state") or "").strip()
    ce = ev.get("coverage_engine") or {}
    conf = _sf(ce.get("confidence"), 0.0)
    boost = _sf(ce.get("boost"), 1.0)
    ch = abs(_sf(ev.get("change"), 0.0))
    if cs in ("leader", "developing", "followup") and conf >= 0.45 and boost >= 1.02:
        return True
    if cs == "resolution_watch" and conf >= 0.5 and h2r_hours(ev) < 72:
        return True
    if cs == "bridge" and ch >= 0.035:
        return True
    return False


def h2r_hours(ev: dict[str, Any]) -> float:
    poly = ev.get("_poly_native") or {}
    h = ev.get("time_to_resolution_h")
    if h is None:
        h = poly.get("time_to_resolution_h")
    return _sf(h, 9999.0)


def _policy_blocks_continuity(ev: dict[str, Any]) -> bool:
    """Thin / noisy / bad title — no continuity filler."""
    pol = ev.get("editorial_policy_log") or {}
    flags = [str(x).lower() for x in (pol.get("flags") or [])]
    if any(
        x in flags
        for x in (
            "thin_move_cautious",
            "low_liquidity_reduce_confidence",
        )
    ):
        return True
    mq = (ev.get("move_quality") or "").lower()
    if mq == "noise":
        return True
    tq = _sf(ev.get("title_quality"), 0.5)
    if tq < 0.38:
        return True
    dp = _sf(ev.get("duplicate_penalty"), 1.0)
    if dp < 0.82:
        return True
    return False


def _continuity_state_and_reasons(
    ev: dict[str, Any],
    g_snap: dict[str, Any],
    c_snap: dict[str, Any],
    now_ts: float,
) -> tuple[str | None, list[str], float]:
    """
    Returns (state or None, reasons, weak_trend_score).
    Explicit deterministic rules only.
    """
    poly = ev.get("_poly_native") or {}
    reasons: list[str] = []
    sid = ev.get("canonical_story_id") or ev.get("story_id") or ""

    root = _sf((ev.get("decision_log") or {}).get("final_score"), _sf(ev.get("score"), 0.0))
    vd = abs(_sf(poly.get("volume_delta"), 0.0))
    ch = abs(_sf(ev.get("change"), 0.0))
    vol24 = _sf(ev.get("volume24h"), 0.0)
    band = (
        ev.get("time_to_resolution_band") or poly.get("time_to_resolution_band") or ""
    ).lower()
    h2r = h2r_hours(ev)
    bridges = ev.get("_bridge_market_ids") or poly.get("bridge_market_ids") or []
    cycles_g = int(g_snap.get("cycles_seen") or 0)
    cycles_c = int(c_snap.get("cycles_seen_weak") or 0)
    peak = _sf(g_snap.get("peak_score"), _sf(c_snap.get("peak_score_weak"), 0.0))

    # Weak trend score (0–1): observable composites only
    wts = min(
        1.0,
        (vd / 80_000.0) * 0.35
        + min(1.0, ch * 12.0) * 0.3
        + (1.0 if vol24 >= 8_000 else vol24 / 8_000.0 * 0.5) * 0.25
        + (0.1 if cycles_g >= 2 else 0.0),
    )

    # Hard exclusions
    if root < 22.0 and vol24 < 3_000:
        return None, ["root_and_volume_too_low"], wts
    if _policy_blocks_continuity(ev):
        return None, ["policy_or_quality_block"], wts

    cs_g = (ev.get("coverage_state") or "").strip()

    # 1) Low resolution watch (muted move, approaching end)
    if (
        band in ("near", "imminent", "medium")
        and h2r < 120.0
        and ch < 0.042
        and cs_g != "resolution_watch"
    ):
        reasons.extend(
            ["resolution_window_muted", "band_" + band, f"h2r_{h2r:.1f}"]
        )
        return "low_resolution_watch", reasons, wts

    # 2) Bridge light
    if bridges and len(bridges) > 0 and ch < 0.038 and cs_g != "bridge":
        reasons.append("bridge_ids_weak_move")
        return "bridge_light", reasons, wts

    # 3) Slow developing
    if (
        cycles_g >= 3
        and 0.008 <= ch <= 0.04
        and 38.0 <= root <= 85.0
        and vd < 45_000.0
    ):
        reasons.append("multi_cycle_moderate_move")
        return "slow_developing", reasons, wts

    # 4) State update (stable, live, repeated cycles)
    if (
        cycles_g >= 2
        and 32.0 <= root <= 78.0
        and ch < 0.025
        and vol24 >= 6_000
    ):
        reasons.append("stable_multi_cycle_snapshot")
        return "state_update", reasons, wts

    # 5) Context (weak momentum but persistent family/story)
    if (
        (cycles_g >= 2 or cycles_c >= 1)
        and root >= 28.0
        and wts >= 0.22
        and (peak <= 0 or root >= peak * 0.55)
    ):
        reasons.append("persistent_weak_context")
        return "context", reasons, wts

    return None, ["no_continuity_rule_matched"], wts


def _repeat_penalties(
    ev: dict[str, Any],
    cc: dict[str, Any],
    now_ts: float,
    cstate: str,
) -> float:
    """Stricter than dominant coverage — decay fast on repeat."""
    sid = ev.get("canonical_story_id") or ev.get("story_id") or ""
    fid = str(ev.get("market_family_id") or "solo")
    cat = (ev.get("category") or ev.get("cat_slug") or "").lower()

    m = 1.0
    st = (cc.get("stories") or {}).get(sid) or {}
    lp = _sf(st.get("last_continuity_publish_ts"), 0.0)
    if lp and (now_ts - lp) < 4 * 3600:
        m *= 0.88
    if lp and (now_ts - lp) < 90 * 60:
        m *= 0.82

    last_st_map = cc.get("last_continuity_state_by_story") or {}
    if cstate and sid and last_st_map.get(sid) == cstate:
        m *= 0.91

    flp = _sf((cc.get("family_last_continuity_publish") or {}).get(fid), 0.0)
    if flp and (now_ts - flp) < 2.5 * 3600:
        m *= 0.93

    clp = _sf((cc.get("category_last_continuity_publish") or {}).get(cat), 0.0)
    if cat and clp and (now_ts - clp) < 2 * 3600:
        m *= 0.94

    vd = abs(_sf((ev.get("_poly_native") or {}).get("volume_delta"), 0.0))
    ch = abs(_sf(ev.get("change"), 0.0))
    if vd < 4_000 and ch < 0.006:
        m *= 0.9

    return max(0.72, min(1.0, m))


def _decay_factor(c_snap: dict[str, Any]) -> float:
    stale = int(c_snap.get("stale_cycles", 0))
    base = 1.0 - min(0.45, stale * _DECAY_PER_STALE_CYCLE)
    return max(0.55, base)


def _update_weak_memory(
    cc: dict[str, Any],
    ev: dict[str, Any],
    sid: str,
    now_ts: float,
) -> None:
    if not sid:
        return
    snap = _cc_story(cc, sid)
    sc = _sf(ev.get("score"), 0.0)
    prev_peak = _sf(snap.get("peak_score_weak"), 0.0)
    snap["peak_score_weak"] = max(prev_peak, sc)
    snap["last_seen_ts"] = now_ts
    snap["cycles_seen_weak"] = int(snap.get("cycles_seen_weak", 0)) + 1
    snap["family_id"] = str(ev.get("market_family_id") or "solo")
    band = (
        ev.get("time_to_resolution_band")
        or (ev.get("_poly_native") or {}).get("time_to_resolution_band")
        or ""
    )
    snap["resolution_band"] = band
    if prev_peak > 0 and sc < prev_peak * 0.92:
        snap["stale_cycles"] = int(snap.get("stale_cycles", 0)) + 1
    elif sc >= prev_peak * 0.98:
        snap["stale_cycles"] = 0


def apply_continuity_coverage_batch(
    events: list[dict[str, Any]],
    j_state: dict[str, Any] | None,
    *,
    now_ts: float | None = None,
) -> None:
    if not events or j_state is None:
        return
    ts = float(now_ts if now_ts is not None else time.time())
    cc = j_state.setdefault(CONTINUITY_KEY, {})
    cc["version"] = ENGINE_VERSION
    cc["cycle_n"] = int(cc.get("cycle_n", 0)) + 1

    streak = int(cc.get("no_publish_streak", 0))

    scores = [_sf(e.get("score"), 0.0) for e in events]
    batch_max = max(scores) if scores else 0.0

    # Batch-level: any strong dominant?
    batch_has_strong = any(
        _sf(e.get("score"), 0) >= batch_max * 0.92 and _is_dominant_strong(e)
        for e in events
    )

    seen_sid: set[str] = set()
    for ev in events:
        sid = ev.get("canonical_story_id") or ev.get("story_id") or ""
        if sid and sid not in seen_sid:
            seen_sid.add(sid)
            _update_weak_memory(cc, ev, sid, ts)

    for ev in events:
        sid = ev.get("canonical_story_id") or ev.get("story_id") or "unknown"
        g_snap = _gundem_story(j_state, sid)
        c_snap = (cc.get("stories") or {}).get(sid) or {}

        dom = _is_dominant_strong(ev)
        if dom:
            ev["continuity_eligible"] = False
            ev["continuity_reason"] = ["suppressed_dominant_coverage_active"]
            ev["continuity_state"] = None
            ev["continuity_role_hint"] = None
            ev["continuity_coverage"] = json_safe(
                {
                    "schema_version": CONTRACT_SCHEMA_VERSION,
                    "eligible": False,
                    "state": None,
                    "boost": 1.0,
                    "reason": ["suppressed_dominant_coverage_active"],
                    "weak_trend_score": 0.0,
                    "no_publish_streak": streak,
                    "repeat_count": int(c_snap.get("continuity_publish_count", 0)),
                    "decay_factor": 1.0,
                    "family_id": str(ev.get("market_family_id") or "solo"),
                    "story_id": sid,
                    "temporal_relaxation": 0.0,
                    "batch_has_strong_dominant": batch_has_strong,
                }
            )
            ev["continuity_log"] = json_safe(
                {"engine": "continuity_coverage", "eligible": False}
            )
            continue

        cstate, reasons, wts = _continuity_state_and_reasons(
            ev, g_snap, c_snap, ts
        )

        if cstate is None or not reasons:
            ev["continuity_eligible"] = False
            ev["continuity_reason"] = reasons
            ev["continuity_state"] = None
            ev["continuity_role_hint"] = None
            ev["continuity_coverage"] = json_safe(
                {
                    "schema_version": CONTRACT_SCHEMA_VERSION,
                    "eligible": False,
                    "state": None,
                    "boost": 1.0,
                    "reason": reasons,
                    "weak_trend_score": round(wts, 4),
                    "no_publish_streak": streak,
                    "repeat_count": int(c_snap.get("continuity_publish_count", 0)),
                    "decay_factor": round(_decay_factor(c_snap), 4),
                    "family_id": str(ev.get("market_family_id") or "solo"),
                    "story_id": sid,
                    "temporal_relaxation": 0.0,
                }
            )
            ev["continuity_log"] = json_safe(
                {"engine": "continuity_coverage", "eligible": False, "reasons": reasons}
            )
            continue

        stale = int(c_snap.get("stale_cycles", 0))
        if stale >= _MAX_STALE_WITHOUT_IMPROVE and wts < 0.18:
            ev["continuity_eligible"] = False
            ev["continuity_reason"] = reasons + ["continuity_decay_stale"]
            ev["continuity_state"] = None
            ev["continuity_role_hint"] = None
            ev["continuity_coverage"] = json_safe(
                {
                    "schema_version": CONTRACT_SCHEMA_VERSION,
                    "eligible": False,
                    "state": None,
                    "boost": 1.0,
                    "reason": ev["continuity_reason"],
                    "weak_trend_score": round(wts, 4),
                    "no_publish_streak": streak,
                    "decay_factor": round(_decay_factor(c_snap), 4),
                    "family_id": str(ev.get("market_family_id") or "solo"),
                    "story_id": sid,
                    "temporal_relaxation": 0.0,
                }
            )
            ev["continuity_log"] = json_safe(
                {"engine": "continuity_coverage", "eligible": False, "decay": True}
            )
            continue

        base = _CONTINUITY_BOOST.get(cstate, 1.0)
        rp = _repeat_penalties(ev, cc, ts, cstate)
        dk = _decay_factor(c_snap)

        streak_boost = 1.0
        if streak >= _STREAK_STRONG:
            streak_boost = _STREAK_BOOST_STRONG
        elif streak >= _STREAK_SOFT:
            streak_boost = _STREAK_BOOST_SOFT

        # Slight global dampen if batch has strong dominant elsewhere
        batch_damp = 0.992 if batch_has_strong else 1.0

        raw = base * rp * dk * streak_boost * batch_damp
        final_m = max(_MULT_MIN, min(_MULT_MAX, raw))

        relax = 0.0
        if cstate in ("state_update", "context") and wts >= 0.25:
            relax = 0.018
        elif cstate == "low_resolution_watch":
            relax = 0.022

        old = _sf(ev.get("score"), 0.0)
        ev["score"] = old * final_m

        ev["continuity_eligible"] = True
        ev["continuity_reason"] = reasons
        ev["continuity_state"] = cstate
        ev["continuity_role_hint"] = _CONTINUITY_ROLE_HINT.get(cstate, "CONTEXT")

        ev["continuity_coverage"] = json_safe(
            {
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "eligible": True,
                "state": cstate,
                "boost": round(final_m, 6),
                "base_boost": base,
                "repeat_penalty_factor": round(rp, 4),
                "decay_factor": round(dk, 4),
                "streak_boost": round(streak_boost, 4),
                "reason": reasons,
                "weak_trend_score": round(wts, 4),
                "no_publish_streak": streak,
                "repeat_count": int(c_snap.get("continuity_publish_count", 0)),
                "family_id": str(ev.get("market_family_id") or "solo"),
                "story_id": sid,
                "temporal_relaxation": round(relax, 4),
                "continuity_repeat_penalty": round(rp, 4),
                "continuity_family_penalty": 1.0,
                "continuity_category_penalty": 1.0,
                "batch_dominant_dampen": round(batch_damp, 4),
            }
        )
        ev["continuity_log"] = json_safe(
            {
                "engine": "continuity_coverage",
                "version": ENGINE_VERSION,
                "eligible": True,
                "state": cstate,
                "role_hint": ev["continuity_role_hint"],
                "multiplier": round(final_m, 6),
            }
        )

    for ev in events:
        try:
            from continuity_editorial_layer import attach_continuity_editorial_metadata

            attach_continuity_editorial_metadata(ev)
        except Exception as _ce_ed:
            bot_logger.debug(f"[ContinuityEditorial] {_ce_ed}")

    _maybe_emit_report(cc, j_state)


def _maybe_emit_report(cc: dict[str, Any], j_state: dict[str, Any]) -> None:
    n = int(cc.get("cycle_n", 0))
    if n % 24 != 0:
        return
    j_state["continuity_report"] = json_safe(
        {
            "cycle": n,
            "no_publish_streak": int(cc.get("no_publish_streak", 0)),
            "stories_tracked": len(cc.get("stories") or {}),
        }
    )


def increment_no_publish_streak(j_state: dict[str, Any] | None) -> None:
    if j_state is None:
        return
    cc = j_state.setdefault(CONTINUITY_KEY, {})
    cc["no_publish_streak"] = int(cc.get("no_publish_streak", 0)) + 1
    cc["last_no_publish_cycle_ts"] = time.time()


def reset_no_publish_streak(j_state: dict[str, Any] | None) -> None:
    if j_state is None:
        return
    cc = j_state.setdefault(CONTINUITY_KEY, {})
    cc["no_publish_streak"] = 0
    cc["last_publish_cycle_ts"] = time.time()


def record_continuity_publish(j_state: dict[str, Any] | None, event: dict[str, Any]) -> None:
    """After successful publish — continuity memory (dominant vs continuity distinguished)."""
    if j_state is None:
        return
    cc = j_state.setdefault(CONTINUITY_KEY, {})
    now = time.time()
    sid = event.get("canonical_story_id") or event.get("story_id")
    if not sid:
        return
    st = _cc_story(cc, sid)
    cov = event.get("continuity_coverage") or {}
    if cov.get("eligible"):
        st["continuity_publish_count"] = int(st.get("continuity_publish_count", 0)) + 1
        st["last_continuity_publish_ts"] = now
        st["last_continuity_state"] = event.get("continuity_state")
        cc.setdefault("last_continuity_publish_ts", now)
        fid = str(event.get("market_family_id") or "solo")
        cc.setdefault("family_last_continuity_publish", {})[fid] = now
        cat = (event.get("category") or event.get("cat_slug") or "").lower()
        if cat:
            cc.setdefault("category_last_continuity_publish", {})[cat] = now
        cc.setdefault("last_continuity_state_by_story", {})[sid] = event.get(
            "continuity_state"
        )
    st["dominant_publish"] = bool(
        (event.get("coverage_engine") or {}).get("boost", 1.0) >= 1.03
    )
    bot_logger.debug(
        f"[ContinuityEngine] publish_record story={sid[:14]}… "
        f"continuity={cov.get('eligible')}"
    )


def merge_continuity_feedback_flags(event: dict[str, Any]) -> dict[str, Any]:
    """Separate learning bucket for continuity vs dominant (metadata)."""
    cc = event.get("continuity_coverage") or {}
    eligible = bool(cc.get("eligible"))
    return {
        "continuity_weight_bucket": "continuity" if eligible else "dominant_or_none",
        "continuity_feedback_flag": eligible,
        "coverage_kind": "continuity" if eligible else "dominant_or_standard",
    }
