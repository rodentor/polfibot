"""
editorial_new_listing_families.py — Purpose-built sentence families for NEW_LISTING.

Data-bound only: opening, early flow, price formation, turnover — no invented catalysts.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editorial_language_engine import OutputMode, SemanticMarketState
    from editorial_language_families import LexicalRotator

# ── Lexical clusters (controlled; rotator avoids immediate repeats) ─────────

LISTING_OPENING_ACTIVITY: tuple[str, ...] = (
    "opening activity",
    "early activity",
    "first-day flow",
    "initial trading",
    "early turnover",
    "opening participation",
    "early market flow",
    "first signs of volume",
)

LISTING_PRICE_FORMATION: tuple[str, ...] = (
    "taking shape",
    "settling",
    "forming",
    "finding an early range",
    "establishing an early level",
    "beginning to find its footing",
    "starting to define a range",
    "finding its opening level",
)

LISTING_EARLY_STATE: tuple[str, ...] = (
    "still finding its level",
    "still taking shape",
    "still early in the price-discovery phase",
    "still settling into an initial range",
    "still developing an opening structure",
)

# Generic momentum clichés — penalized in scoring when richer families exist
LISTING_GENERIC_VERB_PENALTY: frozenset[str] = frozenset(
    ("gaining traction", "building momentum", "moving higher")
)

# Rotation / repetition tracking (memory-backed) — penalize immediate reuse
LISTING_ROTATION_MARKERS: tuple[str, ...] = (
    "taking shape",
    "finding its level",
    "opening activity",
    "early flow",
    "first-day",
    "finding an early range",
    "still finding its level",
)


def _band_words(p: float) -> str:
    """Soft band label for implied odds (no false precision)."""
    ip = int(round(p))
    if 60 <= ip <= 64:
        return "the low-60s"
    if 55 <= ip <= 59:
        return "the mid-50s"
    if 65 <= ip <= 69:
        return "the mid-60s"
    if 70 <= ip <= 74:
        return "the low-70s"
    if 45 <= ip <= 49:
        return "the mid-40s"
    if 50 <= ip <= 54:
        return "the low-50s"
    if 75 <= ip <= 79:
        return "the high-70s"
    if 80 <= ip <= 84:
        return "the low-80s"
    return f"near {ip}%"


def _fmt_money(usd: float) -> str:
    if usd >= 1_000_000:
        return f"${usd/1_000_000:.1f}M"
    if usd >= 1000:
        return f"${int(round(usd/1000))}k"
    return f"${int(round(usd))}"


def _pick(rot: Any, bucket: str, options: tuple[str, ...]) -> str:
    if hasattr(rot, "_pick_from"):
        return rot._pick_from(options, bucket)
    return options[hash(bucket) % len(options)]


def listing_mini_second_sentence(state: Any, rot: Any) -> str:
    """Second editorial beat for mini_brief when primary is single sentence."""
    band = _band_words(getattr(state, "subject_prob", 50.0))
    early = _pick(rot, "nl_early_state", LISTING_EARLY_STATE)
    opening = _pick(rot, "nl_open_act", LISTING_OPENING_ACTIVITY)
    v = _fmt_money(float(getattr(state, "volume_24h_usd", 0) or 0))
    return (
        f"{early.capitalize()}, but {opening} is already enough to sketch an opening range, "
        f"with roughly {v} in 24-hour turnover."
    )


def build_new_listing_families(
    state: Any,
    mode: Any,
    seed: int,
    rot: Any,
) -> list[tuple[str, str]]:
    """
    Registry of NEW_LISTING candidates by output mode + editorial framing.
    Labels prefixed with nl_ for scoring preference.
    """
    q = (getattr(state, "market_question", "") or "")[:120]
    p = int(round(getattr(state, "subject_prob", 50.0)))
    band = _band_words(getattr(state, "subject_prob", 50.0))
    v = _fmt_money(float(getattr(state, "volume_24h_usd", 0) or 0))
    surge = getattr(state, "volume_vs_rolling_avg", None)
    vol_phrase = "as opening turnover builds"
    if surge and float(surge) >= 2.0:
        vol_phrase = "as first-day flow runs above typical levels for this category"
    elif float(getattr(state, "volume_24h_usd", 0) or 0) >= 500_000:
        vol_phrase = "with solid opening turnover"

    o1 = _pick(rot, "nl_open1", LISTING_OPENING_ACTIVITY)
    o2 = _pick(rot, "nl_open2", LISTING_OPENING_ACTIVITY)
    pf1 = _pick(rot, "nl_pf1", LISTING_PRICE_FORMATION)
    pf2 = _pick(rot, "nl_pf2", LISTING_PRICE_FORMATION)
    es1 = _pick(rot, "nl_es1", LISTING_EARLY_STATE)

    # Short title for readability (em dash vs vs.)
    q_title = q.rstrip("?")

    out: list[tuple[str, str]] = []

    mode_val = mode.value if hasattr(mode, "value") else str(mode)

    # --- single_sentence_natural ---
    if mode_val == "single_sentence_natural":
        out.extend(
            [
                (
                    "nl_ss_momentum",
                    f"{q_title} is beginning to {pf1}, with pricing settling in {band} {vol_phrase}.",
                ),
                (
                    "nl_ss_opening",
                    f"Early {o1} is visible in {q_title}, with the market {pf2} around {band}.",
                ),
                (
                    "nl_ss_flow",
                    f"Initial trading in {q_title} is coming together, with implied odds forming in {band} and roughly {v} in 24-hour turnover.",
                ),
                (
                    "nl_ss_structure",
                    f"The market is starting to establish an early shape in {q_title}, with pricing forming around {band}.",
                ),
                (
                    "nl_ss_range",
                    f"{q_title} is {es1}, still pricing in {band} as {o2} accumulates.",
                ),
            ]
        )

    # --- two_sentence_editorial ---
    elif mode_val == "two_sentence_editorial":
        out.extend(
            [
                (
                    "nl_ts_open",
                    f"{q_title} is starting to find an early range. Pricing is forming in {band}, with first-day turnover coming in near {v}.",
                ),
                (
                    "nl_ts_flow",
                    f"Opening interest in {q_title} is building. The line is settling near {band} as {o1} shows up in the tape.",
                ),
                (
                    "nl_ts_shape",
                    f"The listing is still early. Even so, {q_title} is already showing an opening structure, with pricing near {band} and roughly {v} traded in the last day.",
                ),
                (
                    "nl_ts_split",
                    f"First-day flow in {q_title} has been meaningful. Implied odds sit near {p}%, in {band} terms, with participation strong enough to define an initial band.",
                ),
            ]
        )

    # --- compact_social ---
    elif mode_val == "compact_social":
        out.extend(
            [
                (
                    "nl_cs_a",
                    f"{o1.capitalize()} is building in {q_title}, with the market beginning to settle around {band}.",
                ),
                (
                    "nl_cs_b",
                    f"{q_title} shows pricing forming in {band} as opening turnover approaches {v}.",
                ),
                (
                    "nl_cs_c",
                    f"Early tape on {q_title}, {band}, with about {v} in 24-hour turnover.",
                ),
                (
                    "nl_cs_d",
                    f"The {q_title} listing is {pf1}; odds clustering in {band}.",
                ),
            ]
        )

    # --- mini_brief ---
    else:  # mini_brief or unknown → rich listing-first copy
        out.extend(
            [
                (
                    "nl_mb_a",
                    f"The {q_title} listing is beginning to {pf1}, with pricing settling in {band} as {o1} builds. "
                    f"The early flow is solid, though the market still appears to be {es1}.",
                ),
                (
                    "nl_mb_b",
                    f"{q_title} is still early in the session, but turnover near {v} is already enough to sketch an opening range, "
                    f"with implied odds near {p}% ({band}).",
                ),
                (
                    "nl_mb_c",
                    f"Initial trading in {q_title} is coming together quickly, with the market finding an early range as volume picks up (~{v} in 24-hour turnover). "
                    f"The book is {es1}.",
                ),
                (
                    "nl_mb_d",
                    f"Opening participation in {q_title} points to {band} pricing, with first-day flow near {v}. "
                    f"The structure is still loose, but the opening tone is clear.",
                ),
            ]
        )

    # Deterministic shuffle for variety by seed (stable per hour)
    if len(out) > 1:
        h = seed % len(out)
        out = out[h:] + out[:h]

    return out
