"""Insertion guardrail — budgets, feed share, displacement helpers."""

import time

import insertion_guardrail_layer as igl


def test_hourly_and_rolling_budget_block():
    now = 1_000_000.0
    st = {
        "insertion_ts_window": [
            now - 100,
            now - 200,
            now - 300,
            now - 400,
        ],
    }
    r = igl.check_insertion_hard_budgets(st, now)
    assert r["allowed"] is False
    assert r["blocked_reason"] == "hourly_budget"

    # >1h apart so hourly passes; four within 6h → rolling cap (3)
    st2 = {
        "insertion_ts_window": [now - 4000 - 3600 * i for i in range(4)],
    }
    r2 = igl.check_insertion_hard_budgets(st2, now)
    assert r2["allowed"] is False
    assert r2["blocked_reason"] == "rolling_budget"


def test_feed_share_blocks_at_two_in_ten():
    now = time.time()
    st = {
        "feed_share_window": [{"ts": now - i, "insertion": i % 2 == 0} for i in range(10)],
    }
    for i, x in enumerate(st["feed_share_window"]):
        x["insertion"] = i < 2
    r = igl.check_insertion_hard_budgets(st, now)
    assert r["allowed"] is False
    assert r["blocked_reason"] == "share_budget"


def test_displacement_blocks_when_pulse_beats_boosted():
    pulse = {
        "type": "MARKET_PULSE",
        "score": 100.0,
        "story_id": "a",
        "id": "p1",
    }
    ins = {
        "type": "MARKET_PULSE",
        "score": 50.0,
        "story_id": "b",
        "id": "p2",
    }
    unposted = [pulse, ins]
    blocked, d = igl.displacement_blocks_insertion(unposted, ins, 50.0, 1.02)
    assert blocked is True
    assert d["best_pulse_candidate_score"] == 100.0


def test_record_publish_updates_rings():
    js = {}
    igl.record_publish_for_insertion_eval(js, insertion=False, now_ts=10.0)
    igl.record_publish_for_insertion_eval(js, insertion=True, now_ts=11.0)
    st = js["_editorial_insertion"]
    assert st["insertion_ring_last50"][-1] == 1
    assert st["dominant_ring_last50"][-1] == 0
