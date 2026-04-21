"""
editorial_insertion_layer.py — Macro market fallback (market selector only, no new signals).

Runs after continuity, before cooldown. Soft score bias + metadata only.
Does not change signal type or editorial_root semantics.
"""

from __future__ import annotations

import math
import time
from typing import Any

import config as cfg
from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe
from logger_config import bot_logger
from insertion_guardrail_layer import (
    category_rotation_blocks,
    check_insertion_gap,
    check_insertion_hard_budgets,
    clamp_insertion_boost_if_bias,
    compute_best_pulse_score,
    compute_insertion_eval,
    displacement_blocks_insertion,
    insertion_quality_floor_passes,
    note_displacement_attempt,
)

INSERTION_KEY = "_editorial_insertion"
ENGINE_VERSION = 1

_INSERTION_BOOST_MIN = 1.01
_INSERTION_BOOST_MAX = 1.03
_CLAMP_LO = 0.99
_CLAMP_HI = 1.04

_EXCLUDED_CATEGORIES = frozenset({"sports", "entertainment", "science", "pop-culture"})

# Title tokens → domain label (deterministic)
_CENTRAL_BANK_KW = (
    "fed ", "federal reserve", "fomc", "ecb ", "european central", "boj ", "boe ",
    "interest rate", "rate cut", "rate hike", "central bank",
)
_COMMODITIES_KW = (
    "gold", "silver", "oil", "wti", "brent", "natural gas", "copper", "wheat", "corn",
    "commodit",
)
_MACRO_ECON_KW = (
    "gdp", "recession", "inflation", "cpi", "jobs report", "nonfarm", "unemployment",
    "treasury yield", "yield curve",
)


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _h2r_hours(ev: dict[str, Any]) -> float:
    poly = ev.get("_poly_native") or {}
    h = ev.get("time_to_resolution_h")
    if h is None:
        h = poly.get("time_to_resolution_h")
    return _sf(h, 9999.0)


def _btc_eth_only(title: str) -> bool:
    t = title.lower()
    if "bitcoin" in t or "btc" in t.split() or t.startswith("btc"):
        return True
    if "ethereum" in t or " eth" in t or t.startswith("eth "):
        return True
    return False


def _classify_macro_domain(ev: dict[str, Any]) -> str | None:
    """
    Returns domain key or None if not macro-eligible.
    major_crypto: BTC/ETH only (category crypto).
    """
    cat = (ev.get("cat_slug") or ev.get("category") or "").lower().strip()
    title = f"{ev.get('market') or ''} {ev.get('description') or ''}".lower()

    if cat in _EXCLUDED_CATEGORIES:
        return None

    if cat == "crypto":
        if not _btc_eth_only(title):
            return None
        return "major_crypto"

    if cat not in ("finance", "politics", "geopolitics", "world"):
        return None

    if cat == "politics":
        return "politics"
    if cat == "geopolitics":
        return "geopolitics"
    if cat == "world":
        return "geopolitics"

    # finance
    if any(k in title for k in _CENTRAL_BANK_KW):
        return "central_bank"
    if any(k in title for k in _COMMODITIES_KW):
        return "commodities"
    if any(k in title for k in _MACRO_ECON_KW):
        return "macro_economics"
    return "finance"


def _insertion_role(ev: dict[str, Any], domain: str) -> str:
    """STATE | CONTEXT | DEVELOPING | WATCH — forbidden roles never emitted here."""
    h2r = _h2r_hours(ev)
    ch = abs(_sf(ev.get("change"), 0.0))
    if h2r <= 72.0:
        return "WATCH"
    if ch < 0.015:
        return "STATE"
    if ch < 0.055:
        return "DEVELOPING"
    if domain in ("geopolitics", "politics", "world"):
        return "CONTEXT"
    return "STATE"


def _market_perf_weight(market_id: str) -> float:
    try:
        data = cfg.safe_json_load("tweet_performance.json", default={})
        mw = data.get("market_weights") if isinstance(data, dict) else {}
        if isinstance(mw, dict) and market_id:
            return float(mw.get(str(market_id), 1.0))
    except Exception:
        pass
    return 1.0


def _rank_key(ev: dict[str, Any]) -> tuple:
    poly = ev.get("_poly_native") or {}
    auth = _sf((ev.get("decision_log") or {}).get("authority_score"), 0.0)
    vol = _sf(ev.get("volume24h"), 0.0)
    bridges = ev.get("_bridge_market_ids") or poly.get("bridge_market_ids") or []
    nbr = len(bridges) if isinstance(bridges, list) else 0
    mid = str(ev.get("id") or ev.get("raw_data", {}).get("id", "") or "")
    mpw = _market_perf_weight(mid)
    h2r = _h2r_hours(ev)
    # Higher is better: resolution relevance = nearer window (invert h2r for sort max)
    res_term = -min(h2r, 8760.0)
    return (auth, math.log10(vol + 1.0), nbr, mpw, res_term)


def _clear_insertion_flags(events: list[dict[str, Any]]) -> None:
    for ev in events:
        ev["editorial_insertion"] = json_safe(
            {"active": False, "schema_version": CONTRACT_SCHEMA_VERSION}
        )
        ev["editorial_insertion_log"] = json_safe({"engine": "insertion", "active": False})
        ev["insertion_feedback_flag"] = False
        ev["insertion_guardrail"] = json_safe({"allowed": False})
        ev["insertion_blocked"] = None
        ev["insertion_budget_state"] = None
        ev["insertion_eval_snapshot"] = None


def _ins_state(j_state: dict[str, Any]) -> dict[str, Any]:
    return j_state.setdefault(INSERTION_KEY, {})


def _stamp_insertion_observability(
    events: list[dict[str, Any]],
    *,
    eval_snap: dict[str, Any],
    guardrail: dict[str, Any],
    blocked: str | None,
    budget_state: dict[str, Any] | None,
) -> None:
    for ev in events:
        ev["insertion_eval_snapshot"] = json_safe(eval_snap)
        ev["insertion_guardrail"] = json_safe(guardrail)
        ev["insertion_blocked"] = blocked
        ev["insertion_budget_state"] = json_safe(budget_state) if budget_state else None


def apply_editorial_insertion_layer(
    events: list[dict[str, Any]],
    j_state: dict[str, Any] | None,
    *,
    now_ts: float | None = None,
) -> None:
    """
    Select at most one observed macro market for soft boost when:
    - no Tier-1a / Tier-1b unposted candidates (only pulse/roundup-tier signals remain),
    - no continuity-eligible row,
    - anti-spam allows.
    """
    if not events or j_state is None:
        return

    _clear_insertion_flags(events)
    now = float(now_ts if now_ts is not None else time.time())
    st = _ins_state(j_state)
    st["version"] = ENGINE_VERSION

    eval_snap = compute_insertion_eval(st)
    j_state["_insertion_eval"] = eval_snap

    # Lazy import — avoid circular import at module load
    from editorial_tier_routing import assign_publish_pool

    def _make_eid(ev: dict[str, Any]) -> str:
        import main as main_mod

        return main_mod.make_event_id(ev)

    posted_raw = cfg.safe_json_load(cfg.POSTED_EVENTS_FILE, default=list)
    posted_ids: set[str] = (
        set(posted_raw) if isinstance(posted_raw, list) else set()
    )

    unposted: list[dict[str, Any]] = []
    for ev in events:
        try:
            eid = _make_eid(ev)
        except Exception:
            continue
        if eid in posted_ids:
            continue
        unposted.append(ev)

    if not unposted:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": "no_unposted",
                "hourly_remaining": None,
                "window_remaining": None,
                "share_remaining": None,
                "displacement_check": None,
                "quality_check": None,
            },
            blocked=None,
            budget_state=None,
        )
        return

    has_1a = False
    has_1b = False
    has_cont = False
    for ev in unposted:
        et = ev.get("type", "UNKNOWN")
        pool, _ = assign_publish_pool(ev, et)
        if pool == "tier_1a":
            has_1a = True
        elif pool == "tier_1b":
            has_1b = True
        cc = ev.get("continuity_coverage") or {}
        if cc.get("eligible") and ev.get("continuity_eligible"):
            has_cont = True

    # Strong tier or continuity carries the cycle
    if has_1a or has_1b or has_cont:
        br = "continuity_present" if has_cont else "strong_editorial"
        budget = check_insertion_hard_budgets(st, now)
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": br,
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": None,
                "quality_check": None,
            },
            blocked=br,
            budget_state=budget,
        )
        return

    budget = check_insertion_hard_budgets(st, now)
    gap = check_insertion_gap(st, now)
    if not budget["allowed"]:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": budget["blocked_reason"],
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": None,
                "quality_check": None,
            },
            blocked=budget["blocked_reason"],
            budget_state=budget,
        )
        return
    if not gap["ok"]:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": gap["blocked_reason"],
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": None,
                "quality_check": None,
            },
            blocked=gap["blocked_reason"],
            budget_state=budget,
        )
        return

    last_sid = str(st.get("last_insertion_story_id") or "")
    last_fid = str(st.get("last_insertion_family_id") or "")
    last_ins_cat = str(st.get("last_insertion_category") or "").lower()

    candidates: list[tuple[tuple, dict[str, Any], str, str]] = []
    for ev in unposted:
        et = ev.get("type", "UNKNOWN")
        pool, _ = assign_publish_pool(ev, et)
        if pool not in ("tier_2", "tier_3"):
            continue
        dom = _classify_macro_domain(ev)
        if dom is None:
            continue
        vol = _sf(ev.get("volume24h"), 0.0)
        min_v = float(getattr(cfg, "EDITORIAL_INSERTION_MIN_VOLUME", 25_000))
        if vol < min_v:
            continue
        sid = str(ev.get("canonical_story_id") or ev.get("story_id") or "")
        fid = str(ev.get("market_family_id") or "solo")
        cat = (ev.get("category") or ev.get("cat_slug") or "").lower()
        if sid and sid == last_sid:
            continue
        if fid and fid != "solo" and fid == last_fid:
            continue
        if cat and last_ins_cat and cat == last_ins_cat:
            continue

        key = _rank_key(ev)
        candidates.append((key, ev, dom, sid))

    if not candidates:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": "no_macro_candidate",
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": None,
                "quality_check": None,
            },
            blocked="no_macro_candidate",
            budget_state=budget,
        )
        return

    candidates.sort(key=lambda x: x[0], reverse=True)
    _key, winner, domain, _sid = candidates[0]

    q_ok, q_reason = insertion_quality_floor_passes(winner)
    if not q_ok:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": "quality_floor",
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": None,
                "quality_check": {"pass": False, "reason": q_reason},
            },
            blocked="quality_floor",
            budget_state=budget,
        )
        return

    cat_block, cat_reason = category_rotation_blocks(st, winner, now)
    if cat_block:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": "category_rotation",
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": None,
                "quality_check": {"pass": True},
                "category_check": {"pass": False, "reason": cat_reason},
            },
            blocked="category_rotation",
            budget_state=budget,
        )
        return

    raw_score = _sf(winner.get("score"), 0.0)
    auth = _sf((winner.get("decision_log") or {}).get("authority_score"), 0.0)
    raw_boost = _INSERTION_BOOST_MIN + min(
        _INSERTION_BOOST_MAX - _INSERTION_BOOST_MIN,
        auth * (_INSERTION_BOOST_MAX - _INSERTION_BOOST_MIN),
    )
    boost = max(_CLAMP_LO, min(_CLAMP_HI, raw_boost))

    best_pulse = compute_best_pulse_score(unposted, winner)
    boost = clamp_insertion_boost_if_bias(raw_score, boost, best_pulse)

    disp_block, disp_detail = displacement_blocks_insertion(
        unposted, winner, raw_score, boost
    )
    note_displacement_attempt(st, disp_block)
    if disp_block:
        _stamp_insertion_observability(
            events,
            eval_snap=eval_snap,
            guardrail={
                "allowed": False,
                "blocked_reason": "displacement",
                "hourly_remaining": budget.get("hourly_remaining"),
                "window_remaining": budget.get("window_remaining"),
                "share_remaining": budget.get("share_remaining"),
                "displacement_check": {"pass": False, **disp_detail},
                "quality_check": {"pass": True},
            },
            blocked="displacement",
            budget_state=budget,
        )
        return

    role = _insertion_role(winner, domain)
    relax = 0.0
    if role in ("STATE", "CONTEXT"):
        relax = 0.014

    winner["score"] = raw_score * boost

    story_id = str(winner.get("canonical_story_id") or winner.get("story_id") or "")
    fam_id = str(winner.get("market_family_id") or "solo")

    ins_payload = json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "active": True,
            "reason": "empty_cycle_macro",
            "domain": domain,
            "boost": round(boost, 6),
            "role": role,
            "story_id": story_id,
            "family_id": fam_id,
            "temporal_relaxation": round(relax, 4),
        }
    )
    winner["editorial_insertion"] = ins_payload
    winner["editorial_insertion_log"] = json_safe(
        {
            "engine": "macro_insertion",
            "version": ENGINE_VERSION,
            "active": True,
            "domain": domain,
            "role": role,
            "boost": round(boost, 6),
        }
    )
    winner["insertion_feedback_flag"] = True

    gr_ok = {
        "allowed": True,
        "blocked_reason": None,
        "hourly_remaining": budget.get("hourly_remaining"),
        "window_remaining": budget.get("window_remaining"),
        "share_remaining": budget.get("share_remaining"),
        "displacement_check": {"pass": True, **disp_detail},
        "quality_check": {"pass": True, "reason": None},
    }
    _stamp_insertion_observability(
        events,
        eval_snap=eval_snap,
        guardrail=gr_ok,
        blocked=None,
        budget_state=budget,
    )
    winner["insertion_guardrail"] = json_safe(gr_ok)

    bot_logger.info(
        f"[InsertionLayer] macro fallback → '{(winner.get('market') or '')[:60]}' "
        f"domain={domain} role={role} boost={boost:.4f}"
    )


def record_insertion_publish(j_state: dict[str, Any] | None, event: dict[str, Any]) -> None:
    if j_state is None:
        return
    ins = event.get("editorial_insertion") or {}
    if not ins.get("active"):
        return
    st = _ins_state(j_state)
    now = time.time()
    st["last_insertion_ts"] = now
    st["last_insertion_story_id"] = ins.get("story_id") or event.get("story_id")
    st["last_insertion_family_id"] = ins.get("family_id") or event.get("market_family_id")
    cat = (event.get("category") or event.get("cat_slug") or "").lower()
    st["last_insertion_category"] = cat
    win_s = float(getattr(cfg, "EDITORIAL_INSERTION_WINDOW_HOURS", 6)) * 3600.0
    tw = st.setdefault("insertion_ts_window", [])
    if isinstance(tw, list):
        tw.append(now)
        st["insertion_ts_window"] = [
            t for t in tw if isinstance(t, (int, float)) and float(t) >= now - win_s
        ]
    cat_hist = st.setdefault("insertion_category_window", [])
    if cat:
        cat_hist.append(cat)
    st["insertion_category_window"] = cat_hist[-20:]
    cat_last = st.setdefault("insertion_category_last_ts", {})
    if isinstance(cat_last, dict) and cat:
        cat_last[cat] = now
    auth = _sf((event.get("decision_log") or {}).get("authority_score"), 0.0)
    alist = st.setdefault("insertion_authority_scores", [])
    alist.append(auth)
    st["insertion_authority_scores"] = alist[-20:]


def merge_insertion_feedback_flags(event: dict[str, Any]) -> dict[str, Any]:
    active = bool((event.get("editorial_insertion") or {}).get("active"))
    return {
        "insertion_feedback_flag": active,
        "insertion_weight_bucket": "macro_insertion" if active else "standard",
    }
