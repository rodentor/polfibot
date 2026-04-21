"""Publish-time legacy pattern detection + new listing narrative hygiene."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_publish_guard as pg
import editorial_language_engine as ele
import editorial_new_listing_families as nlf
from editorial_language_families import LexicalRotator


def test_legacy_pattern_hits_detects_known_tickers():
    hits = pg.legacy_pattern_hits(
        "Current consensus: 48% (Volume: $561k / 5.6x daily avg)."
    )
    assert "current_consensus_colon" in hits
    assert "paren_volume_label" in hits
    assert "daily_avg_phrase" in hits


def test_new_listing_families_avoid_guard_all_modes():
    st = ele.SemanticMarketState(
        market_id="m1",
        market_slug="nba-test",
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
        volume_24h_usd=561_000.0,
        volume_vs_rolling_avg=2.0,
        distribution_shape="leader_intact",
        event_flags=[],
        mandatory_numbers=["61", "561"],
        ladder=[],
    )
    rot = LexicalRotator({}, "m1")
    for mode in ele.OutputMode:
        for _label, txt in nlf.build_new_listing_families(st, mode, seed=3, rot=rot):
            bad, h = pg.is_legacy_publish_style(txt)
            assert not bad, (mode, txt, h)


def test_build_reply_context_avoids_legacy_strings():
    from main import _build_reply_context

    ev = {
        "type": "NEW_LISTING",
        "market_type": "SPORTS_MATCH",
        "market": "Knicks vs. Hawks",
        "description": "",
        "volume24h": 561_000,
        "surge_ratio": 5.6,
        "curr_price": 0.61,
        "category": "sports",
    }
    main_body = (
        "Early activity is building in Knicks vs. Hawks, with pricing forming in the low-60s."
    )
    ctx, _mode = _build_reply_context(ev, main_post_body=main_body, reply_seed=11)
    bad, hits = pg.is_legacy_publish_style(ctx)
    assert not bad, (ctx, hits)
    assert "Current consensus" not in ctx
    assert "(Volume:" not in ctx
    assert "daily avg" not in ctx.lower()


def test_build_reply_context_never_empty_when_editorial_returns_blank(monkeypatch):
    """Stage B: empty editorial + empty legacy must still yield full fallback prose."""
    from main import _build_reply_context

    import editorial_decision_engine as ede

    monkeypatch.setattr(ede, "generate_reply_text", lambda ev, main_sentence=None: "")

    def _empty_note(ev, body, seed=0):
        return "", "none"

    monkeypatch.setattr("main.build_editorial_reply_note", _empty_note)

    ev = {
        "type": "MARKET_SHOCK",
        "market": "Will X happen by 2027?",
        "category": "politics",
        "curr_price": 0.5,
        "volume24h": 100_000,
    }
    ctx, mode = _build_reply_context(ev, main_post_body="Main body sentence here.", reply_seed=3)
    assert mode == "fallback"
    assert len(ctx.split()) >= 8
    assert "Polymarket" in ctx


def test_main_reply_overlap_low_for_complementary_pair():
    from editorial_reply_language import main_reply_stem_overlap

    main = (
        "Early opening flow in Blackhawks vs. Sharks, with pricing settling in the high-70s."
    )
    reply = (
        "The tape still looks early in Blackhawks vs. Sharks, but opening participation "
        "has already been strong — roughly $610k in 24-hour turnover."
    )
    assert main_reply_stem_overlap(main, reply) < 0.55


def test_new_listing_labels_score_boost_path():
    st = ele.SemanticMarketState(
        market_id="x",
        market_slug="s",
        market_question="Test market?",
        signal_type="NEW_LISTING",
        subject_outcome="Yes",
        subject_label_type="yes_no",
        subject_prob=55.0,
        subject_change_pp=None,
        subject_rank=1,
        leader_outcome="Yes",
        leader_prob=55.0,
        leader_changed=False,
        gap_to_leader_pp=None,
        volume_24h_usd=100_000.0,
        volume_vs_rolling_avg=None,
        distribution_shape="binary",
        event_flags=[],
        mandatory_numbers=["55"],
        ladder=[],
    )
    mem = ele.LexicalMemory(path=os.devnull)
    t_nl = "The Test market? listing is beginning to take shape, with pricing settling in the mid-50s as opening activity builds."
    t_gen = "The Yes path is gaining traction, with pricing near 55% while the broader structure remains stable."
    s_nl = ele.score_candidate(
        t_nl, st, mem, output_mode=ele.OutputMode.SINGLE_SENTENCE_NATURAL, candidate_label="nl_ss_momentum"
    )
    s_gen = ele.score_candidate(
        t_gen, st, mem, output_mode=ele.OutputMode.SINGLE_SENTENCE_NATURAL, candidate_label="m_generic_a"
    )
    assert s_nl > s_gen
