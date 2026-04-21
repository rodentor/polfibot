"""Continuity coverage engine: eligibility, boost bounds, streak, decay, policy, archive metadata."""

import editorial_continuity_coverage as ecc
from editorial_contracts import json_safe
from editorial_publish_pipeline import build_feedback_attribution, build_pipeline_record
from editorial_strategy_contract import build_editorial_strategy_contract
from editorial_copy_staged import build_copy_intent


def _base_event(**kwargs):
    ev = {
        "type": "MARKET_SHOCK",
        "market": "Test market resolution watch",
        "story_id": "story-alpha",
        "canonical_story_id": "story-alpha",
        "category": "politics",
        "cat_slug": "politics",
        "change": 0.02,
        "volume24h": 12000.0,
        "score": 55.0,
        "decision_log": {"final_score": 55.0},
        "market_family_id": "fam1",
        "_poly_native": {
            "volume_delta": 12000.0,
            "time_to_resolution_band": "near",
            "time_to_resolution_h": 48.0,
            "move_quality": "medium",
        },
        "time_to_resolution_band": "near",
        "time_to_resolution_h": 48.0,
    }
    ev.update(kwargs)
    return ev


def test_continuity_eligible_weak_trend_repeated_cycles():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event()
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    assert ev.get("continuity_eligible") is True
    assert ev.get("continuity_state") in ecc._CONTINUITY_BOOST
    assert isinstance(ev.get("continuity_reason"), list)


def test_no_continuity_on_noise():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 1}}}}
    ev = _base_event(
        score=5.0,
        volume24h=100.0,
        decision_log={"final_score": 5.0},
        move_quality="noise",
    )
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    assert ev.get("continuity_eligible") is False


def test_boost_clamped():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event()
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    cc = ev.get("continuity_coverage") or {}
    b = float(cc.get("boost", 1.0))
    assert ecc._MULT_MIN <= b <= ecc._MULT_MAX


def test_no_publish_streak_increment_reset_deterministic():
    js = {}
    ecc.increment_no_publish_streak(js)
    ecc.increment_no_publish_streak(js)
    assert int((js.get(ecc.CONTINUITY_KEY) or {}).get("no_publish_streak", 0)) == 2
    ecc.reset_no_publish_streak(js)
    assert int((js.get(ecc.CONTINUITY_KEY) or {}).get("no_publish_streak", 0)) == 0


def test_continuity_decay_disables_stale():
    j_state = {
        "_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}},
        "_continuity_coverage": {
            "stories": {
                "story-alpha": {
                    "stale_cycles": ecc._MAX_STALE_WITHOUT_IMPROVE,
                    "cycles_seen_weak": 5,
                    "peak_score_weak": 60.0,
                }
            }
        },
    }
    # Düşük wts (<0.18): vol24=3000 ile zayıf trend bileşeni
    ev = _base_event(
        score=40.0,
        decision_log={"final_score": 40.0},
        change=0.001,
        volume24h=3000.0,
        _poly_native={
            "volume_delta": 400.0,
            "time_to_resolution_band": "near",
            "time_to_resolution_h": 48.0,
            "move_quality": "medium",
        },
    )
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    assert ev.get("continuity_eligible") is False
    assert "continuity_decay_stale" in (ev.get("continuity_reason") or [])


def test_policy_blocks_thin_move():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event(editorial_policy_log={"flags": ["thin_move_cautious"]})
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    assert ev.get("continuity_eligible") is False


def test_json_serializable_metadata():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event()
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    json_safe(ev.get("continuity_coverage") or {})
    json_safe(ev.get("continuity_log") or {})


def test_dominant_suppresses_continuity():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event(
        coverage_state="leader",
        coverage_engine={"confidence": 0.55, "boost": 1.04},
    )
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    assert ev.get("continuity_eligible") is False
    assert (ev.get("continuity_coverage") or {}).get("eligible") is False


def test_role_hints():
    assert ecc._CONTINUITY_ROLE_HINT["state_update"] == "STATE_UPDATE"
    assert ecc._CONTINUITY_ROLE_HINT["low_resolution_watch"] == "STATE_WATCH_LIGHT"


def test_feedback_and_pipeline_carry_continuity():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event()
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    ec = {"news_tier": {"tier": "TIER_2"}, "narrative": {"stage": "developing"}}
    fb = build_feedback_attribution(ev, ec, {"final_status": "pass"})
    assert "continuity_weight_bucket" in fb
    assert "coverage_kind" in fb
    pr = build_pipeline_record(
        ev,
        strategy_contract={},
        tier_routing_log={},
        copy_contract_log={},
        publish_guard_result={},
    )
    assert "continuity_coverage" in pr


def test_strategy_contract_and_copy_intent():
    j_state = {"_gundem_coverage": {"stories": {"story-alpha": {"cycles_seen": 4}}}}
    ev = _base_event()
    ecc.apply_continuity_coverage_batch([ev], j_state, now_ts=1_700_000_000.0)
    sc = build_editorial_strategy_contract(ev, {}, strategy_ctx=None, routed_pool="tier_1a")
    assert "continuity_eligible" in sc
    intent = build_copy_intent(ev, {}, sc, {})
    assert intent.get("continuity_tone") != "standard" or not ev.get("continuity_coverage", {}).get(
        "eligible"
    )


def test_record_continuity_publish_updates_state():
    js = {}
    ev = _base_event(
        continuity_coverage={"eligible": True},
        continuity_state="context",
    )
    ecc.record_continuity_publish(js, ev)
    st = (js.get(ecc.CONTINUITY_KEY) or {}).get("stories", {}).get("story-alpha") or {}
    assert st.get("continuity_publish_count", 0) >= 1

