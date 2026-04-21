"""Live sports continuity — domain routing, line-centric prose, guards."""

import continuity_editorial_layer as cel
import live_sports_continuity as lsc
from continuity_editorial_character import (
    evaluate_continuity_character,
    evaluate_live_sports_continuity,
)


def _eligible_ev(**kwargs):
    base = {
        "type": "MARKET_PULSE",
        "market": "O/U 9.5 — Game total",
        "continuity_eligible": True,
        "continuity_coverage": {"eligible": True},
        "continuity_state": "slow_developing",
        "change": 0.02,
        "volume24h": 50_000.0,
        "coverage_state": "developing",
        "coverage_engine": {"confidence": 0.2, "boost": 1.0},
        "story_id": "s1",
        "id": "m1",
        "category": "sports",
        "_poly_native": {"volume_delta": 5000.0, "time_to_resolution_h": 2.0},
    }
    base.update(kwargs)
    return base


def test_live_sports_detection_requires_category_and_window():
    assert not lsc.is_live_sports_continuity_context(
        _eligible_ev(category="politics", is_live=True)
    )
    assert not lsc.is_live_sports_continuity_context(
        _eligible_ev(category="sports", hours_left=10.0)
    )
    assert lsc.is_live_sports_continuity_context(
        _eligible_ev(category="sports", hours_left=2.0)
    )
    assert lsc.is_live_sports_continuity_context(
        _eligible_ev(category="sports", is_live=True, hours_left=None)
    )


def test_pre_game_sports_uses_generic_continuity():
    ev = _eligible_ev(category="sports", hours_left=48.0, change=0.02)
    assert not lsc.is_live_sports_continuity_context(ev)
    assert cel._classify_archetype(ev) == cel.ARCHETYPE_SILENT_DRIFT


def test_live_swing_played_out_archetype():
    ev = _eligible_ev(is_live=True, curr_price=0.91, new_price=0.91, change=0.01)
    assert lsc.classify_live_sports_archetype(ev) == lsc.LIVE_SWING_PLAYED_OUT


def test_live_total_holding_routes_total_kind():
    ev = _eligible_ev(
        is_live=True,
        market="Total points O/U 48.5",
        curr_price=0.45,
        change=0.02,
    )
    assert lsc.live_sports_line_kind(ev) == "total"
    assert lsc.classify_live_sports_archetype(ev) == lsc.LIVE_TOTAL_HOLDING


def test_live_total_templates_are_line_centric():
    pool = lsc.live_sports_template_pool(lsc.LIVE_TOTAL_HOLDING, "total")
    assert pool
    joined = " ".join(pool).lower()
    assert "total" in joined or "over" in joined or "number" in joined
    assert "mid-0s" not in joined
    assert "opening range" not in joined


def test_live_moneyline_one_sided_language_safe():
    pool = lsc.live_sports_template_pool(lsc.LIVE_SWING_PLAYED_OUT, "moneyline")
    assert pool
    s = pool[0]
    assert evaluate_continuity_character(s).ok
    assert evaluate_live_sports_continuity(s).ok
    low = s.lower()
    assert "likely" not in low
    assert "market believes" not in low


def test_listing_and_band_language_rejected_for_live():
    bad_samples = [
        "There is already enough activity to sketch an opening range, even if pricing is still settling.",
        "Pricing sits in the mid-0s territory after the move.",
        "The market is in the low-10s band here.",
        "Real Madrid vs Bayern — More Markets listing is taking shape.",
    ]
    for b in bad_samples:
        assert not evaluate_live_sports_continuity(b).ok, b


def test_mid_0s_low_10s_carryover_rejected():
    assert not evaluate_live_sports_continuity("The read is mid-0s here.").ok
    assert not evaluate_live_sports_continuity("The read is low-10s here.").ok


def test_toward_100_percent_rejected():
    assert not evaluate_live_sports_continuity("Pricing is toward 100% on the side.").ok


def test_probability_pp_stack_rejected():
    assert not evaluate_live_sports_continuity(
        "The side is at 76% after 12pp of movement."
    ).ok


def test_all_live_template_strings_pass_combined_guard():
    for arch, s in lsc.all_live_template_strings():
        assert cel._semantic_safe(s, live_sports=True), f"{arch}: {s[:80]}"


def test_live_sports_sentence_single_calms():
    import re

    ev = _eligible_ev(is_live=True, curr_price=0.5, change=0.04)
    cel.attach_continuity_editorial_metadata(ev)
    s = ev.get("continuity_editorial_sentence")
    assert s
    assert not re.search(r"\.\s+[A-Z]", s)
    assert evaluate_continuity_character(s).ok
    assert evaluate_live_sports_continuity(s).ok
    log = ev.get("continuity_editorial_log") or {}
    assert log.get("live_sports_continuity") is True
    assert log.get("live_sports_line_kind")


def test_generic_non_sports_unchanged():
    ev = {
        "type": "MARKET_PULSE",
        "market": "Fed policy path 2025",
        "continuity_eligible": True,
        "continuity_coverage": {"eligible": True},
        "continuity_state": "slow_developing",
        "change": 0.02,
        "volume24h": 50_000.0,
        "coverage_state": "developing",
        "coverage_engine": {"confidence": 0.2, "boost": 1.0},
        "story_id": "s2",
        "id": "m2",
        "category": "politics",
        "_poly_native": {"volume_delta": 5000.0, "time_to_resolution_h": 500.0},
    }
    arch = cel._classify_archetype(ev)
    assert arch in cel._GENERIC_ARCHETYPES
    assert arch not in lsc.LIVE_SPORTS_ARCHETYPES


def test_fluency_skips_mechanical_for_live_sports_flag():
    import editorial_fluency_layer as fl

    raw = "The market is toward 98% on the close."
    r0 = fl.apply_controlled_fluency(raw, [], seed=1, live_sports=False)
    r1 = fl.apply_controlled_fluency(raw, [], seed=1, live_sports=True)
    assert r1.text.strip() == raw.strip()
    assert r0.applied is True
    assert "has moved toward" in r0.text.lower()
