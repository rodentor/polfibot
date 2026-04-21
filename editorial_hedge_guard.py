"""
editorial_hedge_guard.py — Hedge density detection (tone only, no semantic widening).
"""

from __future__ import annotations

import re
from typing import Any

# Multi-word and single hedge tokens (over-soft when stacked)
_HEDGE_PATTERNS = [
    r"\bappears?\s+to\b",
    r"\bseems?\s+to\b",
    r"\blooks?\s+to\b",
    r"\blooks?\s+like\b",
    r"\bmay\s+be\s+starting\s+to\b",
    r"\bstill\s+appears?\s+to\b",
    r"\bbeginning\s+to\b",
    r"\bstarting\s+to\b",
    r"\bstarting\s+to\s+appear\b",
]
_HEDGE_COMPILED = [re.compile(p, re.I) for p in _HEDGE_PATTERNS]

_FIRM_MARKERS = re.compile(
    r"\b(?:is settling|is finding|is taking shape|is moving into|remains|holds|sits near)\b",
    re.I,
)


def hedge_phrase_count(text: str) -> int:
    t = text or ""
    n = 0
    for c in _HEDGE_COMPILED:
        n += len(c.findall(t))
    return n


def hedge_cluster_count(text: str) -> int:
    """Sentences with 2+ hedge hits."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]
    if not sents:
        sents = [(text or "").strip()]
    clusters = 0
    for s in sents:
        hc = 0
        for c in _HEDGE_COMPILED:
            hc += len(c.findall(s))
        if hc >= 2:
            clusters += 1
    return clusters


def hedge_density_score(text: str) -> float:
    """Higher = softer / more hesitant."""
    return hedge_phrase_count(text) + 1.6 * hedge_cluster_count(text)


def hedge_density_penalty(text: str) -> float:
    hd = hedge_density_score(text)
    return min(2.4, max(0.0, (hd - 1.2) * 0.45))


def extreme_hedge_stacking(text: str) -> bool:
    """Hard reject: one sentence buried in hedges."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]
    if not sents:
        sents = [(text or "").strip()]
    for s in sents:
        hc = hedge_phrase_count(s)
        if hc >= 4:
            return True
        if hc >= 3:
            return True
    if hedge_phrase_count(text) >= 6:
        return True
    return False


def firm_but_safe_language_bonus(text: str) -> float:
    """Prefer direct 'is / remains / sits' without stacked hedges."""
    t = text or ""
    if not t.strip():
        return 0.0
    h = hedge_phrase_count(t)
    if h == 0 and _FIRM_MARKERS.search(t):
        return 0.42
    if h <= 1 and _FIRM_MARKERS.search(t) and hedge_cluster_count(t) == 0:
        return 0.28
    return 0.0


def apply_hedge_tightening(text: str) -> str:
    """
    Deterministic surface tightening — does not change stated facts or probabilities.
    Only removes redundant softeners where a firmer copula is safe.
    """
    if not text:
        return text
    t = text
    repl = [
        (r"\bappears to be finding\b", "is finding"),
        (r"\bseems to be settling\b", "is settling"),
        (r"\blooks to be building\b", "is building"),
        (r"\bstarting to appear to form\b", "is beginning to form"),
        (r"\bappears to be starting to\b", "is beginning to"),
    ]
    for pat, sub in repl:
        t = re.sub(pat, sub, t, flags=re.I)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t
