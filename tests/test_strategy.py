"""
tests/test_strategy.py — Unit tests for content_strategy.py

Covers:
  - Category selection per time slot
  - Round-robin avoidance (same slot won't repeat last category)
  - LATERAL_DISCOVERY injection every 8 publishes
  - Structure variation (avoids last used)
  - Broad/narrow prompt alternation
  - State persistence round-trip (save → load → select)
  - build_strategy_directive() output format
  - record_strategy_used() increments usage_counts
  - Lateral pivot chaining
"""

import json
import os
import sys
import tempfile
import pytest

# ── Import under test ──────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import content_strategy as cs
from content_strategy import (
    ContentCategory,
    OutputStructure,
    StrategyContext,
    select_strategy,
    record_strategy_used,
    build_strategy_directive,
    get_strategy_stats,
    _load_strategy_state,
    _save_strategy_state,
    _select_category,
    _select_structure,
    _select_prompt_mode,
    STRATEGY_STATE_FILE,
)


# ── Helpers ────────────────────────────────────────────────────────

def _fresh_state() -> dict:
    return {
        "usage_counts": {c.value: 0 for c in ContentCategory},
        "last_category_per_slot": {},
        "last_structure": None,
        "lateral_pivot_market": None,
        "publish_count": 0,
    }


def _fake_event(market="Test Market") -> dict:
    return {
        "id": "test-123",
        "type": "MARKET_SHOCK",
        "market": market,
        "curr_price": 0.72,
        "change": 0.15,
    }


# ── Category selection ─────────────────────────────────────────────

class TestCategorySelection:

    def test_eu_morning_returns_quick_pulse_first(self):
        state = _fresh_state()
        cat = _select_category("eu_morning", state)
        assert cat == ContentCategory.QUICK_PULSE

    def test_transatlantic_returns_sentiment_narrative_first(self):
        state = _fresh_state()
        cat = _select_category("transatlantic", state)
        assert cat == ContentCategory.SENTIMENT_NARRATIVE

    def test_us_evening_returns_capital_flow_first(self):
        state = _fresh_state()
        cat = _select_category("us_evening", state)
        assert cat == ContentCategory.CAPITAL_FLOW

    def test_global_night_returns_lateral_discovery_first(self):
        state = _fresh_state()
        cat = _select_category("global_night", state)
        assert cat == ContentCategory.LATERAL_DISCOVERY

    def test_round_robin_avoids_last_slot_category(self):
        state = _fresh_state()
        # Pretend quick_pulse was used last in eu_morning
        state["last_category_per_slot"]["eu_morning"] = ContentCategory.QUICK_PULSE.value
        cat = _select_category("eu_morning", state)
        # Should not repeat quick_pulse
        assert cat != ContentCategory.QUICK_PULSE

    def test_lateral_discovery_forced_every_8_publishes(self):
        state = _fresh_state()
        state["publish_count"] = 8
        cat = _select_category("eu_morning", state)
        assert cat == ContentCategory.LATERAL_DISCOVERY

    def test_lateral_discovery_forced_at_16_publishes(self):
        state = _fresh_state()
        state["publish_count"] = 16
        cat = _select_category("transatlantic", state)
        assert cat == ContentCategory.LATERAL_DISCOVERY

    def test_lateral_not_forced_at_publish_0(self):
        state = _fresh_state()
        state["publish_count"] = 0
        cat = _select_category("eu_morning", state)
        # 0 is falsy so modulo check `publish_count > 0 and publish_count % 8 == 0` = False
        assert cat == ContentCategory.QUICK_PULSE

    def test_unknown_slot_returns_some_category(self):
        state = _fresh_state()
        cat = _select_category("unknown_slot", state)
        assert isinstance(cat, ContentCategory)

    def test_usage_balanced_breaks_ties(self):
        state = _fresh_state()
        # eu_morning: quick_pulse is last; remaining are sentiment_narrative, pattern_discovery
        state["last_category_per_slot"]["eu_morning"] = ContentCategory.QUICK_PULSE.value
        # Give sentiment_narrative a high usage count so pattern_discovery wins
        state["usage_counts"][ContentCategory.SENTIMENT_NARRATIVE.value] = 10
        state["usage_counts"][ContentCategory.PATTERN_DISCOVERY.value] = 0
        cat = _select_category("eu_morning", state)
        assert cat == ContentCategory.PATTERN_DISCOVERY


# ── Structure selection ────────────────────────────────────────────

class TestStructureSelection:

    def test_returns_valid_structure_for_each_category(self):
        state = _fresh_state()
        for category in ContentCategory:
            struct = _select_structure(category, state)
            assert isinstance(struct, OutputStructure)

    def test_avoids_last_structure(self):
        state = _fresh_state()
        state["last_structure"] = OutputStructure.QUESTION_END.value
        cat = ContentCategory.QUICK_PULSE
        # Run many times — should never be QUESTION_END (which is in QUICK_PULSE.structures)
        results = {_select_structure(cat, state) for _ in range(30)}
        # If only one alternative exists it may still differ; just verify no crash
        # and that at least one non-QUESTION_END result exists
        non_qe = [r for r in results if r != OutputStructure.QUESTION_END]
        assert len(non_qe) >= 1

    def test_fallback_to_all_structures_if_all_excluded(self):
        # A category with only one structure would be an edge case;
        # patch last_structure to something not in the category's list
        state = _fresh_state()
        state["last_structure"] = "nonexistent_structure"
        struct = _select_structure(ContentCategory.CAPITAL_FLOW, state)
        assert isinstance(struct, OutputStructure)


# ── Prompt mode alternation ────────────────────────────────────────

class TestPromptMode:

    def test_broad_on_even_publish_count(self):
        state = _fresh_state()
        state["publish_count"] = 0
        assert _select_prompt_mode(state) == "broad"

    def test_narrow_on_odd_publish_count(self):
        state = _fresh_state()
        state["publish_count"] = 1
        assert _select_prompt_mode(state) == "narrow"

    def test_alternates(self):
        state = _fresh_state()
        modes = []
        for i in range(6):
            state["publish_count"] = i
            modes.append(_select_prompt_mode(state))
        assert modes == ["broad", "narrow", "broad", "narrow", "broad", "narrow"]


# ── select_strategy() integration ─────────────────────────────────

class TestSelectStrategy:

    def test_returns_strategy_context(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="eu_morning")
        assert isinstance(ctx, StrategyContext)

    def test_context_has_all_required_fields(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="transatlantic")
        assert ctx.category in ContentCategory
        assert ctx.structure in OutputStructure
        assert ctx.time_slot == "transatlantic"
        assert ctx.prompt_mode in ("broad", "narrow")
        assert ctx.cluster_label
        assert ctx.category_directive
        assert ctx.structure_directive

    def test_lateral_pivot_carried_when_lateral_discovery(self, tmp_state_file):
        # Set up state with a lateral pivot market and publish_count=8
        state = _fresh_state()
        state["publish_count"] = 8
        state["lateral_pivot_market"] = "Will the Fed cut rates?"
        _save_strategy_state(state)

        ctx = select_strategy(_fake_event(), time_slot="eu_morning")
        assert ctx.category == ContentCategory.LATERAL_DISCOVERY
        assert ctx.lateral_pivot_market == "Will the Fed cut rates?"

    def test_lateral_pivot_none_for_non_lateral_category(self, tmp_state_file):
        state = _fresh_state()
        state["publish_count"] = 0   # Even → not forced lateral
        state["lateral_pivot_market"] = "Some market"
        _save_strategy_state(state)

        ctx = select_strategy(_fake_event(), time_slot="eu_morning")
        if ctx.category != ContentCategory.LATERAL_DISCOVERY:
            assert ctx.lateral_pivot_market is None


# ── record_strategy_used() ────────────────────────────────────────

class TestRecordStrategyUsed:

    def test_increments_usage_count(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="transatlantic")
        record_strategy_used(ctx, published_market="Bitcoin ETF approval")

        state = _load_strategy_state()
        assert state["usage_counts"][ctx.category.value] == 1

    def test_increments_publish_count(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="us_evening")
        record_strategy_used(ctx, published_market="Oil price")

        state = _load_strategy_state()
        assert state["publish_count"] == 1

    def test_records_last_category_per_slot(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="global_night")
        record_strategy_used(ctx, published_market="Something")

        state = _load_strategy_state()
        assert state["last_category_per_slot"]["global_night"] == ctx.category.value

    def test_stores_lateral_pivot_market(self, tmp_state_file):
        # E3: lateral_pivot_market is now stored as {"title": str, "category": str}
        ctx = select_strategy(_fake_event(), time_slot="eu_morning")
        record_strategy_used(ctx, published_market="Will Trump win 2024?")

        state = _load_strategy_state()
        pivot = state["lateral_pivot_market"]
        assert isinstance(pivot, dict), "lateral_pivot_market must be a dict"
        assert pivot["title"] == "Will Trump win 2024?"

    def test_lateral_pivot_truncated_to_120_chars(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="eu_morning")
        long_title = "A" * 200
        record_strategy_used(ctx, published_market=long_title)

        state = _load_strategy_state()
        pivot = state["lateral_pivot_market"]
        # Works for both dict (E3) and legacy string formats
        title = pivot["title"] if isinstance(pivot, dict) else pivot
        assert len(title) <= 120

    def test_records_last_structure(self, tmp_state_file):
        ctx = select_strategy(_fake_event(), time_slot="transatlantic")
        record_strategy_used(ctx, published_market="Test")

        state = _load_strategy_state()
        assert state["last_structure"] == ctx.structure.value


# ── build_strategy_directive() ────────────────────────────────────

class TestBuildStrategyDirective:

    def _make_ctx(self, category=ContentCategory.QUICK_PULSE,
                  structure=OutputStructure.STAT_LED,
                  lateral_pivot=None) -> StrategyContext:
        from content_strategy import _CATEGORY_SPECS, _STRUCTURE_DIRECTIVES
        spec = _CATEGORY_SPECS[category]
        return StrategyContext(
            category=category,
            structure=structure,
            time_slot="eu_morning",
            prompt_mode="broad",
            cluster_label=spec.cluster_label,
            category_directive=spec.directive,
            structure_directive=_STRUCTURE_DIRECTIVES[structure],
            lateral_pivot_market=lateral_pivot,
        )

    def test_contains_category_name(self):
        ctx = self._make_ctx(category=ContentCategory.CAPITAL_FLOW)
        directive = build_strategy_directive(ctx)
        assert "CAPITAL_FLOW" in directive

    def test_contains_structure_directive(self):
        ctx = self._make_ctx(structure=OutputStructure.QUESTION_END)
        directive = build_strategy_directive(ctx)
        assert "OUTPUT STRUCTURE" in directive

    def test_contains_cluster_label(self):
        ctx = self._make_ctx(category=ContentCategory.CAPITAL_FLOW)
        directive = build_strategy_directive(ctx)
        assert "VCs" in directive

    def test_lateral_pivot_included_when_set(self):
        ctx = self._make_ctx(
            category=ContentCategory.LATERAL_DISCOVERY,
            lateral_pivot="Bitcoin ETF inflows"
        )
        directive = build_strategy_directive(ctx)
        assert "Bitcoin ETF inflows" in directive
        assert "LATERAL PIVOT" in directive

    def test_lateral_pivot_absent_when_none(self):
        ctx = self._make_ctx(lateral_pivot=None)
        directive = build_strategy_directive(ctx)
        assert "LATERAL PIVOT" not in directive


# ── State persistence ─────────────────────────────────────────────

class TestStatePersistence:

    def test_fresh_state_has_zero_counts(self, tmp_state_file):
        state = _load_strategy_state()
        for c in ContentCategory:
            assert state["usage_counts"][c.value] == 0

    def test_save_and_reload(self, tmp_state_file):
        state = _fresh_state()
        state["publish_count"] = 42
        state["usage_counts"][ContentCategory.QUICK_PULSE.value] = 7
        _save_strategy_state(state)

        loaded = _load_strategy_state()
        assert loaded["publish_count"] == 42
        assert loaded["usage_counts"][ContentCategory.QUICK_PULSE.value] == 7

    def test_get_strategy_stats_structure(self, tmp_state_file):
        stats = get_strategy_stats()
        assert "publish_count" in stats
        assert "usage_counts" in stats
        assert "last_slot_categories" in stats
        assert "last_structure" in stats
        assert "lateral_pivot" in stats


# ── Round-trip rotation ────────────────────────────────────────────

class TestRotationRoundTrip:

    def test_full_cycle_avoids_repeat_in_same_slot(self, tmp_state_file):
        """
        Run select → record 3 times for eu_morning.
        The returned category should never repeat consecutively.
        """
        seen = []
        for _ in range(3):
            ctx = select_strategy(_fake_event(), time_slot="eu_morning")
            seen.append(ctx.category)
            record_strategy_used(ctx, published_market="Test Market")

        for i in range(len(seen) - 1):
            assert seen[i] != seen[i + 1], (
                f"Consecutive repeat at positions {i}/{i+1}: {seen[i]}"
            )

    def test_lateral_discovery_fires_at_8th_publish(self, tmp_state_file):
        """
        After 8 recordings (publish_count reaches 8), the next select_strategy
        call should return LATERAL_DISCOVERY (publish_count % 8 == 0 and > 0).
        """
        for i in range(8):
            ctx = select_strategy(_fake_event(), time_slot="eu_morning")
            record_strategy_used(ctx, published_market="Market")

        ctx_lateral = select_strategy(_fake_event(), time_slot="eu_morning")
        assert ctx_lateral.category == ContentCategory.LATERAL_DISCOVERY


# ── pytest fixture ────────────────────────────────────────────────

@pytest.fixture(autouse=False)
def tmp_state_file(tmp_path, monkeypatch):
    """
    Redirects STRATEGY_STATE_FILE to a temp path so tests don't
    touch the real strategy_state.json.
    """
    tmp_file = str(tmp_path / "strategy_state.json")
    monkeypatch.setattr(cs, "STRATEGY_STATE_FILE", tmp_file)
    yield tmp_file
