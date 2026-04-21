"""Cross-pipeline contract tests: tier routing, strategy, copy, memory, feedback."""

import copy

from editorial_contracts import ensure_numeric_score, json_safe
from editorial_copy_contract import validate_and_repair_copy, build_copy_contract
from editorial_memory_contract import archive_entry_completeness, validate_json_state
from editorial_publish_guard import evaluate_publish_guard_structured, PublishGuardStatus
from editorial_publish_pipeline import build_feedback_attribution, build_pipeline_record
from editorial_root_layers import validate_decision_log
from editorial_strategy_contract import (
    build_editorial_strategy_contract,
    detect_strategy_misalignment,
)
from editorial_tier_routing import assign_publish_pool


def test_tier_a_stays_tier_1a_clean_selective():
    ev = {
        "type": "MARKET_SHOCK",
        "market": "Test market",
        "_tier_a_selective_ok": True,
        "score": 80.0,
        "decision_log": {"authority_score": 0.6},
        "_editorial_root_status": {"overall": "ok"},
    }
    pool, log = assign_publish_pool(ev, "MARKET_SHOCK")
    assert pool == "tier_1a"
    assert log["output_pool"] == "tier_1a"
    assert log["routed_tier_letter"] == "A"


def test_tier_a_downgrades_to_1b_when_selective_fails():
    ev = {
        "type": "MARKET_SHOCK",
        "market": "Test",
        "_tier_a_selective_ok": False,
        "score": 10.0,
        "decision_log": {"authority_score": 0.1},
        "_editorial_root_status": {"overall": "ok"},
        "_poly_native": {"fallback_flags": {}},
    }
    pool, log = assign_publish_pool(ev, "MARKET_SHOCK")
    assert pool == "tier_1b"
    assert log["routed_tier_letter"] == "B"
    assert "tier_a_selective_failed" in " ".join(log.get("reasons", []))


def test_identical_event_identical_routing():
    ev = {
        "type": "WHALE_ALERT",
        "market": "X",
        "_tier_a_selective_ok": True,
        "score": 50.0,
        "decision_log": {},
        "_editorial_root_status": {"overall": "ok"},
    }
    a = assign_publish_pool(copy.deepcopy(ev), "WHALE_ALERT")[1]
    b = assign_publish_pool(copy.deepcopy(ev), "WHALE_ALERT")[1]
    assert a == b


def test_decision_log_numeric_and_serializable():
    d = validate_decision_log(
        {
            "final_score": float("nan"),
            "base_score": 1.2,
            "authority_score": 0.5,
        }
    )
    assert isinstance(d["final_score"], (int, float))
    ok, _ = validate_json_state(d, kind="decision")
    assert ok


def test_headline_trailing_period_repair():
    text = "Headline ends with dot.\n\nBody continues."
    c = build_copy_contract({}, {})
    out, log = validate_and_repair_copy(text, c, role="main")
    assert not out.split("\n\n")[0].strip().endswith(".")
    assert log["final_status"] in ("repaired", "pass")


def test_publish_guard_structured_status():
    r = evaluate_publish_guard_structured("Clean editorial line without issues.")
    assert r["status"] in (PublishGuardStatus.PASS, PublishGuardStatus.SOFT_FAIL)


def test_strategy_mismatch_cascade_first_mention():
    contract = {
        "cascade_flag": True,
        "story_stage": "first_mention",
        "move_type": "repricing",
        "strategy_category": "quick_pulse",
        "time_to_resolution_band": "distant",
    }
    w = detect_strategy_misalignment(contract)
    assert any("cascade" in x for x in w)


def test_pipeline_feedback_attribution_bounded():
    ev = {
        "move_type": "news",
        "decision_log": {"coverage_bucket": "politics"},
        "_poly_native": {"move_quality": "high", "cascade_flag": False},
        "_editorial_root_status": {"overall": "ok"},
    }
    ec = {"news_tier": {"tier": "TIER_2"}, "narrative": {"stage": "developing"}}
    fb = build_feedback_attribution(ev, ec, {"final_status": "pass"})
    assert fb["tweet_role"] == "main"
    assert "schema_version" in fb


def test_archive_completeness_metadata():
    entry = {"story_id": "s1", "tier_routing_log": {"a": 1}}
    meta = archive_entry_completeness(entry)
    assert meta["completeness_ratio"] <= 1.0


def test_performance_weight_downgrades_degraded_root():
    from performance_tracker import _feedback_weight_multiplier

    assert _feedback_weight_multiplier(
        {"editorial_root_status": {"overall": "degraded"}}
    ) < 1.0
    assert _feedback_weight_multiplier(
        {"copy_contract_log": {"final_status": "repaired"}}
    ) < 1.0
