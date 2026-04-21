"""Register guard: terminal/desk tone, soft-number duplication, reply load."""

from editorial_register_guard import (
    duplicate_soft_number_hit,
    evaluate_register_guard,
    register_penalty_for_scoring,
    register_repetition_penalty_recent,
    reply_metric_load_score,
    ticker_symbol_opening_hit,
)


def test_quant_jargon_penalty_nonzero_for_desk_phrases():
    t = "Turnover leads the story so far, with the order book thickening."
    p = register_penalty_for_scoring(t, role="body", signal_type="MARKET_SHOCK")
    assert p > 1.0


def test_hard_reject_ticker_arrow_opening():
    t = "↓ 68,000 is toward 40% after a sharp repricing."
    r = evaluate_register_guard(t, role="body", signal_type="MARKET_SHOCK")
    assert r.should_reject
    assert ticker_symbol_opening_hit(t)


def test_soft_number_duplication_detection():
    bad = "Implied odds sit near 72% (near 72%) with volume solid."
    assert duplicate_soft_number_hit(bad)
    r = evaluate_register_guard(bad, role="body", signal_type="MARKET_SHOCK")
    assert r.should_reject


def test_reply_metric_overload_penalty():
    heavy = (
        "Implied odds sit near 72%, with roughly $88k in 24-hour turnover. "
        "Watch the strike against the tape as the book thickens."
    )
    assert reply_metric_load_score(heavy) >= 8.0
    r = evaluate_register_guard(heavy, role="reply", signal_type="MARKET_SHOCK")
    assert r.should_reject or r.severity.value == "warn"


def test_microstructure_cliche_repetition_penalty_memory():
    mem: dict = {"register_clusters": ["ms_tape_reference", "ms_tape_reference"]}
    t = "The tape still looks early in this market."
    pen = register_repetition_penalty_recent(mem, t, window=48)
    assert pen > 0


def test_safer_candidate_scores_higher_than_jargon_heavy():
    clean = "The level still leads comfortably, with activity holding above normal."
    junk = "Turnover leads the story so far as the book thickens against the tape."
    assert register_penalty_for_scoring(clean, role="body") < register_penalty_for_scoring(
        junk, role="body"
    )


def test_new_listing_rejects_tape_reference():
    t = "Early turnover in the tape, implied odds near 50%."
    r = evaluate_register_guard(t, role="body", signal_type="NEW_LISTING")
    assert r.should_reject


def test_fallback_register_avoids_terminal_phrases_in_family_sample():
    from editorial_language_families import LexicalRotator, _safe_narrative_fallback

    class _S:
        signal_type = "NEW_LISTING"
        subject_outcome = "Yes"
        leader_outcome = ""
        subject_prob = 52.0
        subject_change_pp = None
        event_kind = None

    s = _S()
    rot = LexicalRotator({}, "m1")
    fb = _safe_narrative_fallback(s, rot, 0)
    tl = fb.lower()
    assert "the tape" not in tl
    assert "percentage points of movement" not in tl
    assert "first prints" not in tl


def test_semantic_meaning_preserved_clean_text_not_rejected():
    t = "Pricing on this outcome sits near 64% after a sharp move, with hierarchy unchanged."
    r = evaluate_register_guard(t, role="body", signal_type="MARKET_SHOCK")
    assert not r.should_reject
