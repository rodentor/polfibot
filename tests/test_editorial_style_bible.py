"""House style bible: headlines, pair scoring, overlap, regression hits."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_style_bible as esb


def test_pick_headline_no_trailing_period():
    class S:
        market_question = "Test Market Long Name Here"
        signal_type = "MARKET_SHOCK"
        subject_outcome = "Yes"
        leader_outcome = "No"

    class Story:
        value = "generic"

    h = esb.pick_headline_for_state(S(), Story(), seed=0)
    assert h
    assert not h.endswith(".")


def test_headline_body_overlap_penalty_high_when_duplicated():
    h = "Early activity builds in Knicks vs. Hawks"
    b = "Early activity is building in Knicks vs. Hawks, with pricing forming."
    assert esb.headline_body_overlap_penalty(h, b) >= 0.75


def test_headline_body_overlap_penalty_zero_when_distinct():
    h = "Turnover picks up sharply on Knicks vs. Hawks"
    b = "The line is still settling after the first hour of trade."
    assert esb.headline_body_overlap_penalty(h, b) == 0.0


def test_pair_score_penalizes_same_opener():
    main = "Early activity builds in Knicks vs. Hawks with solid flow."
    bad_reply = "Early activity remains strong as pricing firms."
    good_reply = "The market still appears to be settling into an opening range."
    assert esb.pair_score_main_reply(main, bad_reply) < esb.pair_score_main_reply(main, good_reply)


def test_pair_score_rewards_structure_followup_after_momentum_main():
    main = "Opening flow picks up quickly in this listing."
    reply = "Pricing is still finding a level in the early range."
    assert esb.pair_score_main_reply(main, reply) > 0


def test_cadence_score_two_short_sentences():
    t = (
        "The market is beginning to take shape after the first hour of trade. "
        "Opening activity is already strong."
    )
    assert esb.cadence_score(t) > 0


def test_soft_number_penalty_many_exact_pct():
    t = "At 61% vs 59% and 58% vs 57% the line shows 55%."
    assert esb.soft_number_penalty(t, max_exact=2) > 0


def test_style_regression_headline_period():
    t = "Bad headline.\n\nBody here without issue."
    hits = esb.style_regression_hits(t)
    assert "headline_trailing_period" in hits


def test_style_regression_colon_metric():
    t = "Something: 12% here and more text."
    assert "colon_metric_prefix" in esb.style_regression_hits(t)


def test_style_regression_excessive_dash():
    t = "A — B — C — D here."
    assert "excessive_dash" in esb.style_regression_hits(t)


def test_headline_pools_have_required_keys():
    for key in (
        "challenger_rising",
        "leader_unchanged",
        "leader_flip",
        "structure_intact",
        "sharp_move_no_flip",
        "gap_narrowing",
        "volume_spike",
        "secondary_strengthening",
        "distribution_shift",
        "rotation",
    ):
        assert key in esb.HEADLINE_POOLS
        assert len(esb.HEADLINE_POOLS[key]) >= 1


def test_rules_dataclass_frozen():
    assert esb.RULES.headline_no_final_period is True
