"""
editorial_language_engine.py — Editorial Language Root-Fix Engine
──────────────────────────────────────────────────────────────────
Deterministic, constrained generation: structured semantic state → natural English.
No raw-JSON-to-prose. No belief/causality without evidence. AI is NOT the source of truth.

Pipeline (conceptual): normalize → extract semantics → classify → frame → render variants
→ validate → score → select → update lexical memory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import config as cfg
from editorial_publish_guard import is_legacy_publish_style, legacy_pattern_hits
from editorial_new_listing_families import (
    LISTING_GENERIC_VERB_PENALTY,
    LISTING_ROTATION_MARKERS,
    build_new_listing_families,
    listing_mini_second_sentence,
)
from editorial_presentation import apply_main_post_presentation, polish_surface_text, score_presentation_quality
from editorial_style_bible import (
    headline_body_overlap_penalty,
    soft_number_penalty,
    style_consistency_bonus,
    style_regression_hits,
)
from editorial_hedge_guard import (
    apply_hedge_tightening,
    firm_but_safe_language_bonus,
    hedge_density_penalty,
)
from editorial_numeric_guard import firm_numeric_bonus, numeric_penalty_for_scoring
from editorial_quality_guard import (
    evaluate_narrative_quality_guard,
    evaluate_style_guard,
    story_family_label_bonus,
)
from editorial_fluency_layer import (
    apply_controlled_fluency,
    evaluate_fluency_semantic_safety,
    fluency_bonus_for_scoring,
    fluency_penalty_for_scoring,
)
from editorial_polish_pass import (
    PolishGuardResult,
    apply_editorial_polish_pass,
    evaluate_polish_guard,
    polish_bonus_for_scoring,
    polish_penalty_for_scoring,
    record_opening_shape_for_text,
)
from editorial_register_guard import (
    evaluate_register_guard,
    firm_editorial_register_bonus,
    register_penalty_for_scoring,
    register_repetition_penalty_recent,
)
from editorial_semantic_memory import (
    record_semantic_clusters_for_text,
    semantic_cluster_diversity_penalty,
    semantic_repetition_penalty_recent,
)
from editorial_confidence_policy import classification_confidence, confidence_score_adjustment
from editorial_language_families import derive_story_type
from editorial_sparse_mode import should_use_sparse_mode
from editorial_story_shape import infer_market_shape
from logger_config import bot_logger

# Price parsing from Gamma-shaped objects (single source of truth)
from polymarket_fetcher import _parse_prices
from editorial_decision_engine import generate_editorial_text

# ── Persistence ──────────────────────────────────────────────────
_LEXICAL_MEMORY_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "editorial_language_memory.json"
)


class EditorialEventKind(str, Enum):
    """Editorial taxonomy mapped from signal + semantic flags."""

    LEADER_FLIP = "leader_flip"  # midline / lead rotation (e.g. THRESHOLD_CROSS)
    LEADER_DEFENSE = "leader_defense"
    CHALLENGER_RALLY = "challenger_rally"
    SECONDARY_STRENGTHENING = "secondary_strengthening"
    TAIL_EXPANSION = "tail_expansion"
    PROBABILITY_COMPRESSION = "probability_compression"
    STRUCTURE_INTACT_AFTER_MOVE = "structure_intact_after_move"
    VOLUME_SPIKE_NO_REORDER = "volume_spike_without_reordering"
    BROAD_REPRICING = "broad_repricing"
    SHARP_MOVE_NO_FLIP = "sharp_move_no_flip"
    FLOW_ELEVATED = "flow_elevated"
    NEW_LISTING = "new_listing"
    EXPIRING = "expiring"
    RESOLUTION = "resolution"
    WHALE_FLOW = "whale_flow"
    LIVE_SPORTS = "live_sports"
    GENERIC_MOVE = "generic_move"


class FramingMode(str, Enum):
    MOMENTUM = "momentum"
    TENSION = "tension"
    HIERARCHY = "hierarchy"
    STRUCTURE = "structure"
    DISTRIBUTION = "distribution"
    FLOW = "flow"
    RISK = "risk"


class PerspectiveMode(str, Enum):
    OUTCOME_CENTRIC = "outcome_centric"
    LEADER_CENTRIC = "leader_centric"
    CHALLENGER_CENTRIC = "challenger_centric"
    STRUCTURE_CENTRIC = "structure_centric"
    FLOW_CENTRIC = "flow_centric"
    EVENT_CENTRIC = "event_centric"


class OutputMode(str, Enum):
    SINGLE_SENTENCE_NATURAL = "single_sentence_natural"
    TWO_SENTENCE_EDITORIAL = "two_sentence_editorial"
    COMPACT_SOCIAL = "compact_social"
    MINI_BRIEF = "mini_brief"


# Forbidden: belief, fake causality, hype (case-insensitive substring)
_FORBIDDEN_RE = re.compile(
    r"\b(?:traders?\s+believe|market\s+expects?|investors?\s+are\s+betting|"
    r"confidence\s+is\s+(?:building|rising)|panic\s+buying|conviction\s+is\s+rising|"
    r"the\s+market\s+now\s+sees|likely\s+resolution|clear\s+signal\s+of|"
    r"strong\s+belief\s+in|sentiment\s+is\s+improving|"
    r"market\s+expects\s+peace|investors?\s+are\s+confident)\b",
    re.I,
)

# Ticker-style overuse penalty (we still allow one % clause)
_TICKERISH = re.compile(
    r"^\s*[^.!?]+\([+-]?\d+\s*pp\)\s+on\s+\d+\.?\d*x\s+volume\.?\s*$",
    re.I,
)


@dataclass
class SemanticMarketState:
    """Normalized semantic layer — all generation must derive from this."""

    market_id: str
    market_slug: str
    market_question: str
    signal_type: str
    subject_outcome: str
    subject_label_type: str
    subject_prob: float
    subject_change_pp: float | None
    subject_rank: int
    leader_outcome: str
    leader_prob: float
    leader_changed: bool
    gap_to_leader_pp: float | None
    volume_24h_usd: float
    volume_vs_rolling_avg: float | None
    distribution_shape: str
    event_flags: list[str]
    mandatory_numbers: list[str]
    ladder: list[tuple[str, float]] = field(default_factory=list)
    event_kind: EditorialEventKind = EditorialEventKind.GENERIC_MOVE
    # Optional signal-specific
    hours_left: float | None = None
    whale_usd: float | None = None
    whale_side: str | None = None
    old_price: float | None = None


@dataclass
class EditorialLanguageResult:
    """Result of the editorial language engine."""

    primary_text: str
    output_mode: str
    semantic: SemanticMarketState
    best_score: float
    candidates: list[tuple[str, float, str]]
    framing: str
    perspective: str
    validation_notes: list[str]


def _norm_key(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def build_outcome_ladder(raw_ev: dict) -> list[tuple[str, float]]:
    """Build sorted (name, prob_0_100) ladder from Gamma event."""
    raw_ev = raw_ev or {}
    markets = raw_ev.get("markets") or []

    if len(markets) > 1:
        ladder: list[tuple[str, float]] = []
        for m in markets:
            if m.get("closed") or m.get("resolved"):
                continue
            prices = _parse_prices(m)
            if not prices:
                continue
            yes_p = float(prices[0]) * 100.0
            name = (m.get("groupItemTitle") or m.get("question") or "").strip().rstrip("?")
            if not name or name.lower() in ("yes", "no"):
                continue
            ladder.append((name, yes_p))
        ladder.sort(key=lambda x: -x[1])
        return ladder

    if len(markets) == 1:
        m = markets[0]
        prices = _parse_prices(m)
        outs = m.get("outcomes") or raw_ev.get("outcomes") or []
        if isinstance(outs, str):
            try:
                outs = json.loads(outs)
            except Exception:
                outs = []
        if isinstance(outs, list) and prices and len(outs) == len(prices):
            return [(str(outs[i]), float(prices[i]) * 100.0) for i in range(len(outs))]

    prices = _parse_prices(raw_ev)
    outs = raw_ev.get("outcomes") or []
    if isinstance(outs, str):
        try:
            outs = json.loads(outs)
        except Exception:
            outs = []
    if isinstance(outs, list) and prices and len(outs) == len(prices):
        return [(str(outs[i]), float(prices[i]) * 100.0) for i in range(len(outs))]
    return []


def _find_subject_in_ladder(
    ladder: list[tuple[str, float]],
    leading_outcome: str | None,
    curr_price_01: float,
) -> tuple[str, float, int]:
    """Returns (subject_name, subject_prob_0_100, rank 1-based by probability desc)."""
    if not ladder:
        lo = (leading_outcome or "Outcome").strip()
        return lo, round(float(curr_price_01) * 100.0, 1), 1

    sorted_l = sorted(ladder, key=lambda x: -x[1])
    target_p = round(float(curr_price_01) * 100.0, 1)

    if leading_outcome:
        ln = _norm_key(leading_outcome)
        for j, (name, p) in enumerate(sorted_l):
            nn = _norm_key(name)
            if nn == ln or ln in nn or nn in ln:
                return name, round(p, 1), j + 1

    best_j = min(range(len(sorted_l)), key=lambda i: abs(sorted_l[i][1] - target_p))
    name, p = sorted_l[best_j]
    return name, round(p, 1), best_j + 1


def _classify_distribution(ladder: list[tuple[str, float]], subject_rank: int) -> str:
    if not ladder:
        return "unknown"
    if len(ladder) >= 2:
        top = sorted(ladder, key=lambda x: -x[1])[0][1]
        second = sorted(ladder, key=lambda x: -x[1])[1][1]
        if top >= 55 and (top - second) >= 25:
            return "leader_intact"
        if top < 45:
            return "contested"
        return "competitive"
    return "binary"


def _derive_event_flags(
    state: SemanticMarketState,
) -> None:
    flags: list[str] = []
    ch = state.subject_change_pp or 0.0
    if ch >= 8.0:
        flags.append("sharp_move")
    elif ch >= 3.0:
        flags.append("modest_move")
    else:
        flags.append("marginal_move")

    sr = state.volume_vs_rolling_avg or 0.0
    if sr >= 1.8:
        flags.append("elevated_volume")
    elif sr < 1.0 and sr > 0:
        flags.append("muted_volume")

    if state.subject_rank > 1:
        flags.append("secondary_rising" if ch > 0 else "secondary_soft")
    else:
        flags.append("leader_path")

    if state.gap_to_leader_pp is not None and state.gap_to_leader_pp <= 12:
        flags.append("gap_narrowing")
    elif state.gap_to_leader_pp is not None and state.gap_to_leader_pp > 35:
        flags.append("gap_wide")

    state.event_flags = flags


def _classify_event_kind(sig: str, state: SemanticMarketState) -> EditorialEventKind:
    ladder = state.ladder
    sr = state.subject_rank
    ch = abs(state.subject_change_pp or 0)
    leader_name = state.leader_outcome
    subj = state.subject_outcome
    dist = state.distribution_shape or ""

    if sig == "WHALE_ALERT":
        return EditorialEventKind.WHALE_FLOW
    if sig == "LIVE_SPORTS_SHOCK":
        return EditorialEventKind.LIVE_SPORTS
    if sig == "RESOLUTION":
        return EditorialEventKind.RESOLUTION
    if sig == "NEW_LISTING":
        return EditorialEventKind.NEW_LISTING
    if sig == "EXPIRING_SOON":
        return EditorialEventKind.EXPIRING
    if sig == "THRESHOLD_CROSS":
        return EditorialEventKind.LEADER_FLIP
    if sig == "VOLUME_SURGE" and ch < 3.0:
        return EditorialEventKind.VOLUME_SPIKE_NO_REORDER

    if ladder and len(ladder) >= 2:
        if (
            dist == "leader_intact"
            and ch >= 8.0
            and sr > 1
            and _norm_key(subj) != _norm_key(leader_name)
        ):
            return EditorialEventKind.STRUCTURE_INTACT_AFTER_MOVE

    if ladder and len(ladder) >= 2:
        sorted_l = sorted(ladder, key=lambda x: -x[1])
        top_n = [x[0] for x in sorted_l[:2]]
        if _norm_key(subj) == _norm_key(leader_name) and ch >= 5.0:
            return EditorialEventKind.LEADER_DEFENSE
        if sr > 1 and ch >= 5.0 and _norm_key(subj) != _norm_key(leader_name):
            if ch >= 12.0:
                return EditorialEventKind.CHALLENGER_RALLY
            return EditorialEventKind.SECONDARY_STRENGTHENING
        if sr > 2 and ch >= 3.0:
            return EditorialEventKind.TAIL_EXPANSION

    if ch >= 10.0 and sr == 1:
        return EditorialEventKind.BROAD_REPRICING
    if ch >= 8.0 and sr > 1:
        return EditorialEventKind.SHARP_MOVE_NO_FLIP
    if ch < 3.0 and (state.volume_vs_rolling_avg or 0) >= 2.0:
        return EditorialEventKind.FLOW_ELEVATED
    return EditorialEventKind.GENERIC_MOVE


def normalize_event_to_semantic(event: dict) -> SemanticMarketState | None:
    """Raw pipeline event → SemanticMarketState. Returns None if insufficient data."""
    raw = event.get("raw_data") or {}
    eid = str(event.get("id") or raw.get("id") or "")
    slug = str(raw.get("slug") or "")
    q = (event.get("market") or raw.get("title") or raw.get("question") or "").strip()
    sig = event.get("type") or "UNKNOWN"

    ladder = build_outcome_ladder(raw if isinstance(raw, dict) else {})
    curr = float(event.get("curr_price") or event.get("new_price") or 0.5)
    lo = event.get("leading_outcome")

    subj_name, subj_p, subj_rank = _find_subject_in_ladder(ladder, lo, curr)

    sorted_l = sorted(ladder, key=lambda x: -x[1]) if ladder else []
    if sorted_l:
        leader_name, leader_p = sorted_l[0]
    else:
        leader_name, leader_p = subj_name, subj_p

    gap = None
    if _norm_key(subj_name) != _norm_key(leader_name):
        gap = round(leader_p - subj_p, 1)

    ch_pp = None
    if event.get("change") is not None:
        ch_pp = round(abs(float(event["change"])) * 100.0, 1)

    vol = float(event.get("volume24h") or 0)
    surge = event.get("surge_ratio")
    surge_f = float(surge) if surge is not None else None

    dist = _classify_distribution(ladder, subj_rank)

    # Mandatory numbers for validation (string forms that must appear)
    mand: list[str] = []
    mand.append(str(int(round(subj_p))))
    if ch_pp is not None:
        mand.append(str(int(round(ch_pp))))
    if vol >= 1000:
        if vol >= 1_000_000:
            mand.append(str(round(vol / 1_000_000, 1)))
        else:
            mand.append(str(int(round(vol / 1000))))

    label_type = "named_outcome"
    if subj_name.lower() in ("yes", "no"):
        label_type = "yes_no"

    state = SemanticMarketState(
        market_id=eid,
        market_slug=slug,
        market_question=q,
        signal_type=sig,
        subject_outcome=subj_name,
        subject_label_type=label_type,
        subject_prob=subj_p,
        subject_change_pp=ch_pp,
        subject_rank=subj_rank,
        leader_outcome=leader_name,
        leader_prob=round(leader_p, 1),
        leader_changed=False,
        gap_to_leader_pp=gap,
        volume_24h_usd=vol,
        volume_vs_rolling_avg=surge_f,
        distribution_shape=dist,
        event_flags=[],
        mandatory_numbers=mand,
        ladder=ladder,
        hours_left=event.get("hours_left"),
        whale_usd=float(event["whale_amount"]) if event.get("whale_amount") else None,
        whale_side=(event.get("whale_side") or event.get("whale_outcome") or None),
    )
    if event.get("old_price") is not None:
        state.old_price = float(event["old_price"])

    _derive_event_flags(state)
    state.event_kind = _classify_event_kind(sig, state)
    return state


def _soft_prob_phrase(p: float) -> str:
    """Conservative soft rendering for probabilities."""
    ip = int(round(p))
    if abs(p - round(p)) < 0.05:
        return f"around {ip}%"
    return f"toward {ip}%"


def _vol_activity_phrase(surge: float | None, vol_usd: float) -> str:
    if surge and surge >= 2.0:
        return "as trading activity runs above typical levels"
    if vol_usd >= 500_000:
        return "with elevated participation over the past day"
    if vol_usd >= 100_000:
        return "as activity picks up"
    return "with moderate flow"


def _deterministic_seed(state: SemanticMarketState, editorial_context: dict | None) -> int:
    h = hashlib.sha256(
        f"{state.market_id}|{state.signal_type}|{state.subject_prob}|{time.time()//3600}".encode()
    ).digest()
    return int.from_bytes(h[:4], "big")


def _get_framing_weights() -> dict[str, float]:
    try:
        import config as cfg
        data = cfg.safe_json_load("tweet_performance.json", default={})
        return data.get("framing_weights", {})
    except Exception:
        return {}

def _bandit_select(options: list, weights_dict: dict, seed: int):
    if not options:
        return None
    pool = []
    for opt in options:
        name = str(opt).replace("FramingMode.", "").replace("PerspectiveMode.", "")
        w = weights_dict.get(name, 1.0)
        count = max(1, int(round(w * 10)))
        pool.extend([opt] * count)
    return pool[seed % len(pool)]

def select_framing_perspective(
    state: SemanticMarketState,
    editorial_context: dict | None,
    seed: int,
) -> tuple[FramingMode, PerspectiveMode]:
    """Weighted deterministic selection using historical feedback weights."""
    from editorial_language_families import map_category_to_note_kind, select_framing_from_routing

    if editorial_context and editorial_context.get("editorial_routing_mode") == "event_led":
        return FramingMode.RISK, PerspectiveMode.EVENT_CENTRIC

    kinds = [k for k in FramingMode if k is not FramingMode.RISK]
    persp = [p for p in PerspectiveMode if p is not PerspectiveMode.EVENT_CENTRIC]
    nk = map_category_to_note_kind(editorial_context)

    # Bias: secondary path → tension or momentum + challenger or outcome
    if state.subject_rank > 1:
        fm_fb = FramingMode.TENSION if (seed % 3) != 0 else FramingMode.MOMENTUM
        pm = PerspectiveMode.CHALLENGER_CENTRIC if (seed % 2) == 0 else PerspectiveMode.OUTCOME_CENTRIC
        fm = select_framing_from_routing(nk, seed, fm_fb)
        return fm, pm

    if state.distribution_shape == "leader_intact":
        fm_fb = FramingMode.HIERARCHY if (seed % 2) == 0 else FramingMode.STRUCTURE
        pm = PerspectiveMode.LEADER_CENTRIC if (seed % 3) == 0 else PerspectiveMode.STRUCTURE_CENTRIC
        fm = select_framing_from_routing(nk, seed, fm_fb)
        return fm, pm

    if (state.volume_vs_rolling_avg or 0) >= 2.0:
        fm_fb = FramingMode.FLOW
        pm = PerspectiveMode.FLOW_CENTRIC
        fm = select_framing_from_routing(nk, seed, fm_fb)
        return fm, pm

    weights = _get_framing_weights()
    fm_fb = _bandit_select(kinds, weights, seed)
    pm = _bandit_select(persp, weights, seed)
    fm = select_framing_from_routing(nk, seed, fm_fb)
    return fm, pm


def _fmt_money(usd: float) -> str:
    if usd >= 1_000_000:
        return f"${usd/1_000_000:.1f}M"
    if usd >= 1000:
        return f"${int(round(usd/1000))}k"
    return f"${int(round(usd))}"


def _generate_whale(state: SemanticMarketState) -> list[tuple[str, str]]:
    w = state.whale_usd or 0.0
    side = (state.whale_side or "").strip() or "a side"
    q = state.market_question[:120]
    ip = int(round(state.subject_prob))
    lines = [
        (
            "whale_a",
            f"A large block trade of {_fmt_money(w)} hit this market on the {side} side, "
            f"while implied odds sit near {ip}%. The contract: {q}",
        ),
        (
            "whale_b",
            f"Heavy flow: {_fmt_money(w)} in reported size on {side}, against a backdrop of "
            f"pricing near {ip}% on {q[:100]}",
        ),
    ]
    return lines


def _generate_live_sports(state: SemanticMarketState) -> list[tuple[str, str]]:
    pts = int(round(state.subject_change_pp or 0))
    curr = int(round(state.subject_prob))
    h = state.hours_left
    vol = _fmt_money(state.volume_24h_usd) if state.volume_24h_usd else ""
    tail = f" About {h:.1f}h to resolution." if isinstance(h, (int, float)) else ""
    return [
        (
            "live_a",
            f"In-play repricing: the line has moved sharply ({pts}pp) to near {curr}% "
            f"mid-event, with {vol} in 24-hour traded volume.{tail}",
        ),
        (
            "live_b",
            f"The market is repricing quickly while the event is live — now near {curr}% "
            f"after a {pts}pp move.{tail}",
        ),
    ]


def _generate_resolution(state: SemanticMarketState) -> list[tuple[str, str]]:
    # RESOLUTION often template-only upstream; if we reach here, stay minimal
    sub = state.subject_outcome[:80]
    return [
        (
            "res_a",
            f"Resolved positioning: {sub} — the market has cleared at this outcome "
            f"for: {state.market_question[:100]}",
        ),
    ]


def _narrative_multi_outcome(
    state: SemanticMarketState,
    fm: FramingMode,
    pm: PerspectiveMode,
) -> list[tuple[str, str]]:
    sub = state.subject_outcome[:90]
    lead = state.leader_outcome[:90]
    lp = int(round(state.leader_prob))
    gap = state.gap_to_leader_pp
    vol_note = _vol_activity_phrase(state.volume_vs_rolling_avg, state.volume_24h_usd)
    ch = int(round(state.subject_change_pp or 0))

    cands: list[tuple[str, str]] = []

    sp = _soft_prob_phrase(state.subject_prob)
    if pm == PerspectiveMode.OUTCOME_CENTRIC and state.subject_rank > 1:
        cands.append(
            (
                "m_outcome_a",
                f"The {sub} path is gaining traction, with odds {sp.lower()}, {vol_note}, though {lead} still leads at about {lp}%.",
            )
        )
    if pm == PerspectiveMode.LEADER_CENTRIC or fm == FramingMode.HIERARCHY:
        cands.append(
            (
                "m_leader_a",
                f"{lead} remains the dominant priced outcome at about {lp}%, even as {sub} firms to near {int(round(state.subject_prob))}% on a {ch}pp move.",
            )
        )
    if fm == FramingMode.TENSION and gap is not None:
        cands.append(
            (
                "m_tension_a",
            f"{sub} is advancing as a challenger — now near {int(round(state.subject_prob))}% — while {lead} stays in front by roughly {int(round(gap))} percentage points.",
            )
        )
    if fm == FramingMode.STRUCTURE:
        cands.append(
            (
                "m_struct_a",
            f"The broader hierarchy is unchanged at the top, but {sub} has strengthened toward {int(round(state.subject_prob))}% {vol_note}.",
            )
        )

    # Fallback narrative
    if not cands:
        cands.append(
            (
                "m_generic_a",
                f"{sub} is repricing toward {int(round(state.subject_prob))}% after about {ch}pp of movement, {vol_note}.",
            )
        )
    return cands


def _narrative_binary(
    state: SemanticMarketState,
) -> list[tuple[str, str]]:
    q_short = state.market_question[:100]
    p = int(round(state.subject_prob))
    ch = int(round(state.subject_change_pp or 0))
    sub = state.subject_outcome
    vol_note = _vol_activity_phrase(state.volume_vs_rolling_avg, state.volume_24h_usd)

    return [
        (
            "bin_a",
            f"This contract now prices roughly a {p}% implied probability on '{sub}' for: {q_short} — a {ch}pp move {vol_note}.",
        ),
        (
            "bin_b",
            f"Odds on '{sub}' have shifted to near {p}% ({ch}pp), {vol_note}, in: {q_short}",
        ),
        (
            "bin_c",
            f"Repricing on '{sub}': now near {p}% after a {ch}pp adjustment — {q_short}",
        ),
    ]


def _expiring_variants(state: SemanticMarketState) -> list[tuple[str, str]]:
    p = int(round(state.subject_prob))
    h = state.hours_left
    q = state.market_question[:120]
    ht = f"{h:.0f}h" if isinstance(h, (int, float)) else "soon"
    return [
        (
            "ex_a",
            f"Closing window ({ht}): {q} — still priced near {p}% with meaningful uncertainty.",
        ),
    ]


def generate_candidate_variants(
    state: SemanticMarketState,
    editorial_context: dict | None,
    memory: "LexicalMemory",
    mode: OutputMode,
) -> list[tuple[str, str]]:
    """Multi-variant generation: sentence-family matrix first, then legacy paths, then safe fallback."""
    from editorial_language_families import (
        LexicalRotator,
        build_family_matrix_candidates,
        derive_story_type,
        _safe_narrative_fallback,
    )

    seed = _deterministic_seed(state, editorial_context)
    fm, pm = select_framing_perspective(state, editorial_context, seed)

    rot = LexicalRotator(memory.data, state.market_id or state.market_slug or "global")
    story = derive_story_type(state)
    matrix = build_family_matrix_candidates(state, story, fm, mode, rot)

    sig = state.signal_type

    if sig == "WHALE_ALERT" and state.whale_usd:
        return _generate_whale(state)
    if sig == "LIVE_SPORTS_SHOCK":
        return _generate_live_sports(state)
    if sig == "RESOLUTION":
        return _generate_resolution(state)
    if sig == "EXPIRING_SOON":
        return _expiring_variants(state)

    nl_extra: list[tuple[str, str]] = []
    if sig == "NEW_LISTING":
        nl_extra = build_new_listing_families(state, mode, seed, rot)

    legacy: list[tuple[str, str]] = []
    if state.ladder and len(state.ladder) >= 3:
        legacy = _narrative_multi_outcome(state, fm, pm)
    elif state.ladder and len(state.ladder) == 2:
        legacy = _narrative_multi_outcome(state, fm, pm) + _narrative_binary(state)
    else:
        legacy = _narrative_binary(state)

    out: list[tuple[str, str]] = []
    if nl_extra:
        out.extend(nl_extra)
    if matrix:
        out.extend(matrix)
    out.extend(legacy)
    if not out:
        out.append(("safe_fb", _safe_narrative_fallback(state, rot, lane_index=seed)))
    return out


def _split_two_sentences(text: str) -> str:
    if text.count(".") >= 1:
        parts = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)
        if len(parts) == 2:
            return parts[0].strip() + " " + parts[1].strip()
    # synthetic split at comma
    m = re.search(r", (?:though|while|with|as)\b", text)
    if m:
        i = m.start()
        return text[:i].strip() + ". " + text[i + 2 :].strip()
    return text


def _compact_social(text: str) -> str:
    """
    Lightweight editorial update — natural rhythm, clarity.
    No character cap: do not force ticker-style compression.
    """
    return text.strip()


def _mini_brief(text: str, state: SemanticMarketState) -> str:
    extra = ""
    if state.gap_to_leader_pp is not None and state.subject_rank > 1:
        extra = (
            f" The move narrows the distance to the lead but does not reorder the top outcome."
        )
    return text + extra


def _sentence_count(text: str) -> int:
    return len(re.findall(r"(?<!\d)[.!?]+(?:\s|$)", text))


def _ensure_two_sentence(text: str, state: SemanticMarketState) -> str:
    """Prefer intact two-sentence families; avoid splitting a single editorial line mid-clause."""
    if _sentence_count(text) >= 2:
        return text
    lead = (state.leader_outcome or "").strip()
    lp = int(round(state.leader_prob))
    if lead:
        return (
            text.rstrip()
            + f" {lead.capitalize()} remains the top-priced path at about {lp}%."
        )
    return text + " The broader ranking is unchanged."


def apply_output_mode(
    text: str,
    mode: OutputMode,
    state: SemanticMarketState,
    memory: LexicalMemory | None = None,
) -> str:
    if mode == OutputMode.SINGLE_SENTENCE_NATURAL:
        return text
    if mode == OutputMode.TWO_SENTENCE_EDITORIAL:
        if _sentence_count(text) >= 2:
            return text
        # Try safe boundary split only when it yields two full sentences
        split_try = _split_two_sentences(text)
        if _sentence_count(split_try) >= 2:
            return split_try
        if state.signal_type == "NEW_LISTING":
            return split_try if _sentence_count(split_try) >= 2 else text
        return _ensure_two_sentence(text, state)
    if mode == OutputMode.COMPACT_SOCIAL:
        return _compact_social(text)
    if mode == OutputMode.MINI_BRIEF:
        if state.signal_type == "NEW_LISTING":
            if _sentence_count(text) >= 2:
                return text.strip()
            from editorial_language_families import LexicalRotator

            md = memory.data if memory is not None else {}
            rot = LexicalRotator(md, state.market_id or state.market_slug or "x")
            text = text.rstrip() + " " + listing_mini_second_sentence(state, rot)
            return text.strip()
        return _mini_brief(text, state)
    return text


def validate_output(text: str, state: SemanticMarketState) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    t = text.lower()
    if _FORBIDDEN_RE.search(text):
        reasons.append("forbidden_belief_or_hype_language")
    if _TICKERISH.match(text.strip()):
        reasons.append("ticker_style")

    # Mandatory numbers: at least subject prob integer
    sub_int = str(int(round(state.subject_prob)))
    if sub_int not in text and str(round(state.subject_prob, 1)) not in text:
        # allow "around X%" with X
        if not re.search(rf"\b{sub_int}\s*%", text):
            reasons.append("missing_subject_probability")

    if state.subject_change_pp is not None and state.subject_change_pp >= 5.0:
        cpp = str(int(round(state.subject_change_pp)))
        if cpp not in text and cpp + "pp" not in text.lower().replace(" ", ""):
            # soft fail — move may be implied
            pass

    return (len(reasons) == 0), reasons


def score_candidate(
    text: str,
    state: SemanticMarketState,
    memory: "LexicalMemory",
    output_mode: OutputMode | None = None,
    candidate_label: str | None = None,
) -> float:
    """Weighted score; higher is better."""
    memory.load()
    score = 5.0
    ok, reasons = validate_output(text, state)
    if not ok:
        score -= 2.5 * len(reasons)
    # naturalness heuristics
    wc = len(text.split())
    if 18 <= wc <= 55:
        score += 0.8
    if ", though" in text or ", while" in text:
        score += 0.4
    if output_mode == OutputMode.TWO_SENTENCE_EDITORIAL and _sentence_count(text) >= 2:
        score += 0.5
    if "\n\n" in text:
        score += 0.22
    story = derive_story_type(state)
    score += story_family_label_bonus(story, candidate_label)
    score += confidence_score_adjustment(state, story, candidate_label)
    # repetition penalty
    score -= memory.repetition_penalty(text)
    score -= semantic_repetition_penalty_recent(memory.data, text)
    score -= semantic_cluster_diversity_penalty(text)
    score -= register_repetition_penalty_recent(memory.data, text)
    score -= numeric_penalty_for_scoring(text, output_mode, signal_type=state.signal_type)
    score += firm_numeric_bonus(text)
    score -= hedge_density_penalty(text)
    score += firm_but_safe_language_bonus(text)
    # Deprioritize ticker / internal-summary phrasing (publish guard patterns)
    lg = legacy_pattern_hits(text)
    if lg:
        score -= min(6.0, 1.4 * len(lg))
    # NEW_LISTING: prefer registry families over generic matrix / fallback
    if state.signal_type == "NEW_LISTING" and candidate_label and candidate_label.startswith(
        "nl_"
    ):
        score += 1.25
    if state.signal_type == "NEW_LISTING":
        tl = text.lower()
        for g in LISTING_GENERIC_VERB_PENALTY:
            if g in tl:
                score -= 0.85
                break
        if "snapshot:" in tl and candidate_label and not candidate_label.startswith("nl_"):
            score -= 1.15
        if (
            candidate_label
            and not candidate_label.startswith("nl_")
            and (candidate_label.startswith("bin_") or candidate_label.startswith("m_"))
        ):
            score -= 0.45
    score += score_presentation_quality(text)
    if "\n\n" in text:
        _hl, _bd = text.split("\n\n", 1)
        score -= headline_body_overlap_penalty(_hl, _bd)
    score += style_consistency_bonus(text)
    score -= soft_number_penalty(text)
    score -= register_penalty_for_scoring(
        text, role="body", signal_type=state.signal_type or ""
    )
    score -= polish_penalty_for_scoring(
        text, role="body", memory_data=memory.data
    )
    score += polish_bonus_for_scoring(text, role="body")
    score += fluency_bonus_for_scoring(text)
    score -= fluency_penalty_for_scoring(text)
    score += firm_editorial_register_bonus(text)
    for _ in style_regression_hits(text):
        score -= 0.28
    # hallucination risk: too many numbers not in mandatory
    nums = re.findall(r"\b\d{1,3}\s*%", text)
    mand = set(state.mandatory_numbers)
    for n in nums:
        d = re.sub(r"\s+", "", n.replace("%", ""))
        if d not in mand and d not in "".join(mand):
            score -= 0.3
    return max(0.0, score)


class LexicalMemory:
    """Lightweight phrase / frame memory to reduce repetition."""

    def __init__(self, path: str = _LEXICAL_MEMORY_PATH):
        self.path = path
        self.data: dict[str, Any] = {"phrases": [], "frames": [], "ts": 0}

    def load(self) -> None:
        self.data = cfg.safe_json_load(self.path, default=lambda: {"phrases": [], "frames": []})
        if not isinstance(self.data, dict):
            self.data = {"phrases": [], "frames": []}

    def save(self) -> None:
        self.data["ts"] = time.time()
        try:
            cfg.atomic_json_write(self.path, self.data)
        except Exception as e:
            bot_logger.debug(f"[LexicalMemory] save skipped: {e}")

    def repetition_penalty(self, text: str) -> float:
        self.load()
        phrases = self.data.get("phrases") or []
        pen = 0.0
        tl = text.lower()
        for p in phrases[-40:]:
            if len(p) > 12 and p.lower() in tl:
                pen += 0.35
        try:
            from editorial_language_families import SECONDARY_RISING_VERBS

            for m in SECONDARY_RISING_VERBS:
                if m in tl:
                    recent = self.data.get("movement_verbs") or []
                    if m in recent[-10:]:
                        pen += 0.45
        except Exception:
            pass
        recent_lp = self.data.get("listing_phrases") or []
        for m in LISTING_ROTATION_MARKERS:
            if m in tl and m in recent_lp[-18:]:
                pen += 0.42
        for key in ("cadence", "perspectives"):
            recent = self.data.get(key) or []
            last = recent[-6:] if recent else []
            if len(last) >= 3 and len(set(last[-3:])) == 1:
                pen += 0.2
        return min(pen, 3.0)

    def record(
        self,
        text: str,
        framing: str,
        perspective: str | None = None,
        cadence_label: str | None = None,
    ) -> None:
        self.load()
        words = [w for w in re.findall(r"[A-Za-z]+", text.lower()) if len(w) > 3][:12]
        for i in range(len(words) - 2):
            self.data.setdefault("phrases", []).append(" ".join(words[i : i + 3]))
        self.data.setdefault("frames", []).append(framing)
        if perspective:
            self.data.setdefault("perspectives", []).append(perspective)
            self.data["perspectives"] = (self.data.get("perspectives") or [])[-120:]
        if cadence_label:
            self.data.setdefault("cadence", []).append(cadence_label)
            self.data["cadence"] = (self.data.get("cadence") or [])[-120:]
        tl = text.lower()
        try:
            from editorial_language_families import SECONDARY_RISING_VERBS

            for m in SECONDARY_RISING_VERBS:
                if m in tl:
                    self.data.setdefault("movement_verbs", []).append(m)
                    break
        except Exception:
            pass
        try:
            for m in LISTING_ROTATION_MARKERS:
                if m in tl:
                    self.data.setdefault("listing_phrases", []).append(m)
                    break
        except Exception:
            pass
        try:
            record_semantic_clusters_for_text(self.data, text)
        except Exception:
            pass
        try:
            record_opening_shape_for_text(self.data, text)
        except Exception:
            pass
        self.data["phrases"] = (self.data.get("phrases") or [])[-500:]
        self.data["frames"] = (self.data.get("frames") or [])[-200:]
        self.data["movement_verbs"] = (self.data.get("movement_verbs") or [])[-200:]
        self.save()


def resolve_output_mode(editorial_context: dict | None, seed: int = 0) -> OutputMode:
    """Map content_strategy note routing + config to OutputMode."""
    from editorial_language_families import map_category_to_note_kind, select_output_mode_from_routing

    default = getattr(cfg, "EDITORIAL_LANGUAGE_OUTPUT_MODE", "compact_social")
    base = next((om for om in OutputMode if om.value == default), None) or OutputMode.COMPACT_SOCIAL
    nk_mod = map_category_to_note_kind(editorial_context)
    routed = select_output_mode_from_routing(nk_mod, seed, base)
    if not editorial_context:
        return routed
    ctx = editorial_context.get("_strategy_ctx")
    if ctx is None:
        return routed
    try:
        sval = ctx.structure.value if hasattr(ctx.structure, "value") else str(ctx.structure)
        if sval in ("QUESTION_END", "DECLARATIVE", "CONTEXT_NOTE"):
            return OutputMode.TWO_SENTENCE_EDITORIAL
    except Exception:
        pass
    return routed


def _minimal_safe_narrative(state: SemanticMarketState) -> str:
    """Last-resort line: grounded, no dashboard structure."""
    sub = (state.subject_outcome or "This outcome")[:90]
    p = int(round(state.subject_prob))
    return (
        f"Pricing on '{sub}' sits near {p}% in this market, "
        f"with the tone still developing and no change to the core facts."
    )


def _apply_body_polish_pipeline(
    presented: str, memory: LexicalMemory
) -> tuple[str | None, PolishGuardResult | None]:
    """Presentation-only polish + guard. Returns (text, failed_guard_if_any)."""
    pp = apply_editorial_polish_pass(
        presented, role="body", memory_data=memory.data
    )
    t = pp.text
    pg = evaluate_polish_guard(t, role="body", memory_data=memory.data)
    if pg.should_reject:
        return None, pg
    return t, None


def _apply_fluency_layer_safe(
    polished: str,
    state: SemanticMarketState,
    seed: int,
    memory: LexicalMemory,
    event: dict | None = None,
) -> str:
    """
    Controlled fluency after polish + register. Reverts to polished on any safety fail.
    Outcome emphasis runs before fluency when dominance holds; fluency must not bury the anchor.
    """
    from outcome_emphasis_layer import (
        _preserve_numeric_payload,
        apply_outcome_emphasis_transform,
        dominance_from_semantic_state,
        outcome_leads_sentence,
    )

    base_for_fluency = polished
    dom, anchor, dom_h = dominance_from_semantic_state(state, event)
    emphasized_ok = False
    if dom and anchor and getattr(cfg, "USE_OUTCOME_EMPHASIS_LAYER", True):
        em = apply_outcome_emphasis_transform(polished, anchor, domain=dom_h)
        if _preserve_numeric_payload(polished, em):
            base_for_fluency = em
            emphasized_ok = True

    mand = list(state.mandatory_numbers or [])
    fr = apply_controlled_fluency(
        base_for_fluency,
        mand,
        seed=seed,
        memory_data=memory.data,
    )
    candidate = fr.text if fr.applied else base_for_fluency
    fs = evaluate_fluency_semantic_safety(
        candidate,
        mandatory_numbers=mand,
        baseline_text=base_for_fluency,
    )
    if fs.should_reject:
        return base_for_fluency
    if (
        dom
        and anchor
        and emphasized_ok
        and not outcome_leads_sentence(candidate, anchor)
    ):
        return base_for_fluency
    if fr.applied:
        pg2 = evaluate_polish_guard(
            candidate, role="body", memory_data=memory.data
        )
        if pg2.should_reject:
            return base_for_fluency
        ok, _ = validate_output(candidate, state)
        if not ok:
            return base_for_fluency
    return candidate


def _waterfall_rank(
    scored: list[tuple[str, float, str]],
    state: SemanticMarketState,
) -> list[tuple[str, float, str]]:
    ranked = sorted(scored, key=lambda x: -x[1])
    if state.signal_type != "NEW_LISTING":
        return ranked
    nl = [x for x in ranked if x[0].startswith("nl_")]
    rest = [x for x in ranked if not x[0].startswith("nl_")]
    return nl + rest if nl else ranked


def _select_editorial_candidate_waterfall(
    scored: list[tuple[str, float, str]],
    state: SemanticMarketState,
    memory: LexicalMemory,
    mode: OutputMode,
    seed: int,
    event: dict | None = None,
) -> tuple[str, float, str, dict[str, Any]]:
    from editorial_language_families import LexicalRotator, _safe_narrative_fallback

    stats: dict[str, Any] = {
        "candidates_total": len(scored),
        "rejected_semantic": 0,
        "rejected_guard": 0,
        "guard_reasons": [],
        "fallback_used": False,
    }
    ranked = _waterfall_rank(scored, state)

    for label, sc, txt in ranked:
        primary = apply_output_mode(txt, mode, state, memory=memory)
        ok, _ = validate_output(primary, state)
        if not ok:
            stats["rejected_semantic"] += 1
            continue
        presented = apply_main_post_presentation(primary, mode, state, seed=seed)
        ok2, _ = validate_output(presented, state)
        if not ok2:
            stats["rejected_semantic"] += 1
            continue
        guard = evaluate_style_guard(presented)
        if guard.should_reject:
            stats["rejected_guard"] += 1
            stats["guard_reasons"].append(
                {
                    "label": label,
                    "hard": list(guard.hard_forbidden_hits),
                    "soft": list(guard.regression_hits),
                }
            )
            continue
        narr = evaluate_narrative_quality_guard(
            presented, output_mode=mode, signal_type=state.signal_type
        )
        if narr.should_reject:
            stats["rejected_guard"] += 1
            stats["guard_reasons"].append(
                {
                    "label": label,
                    "narrative": list(narr.hard_forbidden_hits),
                }
            )
            continue
        polished, pg_fail = _apply_body_polish_pipeline(presented, memory)
        if polished is None:
            stats["rejected_guard"] += 1
            pg = pg_fail or evaluate_polish_guard(
                presented, role="body", memory_data=memory.data
            )
            stats["guard_reasons"].append(
                {
                    "label": label,
                    "polish": pg.reasons
                    + pg.ratio_hits
                    + pg.slot_hits
                    + pg.micro_hits
                    + pg.headline_hits,
                }
            )
            continue
        reg = evaluate_register_guard(
            polished, role="body", signal_type=state.signal_type or ""
        )
        if reg.should_reject:
            stats["rejected_guard"] += 1
            stats["guard_reasons"].append(
                {
                    "label": label,
                    "register": reg.warnings
                    + reg.microstructure_hits
                    + reg.turnover_cluster_hits
                    + reg.ticker_hits,
                }
            )
            continue
        out = _apply_fluency_layer_safe(polished, state, seed, memory, event)
        presented = apply_hedge_tightening(out)
        return (label, sc, presented, stats)

    stats["fallback_used"] = True
    rot = LexicalRotator(memory.data, state.market_id or state.market_slug or "global")
    fb = _safe_narrative_fallback(state, rot, lane_index=seed)
    primary = apply_output_mode(fb, mode, state, memory=memory)
    presented = apply_main_post_presentation(primary, mode, state, seed=seed)
    ok_fb, _ = validate_output(presented, state)
    if (
        ok_fb
        and not evaluate_style_guard(presented).should_reject
        and not evaluate_narrative_quality_guard(
            presented, output_mode=mode, signal_type=state.signal_type
        ).should_reject
    ):
        pol, _pgf = _apply_body_polish_pipeline(presented, memory)
        if pol is not None and not evaluate_register_guard(
            pol, role="body", signal_type=state.signal_type or ""
        ).should_reject:
            out = _apply_fluency_layer_safe(pol, state, seed, memory, event)
            presented = apply_hedge_tightening(out)
            best_score = score_candidate(
                presented, state, memory, output_mode=mode, candidate_label="safe_fallback"
            )
            return ("safe_fallback", best_score, presented.strip(), stats)

    plain = polish_surface_text(primary, is_reply=False)
    if (
        validate_output(plain, state)[0]
        and not evaluate_style_guard(plain).should_reject
        and not evaluate_narrative_quality_guard(
            plain, output_mode=mode, signal_type=state.signal_type
        ).should_reject
    ):
        pol, _pgf = _apply_body_polish_pipeline(plain, memory)
        if pol is not None and not evaluate_register_guard(
            pol, role="body", signal_type=state.signal_type or ""
        ).should_reject:
            out = _apply_fluency_layer_safe(pol, state, seed, memory, event)
            plain = apply_hedge_tightening(out)
            best_score = score_candidate(
                plain, state, memory, output_mode=mode, candidate_label="safe_fallback_plain"
            )
            return ("safe_fallback_plain", best_score, plain.strip(), stats)

    minimal = polish_surface_text(_minimal_safe_narrative(state), is_reply=False)
    polm, _pgm = _apply_body_polish_pipeline(minimal, memory)
    if polm is not None and not evaluate_register_guard(
        polm, role="body", signal_type=state.signal_type or ""
    ).should_reject:
        minimal = apply_hedge_tightening(
            _apply_fluency_layer_safe(polm, state, seed, memory, event)
        )
    elif polm is not None:
        minimal = polm
    best_score = score_candidate(
        minimal, state, memory, output_mode=mode, candidate_label="safe_fallback_minimal"
    )
    return ("safe_fallback_minimal", best_score, minimal.strip(), stats)


def build_editorial_language(
    event: dict,
    editorial_context: dict | None = None,
) -> EditorialLanguageResult | None:
    """
    Main entry: structured event dict → best editorial string + metadata.
    Returns None when the engine declines (caller uses template/AI path).
    """
    sig = event.get("type") or ""
    if sig in getattr(cfg, "EDITORIAL_LANGUAGE_SKIP_SIGNALS", ()):
        return None

    try:
        state = normalize_event_to_semantic(event)
    except Exception as e:
        bot_logger.warning(f"[EditorialLanguage] normalize failed: {e}")
        return None
    if state is None:
        return None

    seed = _deterministic_seed(state, editorial_context)
    fm, pm = select_framing_perspective(state, editorial_context, seed)
    mode = resolve_output_mode(editorial_context, seed)

    memory = LexicalMemory()
    memory.load()

    # Deterministic structural editorial decision engine (single-sentence contract).
    # Replaces the legacy multi-variant family matrix output logic.
    realization_log: dict[str, Any] = {
        "realization_attempted": True,
        "realization_valid": False,
        "validation_reason": None,
        "metrics_sanitized": False,
        "title_complete": None,
        "reply_skipped_due_to_invalid_output": False,
        "fallback_regeneration_attempted": False,
    }
    try:
        from editorial_decision_engine import (
            RealizationFailure,
            generate_editorial_text as _det_generate,
            is_title_complete,
            market_classifier,
            validate_structural_metrics,
        )

        _tc, _twhy = is_title_complete(event)
        realization_log["title_complete"] = bool(_tc)
        # metric sanity check (used for observability only; generator may omit)
        _mtype, _sigs = market_classifier(event)
        _m_ok, _m_info = validate_structural_metrics(event, _sigs)
        realization_log["metrics_sanitized"] = bool(_m_info.get("metrics_sanitized"))

        try:
            primary = _det_generate(event, editorial_context=editorial_context, strict=False).strip()
            realization_log["realization_valid"] = True
            realization_log["validation_reason"] = "ok"
        except RealizationFailure as e:
            realization_log["fallback_regeneration_attempted"] = True
            # One strict regeneration attempt (simpler, safer naturalization).
            try:
                primary = _det_generate(event, editorial_context=editorial_context, strict=True).strip()
                realization_log["realization_valid"] = True
                realization_log["validation_reason"] = f"regenerated_strict_after:{str(e)[:120]}"
            except RealizationFailure as e2:
                realization_log["realization_valid"] = False
                realization_log["validation_reason"] = f"invalid_output_failure:{str(e2)[:160]}"
                raise
    except RealizationFailure:
        # Propagate hard failures to the caller so the publish loop can skip.
        raise
    except Exception as e:
        bot_logger.warning(f"[EditorialRealization] primary_generation_failed: {e}")
        return None

    if not primary:
        return None

    best_label = "det_structural"
    best_score = score_candidate(primary, state, memory, output_mode=mode, candidate_label=best_label)
    scored: list[tuple[str, float, str]] = [(best_label, best_score, primary)]
    notes: list[str] = []
    qstats = {
        "candidates_total": 1,
        "rejected_semantic": 0,
        "rejected_guard": 0,
        "fallback_used": False,
        "guard_reasons": [],
    }
    _cov_story = derive_story_type(state)
    bot_logger.info(
        f"[EditorialCoverage] story_type={_cov_story.value} "
        f"confidence={classification_confidence(state, _cov_story):.2f} "
        f"market_shape={infer_market_shape(state).value} "
        f"sparse_input={should_use_sparse_mode(state)} "
        f"fallback_used={qstats.get('fallback_used')} selected_label={best_label}"
    )

    # Hard realization contract: if a downstream style guard rejects, we do NOT publish a
    # generic fallback. Treat as invalid realization failure (main loop may skip candidate).
    final_guard = evaluate_style_guard(primary)
    if final_guard.should_reject:
        try:
            from editorial_decision_engine import RealizationFailure

            realization_log["realization_valid"] = False
            realization_log["validation_reason"] = "style_guard_reject"
            raise RealizationFailure("style_guard_reject")
        except Exception:
            return None

    legacy_bad, legacy_hits = is_legacy_publish_style(primary)
    bot_logger.info(
        f"[EditorialPublish] trace signal={state.signal_type} story={state.event_kind.value} "
        f"framing={fm.value} perspective={pm.value} mode={mode.value} "
        f"selected_label={best_label} score={best_score:.2f} "
        f"quality_total={qstats['candidates_total']} "
        f"rejected_semantic={qstats['rejected_semantic']} "
        f"rejected_guard={qstats['rejected_guard']} "
        f"fallback_used={qstats['fallback_used']} "
        f"top_candidates={[(l, round(s, 2)) for l, s, _ in scored[:6]]}"
    )
    if qstats.get("guard_reasons"):
        bot_logger.info(
            f"[EditorialQuality] guard_rejections={qstats['guard_reasons'][:8]}"
        )
    if legacy_bad:
        bot_logger.warning(
            f"[EditorialPublish] legacy_pattern_after_selection "
            f"hits={legacy_hits} preview={primary[:200]!r}"
        )

    try:
        bot_logger.info(
            "[EditorialRealization] %s",
            json.dumps(json_safe(realization_log), ensure_ascii=False),
        )
    except Exception:
        pass

    memory.record(primary, f"{fm.value}:{pm.value}", perspective=pm.value, cadence_label=mode.value)

    return EditorialLanguageResult(
        primary_text=primary.strip(),
        output_mode=mode.value,
        semantic=state,
        best_score=best_score,
        candidates=scored,
        framing=fm.value,
        perspective=pm.value,
        validation_notes=notes,
    )
