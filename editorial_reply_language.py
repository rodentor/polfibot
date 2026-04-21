"""
editorial_reply_language.py — Thread reply / snapshot editorial layer.

Complements the main post without repeating stems or narrative angle.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from editorial_presentation import apply_reply_presentation
from editorial_quality_guard import evaluate_pair_reply_guard, evaluate_style_guard
from editorial_semantic_memory import main_reply_semantic_overlap_penalty
from editorial_polish_pass import (
    apply_editorial_polish_pass,
    evaluate_reply_polish_guard,
)
from editorial_register_guard import (
    evaluate_register_guard,
    register_penalty_for_scoring,
    reply_metric_load_score,
)
from editorial_sparse_mode import should_suppress_reply_event
from editorial_style_bible import pair_score_main_reply, triad_cluster_penalty, triad_progression_bonus
from logger_config import bot_logger

REPLY_STRATEGY_LISTING_SNAPSHOT = "listing_snapshot"
REPLY_STRATEGY_LISTING_STRUCTURE = "listing_structure_followup"
REPLY_STRATEGY_LISTING_ACTIVITY = "listing_activity_followup"
REPLY_STRATEGY_LISTING_RANGE = "listing_range_followup"
REPLY_STRATEGY_LISTING_CONTINUITY = "listing_continuation"


class ReplyNoteKind(str, Enum):
    SNAPSHOT_NOTE = "snapshot_note"
    STRUCTURE_NOTE = "structure_note"
    ACTIVITY_NOTE = "activity_note"
    RANGE_NOTE = "range_note"
    CONTINUITY_NOTE = "continuity_note"


_OPENING_HINTS = re.compile(
    r"\b(early activity|opening|first-day|initial trading|flow picks|beginning to)\b",
    re.I,
)
_STRUCTURE_HINTS = re.compile(
    r"\b(taking shape|finding its level|structure|settling|footing|range)\b",
    re.I,
)
_ACTIVITY_HINTS = re.compile(
    r"\b(turnover|volume|flow|participation|traded)\b",
    re.I,
)


def _norm_words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (s or "").lower()) if len(w) >= 4}


def main_reply_stem_overlap(main: str, reply: str) -> float:
    """Jaccard on content words — high overlap means redundant reply."""
    a, b = _norm_words(main), _norm_words(reply)
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def classify_main_angle(main_lower: str) -> str:
    o = bool(_OPENING_HINTS.search(main_lower))
    s = bool(_STRUCTURE_HINTS.search(main_lower))
    a = bool(_ACTIVITY_HINTS.search(main_lower))
    if o and not s:
        return "flow_opening"
    if s and not o:
        return "structure"
    if a and not s:
        return "activity"
    if o and s:
        return "mixed"
    return "neutral"


def display_prob_for_reply(event: dict) -> int:
    """Same probability source as main hook / templates — no fabrication."""
    e_type = event.get("type", "")
    archetype = event.get("market_type", "BINARY")
    ad = event.get("archetype_data") or {}

    if e_type == "MARKET_SHOCK":
        p = event.get("new_price", event.get("curr_price", 0.5))
        return round(float(p) * 100)
    if e_type in ("VOLUME_SURGE", "MOMENTUM_SHIFT", "LIVE_SPORTS_SHOCK"):
        p = event.get("curr_price", event.get("new_price", 0.5))
        return round(float(p) * 100)

    if archetype == "PRICE_TARGET" and ad.get("nearest_prob") is not None:
        return round(float(ad["nearest_prob"]) * 100)
    if archetype == "QUANTITATIVE" and ad.get("top_prob") is not None:
        return round(float(ad["top_prob"]) * 100)
    if archetype in ("CANDIDATE_RACE", "RANKING") and ad.get("leader_prob") is not None:
        return round(float(ad["leader_prob"]) * 100)
    if archetype == "SPORTS_MATCH" and ad.get("fav_prob") is not None:
        return round(float(ad["fav_prob"]) * 100)
    if archetype == "TIMELINE" and ad.get("highest_prob") is not None:
        return round(float(ad["highest_prob"]) * 100)
    return round(float(event.get("curr_price", event.get("new_price", 0.5))) * 100)


def select_reply_note_kind(
    main_body: str,
    e_type: str,
    seed: int,
) -> ReplyNoteKind:
    ml = (main_body or "").lower()
    angle = classify_main_angle(ml)

    if e_type == "NEW_LISTING":
        if angle == "flow_opening":
            order = (
                ReplyNoteKind.STRUCTURE_NOTE,
                ReplyNoteKind.RANGE_NOTE,
                ReplyNoteKind.CONTINUITY_NOTE,
            )
        elif angle == "structure":
            order = (
                ReplyNoteKind.ACTIVITY_NOTE,
                ReplyNoteKind.SNAPSHOT_NOTE,
                ReplyNoteKind.CONTINUITY_NOTE,
            )
        elif angle == "activity":
            order = (
                ReplyNoteKind.STRUCTURE_NOTE,
                ReplyNoteKind.RANGE_NOTE,
                ReplyNoteKind.CONTINUITY_NOTE,
            )
        else:
            order = (
                ReplyNoteKind.SNAPSHOT_NOTE,
                ReplyNoteKind.ACTIVITY_NOTE,
                ReplyNoteKind.RANGE_NOTE,
            )
        return order[seed % len(order)]

    fallback = (
        ReplyNoteKind.SNAPSHOT_NOTE,
        ReplyNoteKind.ACTIVITY_NOTE,
        ReplyNoteKind.STRUCTURE_NOTE,
    )
    return fallback[seed % len(fallback)]


def _fmt_money(n: float) -> str:
    if n >= 1_000_000:
        return f"${n/1_000_000:.1f}M"
    if n >= 1000:
        return f"${int(round(n/1000))}k"
    return f"${int(round(n))}"


def _band(p: float) -> str:
    """Qualitative band only — never 'near X%' (avoids duplicating headline probability)."""
    ip = int(round(p))
    if 60 <= ip <= 64:
        return "the low-60s"
    if 45 <= ip <= 49:
        return "the mid-40s"
    if 75 <= ip <= 79:
        return "the high-70s"
    if 80 <= ip <= 84:
        return "the low-80s"
    if 50 <= ip <= 54:
        return "the low-50s"
    if 55 <= ip <= 59:
        return "the mid-50s"
    if 65 <= ip <= 69:
        return "the high-60s"
    if 70 <= ip <= 74:
        return "the low-70s"
    decade = (ip // 10) * 10
    if ip % 10 <= 3:
        return f"the low-{decade}s"
    if ip % 10 >= 7:
        return f"the high-{decade}s"
    return f"the mid-{decade}s"


def _reply_candidates(
    note: ReplyNoteKind,
    prob: int,
    vol_s: str,
    ratio_sentence: str,
    archetype: str,
    *,
    market_title: str,
) -> list[str]:
    band = _band(float(prob))
    mt = (market_title or "This market")[:90]

    pool: list[str] = []
    if note == ReplyNoteKind.STRUCTURE_NOTE:
        pool = [
            f"Opening participation is already strong on {mt}, with roughly {vol_s} in 24-hour turnover.{ratio_sentence}",
            f"There is already enough activity to sketch an opening range, even if pricing is still settling around {band}.{ratio_sentence}",
            f"The early structure is loose, but the listing reads {band} in implied terms, and participation is already meaningful.{ratio_sentence}",
        ]
    elif note == ReplyNoteKind.ACTIVITY_NOTE:
        pool = [
            f"The early flow is solid, though the market still appears to be finding its level, and about {vol_s} has traded in the last day.{ratio_sentence}",
            f"Early turnover has been the headline, at roughly {vol_s} in 24-hour turnover, enough to give this contract an initial shape.{ratio_sentence}",
            f"Participation has been brisk for a fresh listing, with {vol_s} in 24-hour turnover, while pricing sits in {band}.{ratio_sentence}",
        ]
    elif note == ReplyNoteKind.RANGE_NOTE:
        pool = [
            f"The opening range is starting to come into view, with implied odds clustering around {band} and turnover near {vol_s}.{ratio_sentence}",
            f"Pricing is forming in {band}, a workable early band, on roughly {vol_s} in the last day.{ratio_sentence}",
            f"For now, {band} reads as the working band, on about {vol_s} in 24-hour turnover.{ratio_sentence}",
        ]
    elif note == ReplyNoteKind.CONTINUITY_NOTE:
        pool = [
            f"Same contract, still early, but activity already shows a clear opening tone around {band}.{ratio_sentence}",
            f"Participation alone, roughly {vol_s}, is enough framing for a first read, while finer structure can wait.{ratio_sentence}",
            f"The listing is still finding its feet, yet {vol_s} in turnover already frames an initial band.{ratio_sentence}",
        ]
    else:
        pool = [
            f"Implied odds sit near {prob}%, in {band} territory, with turnover already meaningful.{ratio_sentence}",
            f"Pricing aligns with {band} on about {vol_s} traded over the past day.{ratio_sentence}",
            f"At {band} pricing, roughly {vol_s} in 24-hour turnover, still early in how the range takes shape.{ratio_sentence}",
        ]

    if archetype == "PRICE_TARGET":
        pool = [
            p
            + " The next signal is how the market holds this level as participation deepens."
            for p in pool
        ]
    return pool


def build_editorial_reply_note(
    event: dict,
    main_post_body: str,
    *,
    seed: int = 0,
) -> tuple[str, str]:
    """
    Returns (reply_snapshot_line, strategy_key) for thread assembly.
    main_post_body: body only, no URL.
    """
    e_type = event.get("type", "")
    archetype = event.get("market_type", "BINARY")
    vol24 = float(event.get("volume24h", 0))
    category = event.get("category", "") or ""

    def _v(n: float) -> str:
        if n >= 1_000_000:
            return f"${round(n / 1_000_000, 1)}M"
        if n >= 1000:
            return f"${round(n / 1000)}k"
        return f"${round(n)}"

    vol_short = _v(vol24)
    ratio = float(event.get("surge_ratio", 0))
    if not ratio and vol24 >= 5000:
        import config as cfg

        baseline = getattr(cfg, "CATEGORY_VOLUME_BASELINES", {}).get(category, 50_000)
        if baseline > 0:
            ratio = vol24 / baseline

    ratio_sentence = ""
    if ratio >= 2.0:
        ratio_sentence = " Activity is well above normal for this category."

    mt = (event.get("market") or "")[:120]
    prob = display_prob_for_reply(event)

    note_kind = select_reply_note_kind(main_post_body, e_type, seed)
    candidates = _reply_candidates(
        note_kind,
        prob,
        vol_short,
        ratio_sentence,
        archetype,
        market_title=mt,
    )

    _main = (main_post_body or "").strip()
    _hl: str | None = None
    _body_main = _main
    if "\n\n" in _main:
        _parts = _main.split("\n\n", 1)
        _hl = _parts[0].strip()
        _body_main = _parts[1].strip()

    def _reply_rank_key(c: str) -> float:
        regp = register_penalty_for_scoring(
            c.strip(), role="reply", signal_type=e_type or ""
        )
        rml = reply_metric_load_score(c)
        bal = 0.65 if rml < 7.5 and regp < 2.8 else 0.0
        return (
            pair_score_main_reply(main_post_body, c)
            - 1.85 * main_reply_stem_overlap(main_post_body, c)
            - main_reply_semantic_overlap_penalty(main_post_body, c)
            - triad_cluster_penalty(_hl, _body_main, c)
            + triad_progression_bonus(_hl, _body_main, c)
            - regp
            - 0.55 * max(0.0, rml - 6.0)
            + bal
        )

    ranked = sorted(candidates, key=_reply_rank_key, reverse=True)
    best: str | None = None
    pair_rejected = 0
    for c in ranked:
        r = apply_reply_presentation(c.strip())
        rp = apply_editorial_polish_pass(r, role="reply").text
        pg = evaluate_reply_polish_guard(rp)
        if pg.should_reject:
            pair_rejected += 1
            continue
        g1 = evaluate_style_guard(rp, role="reply")
        g2 = evaluate_pair_reply_guard(main_post_body, rp)
        g3 = evaluate_register_guard(rp, role="reply", signal_type=e_type or "")
        if g1.should_reject or g2.should_reject or g3.should_reject:
            pair_rejected += 1
            continue
        best = rp
        break

    if best is None:

        def _safe_fb() -> str:
            return (
                f"On {mt}, participation is still early, with roughly {vol_short} in 24-hour turnover"
                f"{ratio_sentence}."
            )

        fb = _safe_fb()
        best = apply_reply_presentation(fb)
        best = apply_editorial_polish_pass(best, role="reply").text
        if evaluate_reply_polish_guard(best).should_reject or evaluate_style_guard(
            best, role="reply"
        ).should_reject:
            best = apply_reply_presentation(
                f"On {mt}, participation is still early, with roughly {vol_short} in 24-hour turnover"
                f"{ratio_sentence}."
            )
            best = apply_editorial_polish_pass(best, role="reply").text

    if should_suppress_reply_event(event, _body_main, best or ""):
        bot_logger.info(
            "[EditorialReplyQuality] reply_suppressed_sparse_context "
            f"vol24={vol24} words_main={len(_body_main.split())}"
        )
        return "", "suppressed_sparse"

    strat_map = {
        ReplyNoteKind.SNAPSHOT_NOTE: REPLY_STRATEGY_LISTING_SNAPSHOT
        if e_type == "NEW_LISTING"
        else "generic_snapshot",
        ReplyNoteKind.STRUCTURE_NOTE: REPLY_STRATEGY_LISTING_STRUCTURE
        if e_type == "NEW_LISTING"
        else "generic_structure",
        ReplyNoteKind.ACTIVITY_NOTE: REPLY_STRATEGY_LISTING_ACTIVITY
        if e_type == "NEW_LISTING"
        else "generic_activity",
        ReplyNoteKind.RANGE_NOTE: REPLY_STRATEGY_LISTING_RANGE
        if e_type == "NEW_LISTING"
        else "generic_range",
        ReplyNoteKind.CONTINUITY_NOTE: REPLY_STRATEGY_LISTING_CONTINUITY
        if e_type == "NEW_LISTING"
        else "generic_continuity",
    }
    strat_key = strat_map.get(note_kind, "snapshot")
    if pair_rejected >= len(candidates):
        strat_key = f"{strat_key}_fallback"
    bot_logger.info(
        f"[EditorialReplyQuality] note_kind={note_kind.value} candidates={len(candidates)} "
        f"pair_rejected={pair_rejected} strat={strat_key}"
    )
    return best.strip(), strat_key
