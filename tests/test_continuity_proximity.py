"""Continuity seçiminde proximity / pulse hacim ön filtreleri."""

import time

from continuity_publish_lane import _market_proximity_blocks, _pulse_volume_publishable


def test_proximity_blocks_tier_a_within_window():
    now = time.time()
    ev = {
        "type": "WHALE_ALERT",
        "id": "m123",
        "raw_data": {"id": "m123"},
    }
    j_state = {"market_pub:m123": now - 30 * 60}
    assert _market_proximity_blocks(ev, j_state, now) is True


def test_proximity_allows_after_window():
    now = time.time()
    ev = {
        "type": "WHALE_ALERT",
        "id": "m123",
        "raw_data": {"id": "m123"},
    }
    j_state = {"market_pub:m123": now - 130 * 60}
    assert _market_proximity_blocks(ev, j_state, now) is False


def test_pulse_volume_publishable_market_pulse():
    assert _pulse_volume_publishable({"type": "MARKET_PULSE", "volume24h": 42_000}) is False
    assert _pulse_volume_publishable({"type": "MARKET_PULSE", "volume24h": 70_000}) is True
    assert _pulse_volume_publishable({"type": "WHALE_ALERT", "volume24h": 5_000}) is True
