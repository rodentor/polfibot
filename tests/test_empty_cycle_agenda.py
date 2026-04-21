"""empty_cycle_agenda — seçim ve gündem eşleşmesi."""

import time

import config as cfg
from empty_cycle_agenda import (
    agenda_topic_match,
    agenda_relevance_score,
    empty_cycle_agenda_cooldown_ok,
    select_empty_cycle_agenda_candidate,
)


def test_agenda_topic_match_trend():
    ev = {"market": "Will Trump announce tariffs before July?", "description": "", "category": "politics"}
    assert agenda_topic_match(ev, []) is True  # narrative: trump / tariff
    assert agenda_topic_match(ev, ["Trump"]) is True  # trend listesi (token örtüşmesi)


def test_agenda_topic_match_narrative_keyword():
    ev = {"market": "Will Congress vote on tariffs this week?", "description": ""}
    assert agenda_topic_match(ev, []) is True


def test_agenda_topic_match_sports_allowlist():
    ev = {
        "market": "NFL Super Bowl 2026 winner",
        "description": "",
        "category": "sports",
    }
    assert agenda_topic_match(ev, []) is True


def test_select_candidate_respects_min_nw():
    posted = set()
    j_state = {}
    ev = {
        "type": "MARKET_PULSE",
        "category": "politics",
        "market": "Will Congress vote on tariffs this week?",
        "description": "",
        "volume24h": 50_000,
        "nw_score": 8.0,
        "score": 10.0,
        "id": "m1",
        "raw_data": {"id": "m1"},
        "_poly_native": {"title_quality": 0.5, "move_type": "shift"},
    }

    def mid(e):
        return f"{e['id']}_x"

    assert select_empty_cycle_agenda_candidate(
        [ev],
        posted_ids=posted,
        make_event_id=mid,
        j_state=j_state,
        trending_keywords=[],
    ) is None

    ev["nw_score"] = 22.0
    r = select_empty_cycle_agenda_candidate(
        [ev],
        posted_ids=posted,
        make_event_id=mid,
        j_state=j_state,
        trending_keywords=[],
    )
    assert r is not None


def test_agenda_relevance_score_boosts_trend():
    ev = {
        "market": "Trump tariffs China before July?",
        "description": "",
        "category": "politics",
        "nw_score": 30.0,
        "score": 40.0,
    }
    s0 = agenda_relevance_score(ev, [])
    s1 = agenda_relevance_score(ev, ["Trump", "China"])
    assert s1 > s0


def test_cooldown_blocks(monkeypatch):
    monkeypatch.setattr(cfg, "GUARANTEED_CYCLE_ALWAYS", False)
    monkeypatch.setattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_HOURS_BETWEEN", 3.0)
    j_state = {"_last_empty_cycle_agenda_ts": time.time()}
    assert empty_cycle_agenda_cooldown_ok(j_state) is False
    j_state = {"_last_empty_cycle_agenda_ts": time.time() - 4 * 3600}
    assert empty_cycle_agenda_cooldown_ok(j_state) is True
