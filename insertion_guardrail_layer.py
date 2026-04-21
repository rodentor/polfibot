"""
insertion_guardrail_layer.py — Evaluation + hard budgets for editorial insertion (macro fallback).

Does not create signals or change tier routing. Only gates insertion quality and frequency.
"""

from __future__ import annotations

import time
from typing import Any

import config as cfg
from editorial_contracts import json_safe

_INSERTION_ST = "_editorial_insertion"


def _ins_state(j_state: dict[str, Any]) -> dict[str, Any]:
    return j_state.setdefault(_INSERTION_ST, {})


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def record_publish_for_insertion_eval(
    j_state: dict[str, Any] | None,
    *,
    insertion: bool,
    continuity: bool = False,
    now_ts: float | None = None,
) -> None:
    """
    Call on every successful publish to maintain feed-share window and eval ring.
    insertion=True only when editorial_insertion.active on that publish.
    """
    if j_state is None:
        return
    now = float(now_ts if now_ts is not None else time.time())
    st = _ins_state(j_state)
    share_w = int(getattr(cfg, "EDITORIAL_INSERTION_SHARE_WINDOW", 10))
    fw = st.setdefault("feed_share_window", [])
    fw.append(
        {
            "ts": now,
            "insertion": bool(insertion),
            "continuity": bool(continuity),
        }
    )
    st["feed_share_window"] = fw[-max(share_w, 50) :]

    ring = st.setdefault("insertion_ring_last50", [])
    ring.append(1 if insertion else 0)
    st["insertion_ring_last50"] = ring[-50:]

    dom_ring = st.setdefault("dominant_ring_last50", [])
    dom_ring.append(0 if insertion else 1)
    st["dominant_ring_last50"] = dom_ring[-50:]

    cont_ring = st.setdefault("continuity_ring_last50", [])
    cont_ring.append(1 if continuity else 0)
    st["continuity_ring_last50"] = cont_ring[-50:]


def _insertion_ts_in_window(st: dict[str, Any], now: float, window_s: float) -> list[float]:
    tw = st.get("insertion_ts_window")
    if not isinstance(tw, list):
        return []
    cutoff = now - window_s
    return [float(t) for t in tw if isinstance(t, (int, float)) and float(t) >= cutoff]


def check_insertion_hard_budgets(st: dict[str, Any], now: float) -> dict[str, Any]:
    """
    All three budgets must pass. Returns allowed + remaining counts + reason code.
    """
    max_h = int(getattr(cfg, "EDITORIAL_INSERTION_MAX_PER_HOUR", 1))
    win_h = float(getattr(cfg, "EDITORIAL_INSERTION_WINDOW_HOURS", 6))
    max_win = int(getattr(cfg, "EDITORIAL_INSERTION_MAX_PER_WINDOW", 3))
    share_n = int(getattr(cfg, "EDITORIAL_INSERTION_SHARE_WINDOW", 10))
    share_max = float(getattr(cfg, "EDITORIAL_INSERTION_SHARE_MAX", 0.20))

    hourly = _insertion_ts_in_window(st, now, 3600.0)
    rolling = _insertion_ts_in_window(st, now, win_h * 3600.0)

    hourly_remaining = max(0, max_h - len(hourly))
    window_remaining = max(0, max_win - len(rolling))

    if len(hourly) >= max_h:
        return {
            "allowed": False,
            "blocked_reason": "hourly_budget",
            "hourly_remaining": 0,
            "window_remaining": window_remaining,
            "share_remaining": None,
        }
    if len(rolling) >= max_win:
        return {
            "allowed": False,
            "blocked_reason": "rolling_budget",
            "hourly_remaining": hourly_remaining,
            "window_remaining": 0,
            "share_remaining": None,
        }

    fw = st.get("feed_share_window") or []
    if not isinstance(fw, list):
        fw = []
    tail = fw[-share_n:] if share_n else fw
    ins_in_share = sum(1 for x in tail if isinstance(x, dict) and x.get("insertion"))
    n = len(tail)
    cap_full = int(share_max * share_n + 1e-9)
    if n == 0:
        max_ins = cap_full
    else:
        max_ins = min(cap_full, max(1, int(share_max * n + 0.999)))
    share_remaining = max(0, max_ins - ins_in_share)

    if ins_in_share >= max_ins:
        return {
            "allowed": False,
            "blocked_reason": "share_budget",
            "hourly_remaining": hourly_remaining,
            "window_remaining": window_remaining,
            "share_remaining": 0,
        }

    return {
        "allowed": True,
        "blocked_reason": None,
        "hourly_remaining": hourly_remaining,
        "window_remaining": window_remaining,
        "share_remaining": share_remaining,
    }


def check_insertion_gap(st: dict[str, Any], now: float) -> dict[str, Any]:
    min_gap = float(getattr(cfg, "EDITORIAL_INSERTION_MIN_GAP_S", 45 * 60))
    last_ts = _sf(st.get("last_insertion_ts"), 0.0)
    if last_ts and (now - last_ts) < min_gap:
        return {"ok": False, "blocked_reason": "cooldown", "gap_remaining_s": min_gap - (now - last_ts)}
    return {"ok": True, "blocked_reason": None, "gap_remaining_s": None}


def insertion_quality_floor_passes(ev: dict[str, Any]) -> tuple[bool, str | None]:
    """Stricter than normal macro: authority, volume, policy, title, thin move."""
    auth = _sf((ev.get("decision_log") or {}).get("authority_score"), 0.0)
    amin = float(getattr(cfg, "EDITORIAL_INSERTION_AUTHORITY_MIN", 0.35))
    if auth < amin:
        return False, "authority_floor"

    vol = _sf(ev.get("volume24h"), 0.0)
    min_v = float(getattr(cfg, "EDITORIAL_INSERTION_MIN_VOLUME", 25_000))
    if vol < min_v:
        return False, "volume_floor"

    pol = ev.get("editorial_policy_log") or {}
    flags = [str(x).lower() for x in (pol.get("flags") or [])]
    if any(
        x in flags
        for x in (
            "thin_move_cautious",
            "low_liquidity_reduce_confidence",
        )
    ):
        return False, "policy_unsafe"

    mq = (ev.get("move_quality") or "").lower()
    if mq in ("noise", "spike"):
        return False, "thin_move"

    tq = _sf(ev.get("title_quality"), 0.5)
    tq_min = float(getattr(cfg, "EDITORIAL_INSERTION_TITLE_QUALITY_MIN", 0.38))
    if tq < tq_min:
        return False, "title_quality"

    ers = (ev.get("_editorial_root_status") or {}).get("overall", "")
    if ers and str(ers).lower() not in ("ok", "pass", "passed"):
        return False, "root_not_ok"

    return True, None


def category_rotation_blocks(
    st: dict[str, Any],
    ev: dict[str, Any],
    now: float,
) -> tuple[bool, str | None]:
    """
    Same category as last insertion, repeated category in window, or same family.
    """
    cat = (ev.get("category") or ev.get("cat_slug") or "").lower().strip()
    fid = str(ev.get("market_family_id") or "solo")
    last_cat = str(st.get("last_insertion_category") or "").lower()
    last_fid = str(st.get("last_insertion_family_id") or "")
    if cat and last_cat and cat == last_cat:
        return True, "same_category_as_last"

    if fid and fid != "solo" and last_fid and fid == last_fid:
        return True, "same_family"

    cool = float(getattr(cfg, "EDITORIAL_INSERTION_CATEGORY_COOLDOWN_S", 2 * 3600))
    cat_last = st.get("insertion_category_last_ts") or {}
    if isinstance(cat_last, dict) and cat:
        prev = _sf(cat_last.get(cat), 0.0)
        if prev and (now - prev) < cool:
            return True, "category_cooldown"

    hist = st.get("insertion_category_window") or []
    if isinstance(hist, list) and cat:
        recent = [str(x).lower() for x in hist[-8:] if x]
        if recent.count(cat) >= 2:
            return True, "category_repeated_window"

    return False, None


def compute_insertion_eval(st: dict[str, Any]) -> dict[str, Any]:
    ring = st.get("insertion_ring_last50") or []
    if not isinstance(ring, list):
        ring = []
    ins_ct = sum(1 for x in ring if x)
    n = len(ring)
    insertion_share = round(ins_ct / n, 4) if n else 0.0

    dom = st.get("dominant_ring_last50") or []
    if not isinstance(dom, list):
        dom = []
    dom_ct = sum(1 for x in dom if x)
    ins_vs_dom = round(ins_ct / max(dom_ct, 1), 4) if (ins_ct or dom_ct) else 0.0

    cring = st.get("continuity_ring_last50") or []
    if not isinstance(cring, list):
        cring = []
    cont_ct = sum(1 for x in cring if x)
    ins_vs_cont = round(ins_ct / max(cont_ct, 1), 4) if (ins_ct or cont_ct) else 0.0

    attempts = int(st.get("insertion_displacement_checks", 0) or 0)
    blocks = int(st.get("insertion_displacement_blocks", 0) or 0)
    disp_rate = round(blocks / max(attempts, 1), 4)

    auth_scores = st.get("insertion_authority_scores") or []
    if not isinstance(auth_scores, list):
        auth_scores = []
    q_avg = (
        round(sum(auth_scores) / len(auth_scores), 4) if auth_scores else None
    )

    return json_safe(
        {
            "insertion_count_last_50": int(ins_ct),
            "insertion_share": insertion_share,
            "insertion_vs_dominant_ratio": ins_vs_dom,
            "insertion_vs_continuity_ratio": ins_vs_cont,
            "insertion_displacement_rate": disp_rate,
            "insertion_quality_score_avg": q_avg,
            "insertion_last_publish_ts": st.get("last_insertion_ts"),
        }
    )


def compute_best_pulse_score(unposted: list[dict[str, Any]], winner: dict[str, Any]) -> float:
    from editorial_tier_routing import assign_publish_pool

    best_pulse = 0.0
    for ev in unposted:
        et = ev.get("type", "UNKNOWN")
        pool, _ = assign_publish_pool(ev, et)
        sc = _sf(ev.get("score"), 0.0)
        if pool == "tier_2" and et == "MARKET_PULSE" and ev is not winner:
            best_pulse = max(best_pulse, sc)
    return best_pulse


def displacement_blocks_insertion(
    unposted: list[dict[str, Any]],
    winner: dict[str, Any],
    winner_raw_score: float,
    boost: float,
) -> tuple[bool, dict[str, Any]]:
    """
    Block if a tier_2 MARKET_PULSE beats insertion even after boost (pulse should win).
    """
    best_pulse = compute_best_pulse_score(unposted, winner)

    boosted = winner_raw_score * boost
    detail = {
        "best_pulse_candidate_score": round(best_pulse, 4),
        "insertion_candidate_raw_score": round(winner_raw_score, 4),
        "boost_applied": round(boost, 6),
        "insertion_boosted_score": round(boosted, 4),
    }

    eps = 1e-6
    if best_pulse > boosted + eps:
        return True, detail

    return False, detail


def clamp_insertion_boost_if_bias(
    raw_score: float,
    boost: float,
    best_pulse: float,
) -> float:
    """If insertion only beats pulse via boost, cap boost so pulse is not leapfrogged unfairly."""
    if raw_score <= 0:
        return boost
    if best_pulse <= raw_score + 1e-6:
        return boost
    boosted = raw_score * boost
    if best_pulse > raw_score + 1e-6 and best_pulse < boosted - 1e-6:
        cap = (best_pulse * 0.999) / raw_score
        return max(1.01, min(boost, cap))
    return boost


def note_displacement_attempt(st: dict[str, Any], blocked: bool) -> None:
    st["insertion_displacement_checks"] = int(st.get("insertion_displacement_checks", 0) or 0) + 1
    if blocked:
        st["insertion_displacement_blocks"] = int(st.get("insertion_displacement_blocks", 0) or 0) + 1
