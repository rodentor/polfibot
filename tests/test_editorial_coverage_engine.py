"""Gündem coverage engine — soft boosts, state machine, anti-spam."""

from __future__ import annotations

import time

import editorial_coverage_engine as ce


def _base_ev(**kwargs):
    e = {
        "score": 100.0,
        "change": 0.04,
        "canonical_story_id": "story_a",
        "market_family_id": "fam1",
        "category": "politics",
        "cascade_flag": False,
        "_editorial_root_status": {"overall": "ok"},
        "_poly_native": {
            "volume_delta": 50_000.0,
            "time_to_resolution_band": "far",
        },
        "time_to_resolution_h": 200.0,
        "time_to_resolution_band": "far",
        "_bridge_market_ids": [],
    }
    e.update(kwargs)
    dl = e.setdefault("decision_log", {})
    dl.setdefault("final_score", e["score"])
    return e


def test_mechanical_boost_and_state():
    j_state: dict = {}
    ev = _base_ev()
    ce.apply_coverage_layer_batch([ev], j_state, now_ts=time.time())
    assert ev.get("coverage_state") in ce.COVERAGE_BOOST_BASE
    assert "coverage_engine" in ev
    assert ev["coverage_engine"]["boost"] >= ce._COVERAGE_MULT_MIN
    assert ev["coverage_engine"]["boost"] <= ce._COVERAGE_MULT_MAX
    assert ev.get("coverage_role_hint")


def test_no_tier_override_fields():
    ev = _base_ev()
    ce.apply_coverage_layer_batch([ev], {}, now_ts=time.time())
    assert "tier_routing_log" not in ev or ev.get("tier_routing_log") is None


def test_resolution_watch_priority():
    ev = _base_ev(
        time_to_resolution_band="near",
        time_to_resolution_h=24.0,
    )
    ev["_poly_native"]["time_to_resolution_band"] = "near"
    ce.apply_coverage_layer_batch([ev], {}, now_ts=time.time())
    assert ev.get("coverage_state") == "resolution_watch"


def test_publish_updates_memory():
    j_state: dict = {}
    ev = _base_ev(
        coverage_state="leader",
        score=120.0,
    )
    ce.record_coverage_publish(j_state, ev)
    st = (j_state.get(ce.COVERAGE_STATE_KEY) or {}).get("stories", {}).get("story_a")
    assert st is not None
    assert st.get("publish_count") == 1


def test_cooldown_multiplier_reads_relaxation():
    from editorial_root_layers import editorial_cooldown_multiplier

    ev = {
        "story_active": True,
        "story_trend_score": 0.0,
        "coverage_engine": {"temporal_relaxation": 0.05},
    }
    m0 = editorial_cooldown_multiplier({"story_active": True, "story_trend_score": 0.0})
    m1 = editorial_cooldown_multiplier(ev)
    assert m1 >= m0
