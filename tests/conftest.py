"""
pytest configuration — shared fixtures for all polfiBOT tests.
All tests run without hitting external APIs.
"""
import sys
import os
import json
import pytest

# Ensure the project root is importable regardless of where pytest is invoked
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Sample event data used across multiple test modules ─────────────
SAMPLE_MARKET_SHOCK = {
    "id": "test-001",
    "type": "MARKET_SHOCK",
    "market": "Will the Federal Reserve cut rates in June 2026?",
    "entity_name": "Federal Reserve",
    "leading_outcome": "Yes",
    "curr_price": 0.67,
    "new_price": 0.67,
    "old_price": 0.54,
    "change": 0.13,
    "volume24h": 284_000,
    "total_volume": 4_200_000,
    "hours_left": 58,
    "market_type": "BINARY",
    "category": "finance",
    "url": "https://polymarket.com/event/fed-rate-cut-june-2026",
    "surge_ratio": 2.8,
    "archetype_data": {},
}

SAMPLE_WHALE = {
    **SAMPLE_MARKET_SHOCK,
    "id": "test-002",
    "type": "WHALE_ALERT",
    "whale_amount": 45_000,
    "whale_outcome": "Yes",
    "whale_side": "buy",
}

SAMPLE_EXPIRING = {
    **SAMPLE_MARKET_SHOCK,
    "id": "test-003",
    "type": "EXPIRING_SOON",
    "hours_left": 5,
}

SAMPLE_MARKET_PULSE = {
    **SAMPLE_MARKET_SHOCK,
    "id": "test-004",
    "type": "MARKET_PULSE",
}


@pytest.fixture
def market_shock():
    return dict(SAMPLE_MARKET_SHOCK)


@pytest.fixture
def whale_event():
    return dict(SAMPLE_WHALE)


@pytest.fixture
def expiring_event():
    return dict(SAMPLE_EXPIRING)


@pytest.fixture
def market_pulse():
    return dict(SAMPLE_MARKET_PULSE)


@pytest.fixture
def fixture_file(tmp_path):
    """Write sample_market.json to a temp dir and return the path."""
    p = tmp_path / "sample_market.json"
    p.write_text(json.dumps(SAMPLE_MARKET_SHOCK))
    return str(p)


@pytest.fixture(autouse=True)
def _reader_comfort_off_for_tests(monkeypatch):
    """Golden/template testleri ham şablon token'larına göre; üretimde READER_COMFORT açık."""
    import config as cfg

    monkeypatch.setattr(cfg, "READER_COMFORT_ENABLED", False)
