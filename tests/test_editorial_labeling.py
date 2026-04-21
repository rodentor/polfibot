"""editorial_labeling — ham Polymarket başlığını haber etiketine."""
from editorial_labeling import naturalize_polymarket_label


def test_strips_question_mark_and_x():
    raw = "Russia x Ukraine ceasefire by June 30, 2026?"
    out = naturalize_polymarket_label(raw)
    assert "?" not in out
    assert "Russia–Ukraine" in out
    assert "x Ukraine" not in out
    assert "June 30" in out


def test_yes_no_unchanged():
    assert naturalize_polymarket_label("Yes") == "Yes"
    assert naturalize_polymarket_label("NO").lower() == "no"


def test_will_prefix_removed():
    out = naturalize_polymarket_label("Will Trump win in 2028?")
    assert not out.lower().startswith("will")
    assert "Trump" in out
