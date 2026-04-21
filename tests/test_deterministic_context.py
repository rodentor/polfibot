"""Unit tests for deterministic_context layer (additive states only)."""

import config as cfg
from deterministic_context import (
    STATE_ABSORPTION_FORMING,
    STATE_MOMENTUM_FADING,
    STATE_PRESSURE_BUILDING,
    STATE_RANGE_COMPRESSION,
    STATE_STABILIZATION,
    build_deterministic_context,
)


def test_disabled_returns_none(monkeypatch):
    monkeypatch.setattr(cfg, "DETERMINISTIC_CONTEXT_ENABLED", False)
    out = build_deterministic_context(
        {"type": "MARKET_SHOCK", "change": 0.1, "volume24h": 100_000}
    )
    assert out is None


def test_market_shock_pressure():
    out = build_deterministic_context(
        {
            "type": "MARKET_SHOCK",
            "change": 0.14,
            "volume24h": 80_000,
        }
    )
    assert out is not None
    assert out["schema_version"] == cfg.DETERMINISTIC_CONTEXT_SCHEMA_VERSION
    assert STATE_PRESSURE_BUILDING in out["states"]
    assert "summary_line" in out and out["summary_line"]


def test_market_shock_momentum_fading():
    out = build_deterministic_context(
        {
            "type": "MARKET_SHOCK",
            "change": -0.16,
            "volume24h": 30_000,
        }
    )
    assert out is not None
    assert out["states"] == [STATE_MOMENTUM_FADING]


def test_volume_surge_pressure():
    out = build_deterministic_context(
        {
            "type": "VOLUME_SURGE",
            "surge_ratio": 5.5,
            "volume24h": 120_000,
        }
    )
    assert out is not None
    assert STATE_PRESSURE_BUILDING in out["states"]


def test_momentum_shift_fading():
    out = build_deterministic_context(
        {
            "type": "MOMENTUM_SHIFT",
            "cumulative_change": 0.04,
            "consecutive_moves": 3,
        }
    )
    assert out is not None
    assert out["states"] == [STATE_MOMENTUM_FADING]


def test_unknown_type():
    out = build_deterministic_context({"type": "WHALE_ALERT", "change": 0.1})
    assert out is None
