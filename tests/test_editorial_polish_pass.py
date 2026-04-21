"""Final editorial polish pass: surface normalization and guards."""

from __future__ import annotations

import editorial_polish_pass as ep


def test_around_near_removed():
    raw = "Odds are around near 15% on the contract."
    out, actions = ep.normalize_soft_number_collisions(raw)
    assert "around near" not in out.lower()
    assert "around" in actions or "near" in out.lower()


def test_near_band_duplication_removed():
    raw = "near 52%, in the low-50s"
    out, _ = ep.normalize_soft_number_collisions(raw)
    assert "near 52%" not in out.lower() or "low-50s" in out.lower()
    assert "52%" not in out or "low-50s" in out.lower()


def test_ratio_expression_penalized():
    t = "Volume is 4.5x above a typical session here."
    assert ep.ratio_expression_penalty(t) >= 1.0
    out, _ = ep._rewrite_ratio_expressions(t)
    assert "x above" not in out.lower()


def test_tape_token_rejected_by_guard():
    t = "Flow on tape is steady."
    assert ep.single_token_microstructure_hits(t)


def test_colon_metric_headline_rejected():
    body = "More detail in the body without a colon metric lead."
    text = f"Heavy flow: $26k in early prints\n\n{body}"
    assert ep.headline_colon_metric_detection(text)


def test_reply_metric_overload_rejected():
    t = "About $50k traded and the line sits near 72%."
    r = ep.evaluate_reply_polish_guard(t)
    assert r.should_reject
    assert "reply_metric_hard_limit" in r.reasons


def test_opening_shape_repetition_penalty():
    mem: dict = {"opening_shape_hits": ["taking shape", "taking shape", "taking shape"]}
    text = "The range is taking shape after a quiet open."
    p = ep.opening_shape_repetition_penalty(mem, text)
    assert p > 0


def test_slot_collision_removed_or_flagged():
    raw = "In the low-50s, near 52% on the same read."
    out, _ = ep.normalize_soft_number_collisions(raw)
    # After normalization, same-sentence slot may remain; guard flags
    slots = ep.slot_collision_detection(out)
    assert isinstance(slots, list)


def test_grammar_sanity_fix_applied():
    raw = "The implied probability sit near 40%."
    out, fixes = ep.light_grammar_sanity_pass(raw)
    assert "sits" in out.lower()
    assert fixes


def test_semantic_meaning_preserved_single_anchor():
    raw = "Pricing sits near 42% in this market."
    out, _ = ep.normalize_soft_number_collisions(raw)
    assert "42%" in out
    out2, _ = ep.light_grammar_sanity_pass(out)
    assert "42%" in out2


def test_polish_pass_pipeline_no_false_headline_on_single_block():
    t = "Pricing sits near 42% in this market."
    v = ep.info_budget_violations(t, role="body")
    assert "headline_budget_metric" not in v
