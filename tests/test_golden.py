"""
test_golden.py — Golden output tests.
Given fixed fixture + cached AI responses, verify output meets editorial standards.
All AI calls stubbed. Tests focus on structure, not exact string matching.
"""
import re
import pytest
from unittest.mock import patch
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_rewriter


@pytest.fixture(autouse=True)
def reset_state():
    ai_rewriter.SKIP_AI = True
    ai_rewriter.cache_clear()
    yield
    ai_rewriter.SKIP_AI = False
    ai_rewriter.cache_clear()


# ── Helpers ──────────────────────────────────────────────────────────

def _body(text: str) -> str:
    """Return tweet body (without URL)."""
    return text.split("\n\n")[0]


def _sentence_count(text: str) -> int:
    # Only count sentence-ending punctuation (not decimal points like 5.7x)
    return len(re.findall(r'(?<!\d)[.!?]+(?:\s|$)', text))


def _numbers_in(text: str) -> list:
    return re.findall(r'\d+(?:\.\d+)?(?:%|pp|k|M|B|h|x)\b|\$[\d,.]+[kKmMbB]?', text)


# ── Golden output tests ───────────────────────────────────────────────

class TestGoldenMarketShock:

    def test_leads_with_subject_not_article(self, market_shock):
        body = _body(ai_rewriter.generate_news_cast(market_shock))
        assert not body.startswith("The market"), "Should not lead with generic 'The market'"

    def test_contains_directional_verb(self, market_shock):
        body = _body(ai_rewriter.generate_news_cast(market_shock))
        assert any(
            v in body for v in (
                "rises", "falls", "rose", "fell", "drops", "surges",
                "rise", "fall", "moved", "shift", "shifting",
            )
        ), "MARKET_SHOCK must contain a directional verb"

    def test_has_old_and_new_probability(self, market_shock):
        body = _body(ai_rewriter.generate_news_cast(market_shock))
        percentages = re.findall(r'\d+%', body)
        assert len(percentages) >= 2, f"Expected at least 2 probabilities, found: {percentages}"

    def test_max_three_sentences(self, market_shock):
        # Template produces: "X rises from A% to B% (Cpp). Resolves in D days. $Ek traded in 24h."
        # That is 3 sentence-ending punctuation marks — acceptable for data-dense template.
        body = _body(ai_rewriter.generate_news_cast(market_shock))
        assert _sentence_count(body) <= 3, f"Exceeded 3 sentences: {body}"

    def test_no_banned_phrases(self, market_shock):
        body = _body(ai_rewriter.generate_news_cast(market_shock)).lower()
        banned = [
            "part of a wider", "amid broader", "sentiment has shifted",
            "all eyes on", "clock is ticking", "gaining attention",
            "amid growing speculation", "market activity suggests",
            "will resolve", "will not qualify",
        ]
        for phrase in banned:
            assert phrase not in body, f"Banned phrase found: '{phrase}'"

    def test_numbers_not_invented(self, market_shock):
        """All numbers in output must trace to the fixture."""
        body = _body(ai_rewriter.generate_news_cast(market_shock))
        nums = _numbers_in(body)
        # Known template numbers from the fixture
        allowed_pool = {"67%", "54%", "13pp", "$284k", "2.8x", "5.7x", "58h", "$4.2M", "24h", "2.8x"}
        invented = [n for n in nums if n not in allowed_pool]
        assert not invented, f"Possibly invented numbers: {invented}"


class TestGoldenWhaleAlert:

    def test_contains_dollar_amount(self, whale_event):
        body = _body(ai_rewriter.generate_news_cast(whale_event))
        assert "$45k" in body, "Whale amount must appear in output"

    def test_contains_probability(self, whale_event):
        body = _body(ai_rewriter.generate_news_cast(whale_event))
        assert "67%" in body

    def test_no_hashtags(self, whale_event):
        body = _body(ai_rewriter.generate_news_cast(whale_event))
        assert "#" not in body


class TestGoldenExpiringSoon:

    def test_contains_time_signal(self, expiring_event):
        body = _body(ai_rewriter.generate_news_cast(expiring_event))
        assert "5h" in body or "resolves" in body.lower()

    def test_contains_stake_amount(self, expiring_event):
        body = _body(ai_rewriter.generate_news_cast(expiring_event))
        # total_volume = 4.2M → "at stake"
        assert "$" in body and ("stake" in body.lower() or "M" in body)


class TestGoldenTemplateOnlyTypes:

    @pytest.mark.parametrize("sig_type", list(ai_rewriter._TEMPLATE_ONLY_SIGNAL_TYPES))
    def test_template_only_no_ai_call(self, market_shock, sig_type):
        """İstisna kapalıyken template-only tiplerde AI çağrılmaz (SKIP_AI=False olsa bile)."""
        ev = {**market_shock, "type": sig_type}
        with patch.object(ai_rewriter.cfg, "TEMPLATE_ONLY_AI_POLISH_EXCEPTION", False):
            with patch.object(
                ai_rewriter, "_generate_ai_polish", wraps=ai_rewriter._generate_ai_polish
            ) as mock_polish:
                ai_rewriter.SKIP_AI = False
                ai_rewriter.generate_news_cast(ev)
                ai_rewriter.SKIP_AI = True
                mock_polish.assert_not_called()


class TestLocalRewrite:

    def test_filler_words_removed(self):
        sample = "Currently, the market is basically at 67%."
        result = ai_rewriter._local_rewrite(sample)
        assert "currently" not in result.lower()
        assert "basically" not in result.lower()

    def test_numbers_preserved(self):
        sample = "The market is very clearly at 67%, with $284k traded."
        result = ai_rewriter._local_rewrite(sample)
        assert "67%" in result
        assert "$284k" in result

    def test_no_double_spaces(self):
        sample = "This is really very important."
        result = ai_rewriter._local_rewrite(sample)
        assert "  " not in result


# ── Plain-data jargon guard tests ────────────────────────────────────

class TestPlainDataJargon:
    """Validate that banned jargon phrases are rejected by validate_editorial_output."""

    def setup_method(self):
        import sys, os
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from editorial_decision_engine import validate_editorial_output
        self.validate = validate_editorial_output

    def _event(self):
        return {"market": "Will peace deal happen?", "title_quality": 0.5}

    def test_distribution_is_banned(self):
        ok, reason = self.validate(
            "Top outcome at 45%. The distribution is tight and level-centered.",
            self._event(), mode="primary"
        )
        assert not ok, "distribution language must be rejected"

    def test_ladder_reads_is_banned(self):
        ok, reason = self.validate(
            "Yes leads at 60%. The ladder reads spread beyond the top outcome.",
            self._event(), mode="primary"
        )
        assert not ok

    def test_level_centered_is_banned(self):
        ok, reason = self.validate(
            "April 2026 centers on 35% on $200k 24h volume, level-centered.",
            self._event(), mode="primary"
        )
        assert not ok

    def test_plain_data_sentence_passes(self):
        ok, reason = self.validate(
            "April 2026 at 35%, May 2026 at 28% (7pp apart) on $200k 24h volume.",
            self._event(), mode="primary"
        )
        assert ok, f"Plain data sentence should pass, got: {reason}"

    def test_plain_reply_with_outcome_passes(self):
        ok, reason = self.validate(
            "May 2026 is second at 28%, 7pp behind April.",
            self._event(), mode="reply",
            main_text="April 2026 at 35%, May 2026 at 28% (7pp apart) on $200k 24h volume."
        )
        assert ok, f"Plain reply should pass, got: {reason}"
