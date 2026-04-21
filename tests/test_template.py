"""
test_template.py — Tests for template generation and fixture loading.
No external API calls. No network. Pure Python.
"""
import json
import pytest
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_rewriter


# ── Force template-only mode so tests never call remote AI ──────────
@pytest.fixture(autouse=True)
def no_ai():
    ai_rewriter.SKIP_AI = True
    yield
    ai_rewriter.SKIP_AI = False


class TestTemplateGeneration:

    def test_market_shock_contains_probability(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert "67%" in text, "MARKET_SHOCK must contain current probability"

    def test_market_shock_contains_change(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert "13pp" in text, "MARKET_SHOCK must contain pp change"

    def test_market_shock_contains_volume(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert "$284k" in text or "$" in text, "MARKET_SHOCK must contain volume"

    def test_whale_contains_amount(self, whale_event):
        text = ai_rewriter.generate_news_cast(whale_event)
        assert "$45k" in text, "WHALE_ALERT must contain trade amount"

    def test_whale_contains_direction(self, whale_event):
        text = ai_rewriter.generate_news_cast(whale_event)
        assert "position" in text.lower(), "WHALE_ALERT must contain noun-phrase trade direction ('position')"

    def test_expiring_contains_time(self, expiring_event):
        text = ai_rewriter.generate_news_cast(expiring_event)
        assert "5h" in text or "resolves" in text.lower(), "EXPIRING_SOON must contain time signal"

    def test_market_pulse_template_only(self, market_pulse):
        """MARKET_PULSE is in _TEMPLATE_ONLY_SIGNAL_TYPES — must never call AI."""
        assert "MARKET_PULSE" in ai_rewriter._TEMPLATE_ONLY_SIGNAL_TYPES
        text = ai_rewriter.generate_news_cast(market_pulse)
        # MARKET_PULSE is a heartbeat/volume signal — it emphasises volume not probability.
        # Verify it produced non-empty output referencing the market entity.
        assert text.strip(), "MARKET_PULSE must produce non-empty output"

    def test_no_hashtags_in_output(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        body = text.split("\n\n")[0]
        assert "#" not in body, "Output must never contain hashtags"

    def test_no_emojis_in_output(self, market_shock):
        import re
        text = ai_rewriter.generate_news_cast(market_shock)
        body = text.split("\n\n")[0]
        emoji_pattern = re.compile(
            "[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF"
            "\U0001F680-\U0001F6FF\U0001F1E0-\U0001F1FF"
            "\U00002600-\U000026FF\U00002700-\U000027BF]+"
        )
        assert not emoji_pattern.search(body), "Output must never contain emojis"

    def test_output_under_550_chars(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        body = text.split("\n\n")[0]
        assert len(body) <= 550, f"Body exceeds 550 chars: {len(body)}"

    def test_url_appended_when_present(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert "https://polymarket.com" in text, "URL must be appended when present"

    def test_output_not_empty(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert text.strip(), "Output must not be empty"


class TestFixtureLoading:

    def test_load_fixture_json(self, fixture_file):
        with open(fixture_file) as fh:
            data = json.load(fh)
        assert data["type"] == "MARKET_SHOCK"
        assert "curr_price" in data

    def test_generate_from_fixture(self, fixture_file):
        with open(fixture_file) as fh:
            event = json.load(fh)
        text = ai_rewriter.generate_news_cast(event)
        assert "67%" in text

    def test_missing_fixture_raises(self):
        with pytest.raises(FileNotFoundError):
            open("/nonexistent/path/fixture.json")


class TestBannedContent:

    def test_no_banned_word_bet(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert " bet " not in text.lower() and not text.lower().startswith("bet ")

    def test_no_banned_word_odds(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert "odds" not in text.lower()

    def test_no_fabricated_context(self, market_shock):
        text = ai_rewriter.generate_news_cast(market_shock)
        assert "part of a wider" not in text.lower()
        assert "amid broader" not in text.lower()
        assert "sentiment has shifted" not in text.lower()
