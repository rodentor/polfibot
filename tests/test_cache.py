"""
test_cache.py — Tests for generation cache hit/miss behaviour.
No external API calls.
"""
import pytest
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_rewriter


@pytest.fixture(autouse=True)
def no_ai_and_clear_cache():
    ai_rewriter.SKIP_AI = True
    ai_rewriter.cache_clear()
    yield
    ai_rewriter.SKIP_AI = False
    ai_rewriter.cache_clear()


class TestCacheKey:

    def test_same_input_same_key(self, market_pulse):
        k1 = ai_rewriter._cache_key(market_pulse)
        k2 = ai_rewriter._cache_key(dict(market_pulse))
        assert k1 == k2

    def test_different_type_different_key(self, market_pulse, market_shock):
        k1 = ai_rewriter._cache_key(market_pulse)
        k2 = ai_rewriter._cache_key(market_shock)
        assert k1 != k2

    def test_price_bucketing(self, market_pulse):
        """Prices within the same 5pp bucket produce the same key."""
        ev_a = {**market_pulse, "curr_price": 0.67}  # bucket = 65
        ev_b = {**market_pulse, "curr_price": 0.69}  # bucket = 65
        ev_c = {**market_pulse, "curr_price": 0.70}  # bucket = 70
        k_a = ai_rewriter._cache_key(ev_a)
        k_b = ai_rewriter._cache_key(ev_b)
        k_c = ai_rewriter._cache_key(ev_c)
        assert k_a == k_b, "Same 5pp bucket → same cache key"
        assert k_a != k_c, "Different 5pp bucket → different cache key"

    def test_different_outcome_different_key(self, market_pulse):
        ev_yes = {**market_pulse, "leading_outcome": "Yes"}
        ev_no  = {**market_pulse, "leading_outcome": "No"}
        assert ai_rewriter._cache_key(ev_yes) != ai_rewriter._cache_key(ev_no)


class TestCacheHitMiss:

    def test_cache_miss_on_first_call(self, market_pulse):
        ck = ai_rewriter._cache_key(market_pulse)
        assert ck not in ai_rewriter._GENERATION_CACHE

    def test_cache_populated_after_call(self, market_pulse):
        ck = ai_rewriter._cache_key(market_pulse)
        ai_rewriter.generate_news_cast(market_pulse)
        # MARKET_PULSE is template-only → should be cached
        assert ck in ai_rewriter._GENERATION_CACHE

    def test_cache_returns_same_output(self, market_pulse):
        t1 = ai_rewriter.generate_news_cast(market_pulse)
        t2 = ai_rewriter.generate_news_cast(market_pulse)
        assert t1 == t2

    def test_cache_not_used_for_ai_eligible_types(self, market_shock):
        """MARKET_SHOCK goes through AI path — cache must NOT be populated."""
        ck = ai_rewriter._cache_key(market_shock)
        ai_rewriter.generate_news_cast(market_shock)
        # MARKET_SHOCK is NOT in _TEMPLATE_ONLY_SIGNAL_TYPES → no cache write
        # (cache is only written for template-only signals)
        assert ck not in ai_rewriter._GENERATION_CACHE

    def test_cache_clear(self, market_pulse):
        ai_rewriter.generate_news_cast(market_pulse)
        assert len(ai_rewriter._GENERATION_CACHE) > 0
        ai_rewriter.cache_clear()
        assert len(ai_rewriter._GENERATION_CACHE) == 0
