"""Tests for editorial_language_engine — validation, forbidden phrases, semantics."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_language_engine as ele


@pytest.fixture
def binary_event():
    return {
        "id": "t-bin",
        "type": "MARKET_SHOCK",
        "market": "Will the Fed cut rates in June 2026?",
        "leading_outcome": "Yes",
        "curr_price": 0.67,
        "new_price": 0.67,
        "old_price": 0.54,
        "change": 0.13,
        "volume24h": 284_000,
        "surge_ratio": 2.8,
        "raw_data": {},
    }


def test_normalize_contains_mandatory_prob(binary_event):
    st = ele.normalize_event_to_semantic(binary_event)
    assert st is not None
    assert 60 <= st.subject_prob <= 70
    assert st.mandatory_numbers


def test_forbidden_phrase_detected():
    st = ele.SemanticMarketState(
        market_id="x",
        market_slug="",
        market_question="q",
        signal_type="MARKET_SHOCK",
        subject_outcome="Yes",
        subject_label_type="yes_no",
        subject_prob=67.0,
        subject_change_pp=13.0,
        subject_rank=1,
        leader_outcome="Yes",
        leader_prob=67.0,
        leader_changed=False,
        gap_to_leader_pp=None,
        volume_24h_usd=284000.0,
        volume_vs_rolling_avg=2.8,
        distribution_shape="binary",
        event_flags=[],
        mandatory_numbers=["67"],
    )
    bad = "Traders believe the price is 67% now."
    ok, reasons = ele.validate_output(bad, st)
    assert not ok
    assert any("forbidden" in r for r in reasons)


def test_build_editorial_language_skips_roundup():
    ev = {"type": "CATEGORY_ROUNDUP", "market": "x", "id": "1"}
    assert ele.build_editorial_language(ev) is None


def test_score_higher_for_clean_output(binary_event):
    st = ele.normalize_event_to_semantic(binary_event)
    mem = ele.LexicalMemory(path="/dev/null")  # may fail on save — use temp
    import tempfile

    p = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
    p.close()
    try:
        m = ele.LexicalMemory(path=p.name)
        t = (
            "This contract now prices roughly a 67% implied probability on 'Yes' "
            "for: Will the Fed cut rates in June 2026? — a 13pp move as activity picks up."
        )
        s = ele.score_candidate(t, st, m)
        assert s > 0
    finally:
        os.unlink(p.name)


def test_soft_prob_phrase():
    assert "67" in ele._soft_prob_phrase(67.2) or "67" in ele._soft_prob_phrase(67.0)
