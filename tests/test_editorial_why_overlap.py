"""Title vs news_context overlap — avoid echo in 5W1H lead."""

from editorial_decision_engine import (
    _news_why_clause,
    _title_why_token_overlap_ratio,
)


def test_overlap_high_when_description_repeats_title():
    title = "Presidential Election Winner 2028"
    why = "The 2028 US Presidential Election is scheduled to take place on November 7, 2028."
    r = _title_why_token_overlap_ratio(title, why)
    assert r >= 0.4


def test_news_why_picks_less_redundant_sentence():
    event = {
        "market": "Presidential Election Winner 2028",
        "news_context": (
            "The 2028 US Presidential Election is scheduled for November 7, 2028. "
            "Trading volume reflects early positioning among candidates."
        ),
    }
    w = _news_why_clause(event, max_chars=200)
    assert "scheduled" not in w.lower() or "volume" in w.lower()
    assert "positioning" in w.lower() or "trading" in w.lower()


def test_news_why_empty_when_all_echo_title():
    event = {
        "market": "Presidential Election Winner 2028",
        "news_context": (
            "The 2028 US Presidential Election will decide the White House winner. "
            "This market tracks the presidential election outcome for 2028."
        ),
    }
    w = _news_why_clause(event, max_chars=200)
    assert w == ""
