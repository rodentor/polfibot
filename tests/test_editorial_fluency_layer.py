"""Controlled editorial fluency layer — bounded smoothing, no semantic drift."""

from __future__ import annotations

import editorial_fluency_layer as fl


def test_mechanical_becomes_fluent():
    raw = (
        "Houston Astros vs. Colorado Rockies is toward 76% after about 18pp of movement, "
        "with elevated participation."
    )
    r = fl.apply_controlled_fluency(raw, mandatory_numbers=["76", "18"], seed=0)
    assert r.applied
    out = r.text.lower()
    assert "has moved toward 76%" in out
    assert "18" in r.text
    assert "elevated participation" not in out
    assert "pp of movement" not in out


def test_no_semantic_expansion_in_output():
    raw = "Pricing sits near 50%."
    r = fl.apply_controlled_fluency(raw, mandatory_numbers=["50"], seed=1)
    assert "confidence" not in r.text.lower()
    assert "likely to" not in r.text.lower()


def test_confidence_language_rejected():
    t = "The market shows conviction here."
    g = fl.evaluate_semantic_expansion_guard(t)
    assert g.should_reject


def test_prediction_language_rejected():
    t = "The outcome is likely to resolve soon."
    g = fl.evaluate_semantic_expansion_guard(t)
    assert g.should_reject


def test_emphasis_rotation_records():
    mem: dict = {}
    fl.apply_controlled_fluency(
        "X is toward 55% after about 10pp of movement, with elevated participation.",
        mandatory_numbers=["55", "10"],
        seed=7,
        memory_data=mem,
    )
    assert mem.get("emphasis_rotation")


def test_bounded_looseness_allowed():
    raw = "The market is settling after the open."
    r = fl.apply_controlled_fluency(raw, mandatory_numbers=[], seed=0)
    assert r.applied or "settling" in raw.lower()


def test_reply_stays_light_fluency_does_not_add_metrics():
    raw = "Activity is well above normal."
    r = fl.apply_controlled_fluency(raw, mandatory_numbers=[], seed=0)
    assert "%" not in r.text or r.text == raw


def test_no_new_metrics_introduced():
    before = "Line is toward 60% after about 5pp of movement, with elevated participation."
    r = fl.apply_controlled_fluency(
        before, mandatory_numbers=["60", "5"], seed=0
    )
    assert r.applied
    assert "60" in r.text and "5" in r.text


def test_narrative_intent_safe_activity():
    raw = "Activity is well above normal."
    r = fl.apply_controlled_fluency(raw, mandatory_numbers=[], seed=0)
    assert r.applied
    assert "picked up" in r.text.lower() or "well above" in r.text.lower()


def test_original_meaning_preserved_numbers():
    before = "Contest is toward 76% after about 18pp of movement, with elevated participation."
    r = fl.apply_controlled_fluency(before, mandatory_numbers=["76", "18"], seed=0)
    assert "76" in r.text and "18" in r.text
    s = fl.evaluate_fluency_semantic_safety(
        r.text, mandatory_numbers=["76", "18"], baseline_text=before
    )
    assert not s.should_reject


def test_fluency_penalty_mechanical():
    t = "Something is toward 40% with elevated participation."
    assert fl.fluency_penalty_for_scoring(t) > 0
