"""Continuity editorial layer — calm prose, archetypes, semantic safety."""

import continuity_editorial_layer as cel


def _eligible_ev(**kwargs):
    base = {
        "type": "MARKET_PULSE",
        "market": "Fed policy path 2025",
        "continuity_eligible": True,
        "continuity_coverage": {"eligible": True},
        "continuity_state": "slow_developing",
        "change": 0.02,
        "volume24h": 50_000.0,
        "coverage_state": "developing",
        "coverage_engine": {"confidence": 0.2, "boost": 1.0},
        "story_id": "s1",
        "id": "m1",
        "_poly_native": {"volume_delta": 5000.0, "time_to_resolution_h": 500.0},
        "_tier_a_selective_ok": True,
        "_editorial_root_status": {"overall": "ok"},
    }
    base.update(kwargs)
    return base


def test_returns_none_without_scoring_continuity():
    ev = _eligible_ev()
    ev["continuity_coverage"] = {"eligible": False}
    assert cel.build_continuity_editorial_sentence(ev) is None


def test_returns_none_when_dominant_strong():
    ev = _eligible_ev(
        coverage_state="leader",
        coverage_engine={"confidence": 0.5, "boost": 1.03},
    )
    assert cel.build_continuity_editorial_sentence(ev) is None


def test_returns_none_on_spike_move():
    ev = _eligible_ev(change=0.22)
    assert cel.build_continuity_editorial_sentence(ev) is None


def test_sentence_calm_and_safe():
    ev = _eligible_ev()
    s = cel.build_continuity_editorial_sentence(ev)
    assert s
    assert s.endswith(".")
    assert cel._semantic_safe(s)
    low = s.lower()
    assert "expected" not in low
    assert "market believes" not in low


def test_archetype_mapping_from_continuity_state():
    ev = _eligible_ev(continuity_state="state_update")
    assert cel._classify_archetype(ev) == cel.ARCHETYPE_STRUCTURE_INTACT


def test_attach_metadata():
    ev = _eligible_ev()
    cel.attach_continuity_editorial_metadata(ev)
    assert ev.get("continuity_editorial_archetype")
    log = ev.get("continuity_editorial_log") or {}
    assert log.get("eligible") is True


def test_generate_news_cast_uses_continuity_prose():
    from ai_rewriter import generate_news_cast

    ev = _eligible_ev()
    cel.attach_continuity_editorial_metadata(ev)
    assert ev.get("continuity_editorial_sentence")
    out = generate_news_cast(ev, editorial_context={})
    assert ev["continuity_editorial_sentence"][:40] in out or out.startswith(
        ev["continuity_editorial_sentence"][:20]
    )


def test_all_template_strings_pass_semantic_guard():
    for arch, pool in cel._TEMPLATES.items():
        for s in pool:
            assert cel._semantic_safe(s), f"{arch}: {s[:80]!r}"
