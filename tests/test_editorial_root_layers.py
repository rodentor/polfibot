"""Root editorial layers — scoring weights, Tier-A selective, no probability mutation."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config as cfg
import editorial_root_layers as erl


def test_coverage_bucket_politics():
    ev = {"category": "politics", "market": "Will X win?", "volume24h": 100_000}
    assert erl.map_coverage_bucket(ev) == "politics"
    assert erl.coverage_weight(ev) == 1.0


def test_crypto_major_vs_noise():
    hi = {"category": "crypto", "market": "Bitcoin ETF approval", "volume24h": 300_000}
    lo = {"category": "crypto", "market": "Obscure altcoin", "volume24h": 5_000}
    assert erl.map_coverage_bucket(hi) == "crypto_major"
    assert erl.map_coverage_bucket(lo) == "crypto_noise"


def test_tier_a_exempt_always_ok():
    ev = {
        "type": "WHALE_ALERT",
        "category": "crypto",
        "market": "Test",
        "volume24h": 1_000,
        "change": 0.01,
    }
    assert ev["type"] in cfg.ROOT_LAYER_TIER_A_EXEMPT_TYPES
    assert erl.qualifies_tier_a_selective(ev, final_score=10.0, authority_score=0.1)


def test_apply_layers_sets_decision_log():
    state = {"clusters": {}, "story_last_publish_ts": {}}
    ev = {
        "id": "m1",
        "type": "MARKET_SHOCK",
        "category": "politics",
        "market": "Presidential election outcome",
        "volume24h": 400_000,
        "change": 0.08,
        "curr_price": 0.55,
    }
    ev["score"] = 100.0
    erl.apply_root_editorial_layers([ev], state, {}, {})
    assert "decision_log" in ev
    assert "final_score" in ev["decision_log"]
    assert ev["decision_log"]["coverage_bucket"] == "politics"
    assert "poly_mult" in ev["decision_log"]
    assert ev.get("market_family_id")
    assert ev.get("move_quality") in ("strong", "thin", "uncertain")
    assert "_poly_native" in ev


def test_major_move_qualifies_tier_a():
    ev = {"type": "MARKET_SHOCK", "change": 0.15, "category": "science", "market": "X", "volume24h": 200_000}
    assert erl.major_probability_jump(ev)
    assert erl.qualifies_tier_a_selective(ev, final_score=1.0, authority_score=0.1)
