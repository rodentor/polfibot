"""Macro editorial insertion layer — selector only, no new signal types."""

import editorial_insertion_layer as eil
from editorial_publish_pipeline import build_feedback_attribution, build_pipeline_record
from editorial_tier_routing import assign_publish_pool


def _pulse_finance(vol: float = 80_000.0, **kwargs):
    return {
        "type": "MARKET_PULSE",
        "market": "Fed rate cut in 2025",
        "category": "finance",
        "cat_slug": "finance",
        "volume24h": vol,
        "change": 0.01,
        "score": 70.0,
        "nw_score": 70.0,
        "story_id": "s-fed",
        "canonical_story_id": "s-fed",
        "market_family_id": "fam-a",
        "decision_log": {"authority_score": 0.55, "final_score": 70.0},
        "id": "m1",
        "_poly_native": {"time_to_resolution_h": 200.0, "volume_delta": 1000.0},
        "_tier_a_selective_ok": True,
        "_editorial_root_status": {"overall": "ok"},
        **kwargs,
    }


def _momentum():
    return {
        "type": "MOMENTUM_SHIFT",
        "market": "Momentum market",
        "category": "finance",
        "volume24h": 100_000.0,
        "change": 0.04,
        "score": 80.0,
        "nw_score": 80.0,
        "story_id": "s-mom",
        "id": "m2",
        "_tier_a_selective_ok": True,
        "_editorial_root_status": {"overall": "ok"},
    }


def test_insertion_skips_when_tier_1b_exists():
    events = [_momentum(), _pulse_finance()]
    j_state = {}
    eil.apply_editorial_insertion_layer(events, j_state, now_ts=1_800_000_000.0)
    assert not (events[0].get("editorial_insertion") or {}).get("active")
    assert not (events[1].get("editorial_insertion") or {}).get("active")


def test_insertion_skips_when_continuity_eligible():
    ev = _pulse_finance()
    ev["continuity_eligible"] = True
    ev["continuity_coverage"] = {"eligible": True}
    events = [ev]
    j_state = {}
    eil.apply_editorial_insertion_layer(events, j_state, now_ts=1_800_000_000.0)
    assert not (events[0].get("editorial_insertion") or {}).get("active")


def test_insertion_selects_pulse_when_only_tier23():
    ev = _pulse_finance()
    events = [ev]
    j_state = {}
    pool, _ = assign_publish_pool(ev, ev["type"])
    assert pool == "tier_2"
    eil.apply_editorial_insertion_layer(events, j_state, now_ts=1_800_000_000.0)
    ins = events[0].get("editorial_insertion") or {}
    assert ins.get("active") is True
    assert ins.get("reason") == "empty_cycle_macro"
    lo, hi = eil._CLAMP_LO, eil._CLAMP_HI
    assert lo <= float(ins.get("boost", 1.0)) <= hi
    assert events[0].get("insertion_feedback_flag") is True


def test_non_macro_category_rejected():
    ev = _pulse_finance()
    ev["category"] = "sports"
    ev["cat_slug"] = "sports"
    events = [ev]
    j_state = {}
    eil.apply_editorial_insertion_layer(events, j_state, now_ts=1_800_000_000.0)
    assert not (events[0].get("editorial_insertion") or {}).get("active")


def test_merge_feedback_flags():
    ev = _pulse_finance()
    ev["editorial_insertion"] = {"active": True}
    fb = build_feedback_attribution(ev, {}, {"final_status": "pass"})
    assert fb.get("insertion_feedback_flag") is True
    assert fb.get("insertion_weight_bucket") == "macro_insertion"


def test_pipeline_record_includes_insertion():
    ev = _pulse_finance()
    ev["editorial_insertion"] = {"active": True, "domain": "finance", "role": "STATE", "boost": 1.02}
    pr = build_pipeline_record(
        ev,
        strategy_contract={},
        tier_routing_log={},
        copy_contract_log={},
        publish_guard_result={},
    )
    assert pr["editorial_insertion"]["active"] is True
