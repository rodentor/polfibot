"""
editorial_confidence_policy.py — Classification confidence bands (routing quality, not facts).
"""

from __future__ import annotations

from enum import Enum
from typing import Any


class ConfidenceBand(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


def classification_confidence(state: Any, story: Any) -> float:
    """
    0–1 heuristic: richer ladder + clearer move + non-generic story → higher.
    """
    score = 0.42
    ladder = getattr(state, "ladder", None) or []
    if len(ladder) >= 2:
        score += 0.18
    if len(ladder) >= 3:
        score += 0.08
    ch = getattr(state, "subject_change_pp", None)
    if ch is not None and ch >= 3:
        score += 0.12
    flags = getattr(state, "event_flags", []) or []
    if len(flags) >= 3:
        score += 0.08
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    if vol >= 50_000:
        score += 0.06

    sv = story.value if hasattr(story, "value") else str(story)
    if sv == "generic":
        score -= 0.18
    if sv in ("binary_near_even", "crowded_top", "sparse_signal_market", "low_information_listing"):
        score -= 0.08

    return max(0.0, min(1.0, score))


def confidence_band(conf: float) -> ConfidenceBand:
    if conf < 0.45:
        return ConfidenceBand.LOW
    if conf < 0.68:
        return ConfidenceBand.MEDIUM
    return ConfidenceBand.HIGH


def confidence_score_adjustment(state: Any, story: Any, candidate_label: str | None) -> float:
    """
    Penalize over-specific matrix labels when confidence is low.
    """
    conf = classification_confidence(state, story)
    band = confidence_band(conf)
    adj = 0.0
    if band == ConfidenceBand.HIGH:
        adj += 0.25
    elif band == ConfidenceBand.MEDIUM:
        adj += 0.05
    else:
        adj -= 0.35
        if candidate_label and any(
            candidate_label.startswith(p)
            for p in ("CR_", "LF_", "SNF_", "GN_", "SI_", "VS_")
        ):
            adj -= 0.25
    return adj


def prefer_neutral_framing(story: Any, band: ConfidenceBand) -> bool:
    """When unsure, avoid highly specific challenger/flip language."""
    if band != ConfidenceBand.LOW:
        return False
    sv = story.value if hasattr(story, "value") else str(story)
    return sv in ("challenger_rising", "leader_flip", "sharp_move_no_flip", "generic")
