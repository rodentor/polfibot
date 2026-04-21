"""
editorial_numeric_guard.py — Numeric density analysis (presentation-only, no fact changes).

Penalties and severe-compression flags inform scoring and waterfall rejection.
"""

from __future__ import annotations

import re
from typing import Any

_RE_EXACT_PCT = re.compile(r"\b\d{1,3}\s*%")
_RE_SOFT_PCT = re.compile(
    r"\b(?:around|near|toward|about)\s+\d{1,3}\s*%",
    re.I,
)
_RE_DOLLAR_K = re.compile(r"\$[\d.,]+[kKmM]|\$\d{1,4}\b")
_RE_X_AVG = re.compile(r"\b\d+\.?\d*x\b", re.I)
_RE_24H = re.compile(r"\b24\s*h(?:our)?\b", re.I)
_RE_POINTS = re.compile(r"\b\d+\.?\d*\s*(?:pp|points)\b", re.I)


def exact_percent_count(text: str) -> int:
    return len(_RE_EXACT_PCT.findall(text or ""))


def soft_percent_phrase_count(text: str) -> int:
    return len(_RE_SOFT_PCT.findall(text or ""))


def dollar_notional_hits(text: str) -> int:
    return len(_RE_DOLLAR_K.findall(text or ""))


def x_multiple_count(text: str) -> int:
    return len(_RE_X_AVG.findall(text or ""))


def numeric_cluster_count(text: str) -> int:
    """Rough count of distinct numeric anchors (% , $ , x-multiple , pp)."""
    t = text or ""
    n = 0
    n += len(_RE_EXACT_PCT.findall(t))
    n += len(_RE_DOLLAR_K.findall(t))
    n += len(_RE_X_AVG.findall(t))
    n += len(_RE_POINTS.findall(t))
    return n


def heavy_metric_phrase_count(text: str) -> int:
    """Clauses that stack activity + money + mult + window (full text)."""
    t = text or ""
    pen = 0
    if _RE_DOLLAR_K.search(t) and _RE_EXACT_PCT.search(t) and _RE_X_AVG.search(t):
        pen += 1
    if _RE_24H.search(t) and _RE_DOLLAR_K.search(t) and _RE_EXACT_PCT.search(t):
        pen += 1
    return pen


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]


def numeric_density_score(text: str) -> float:
    """
    Higher = more cluttered (not normalized 0-1; use for relative ranking).
    """
    t = text or ""
    if not t.strip():
        return 0.0
    sents = _sentences(t) or [t]
    worst = 0.0
    for s in sents:
        pct = exact_percent_count(s)
        soft = soft_percent_phrase_count(s)
        dol = dollar_notional_hits(s)
        xm = x_multiple_count(s)
        pts = len(_RE_POINTS.findall(s))
        score = (
            pct * 1.35
            + max(0, pct - 1) * 1.2
            + dol * 1.1
            + xm * 1.45
            + pts * 0.9
            - min(1, soft) * 0.4
        )
        worst = max(worst, score)
    worst += heavy_metric_phrase_count(t) * 2.0
    return worst


def severe_numeric_compression(text: str) -> bool:
    """Hard reject: dashboard-style stacking in one sentence."""
    t = text or ""
    for s in _sentences(t) or [t]:
        pct = exact_percent_count(s)
        if pct >= 3:
            return True
        if pct >= 2 and (dollar_notional_hits(s) >= 1 or x_multiple_count(s) >= 1):
            return True
        if (
            pct >= 1
            and dollar_notional_hits(s) >= 1
            and x_multiple_count(s) >= 1
            and (_RE_24H.search(s) is not None)
        ):
            return True
    if numeric_density_score(t) >= 8.5:
        return True
    return False


def numeric_penalty_for_scoring(
    text: str,
    output_mode: Any | None = None,
    *,
    signal_type: str = "",
) -> float:
    """
    Positive = subtract from candidate score. Mode-aware tolerance.
    """
    t = text or ""
    mode_val = output_mode.value if hasattr(output_mode, "value") else str(output_mode or "")
    mult = 1.0
    if mode_val == "mini_brief":
        mult = 0.82
    elif mode_val in ("single_sentence_natural", "compact_social"):
        mult = 1.12
    if signal_type == "NEW_LISTING":
        mult *= 1.18

    nd = numeric_density_score(t)
    pen = max(0.0, (nd - 2.8) * 0.38) * mult
    pen += heavy_metric_phrase_count(t) * 0.65 * mult
    # Many exact % in one block without sentence split
    if exact_percent_count(t) >= 4:
        pen += 0.85 * mult
    return min(pen, 3.2)


def firm_numeric_bonus(text: str) -> float:
    """Reward exactly one clear % anchor with prose elsewhere."""
    t = text or ""
    pct = exact_percent_count(t)
    if pct == 1 and dollar_notional_hits(t) == 0 and x_multiple_count(t) == 0:
        return 0.35
    if pct <= 1 and soft_percent_phrase_count(t) >= 1 and numeric_cluster_count(t) <= 3:
        return 0.22
    return 0.0
