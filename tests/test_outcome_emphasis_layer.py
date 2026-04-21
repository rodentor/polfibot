"""Outcome emphasis — anchor-first when dominant, payload-safe."""

import outcome_emphasis_layer as oel


def test_buried_no_rewritten():
    t = "The market still favors No on balance, with flow steady."
    out = oel.apply_outcome_emphasis_transform(t, "No", domain="general")
    assert out.lower().startswith("no")


def test_publish_skips_whale_signal_type():
    ev = {"type": "WHALE_ALERT", "curr_price": 0.7, "leading_outcome": "Yes"}
    text = "$2.1M buys Yes at 72%."
    out, meta = oel.apply_outcome_emphasis_for_publish(text, ev)
    assert out == text
    assert meta.get("skipped") == "signal_type"


def test_publish_preserves_dollar():
    ev = {"type": "MARKET_PULSE", "curr_price": 0.7, "leading_outcome": "Yes"}
    text = "Heavy flow: $450k on Yes at 68%."
    out, meta = oel.apply_outcome_emphasis_for_publish(text, ev)
    assert "$450k" in out or meta.get("skipped") == "payload"


def test_outcome_leads_detection():
    assert oel.outcome_leads_sentence("No still leads, with X.", "No")
    assert not oel.outcome_leads_sentence("The tape favors No.", "No")
