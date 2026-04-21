"""Story coverage, headlines, confidence, sparse mode, triad helpers."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_language_engine as ele
import editorial_language_families as fam
import editorial_story_shape as ess
from editorial_confidence_policy import classification_confidence, confidence_band
from editorial_sparse_mode import should_use_sparse_mode
from editorial_style_bible import HEADLINE_POOLS, pick_headline_for_state, triad_cluster_penalty


def _state(**kwargs):
    defaults = dict(
        market_id="1",
        market_slug="s",
        market_question="Will X win?",
        signal_type="MARKET_SHOCK",
        subject_outcome="Yes",
        subject_label_type="yes_no",
        subject_prob=52.0,
        subject_change_pp=1.0,
        subject_rank=1,
        leader_outcome="Yes",
        leader_prob=52.0,
        leader_changed=False,
        gap_to_leader_pp=None,
        volume_24h_usd=150_000.0,
        volume_vs_rolling_avg=1.2,
        distribution_shape="binary",
        event_flags=["marginal_move", "leader_path", "muted_volume"],
        mandatory_numbers=["52"],
        ladder=[],
    )
    defaults.update(kwargs)
    return ele.SemanticMarketState(**defaults)


def test_derive_near_even_binary():
    st = _state(subject_prob=51.0, subject_change_pp=0.5, ladder=[], mandatory_numbers=["51"])
    assert fam.derive_story_type(st) == fam.StoryType.BINARY_NEAR_EVEN


def test_headline_pool_exists_for_slow_drift_key():
    assert "slow_drift" in HEADLINE_POOLS
    assert len(HEADLINE_POOLS["dominant_outcome_hold"]) >= 2


def test_pick_headline_no_period():
    st = _state(market_question="Test market title here", signal_type="MARKET_SHOCK")
    story = fam.StoryType.SLOW_DRIFT
    h = pick_headline_for_state(st, story, seed=1)
    assert h
    assert not h.endswith(".")


def test_classification_confidence_band():
    st = _state()
    story = fam.StoryType.LEADER_FLIP
    conf = classification_confidence(st, story)
    assert 0 <= conf <= 1
    assert confidence_band(conf) is not None


def test_sparse_mode_not_triggered_on_high_volume():
    st = _state(volume_24h_usd=500_000, ladder=[("A", 60), ("B", 40)])
    assert not should_use_sparse_mode(st)


def test_market_shape_infer():
    st = _state(subject_prob=88.0, ladder=[("Yes", 88), ("No", 12)])
    assert ess.infer_market_shape(st) == ess.MarketShape.DOMINANT_TOP


def test_triad_penalty_duplicate_clusters():
    hl = "Opening activity builds on the tape"
    body = "The market is taking shape with early flow."
    reply = "Taking shape remains the theme as flow builds."
    assert triad_cluster_penalty(hl, body, reply) > 0
