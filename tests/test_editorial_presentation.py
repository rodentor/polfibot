"""Editorial presentation layer: headlines, punctuation, scoring, guard."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_language_engine as ele
import editorial_presentation as ep


def _listing_state():
    return ele.SemanticMarketState(
        market_id="m1",
        market_slug="x",
        market_question="Knicks vs. Hawks",
        signal_type="NEW_LISTING",
        subject_outcome="Knicks",
        subject_label_type="named_outcome",
        subject_prob=61.0,
        subject_change_pp=None,
        subject_rank=1,
        leader_outcome="Knicks",
        leader_prob=61.0,
        leader_changed=False,
        gap_to_leader_pp=None,
        volume_24h_usd=400_000.0,
        volume_vs_rolling_avg=2.0,
        distribution_shape="leader_intact",
        event_flags=[],
        mandatory_numbers=["61"],
        ladder=[],
    )


def test_headline_mini_brief_adds_block_without_period_in_headline():
    st = _listing_state()
    primary = (
        "The Knicks vs. Hawks listing is beginning to take shape, with pricing settling in the low-60s "
        "as opening activity builds. The early flow is solid."
    )
    out = ep.compose_headline_and_body(primary, st, ele.OutputMode.MINI_BRIEF, seed=2)
    assert "\n\n" in out
    first = out.split("\n\n")[0]
    assert not first.endswith(".")
    assert "61" in out or "low-60s" in out.lower() or "60" in out


def test_no_headline_for_single_sentence_mode():
    st = _listing_state()
    primary = "One sentence only."
    out = ep.compose_headline_and_body(primary, st, ele.OutputMode.SINGLE_SENTENCE_NATURAL, seed=0)
    assert out == ep.polish_surface_text("One sentence only.", is_reply=False)


def test_presentation_guard_flags_label_colon():
    hits = ep.presentation_regression_hits("Volume: $561k in turnover today.")
    assert "label_colon_metric" in hits


def test_polish_replaces_em_dash():
    s = "Knicks vs. Hawks — early pricing near 61%."
    p = ep.polish_surface_text(s, is_reply=False)
    assert "—" not in p
    assert "," in p


def test_headline_body_overlap_penalty_util():
    h = "Early activity builds in Knicks vs. Hawks"
    b = "Early activity is building in Knicks vs. Hawks, with pricing forming."
    assert ep._stem_overlap(h, b) > 0.25


def test_score_presentation_quality_boosts_two_sentence():
    t = "The market is beginning to take shape. Opening activity is already strong."
    assert ep.score_presentation_quality(t) > 0
