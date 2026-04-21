"""
editorial_sparse_mode.py — Thin input / weak signal → less editorial specificity.
"""

from __future__ import annotations

from typing import Any


def sparse_input_signals(state: Any) -> dict[str, Any]:
    q = (getattr(state, "market_question", "") or "").strip()
    ladder = getattr(state, "ladder", None) or []
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    ch = getattr(state, "subject_change_pp", None)
    return {
        "short_title": len(q) < 12,
        "no_ladder": len(ladder) < 2,
        "low_volume": vol > 0 and vol < 3_000,
        "no_move": ch is None or abs(ch) < 0.5,
    }


def should_use_sparse_mode(state: Any) -> bool:
    s = sparse_input_signals(state)
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    if vol >= 40_000:
        return False
    hits = sum(1 for v in s.values() if v)
    return hits >= 3


def should_suppress_headline(state: Any, body_text: str) -> bool:
    """Weak body or sparse context → headline can imbalance the pair."""
    if should_use_sparse_mode(state):
        return True
    if len((body_text or "").split()) < 14:
        return True
    return False


def should_suppress_reply(state: Any, main_body: str, reply_candidate: str) -> bool:
    """Optional: skip thread reply when continuation adds little."""
    if should_use_sparse_mode(state) and len((main_body or "").split()) < 10:
        return True
    if len((reply_candidate or "").split()) < 8:
        return True
    return False


def should_suppress_reply_event(event: dict[str, Any], main_body: str, reply_candidate: str) -> bool:
    """Sparse pipeline context: thin volume + thin main body → skip weak reply."""
    vol = float(event.get("volume24h") or 0)
    if vol < 2_500 and len((main_body or "").split()) < 11:
        return True
    if len((reply_candidate or "").split()) < 7:
        return True
    return False
