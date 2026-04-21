"""
editorial_coverage_engine.py — Trend-aware gündem coverage (post-calibration, pre–tier routing).

Soft score multipliers + metadata only. Does not change tier thresholds, strategy contracts,
or publish guard; does not bypass tweet_controller cooldown.
"""

from __future__ import annotations

import time
from typing import Any

import config as cfg
from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe
from logger_config import bot_logger

COVERAGE_STATE_KEY = "_gundem_coverage"
ENGINE_VERSION = 1

# Base multipliers (Part: coverage_boost) — product with anti-spam then clamped
COVERAGE_BOOST_BASE: dict[str, float] = {
    "leader": 1.05,
    "developing": 1.03,
    "followup": 1.02,
    "bridge": 1.02,
    "resolution_watch": 1.03,
    "context": 1.00,
}

COVERAGE_ROLE_HINT: dict[str, str] = {
    "leader": "BREAKING",
    "developing": "FOLLOW_UP",
    "followup": "MOMENTUM_UPDATE",
    "bridge": "CONTEXT_LINK",
    "resolution_watch": "STATE_WATCH",
    "context": "BACKGROUND",
}

# Final coverage multiplier clamp (never overrides root; bounded nudge)
_COVERAGE_MULT_MIN = 0.95
_COVERAGE_MULT_MAX = 1.10

# Dominance / detection thresholds (deterministic)
_SCORE_DOMINANCE = 72.0
_CONFIDENCE_VOL_DELTA = 12_000.0
_CONFIDENCE_CHANGE = 0.025
_REPEAT_SOFT_WINDOW_S = 3 * 3600
_FAMILY_SOFT_WINDOW_S = 2 * 3600
_CONTEXT_COOL_RATIO = 0.62
_RES_HOURS_WATCH = 72.0


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _root_final(ev: dict[str, Any]) -> float:
    dl = ev.get("decision_log") or {}
    return _sf(dl.get("final_score"), _sf(ev.get("score"), 0.0))


def _confidence(ev: dict[str, Any]) -> float:
    """Data-backed confidence 0–1 (no ML)."""
    poly = ev.get("_poly_native") or {}
    vd = abs(_sf(poly.get("volume_delta"), 0.0))
    ch = abs(_sf(ev.get("change"), 0.0))
    root = _root_final(ev)
    st = (ev.get("_editorial_root_status") or {}).get("overall") or ""
    c = 0.35
    if st == "ok":
        c += 0.2
    elif st == "partial":
        c += 0.1
    if vd >= _CONFIDENCE_VOL_DELTA:
        c += 0.15
    elif vd >= _CONFIDENCE_VOL_DELTA * 0.35:
        c += 0.08
    if ch >= _CONFIDENCE_CHANGE:
        c += 0.12
    elif ch >= 0.012:
        c += 0.06
    if root >= _SCORE_DOMINANCE:
        c += 0.1
    if ev.get("cascade_flag"):
        c += 0.08
    return max(0.0, min(1.0, c))


def _infer_state(
    ev: dict[str, Any],
    snap: dict[str, Any],
    now_ts: float,
    batch_rank: int,
    batch_max: float,
) -> str:
    """Infer coverage_state from signals + persisted story snapshot."""
    poly = ev.get("_poly_native") or {}
    vd = abs(_sf(poly.get("volume_delta"), 0.0))
    ch = abs(_sf(ev.get("change"), 0.0))
    band = (ev.get("time_to_resolution_band") or poly.get("time_to_resolution_band") or "").lower()
    h2r = ev.get("time_to_resolution_h")
    if h2r is None:
        h2r = poly.get("time_to_resolution_h")
    h2rf = _sf(h2r, 9999.0) if h2r is not None else 9999.0

    sid = ev.get("canonical_story_id") or ev.get("story_id") or ""
    publish_count = int(snap.get("publish_count", 0))
    peak = _sf(snap.get("peak_score"), 0.0)
    cycles_seen = int(snap.get("cycles_seen", 0))
    cur = _sf(ev.get("score"), 0.0)

    # Resolution proximity
    if band in ("imminent", "near") and h2rf < _RES_HOURS_WATCH:
        return "resolution_watch"

    # Bridge / related market emergence
    bridges = ev.get("_bridge_market_ids") or poly.get("bridge_market_ids") or []
    if bridges and len(bridges) > 0:
        return "bridge"

    # Story cooling vs peak
    if peak > 0 and cur < peak * _CONTEXT_COOL_RATIO and publish_count >= 1:
        return "context"

    # Dominant in batch (relative)
    rel = cur / batch_max if batch_max > 0 else 0.0
    dominant = cur >= _SCORE_DOMINANCE or (rel >= 0.82 and batch_rank <= 2)

    if publish_count == 0:
        if cycles_seen <= 1 and dominant:
            return "leader"
        if cycles_seen >= 2 and dominant:
            return "developing"
        return "context" if not dominant else "developing"

    if publish_count >= 1:
        if vd >= _CONFIDENCE_VOL_DELTA * 0.25 or ch >= 0.015:
            return "followup"
        if dominant:
            return "developing"

    return "context"


def _anti_spam_multiplier(
    ev: dict[str, Any],
    cov: dict[str, Any],
    now_ts: float,
) -> float:
    """Reduce boost when same story/family/category floods (soft, never zero)."""
    sid = ev.get("canonical_story_id") or ev.get("story_id") or ""
    fid = str(ev.get("market_family_id") or "solo")
    cat = (ev.get("category") or ev.get("cat_slug") or "").lower()

    stories = cov.get("stories") or {}
    fam_lp = cov.get("family_last_publish") or {}
    cat_lp = cov.get("category_last_publish") or {}

    m = 1.0

    st = stories.get(sid) or {}
    lp = _sf(st.get("last_publish_ts"), 0.0)
    if lp > 0 and (now_ts - lp) < _REPEAT_SOFT_WINDOW_S:
        pc = int(st.get("publish_count", 0))
        if pc >= 1:
            m *= 0.97
        if pc >= 3:
            m *= 0.94

    flp = _sf(fam_lp.get(fid), 0.0)
    if flp > 0 and (now_ts - flp) < _FAMILY_SOFT_WINDOW_S:
        m *= 0.98

    clp = _sf(cat_lp.get(cat), 0.0)
    if clp > 0 and (now_ts - clp) < _FAMILY_SOFT_WINDOW_S * 0.5:
        m *= 0.985

    poly = ev.get("_poly_native") or {}
    vd = abs(_sf(poly.get("volume_delta"), 0.0))
    if vd < _CONFIDENCE_VOL_DELTA * 0.08 and not ev.get("cascade_flag"):
        m *= 0.99

    return max(0.85, min(1.0, m))


def _temporal_relaxation(state: str, ev: dict[str, Any], snap: dict[str, Any]) -> float:
    """Soft cooldown hint (applied in editorial_cooldown_multiplier)."""
    pc = int(snap.get("publish_count", 0))
    if state in ("leader", "developing", "resolution_watch") and pc <= 2:
        return 0.05 if ev.get("cascade_flag") else 0.035
    if state == "followup":
        return 0.022
    if state == "bridge":
        return 0.015
    return 0.0


def _update_cycle_snapshots(
    events: list[dict[str, Any]],
    cov: dict[str, Any],
    now_ts: float,
) -> None:
    """Per-cycle dominance memory (before publish)."""
    stories = cov.setdefault("stories", {})
    seen_sid: set[str] = set()
    peak_run = 0.0
    for ev in events:
        peak_run = max(peak_run, _sf(ev.get("score"), 0.0))

    for ev in events:
        sid = ev.get("canonical_story_id") or ev.get("story_id") or ""
        if not sid:
            continue
        snap = stories.setdefault(sid, {})
        sc = _sf(ev.get("score"), 0.0)
        snap["peak_score"] = max(_sf(snap.get("peak_score"), 0.0), sc, peak_run * 0.99)
        snap["last_seen_ts"] = now_ts
        if sid not in seen_sid:
            seen_sid.add(sid)
            snap["cycles_seen"] = int(snap.get("cycles_seen", 0)) + 1
        # Decay rate heuristic (observability)
        prev_peak = _sf(snap.get("_prev_peak", 0.0), 0.0)
        if prev_peak > 0 and sc > 0:
            snap["decay_rate"] = round(max(0.0, (prev_peak - sc) / prev_peak), 4)
        snap["_prev_peak"] = snap.get("peak_score", sc)


def apply_coverage_layer_batch(
    events: list[dict[str, Any]],
    j_state: dict[str, Any] | None,
    *,
    now_ts: float | None = None,
) -> None:
    """
    Mutates event['score'] with bounded coverage multiplier; attaches coverage_* metadata.
    Persists cycle snapshots into j_state[COVERAGE_STATE_KEY].
    """
    if not events:
        return
    if j_state is None:
        return
    ts = float(now_ts if now_ts is not None else time.time())
    cov = j_state.setdefault(COVERAGE_STATE_KEY, {})
    cov["version"] = ENGINE_VERSION
    cov["cycle_n"] = int(cov.get("cycle_n", 0)) + 1

    scores = [_sf(e.get("score"), 0.0) for e in events]
    batch_max = max(scores) if scores else 0.0
    ranked = sorted(
        range(len(events)),
        key=lambda i: scores[i],
        reverse=True,
    )
    rank_map = {idx: r for r, idx in enumerate(ranked)}

    _update_cycle_snapshots(events, cov, ts)

    for i, ev in enumerate(events):
        sid = ev.get("canonical_story_id") or ev.get("story_id") or "unknown"
        fid = str(ev.get("market_family_id") or "solo")
        snap = (cov.get("stories") or {}).get(sid, {})

        state = _infer_state(
            ev,
            snap,
            ts,
            rank_map.get(i, 99),
            batch_max,
        )
        base = COVERAGE_BOOST_BASE.get(state, 1.0)
        anti = _anti_spam_multiplier(ev, cov, ts)
        raw = base * anti
        final_m = max(_COVERAGE_MULT_MIN, min(_COVERAGE_MULT_MAX, raw))
        conf = _confidence(ev)
        relax = _temporal_relaxation(state, ev, snap)

        old = _sf(ev.get("score"), 0.0)
        ev["score"] = old * final_m

        repeat_n = int(snap.get("publish_count", 0))

        ev["coverage_state"] = state
        ev["coverage_role_hint"] = COVERAGE_ROLE_HINT.get(state, "BACKGROUND")
        ev["coverage_engine"] = json_safe(
            {
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "state": state,
                "confidence": round(conf, 4),
                "boost": round(final_m, 6),
                "base_boost": base,
                "anti_spam_factor": round(anti, 6),
                "story_id": sid,
                "family_id": fid,
                "repeat_count": repeat_n,
                "temporal_relaxation": round(relax, 4),
                "batch_rank": rank_map.get(i, -1),
                "cycle": cov["cycle_n"],
            }
        )
        ev["coverage_log"] = json_safe(
            {
                "engine": "gundem_coverage",
                "version": ENGINE_VERSION,
                "state": state,
                "role_hint": ev["coverage_role_hint"],
                "multiplier": round(final_m, 6),
                "confidence": round(conf, 4),
            }
        )


def record_coverage_publish(j_state: dict[str, Any] | None, event: dict[str, Any]) -> None:
    """Call after successful X publish — updates story/family publish memory."""
    if j_state is None:
        return
    cov = j_state.setdefault(COVERAGE_STATE_KEY, {})
    now = time.time()
    sid = event.get("canonical_story_id") or event.get("story_id")
    if not sid:
        return
    stories = cov.setdefault("stories", {})
    st = stories.setdefault(sid, {})
    st["publish_count"] = int(st.get("publish_count", 0)) + 1
    st["last_publish_ts"] = now
    st["coverage_stage"] = int(st.get("coverage_stage", 0)) + 1
    st["peak_score"] = max(
        _sf(st.get("peak_score"), 0.0),
        _sf(event.get("score"), 0.0),
    )

    fid = str(event.get("market_family_id") or "solo")
    cov.setdefault("family_last_publish", {})[fid] = now
    cat = (event.get("category") or event.get("cat_slug") or "").lower()
    if cat:
        cov.setdefault("category_last_publish", {})[cat] = now

    st["last_story_publish"] = now
    bot_logger.debug(
        f"[CoverageEngine] publish_record story={sid[:16]}… "
        f"count={st['publish_count']} state={(event.get('coverage_state') or '')}"
    )
