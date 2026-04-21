"""Quality guarantee + policy tests (presentation-only)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_quality_guard as eqg
from editorial_quality_guard import StyleGuardSeverity


def test_hard_reject_colon_metric_label():
    t = "Volume: 12% here with more context."
    r = eqg.evaluate_style_guard(t)
    assert r.should_reject
    assert r.hard_forbidden_hits


def test_hard_reject_legacy_consensus():
    t = "Current consensus: Yes at 61%."
    r = eqg.evaluate_style_guard(t)
    assert r.should_reject


def test_hard_reject_paren_volume():
    t = "The line moved (Volume: $561k in 24h) sharply."
    r = eqg.evaluate_style_guard(t)
    assert r.should_reject


def test_multi_soft_reject_two_hits():
    t = "Bad headline.\n\nSecond line with : 12% metric prefix here."
    r = eqg.evaluate_style_guard(t)
    assert r.should_reject
    assert r.severity == StyleGuardSeverity.REJECT


def test_warn_single_soft_not_rejected():
    t = "Some narrative text with 61% implied probability and a calm second clause, though the tape is thin."
    r = eqg.evaluate_style_guard(t)
    assert not r.should_reject


def test_pair_guard_rejects_mirror_opener():
    main = "Early activity builds in Knicks vs Hawks with solid flow."
    reply = "Early activity builds in Knicks vs Hawks still today."
    pr = eqg.evaluate_pair_reply_guard(main, reply)
    assert pr.should_reject


def test_pair_guard_allows_complementary():
    main = "Early activity builds in Knicks vs Hawks with solid flow."
    reply = "The market still appears to be settling into an opening range."
    pr = eqg.evaluate_pair_reply_guard(main, reply)
    assert not pr.should_reject


def test_story_bonus_cr_prefix():
    from editorial_language_families import StoryType

    b = eqg.story_family_label_bonus(StoryType.CHALLENGER_RISING, "CR_A")
    assert b > 0
    assert eqg.story_family_label_bonus(StoryType.CHALLENGER_RISING, "bin_a") == 0.0


def test_waterfall_rank_new_listing_prefers_nl():
    import editorial_language_engine as ele

    scored = [
        ("bin_a", 9.0, "x"),
        ("nl_mb_a", 8.0, "y"),
        ("m_generic_a", 7.0, "z"),
    ]
    st = ele.SemanticMarketState(
        market_id="1",
        market_slug="s",
        market_question="q",
        signal_type="NEW_LISTING",
        subject_outcome="A",
        subject_label_type="x",
        subject_prob=50.0,
        subject_change_pp=None,
        subject_rank=1,
        leader_outcome="A",
        leader_prob=50.0,
        leader_changed=False,
        gap_to_leader_pp=None,
        volume_24h_usd=100_000.0,
        volume_vs_rolling_avg=None,
        distribution_shape="binary",
        event_flags=[],
        mandatory_numbers=["50"],
    )
    ranked = ele._waterfall_rank(scored, st)
    assert ranked[0][0] == "nl_mb_a"


def test_safe_fallback_never_legacy_dashboard():
    import editorial_language_engine as ele

    st = ele.SemanticMarketState(
        market_id="1",
        market_slug="s",
        market_question="Will X happen?",
        signal_type="MARKET_SHOCK",
        subject_outcome="Yes",
        subject_label_type="yes_no",
        subject_prob=61.0,
        subject_change_pp=5.0,
        subject_rank=1,
        leader_outcome="Yes",
        leader_prob=61.0,
        leader_changed=False,
        gap_to_leader_pp=None,
        volume_24h_usd=200_000.0,
        volume_vs_rolling_avg=1.5,
        distribution_shape="binary",
        event_flags=[],
        mandatory_numbers=["61"],
    )
    m = ele._minimal_safe_narrative(st)
    g = eqg.evaluate_style_guard(m)
    assert not g.should_reject
    assert "Current consensus" not in m
