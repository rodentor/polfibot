"""Numeric density, hedge density, semantic repetition (presentation layer)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_hedge_guard as ehg
import editorial_numeric_guard as eng
import editorial_semantic_memory as esm
import editorial_quality_guard as eqg


def test_severe_numeric_compression_multi_metric():
    t = "April 30 near 28%, up 26 points, with $424k volume and 2.8x avg in 24h activity."
    assert eng.severe_numeric_compression(t)


def test_numeric_penalty_prefers_cleaner_sentence():
    cluttered = "Yes near 61% with $561k turnover and 5.6x recent average in 24h activity."
    clean = "Yes sits near 61%, with heavier trading over the past day."
    assert eng.numeric_penalty_for_scoring(cluttered) > eng.numeric_penalty_for_scoring(clean)


def test_extreme_hedge_rejected_by_narrative_guard():
    t = "The market appears to be starting to find what seems to be an early range that looks to be building."
    assert ehg.extreme_hedge_stacking(t)
    assert eqg.evaluate_narrative_quality_guard(t, signal_type="MARKET_SHOCK").should_reject


def test_hedge_tightening_firms_without_changing_numbers():
    soft = "The tape appears to be finding its level near 61%."
    out = ehg.apply_hedge_tightening(soft)
    assert "61%" in out
    assert "appears to be finding" not in out.lower() or "is finding" in out.lower()


def test_semantic_clusters_detect_movement_family():
    t = "The path is gaining traction while the leader still leads at the top."
    ids = esm.detect_semantic_clusters(t)
    assert "secondary_rising" in ids
    assert "leader_holding" in ids


def test_main_reply_semantic_overlap_penalty():
    main = "Opening activity builds while pricing takes shape in the low-60s."
    bad_reply = "The market is still taking shape with early activity visible."
    good_reply = "Turnover is already meaningful, even if the hierarchy at the top is unchanged."
    assert esm.main_reply_semantic_overlap_penalty(main, bad_reply) >= esm.main_reply_semantic_overlap_penalty(
        main, good_reply
    )


def test_pair_semantic_hard_overlap_guard():
    main = (
        "Opening activity builds and the hierarchy remains intact near 60%, "
        "with the book taking shape."
    )
    reply = (
        "Opening activity continues and the hierarchy remains intact, "
        "while the listing keeps taking shape."
    )
    assert eqg.evaluate_pair_reply_guard(main, reply).should_reject


def test_semantic_recent_penalty_increases_with_reuse():
    mem = {"semantic_clusters": ["opening_shape", "opening_shape", "opening_shape"]}
    t = "Pricing is taking shape in the early range on this listing."
    assert esm.semantic_repetition_penalty_recent(mem, t) > 0.5


def test_fallback_lanes_rotate():
    from editorial_language_families import LexicalRotator, _safe_narrative_fallback

    class S:
        signal_type = "NEW_LISTING"
        subject_outcome = "Yes"
        leader_outcome = "Yes"
        subject_prob = 55.0
        subject_change_pp = None
        event_kind = None

    rot = LexicalRotator({}, "m1")
    a = _safe_narrative_fallback(S(), rot, lane_index=0)
    b = _safe_narrative_fallback(S(), rot, lane_index=1)
    assert a != b
