"""
analytics_fetcher.py — Polymarket Analytics (Falcon API) client.

Base URL : https://api.polymarketanalytics.com
Auth     : Authorization: Bearer {POLYMARKET_ANALYTICS_API_KEY}
Method   : POST, Content-Type: application/json

Endpoints:
  /v2/traders/stats    — Historical trader performance (PnL, ROI, win rate, drawdown)
  /v2/markets/retrieve — Analytics-enriched market data with filtering
  /v2/cross/compare    — Polymarket vs Kalshi price / volume comparison

Design principles:
  - All functions return None on any error (never raise) — pipeline must never stop on analytics failure.
  - Logs WARNING on HTTP errors, DEBUG on missing key / empty response.
  - Thread-safe: no global mutable state; each call is stateless.
"""

from __future__ import annotations

import os
import time

import requests

import config as cfg
from logger_config import bot_logger

# ──────────────────────────────────────────────────────────────────────────────
# Constants
# ──────────────────────────────────────────────────────────────────────────────

_BASE    = getattr(cfg, "ANALYTICS_API_URL", "https://api.polymarketanalytics.com")
_TIMEOUT = 12   # seconds — fast enough for inline enrichment
_ENV_KEY = getattr(cfg, "ANALYTICS_API_KEY_ENV", "POLYMARKET_ANALYTICS_API_KEY")


# ──────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────────────────────

def _headers() -> dict | None:
    """Returns request headers with Bearer token, or None if key not configured."""
    key = os.getenv(_ENV_KEY, "").strip()
    if not key:
        bot_logger.debug("[Analytics] %s not set — Falcon API calls skipped.", _ENV_KEY)
        return None
    return {
        "Authorization": f"Bearer {key}",
        "Content-Type":  "application/json",
    }


def _post(endpoint: str, payload: dict) -> dict | list | None:
    """Generic POST helper. Returns parsed JSON body or None on any failure."""
    hdrs = _headers()
    if hdrs is None:
        return None
    url = f"{_BASE}/{endpoint.lstrip('/')}"
    try:
        resp = requests.post(url, json=payload, headers=hdrs, timeout=_TIMEOUT)
        if resp.status_code == 200:
            return resp.json()
        bot_logger.warning(
            "[Analytics] POST %s → HTTP %d: %s",
            endpoint, resp.status_code, resp.text[:200],
        )
        return None
    except requests.exceptions.Timeout:
        bot_logger.warning("[Analytics] POST %s timeout (>%ds)", endpoint, _TIMEOUT)
        return None
    except Exception as exc:
        bot_logger.warning("[Analytics] POST %s error: %s", endpoint, exc)
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────────────────────

def is_configured() -> bool:
    """True when POLYMARKET_ANALYTICS_API_KEY is set in environment."""
    return bool(os.getenv(_ENV_KEY, "").strip())


def fetch_trader_stats(wallet: str, timeframe: str | None = None) -> dict | None:
    """
    Fetch historical performance metrics for a wallet address.

    Args:
        wallet   : Ethereum/Polygon proxy address (0x...)
        timeframe: Lookback window, e.g. "90d", "30d", "all".
                   Defaults to cfg.ANALYTICS_WHALE_TIMEFRAME ("90d").

    Returns dict with keys (values may be absent depending on API version):
        total_pnl      (float)  — net profit/loss in USD
        roi            (float)  — return on investment, e.g. 0.42 = 42%
        win_rate       (float)  — fraction of winning trades, e.g. 0.67 = 67%
        max_drawdown   (float)  — maximum historical drawdown
        total_trades   (int)    — all-time trade count
        active_positions (int)  — currently open positions
    """
    if not wallet:
        return None
    tf = timeframe or getattr(cfg, "ANALYTICS_WHALE_TIMEFRAME", "90d")
    data = _post("/v2/traders/stats", {"wallet": wallet, "timeframe": tf})
    if not isinstance(data, dict):
        return None
    return data


def fetch_market_analytics(slug: str = "", min_volume: float = 0.0) -> dict | list | None:
    """
    Retrieve analytics-enriched market data.

    Args:
        slug       : Market slug for targeted lookup (optional).
        min_volume : Minimum 24h volume filter in USD (optional).

    Returns a dict or list depending on API response format.
    """
    payload: dict = {}
    if slug:
        payload["slug"] = slug
    if min_volume > 0:
        payload["min_volume"] = min_volume
    return _post("/v2/markets/retrieve", payload)


# ──────────────────────────────────────────────────────────────────────────────
# Convenience: whale trader credibility summary
# ──────────────────────────────────────────────────────────────────────────────

def whale_credibility(wallet: str) -> dict:
    """
    Returns a lightweight credibility summary for a whale wallet.
    Always returns a dict (empty if API unavailable or wallet missing).

    Keys:
        is_smart_money  (bool)   — True when ROI >= threshold AND win_rate >= threshold
        roi_pct         (str)    — human-readable ROI, e.g. "42%"
        winrate_pct     (str)    — human-readable win rate, e.g. "67%"
        pnl_str         (str)    — human-readable PnL, e.g. "$2.3M" or "$150k"
        raw             (dict)   — full API response for downstream use
    """
    empty: dict = {
        "is_smart_money": False, "roi_pct": "", "winrate_pct": "", "pnl_str": "", "raw": {},
    }
    if not wallet:
        return empty

    stats = fetch_trader_stats(wallet)
    if not stats:
        return empty

    roi        = float(stats.get("roi",        stats.get("return_on_investment", 0)) or 0)
    win_rate   = float(stats.get("win_rate",   stats.get("winrate", 0)) or 0)
    total_pnl  = float(stats.get("total_pnl",  stats.get("pnl", 0)) or 0)

    min_roi    = float(getattr(cfg, "ANALYTICS_SMART_MONEY_MIN_ROI",   0.20))
    min_wr     = float(getattr(cfg, "ANALYTICS_SMART_MONEY_MIN_WINRATE", 0.55))
    is_smart   = roi >= min_roi and win_rate >= min_wr

    def _pct(v: float) -> str:
        return f"{round(v * 100)}%" if 0 < abs(v) <= 10 else ""

    def _money(v: float) -> str:
        if abs(v) >= 1_000_000:
            return f"${abs(v) / 1_000_000:.1f}M"
        if abs(v) >= 1_000:
            return f"${int(round(abs(v) / 1000))}k"
        return ""

    return {
        "is_smart_money": is_smart,
        "roi_pct":        _pct(roi),
        "winrate_pct":    _pct(win_rate),
        "pnl_str":        _money(total_pnl),
        "raw":            stats,
    }
