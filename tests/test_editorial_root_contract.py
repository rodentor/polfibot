"""Sözleşme: EditorialRoot gizli değişken yok, kısmi bozulma, geçerli decision_log."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_root_layers as erl


def _minimal_event(**kwargs):
    base = {
        "id": "m1",
        "type": "MARKET_SHOCK",
        "category": "politics",
        "market": "Test market title for contract",
        "volume24h": 200_000.0,
        "change": 0.06,
        "curr_price": 0.52,
        "prev_price": 0.46,
        "prev_vol24": 180_000.0,
        "score": 100.0,
        "raw_data": {"endDate": "2026-12-31T00:00:00Z"},
    }
    base.update(kwargs)
    return base


def test_single_event_no_nameerror():
    state = {"clusters": {}, "story_last_publish_ts": {}}
    ev = _minimal_event()
    erl.apply_root_editorial_layers([ev], state, {}, {})
    assert "decision_log" in ev
    assert ev["decision_log"]["base_score"] == 100.0
    assert "_editorial_root_status" in ev
    assert ev["_editorial_root_status"]["overall"] in ("ok", "partial", "degraded")


def test_empty_title_still_valid_log():
    state = {"clusters": {}, "story_last_publish_ts": {}}
    ev = _minimal_event(market="")
    erl.apply_root_editorial_layers([ev], state, {}, {})
    assert ev["decision_log"]["final_score"] is not None
    assert "poly_mult" in ev["decision_log"]


def test_missing_optional_fields():
    state = {"clusters": {}, "story_last_publish_ts": {}}
    ev = {
        "id": "x",
        "type": "MARKET_SHOCK",
        "category": "politics",
        "market": "Enough words here for title quality path",
        "volume24h": 100_000,
        "change": 0.05,
        "score": 50.0,
    }
    erl.apply_root_editorial_layers([ev], state, {}, {})
    assert ev.get("move_quality") in ("strong", "thin", "uncertain")


def test_get_event_title_canonical():
    assert erl.get_event_title({"market": "A"}) == "A"
    assert erl.get_event_title({"title": "B", "market": ""}) == "B"


def test_batch_titles_explicit():
    evs = [{"market": "one"}, {"market": "two"}]
    assert erl.get_batch_titles(evs) == ["one", "two"]


def test_no_ambient_titles_identifier_in_module():
    import ast
    import inspect

    src = inspect.getsource(erl)
    tree = ast.parse(src)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            names.add(node.id)
    assert "titles" not in names, "free variable `titles` must not appear as Load"


def test_decision_log_has_required_keys():
    state = {"clusters": {}, "story_last_publish_ts": {}}
    ev = _minimal_event()
    erl.apply_root_editorial_layers([ev], state, {}, {})
    dl = ev["decision_log"]
    for k in (
        "base_score",
        "coverage_weight",
        "authority_weight",
        "noise_penalty",
        "poly_mult",
        "component_fallback_flags",
        "failed_components",
        "final_score",
    ):
        assert k in dl


def test_archive_serializable_keys():
    state = {"clusters": {}, "story_last_publish_ts": {}}
    ev = _minimal_event()
    erl.apply_root_editorial_layers([ev], state, {}, {})
    import json

    json.dumps(ev["decision_log"], default=str)
    json.dumps(ev.get("_editorial_root_status") or {}, default=str)
    json.dumps(ev.get("_editorial_root_health") or {}, default=str)
