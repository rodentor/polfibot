"""
editorial_story_shape.py — Market-shape descriptors from existing state only (no new facts).
"""

from __future__ import annotations

from enum import Enum
from typing import Any


class MarketShape(str, Enum):
    NEAR_EVEN = "near_even"
    DOMINANT_TOP = "dominant_top"
    CROWDED_FRONT = "crowded_front"
    WIDE_GAP = "wide_gap"
    NARROW_GAP = "narrow_gap"
    STABLE_HIERARCHY = "stable_hierarchy"
    THIN_LIQUIDITY = "thin_liquidity"
    BALANCED_CONTEST = "balanced_contest"
    FRAGMENTED_TAIL = "fragmented_tail"
    GENERIC = "generic"


def infer_market_shape(state: Any) -> MarketShape:
    ladder = getattr(state, "ladder", None) or []
    sp = float(getattr(state, "subject_prob", 50) or 50)
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    gap = getattr(state, "gap_to_leader_pp", None)
    dist = getattr(state, "distribution_shape", "") or ""

    if vol > 0 and vol < 4_000:
        return MarketShape.THIN_LIQUIDITY

    if len(ladder) >= 3:
        sl = sorted(ladder, key=lambda x: -x[1])
        if sl[0][1] - sl[1][1] < 10:
            return MarketShape.CROWDED_FRONT

    if len(ladder) <= 1 and 45 <= sp <= 55:
        return MarketShape.NEAR_EVEN

    if sp >= 84 or (ladder and sorted(ladder, key=lambda x: -x[1])[0][1] >= 84):
        return MarketShape.DOMINANT_TOP

    if gap is not None and gap <= 12:
        return MarketShape.NARROW_GAP
    if gap is not None and gap >= 35:
        return MarketShape.WIDE_GAP

    if dist == "leader_intact":
        return MarketShape.STABLE_HIERARCHY

    if dist == "contested":
        return MarketShape.BALANCED_CONTEST

    return MarketShape.GENERIC


# Safe phrase clusters for structural commentary (documentation + light matching)
SHAPE_PHRASES: dict[MarketShape, tuple[str, ...]] = {
    MarketShape.NEAR_EVEN: (
        "the market sits near a coin-flip",
        "pricing is effectively balanced",
        "the top of the board is still unresolved",
    ),
    MarketShape.DOMINANT_TOP: (
        "one outcome clearly leads the board",
        "the front-runner holds a wide edge",
        "the top line is firmly in control",
    ),
    MarketShape.CROWDED_FRONT: (
        "several outcomes cluster near the top",
        "the lead pack is tight",
        "the front is crowded",
    ),
    MarketShape.THIN_LIQUIDITY: (
        "the tape is thin",
        "liquidity is light",
        "flow is still limited",
    ),
    MarketShape.NARROW_GAP: (
        "the margin to the lead is narrow",
        "the distance to first place is shrinking",
    ),
    MarketShape.WIDE_GAP: (
        "the gap to the lead remains wide",
        "the challenger is still far from the top",
    ),
    MarketShape.STABLE_HIERARCHY: (
        "the hierarchy is stable",
        "the ranking at the top holds",
    ),
    MarketShape.BALANCED_CONTEST: (
        "the field is still competitive",
        "no single path has run away",
    ),
}
