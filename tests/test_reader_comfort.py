"""reader_comfort_style — okuyucu dostu kısaltma/em-dash düzeltmesi."""
import pytest

import config as cfg
from reader_comfort_style import apply_reader_comfort


@pytest.fixture
def comfort_on(monkeypatch):
    monkeypatch.setattr(cfg, "READER_COMFORT_ENABLED", True)


def test_em_dash_preserved(comfort_on):
    # Em dash is intentionally KEPT: editorial engine builds "Hook — Title — Context"
    # sentences with em dashes. Converting to commas turns them into fragment lists.
    t = apply_reader_comfort("Price moved — now at 50%.")
    assert "\u2014" in t, "Em dash must be preserved (editorial sentence structure)"
    assert "50%" in t


def test_pp_expanded(comfort_on):
    t = apply_reader_comfort("Moved 28pp in one session.")
    assert "28pp" not in t.lower()
    assert "28 percentage points" in t


def test_multiplier_expanded(comfort_on):
    t = apply_reader_comfort("Volume ran 5.8x avg.")
    assert "5.8x" not in t.lower()
    assert "5.8 times the average" in t


def test_24h_hyphenated(comfort_on):
    t = apply_reader_comfort("$400k in 24h volume.")
    assert "24h" not in t
    assert "24-hour" in t


def test_disabled_returns_unchanged(monkeypatch):
    monkeypatch.setattr(cfg, "READER_COMFORT_ENABLED", False)
    raw = "X — 12pp and 3x avg in 24h."
    assert apply_reader_comfort(raw) == raw
