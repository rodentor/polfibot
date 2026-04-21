"""
Blok 3 — Sports content discovery optimization tests.

X organic search works when exact player/team names ("Hurkacz vs Darderi")
appear in the tweet. These tests enforce that contract.
"""

import re
import pytest

import config as cfg


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def _live_sports_event(team_a="Hurkacz", team_b="Darderi", favorite="Hurkacz",
                       fav_prob=0.73, curr_price=0.73, change=0.18, hours_left=2.0,
                       vol24h=45_000, market_title=None):
    if market_title is None:
        market_title = f"{team_a} vs {team_b}"
    return {
        "type": "LIVE_SPORTS_SHOCK",
        "market_type": "SPORTS_MATCH",
        "market": market_title,
        "category": "sports",
        "id": "test_sports_1",
        "archetype_data": {
            "team_a": team_a,
            "team_b": team_b,
            "favorite": favorite,
            "fav_prob": fav_prob,
        },
        "curr_price": curr_price,
        "change": change,
        "hours_left": hours_left,
        "volume24h": vol24h,
        "vol24h": vol24h,
        "new_price": curr_price,
        "old_price": curr_price - change,
    }


# ──────────────────────────────────────────────────────────────────────────────
# S4: _build_archetype_data team name cleaning
# ──────────────────────────────────────────────────────────────────────────────

def test_team_name_strips_tournament_context():
    """'Darderi: 2025 Barcelona Open' → 'Darderi'"""
    from polymarket_fetcher import _build_archetype_data
    fake_event = {
        "title": "Hurkacz vs Darderi: 2025 Barcelona Open",
        "markets": [],
    }
    ad = _build_archetype_data(fake_event, "SPORTS_MATCH")
    ta, tb = ad["team_a"], ad["team_b"]
    assert ta == "Hurkacz", f"Expected 'Hurkacz', got {ta}"
    assert tb == "Darderi", f"Expected 'Darderi', got {tb}"


def test_team_name_clean_wimbledon():
    """'Djokovic vs Alcaraz: Wimbledon 2025' → 'Djokovic', 'Alcaraz'"""
    from polymarket_fetcher import _build_archetype_data
    fake_event = {
        "title": "Novak Djokovic vs Carlos Alcaraz: Wimbledon 2025",
        "markets": [],
    }
    ad = _build_archetype_data(fake_event, "SPORTS_MATCH")
    assert ad["team_a"] == "Novak Djokovic"
    assert ad["team_b"] == "Carlos Alcaraz"


def test_simple_vs_title_unchanged():
    """'Man City vs Arsenal' — no context to strip."""
    from polymarket_fetcher import _build_archetype_data
    fake_event = {
        "title": "Man City vs Arsenal",
        "markets": [],
    }
    ad = _build_archetype_data(fake_event, "SPORTS_MATCH")
    assert ad["team_a"] == "Man City"
    assert ad["team_b"] == "Arsenal"


# ──────────────────────────────────────────────────────────────────────────────
# S1: _contextual_subject() sports bypass
# ──────────────────────────────────────────────────────────────────────────────

def test_live_sports_template_contains_both_names(monkeypatch):
    """LIVE_SPORTS_SHOCK template must contain both player/team names."""
    import ai_rewriter
    monkeypatch.setattr(ai_rewriter, "SKIP_AI", True)
    from ai_rewriter import _generate_with_template

    ev = _live_sports_event()
    result = _generate_with_template(ev)
    assert result is not None, "Template should produce output"
    # Strip URL if present
    text = result.split("polymarket.com")[0].strip().rstrip("|").strip()
    assert "Hurkacz" in text, f"'Hurkacz' missing from: {str(text)}"
    assert "Darderi" in text, f"'Darderi' missing from: {str(text)}"


def test_live_sports_template_uses_vs_format(monkeypatch):
    """Template should use 'X vs Y' format for X search discoverability."""
    import ai_rewriter
    monkeypatch.setattr(ai_rewriter, "SKIP_AI", True)
    from ai_rewriter import _generate_with_template

    ev = _live_sports_event()
    result = _generate_with_template(ev)
    text = (result or "").split("polymarket.com")[0]
    assert re.search(r"Hurkacz\s+vs\s+Darderi", text), (
        f"Expected 'Hurkacz vs Darderi' in: {str(text)}"
    )


def test_live_sports_template_long_title_preserves_names(monkeypatch):
    """Long titles like 'Will Djokovic beat Alcaraz in French Open?' must preserve both names."""
    import ai_rewriter
    monkeypatch.setattr(ai_rewriter, "SKIP_AI", True)
    from ai_rewriter import _generate_with_template

    ev = _live_sports_event(
        team_a="Novak Djokovic",
        team_b="Carlos Alcaraz",
        favorite="Carlos Alcaraz",
        fav_prob=0.62,
        curr_price=0.62,
        change=0.17,
        market_title="Will Novak Djokovic beat Carlos Alcaraz in the 2025 French Open final match",
    )
    result = _generate_with_template(ev)
    text = (result or "").split("polymarket.com")[0]
    assert "Novak Djokovic" in text, f"'Novak Djokovic' missing from: {str(text)}"
    assert "Carlos Alcaraz" in text, f"'Carlos Alcaraz' missing from: {str(text)}"


# ──────────────────────────────────────────────────────────────────────────────
# S3: AI polish guard — sports entity preservation
# ──────────────────────────────────────────────────────────────────────────────

def test_numbers_consistent_rejects_when_both_names_lost():
    """_numbers_consistent() returns False if AI drops both team/player names."""
    from ai_rewriter import _numbers_consistent

    template = "Hurkacz vs Darderi — Hurkacz surges 18pp to 73%. 2h remaining. $45k 24h volume."
    polished_bad = "Tennis odds shifted 18pp to 73% with 2 hours remaining in the match. $45k traded."
    polished_good = "Hurkacz surges 18pp to 73% vs Darderi. 2h remaining. $45k 24h volume."

    ev = _live_sports_event()

    assert not _numbers_consistent(template, polished_bad, event_data=ev), (
        "Should reject polish that drops both team names"
    )
    assert _numbers_consistent(template, polished_good, event_data=ev), (
        "Should accept polish that keeps at least one team name"
    )


def test_numbers_consistent_passes_when_one_name_present():
    """Keeping just one of the two team names is enough to pass the guard."""
    from ai_rewriter import _numbers_consistent

    template = "Man City vs Arsenal — Man City drops 17pp to 38%. 2h remaining. $120k 24h volume."
    polished = "Arsenal edge closer to 62% as Man City drops 17pp. 2h left. $120k in volume."

    ev = _live_sports_event(team_a="Man City", team_b="Arsenal",
                            favorite="Arsenal", fav_prob=0.62,
                            curr_price=0.38, change=-0.17, vol24h=120_000)

    assert _numbers_consistent(template, polished, event_data=ev), (
        "One team name present — should pass"
    )


def test_numbers_consistent_no_sport_ad_unaffected():
    """Non-sports events are not affected by the sports guard (only Rule 4 tested here)."""
    from ai_rewriter import _numbers_consistent

    # Same numbers in both — only checking that sports Rule 4 doesn't fire for BINARY
    template = "Fed rate cut odds rise 15pp to 73%. $200k 24h volume."
    polished = "Fed rate cut probability rose 15pp to 73%. $200k 24h volume."
    ev = {"type": "MARKET_SHOCK", "market_type": "BINARY", "archetype_data": {}}

    assert _numbers_consistent(template, polished, event_data=ev)
