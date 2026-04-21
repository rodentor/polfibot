"""
live_sports_continuity.py — Domain-specific continuity for in-play sports markets.

Does not replace generic continuity; used only when is_live_sports_continuity_context(ev).
Line-centric, non-listing, no probability-band boilerplate.
"""

from __future__ import annotations

import re
from typing import Any

from config import LIVE_SPORTS_WINDOW_H

# ── Live sports archetypes (disjoint from generic continuity archetypes) ─────
LIVE_LINE_STABILIZING = "LIVE_LINE_STABILIZING"
LIVE_SWING_PLAYED_OUT = "LIVE_SWING_PLAYED_OUT"
LIVE_TOTAL_HOLDING = "LIVE_TOTAL_HOLDING"
LIVE_PRESSURE_WITHOUT_RESET = "LIVE_PRESSURE_WITHOUT_RESET"
LIVE_POST_MOVE_CONSOLIDATION = "LIVE_POST_MOVE_CONSOLIDATION"
LIVE_QUIET_HOLD = "LIVE_QUIET_HOLD"
LIVE_SPORTS_ARCHETYPES: frozenset[str] = frozenset(
    {
        LIVE_LINE_STABILIZING,
        LIVE_SWING_PLAYED_OUT,
        LIVE_TOTAL_HOLDING,
        LIVE_PRESSURE_WITHOUT_RESET,
        LIVE_POST_MOVE_CONSOLIDATION,
        LIVE_QUIET_HOLD,
    }
)

_LINE_KIND_TOTAL = "total"
_LINE_KIND_SPREAD = "spread"
_LINE_KIND_MONEYLINE = "moneyline"
_LINE_KIND_DERIVATIVE = "derivative"


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def is_live_sports_continuity_context(ev: dict[str, Any]) -> bool:
    """
    LIVE_SPORTS_CONTINUITY: sports category + in-play window (or explicit is_live).

    Distinguishable from pre-game sports (no short hours_left / not is_live).
    """
    cat = (ev.get("category") or ev.get("cat_slug") or "").lower().strip()
    if cat != "sports":
        return False
    if ev.get("is_live") is True:
        return True
    hl = ev.get("hours_left")
    if hl is None:
        return False
    try:
        h = float(hl)
    except (TypeError, ValueError):
        return False
    return 0 <= h <= float(LIVE_SPORTS_WINDOW_H)


def live_sports_line_kind(ev: dict[str, Any]) -> str:
    """Sub-routing: total / spread / moneyline / derivative (player/special)."""
    title = (ev.get("market") or ev.get("question") or "").lower()
    if re.search(
        r"\b(o/u|over/under|over\s+or\s+under|total\s+points|"
        r"total\s+\d|\.5\s+total\b|\btotal\b.*\d\.\d)",
        title,
    ):
        return _LINE_KIND_TOTAL
    if re.search(
        r"\b(spread|handicap|points\s+spread|cover\s+the|"
        r"-\d+\.5\s+points|\+?\d+\.5\s+points)\b",
        title,
    ):
        return _LINE_KIND_SPREAD
    if re.search(r"\b(moneyline|to win\b|outright|match\s+winner|winner\b)", title):
        return _LINE_KIND_MONEYLINE
    return _LINE_KIND_DERIVATIVE


def classify_live_sports_archetype(ev: dict[str, Any]) -> str:
    """
    Deterministic precedence. Only called when is_live_sports_continuity_context(ev).
    """
    poly = ev.get("_poly_native") or {}
    ch = _sf(ev.get("change"), 0.0)
    ach = abs(ch)
    p = _sf(ev.get("curr_price") or ev.get("new_price"), 0.5)
    kind = live_sports_line_kind(ev)
    bridges = ev.get("_bridge_market_ids") or poly.get("bridge_market_ids") or []
    n_br = len(bridges) if isinstance(bridges, list) else 0
    mt = (poly.get("move_type") or ev.get("move_type") or "").lower()

    if p <= 0.18 or p >= 0.82:
        return LIVE_SWING_PLAYED_OUT

    if kind == _LINE_KIND_TOTAL and ach < 0.052:
        return LIVE_TOTAL_HOLDING

    if ach < 0.022:
        return LIVE_QUIET_HOLD

    last_pp = ev.get("_last_posted_prob")
    if last_pp is not None:
        try:
            lp = float(last_pp)
            cp = _sf(ev.get("curr_price") or ev.get("new_price"), lp)
            if ach < 0.045 and abs(cp - lp) < 0.08:
                return LIVE_POST_MOVE_CONSOLIDATION
        except (TypeError, ValueError):
            pass

    if n_br >= 1 and 0.035 <= ach < 0.085:
        return LIVE_PRESSURE_WITHOUT_RESET

    if mt in ("retracement", "fade", "stall"):
        return LIVE_LINE_STABILIZING

    if ach >= 0.055:
        return LIVE_LINE_STABILIZING

    return LIVE_POST_MOVE_CONSOLIDATION


# Templates: line/total/spread language; no listing / opening-range / band phrasing.
_LIVE_LINE_STABILIZING: dict[str, list[str]] = {
    "default": [
        "Pricing has swung hard and is now settling around the new level on the line.",
        "The live line has repriced and is now holding steady after the sharp move.",
        "After the move, the market is stabilizing near the current mark without a fresh leg.",
        "The number has found a calmer orbit, with two-way flow around the new level.",
        "Volatility has stepped down, and the line is parking near where the tape last reset.",
    ],
    _LINE_KIND_TOTAL: [
        "The total has swung hard and is now holding near the current line after the move.",
        "After the sharp shift, the total is settling around the current number with quieter prints.",
        "Pricing around the total has cooled, with the market hugging the post-move level.",
    ],
    _LINE_KIND_SPREAD: [
        "The spread has repriced sharply and is now stabilizing near the current line.",
        "After the move, the handicap is holding near the new level with calmer two-way flow.",
        "The line on the spread has settled, with less follow-through than the initial swing.",
    ],
    _LINE_KIND_MONEYLINE: [
        "The side price has jumped and is now holding near the new level after the swing.",
        "After the repricing, the live price is parking near the current mark on the board.",
        "The market has digested the move, with quotes clustering near the updated level.",
    ],
    _LINE_KIND_DERIVATIVE: [
        "The prop line has repriced and is now settling near the current level after the flare.",
        "After the swing, pricing is holding closer to the new mark with thinner follow-through.",
        "The specialty contract is stabilizing near the post-move level without a second spike.",
    ],
}

_LIVE_SWING_PLAYED_OUT: dict[str, list[str]] = {
    "default": [
        "The move has largely played out, with pricing now stabilizing near the current number.",
        "The market looks heavily one-sided here, with the line holding after the swing.",
        "Pricing is concentrated around the new level, with the big repricing mostly absorbed.",
        "One side dominates the board now, while the tape quiets near the updated mark.",
        "The swing is mostly in the price, and the market is centering near the new level.",
    ],
    _LINE_KIND_TOTAL: [
        "The total has swung decisively, and pricing now sits heavily on one side of the line.",
        "After the move, the total market reads one-sided, with little fresh counter-flow so far.",
        "The number on the total has shifted hard, and the tape is now parked near the new mark.",
    ],
    _LINE_KIND_SPREAD: [
        "The spread has moved hard, and the live line now reflects a lopsided read.",
        "Pricing on the handicap is heavily tilted, with the line holding after the repricing.",
        "The side has firmed on the spread, and follow-through has thinned near the new level.",
    ],
    _LINE_KIND_MONEYLINE: [
        "The moneyline has swung hard, and the market now reads strongly one-sided.",
        "The favorite is priced heavily here, with the lead holding after the live move.",
        "One outcome is carrying most of the weight, with the line quiet after the swing.",
    ],
    _LINE_KIND_DERIVATIVE: [
        "The contract has repriced in one direction, and the tape is now steadier near the mark.",
        "Pricing has tilted hard to one side, with the level holding after the initial burst of interest.",
        "The move looks largely priced now, with quotes stabilizing near the new number.",
    ],
}

_LIVE_TOTAL_HOLDING: dict[str, list[str]] = {
    "default": [
        "The total is holding near the current line, with the tape quiet after the last adjustment.",
        "Pricing around the total is clustered near the number, with little new follow-through.",
        "The over-under line is steady for now, settling around the post-move level.",
    ],
    _LINE_KIND_TOTAL: [
        "The total is now holding near the current line after the sharp move.",
        "Overs and unders are trading tight to the number, with the market marking time.",
        "The total has found a calmer band, with prints hugging the current line.",
    ],
    _LINE_KIND_SPREAD: [
        "The number is holding steady on the board, with the line quiet after the last nudge.",
        "Pricing is parked near the current mark, with thin follow-through on the live tape.",
    ],
    _LINE_KIND_MONEYLINE: [
        "The price level is holding after the last shift, with the tape going quiet.",
        "Quotes are steady near the current mark, with little new information on the print.",
    ],
    _LINE_KIND_DERIVATIVE: [
        "The level is holding near the last mark, with participation light on the follow-through.",
        "Pricing is steady around the current line, with the market in a holding pattern.",
    ],
}

_LIVE_PRESSURE_WITHOUT_RESET: dict[str, list[str]] = {
    "default": [
        "Pressure is still visible on the tape, but the live line has not fully reset again.",
        "Bid and offer are active, yet the number is holding for now without a clean new mark.",
        "Flow is pressing the tape, while the line stays pinned near the last level.",
        "Size is showing up without a full rerack— the current level is still the story.",
    ],
    _LINE_KIND_TOTAL: [
        "The total is under pressure, but the line has not stepped to a fresh number yet.",
        "Activity is building around the total without a full reset of the posted line.",
    ],
    _LINE_KIND_SPREAD: [
        "The spread is seeing pressure, yet the handicap has not fully repriced again.",
        "Quotes are busy, but the line is holding short of a clean new level for now.",
    ],
    _LINE_KIND_MONEYLINE: [
        "Flow is pressing the price, but the board has not fully reracked the live level.",
        "Interest is elevated, while the number holds short of a fresh reset.",
    ],
    _LINE_KIND_DERIVATIVE: [
        "Order flow is pressing the contract without a full reset of the posted level.",
        "The tape is busy, but the mark has not stepped cleanly to a new line yet.",
    ],
}

_LIVE_POST_MOVE_CONSOLIDATION: dict[str, list[str]] = {
    "default": [
        "The live market has gone through a sharp repricing and is now consolidating.",
        "After the swing, the tape is calmer, with price chopping near the new level.",
        "The move is in the rearview; the market is trading the aftermath near the current mark.",
        "Consolidation shows up as smaller prints, with the line hugging the post-move number.",
    ],
    _LINE_KIND_TOTAL: [
        "The total has digested the move and is now trading quietly around the current line.",
        "After the repricing, the total is consolidating near the number with muted follow-through.",
    ],
    _LINE_KIND_SPREAD: [
        "The spread has cooled after the swing, with the line stabilizing near the new level.",
        "Post-move, the handicap is consolidating without a second leg in the same direction.",
    ],
    _LINE_KIND_MONEYLINE: [
        "The price has cooled after the swing, with quotes stabilizing near the current level.",
        "After the live move, the board is consolidating without a fresh breakout.",
    ],
    _LINE_KIND_DERIVATIVE: [
        "The contract is consolidating after the repricing, with the level steady near the mark.",
        "After the flare, the specialty line is quieter, trading the range near the new number.",
    ],
}

_LIVE_QUIET_HOLD: dict[str, list[str]] = {
    "default": [
        "There is little fresh follow-through so far, with the market holding near the line.",
        "The tape is quiet in-play, with the level steady and small size on each print.",
        "For now it is a calm live read— the number is marking time without a new push.",
        "Flow is light, and the line is holding steady with minimal new information.",
    ],
    _LINE_KIND_TOTAL: [
        "The total is quiet for now, with the line steady and little new follow-through.",
        "Overs and unders are thin, and the number is holding near the last look.",
    ],
    _LINE_KIND_SPREAD: [
        "The spread is quiet, with the handicap steady and scarce follow-through on the tape.",
        "The line is flat for now, with small prints and no fresh rerack.",
    ],
    _LINE_KIND_MONEYLINE: [
        "The board is quiet, with the price level steady and thin activity.",
        "Quotes are flat in-play, with the lead holding and little new flow.",
    ],
    _LINE_KIND_DERIVATIVE: [
        "The prop is quiet, with the level holding and light participation.",
        "Specialty pricing is subdued, with the mark steady and minimal new flow.",
    ],
}

_LIVE_POOLS_RAW: dict[str, dict[str, list[str]]] = {
    LIVE_LINE_STABILIZING: _LIVE_LINE_STABILIZING,
    LIVE_SWING_PLAYED_OUT: _LIVE_SWING_PLAYED_OUT,
    LIVE_TOTAL_HOLDING: _LIVE_TOTAL_HOLDING,
    LIVE_PRESSURE_WITHOUT_RESET: _LIVE_PRESSURE_WITHOUT_RESET,
    LIVE_POST_MOVE_CONSOLIDATION: _LIVE_POST_MOVE_CONSOLIDATION,
    LIVE_QUIET_HOLD: _LIVE_QUIET_HOLD,
}


def live_sports_template_pool(archetype: str, kind: str) -> list[str]:
    """Flattened pool for an archetype × line kind (fallback: default)."""
    block = _LIVE_POOLS_RAW.get(archetype) or {}
    primary = block.get(kind) or []
    fallback = block.get("default") or []
    if primary:
        return primary
    return fallback


def all_live_template_strings() -> list[tuple[str, str]]:
    """(archetype, sentence) for tests."""
    out: list[tuple[str, str]] = []
    for arch, block in _LIVE_POOLS_RAW.items():
        for _k, lines in block.items():
            for s in lines:
                out.append((arch, s))
    return out
