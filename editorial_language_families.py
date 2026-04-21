"""
editorial_language_families.py — Sentence family matrix, strategy routing, lexical rotation.

Meaning stays data-bound; expressive range expands via fixed families + safe clusters.
Imported lazily from editorial_language_engine to avoid circular imports at module load.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

# editorial_language_engine imported lazily in helpers where needed for types


class StoryType(str, Enum):
    """Narrative keys for the sentence family matrix."""

    CHALLENGER_RISING = "challenger_rising"
    LEADER_UNCHANGED = "leader_unchanged"
    LEADER_FLIP = "leader_flip"
    SHARP_MOVE_NO_FLIP = "sharp_move_no_flip"
    VOLUME_SPIKE_WITHOUT_REORDERING = "volume_spike_without_reordering"
    TAIL_EXPANSION = "tail_expansion"
    GAP_NARROWING = "gap_narrowing"
    STRUCTURE_INTACT_AFTER_MOVE = "structure_intact_after_move"
    LEADER_DEFENSE = "leader_defense"
    SECONDARY_STRENGTHENING = "secondary_strengthening"
    SLOW_DRIFT = "slow_drift"
    MUTED_REPRICING = "muted_repricing"
    FLAT_STABILIZATION = "flat_stabilization"
    BINARY_NEAR_EVEN = "binary_near_even"
    DOMINANT_OUTCOME_HOLD = "dominant_outcome_hold"
    CROWDED_TOP = "crowded_top"
    LOW_LIQUIDITY_DISTORTION = "low_liquidity_distortion"
    WEAK_CHALLENGER_PRESSURE = "weak_challenger_pressure"
    LOW_INFORMATION_LISTING = "low_information_listing"
    SPARSE_SIGNAL_MARKET = "sparse_signal_market"
    BROAD_COMPRESSION = "broad_compression"
    SPREAD_TIGHTENING_NO_REORDER = "spread_tightening_no_reorder"
    LEADER_SOFTENING_NO_FLIP = "leader_softening_no_flip"
    GENERIC = "generic"


class EditorialNoteKind(str, Enum):
    """Editorial note kinds routed from content_strategy (ContentCategory)."""

    MOMENTUM_NOTE = "momentum_note"
    STRUCTURE_NOTE = "structure_note"
    TENSION_NOTE = "tension_note"
    LEADER_WATCH = "leader_watch"
    CHALLENGER_WATCH = "challenger_watch"
    DISTRIBUTION_NOTE = "distribution_note"
    FLOW_NOTE = "flow_note"
    ROTATION_NOTE = "rotation_note"


# ContentCategory.value → EditorialNoteKind
_CATEGORY_TO_NOTE: dict[str, EditorialNoteKind] = {
    "quick_pulse": EditorialNoteKind.MOMENTUM_NOTE,
    "sentiment_narrative": EditorialNoteKind.TENSION_NOTE,
    "pattern_discovery": EditorialNoteKind.ROTATION_NOTE,
    "capital_flow": EditorialNoteKind.FLOW_NOTE,
    "lateral_discovery": EditorialNoteKind.DISTRIBUTION_NOTE,
}

# Note kind → (preferred FramingMode values, preferred OutputMode values)
_NOTE_ROUTING: dict[EditorialNoteKind, tuple[tuple[str, ...], tuple[str, ...]]] = {
    EditorialNoteKind.MOMENTUM_NOTE: (
        ("momentum", "flow"),
        ("single_sentence_natural", "compact_social"),
    ),
    EditorialNoteKind.STRUCTURE_NOTE: (
        ("structure", "hierarchy"),
        ("single_sentence_natural", "mini_brief"),
    ),
    EditorialNoteKind.TENSION_NOTE: (
        ("tension", "hierarchy"),
        ("two_sentence_editorial", "mini_brief"),
    ),
    EditorialNoteKind.LEADER_WATCH: (
        ("hierarchy",),
        ("single_sentence_natural", "two_sentence_editorial"),
    ),
    EditorialNoteKind.CHALLENGER_WATCH: (
        ("momentum", "tension"),
        ("two_sentence_editorial", "compact_social"),
    ),
    EditorialNoteKind.DISTRIBUTION_NOTE: (
        ("structure", "distribution"),
        ("mini_brief", "single_sentence_natural"),
    ),
    EditorialNoteKind.FLOW_NOTE: (
        ("flow", "momentum"),
        ("single_sentence_natural", "compact_social"),
    ),
    EditorialNoteKind.ROTATION_NOTE: (
        ("tension", "structure"),
        ("two_sentence_editorial", "mini_brief"),
    ),
}

# Lexical clusters — semantic lock: same situation, different surface
SECONDARY_RISING_VERBS = (
    "gaining traction",
    "building momentum",
    "moving higher",
    "advancing",
    "firming",
    "strengthening",
)

LEADER_UNCHANGED_PHRASES = (
    "though {lead} still leads",
    "while {lead} remains dominant",
    "with leadership unchanged at the top",
    "leaving {lead} in front",
    "without dislodging {lead}",
)

STRUCTURE_INTACT_PHRASES = (
    "the order of outcomes is unchanged",
    "the ranking is stable",
    "the same outcome still leads",
    "no change in the top position",
)


@dataclass
class LexicalRotator:
    """Pick least-recently-used phrasing per cluster using memory snapshot."""

    memory_data: dict[str, Any]
    market_key: str

    def _recent_for(self, key: str) -> list[str]:
        k = f"lex:{self.market_key}:{key}"
        return list(self.memory_data.get(k) or [])

    def _push(self, key: str, phrase: str, cap: int = 24) -> None:
        k = f"lex:{self.market_key}:{key}"
        lst = list(self.memory_data.get(k) or [])
        lst.append(phrase[:120])
        self.memory_data[k] = lst[-cap:]

    def pick_secondary_verb(self) -> str:
        return self._pick_from(SECONDARY_RISING_VERBS, "sec_verb")

    def pick_leader_phrase(self, lead: str) -> str:
        raw = self._pick_from(LEADER_UNCHANGED_PHRASES, "lead_phr")
        return raw.format(lead=lead)

    def pick_structure_phrase(self) -> str:
        return self._pick_from(STRUCTURE_INTACT_PHRASES, "struct_phr")

    def _pick_from(self, options: tuple[str, ...], bucket: str) -> str:
        recent = self._recent_for(bucket)
        for opt in options:
            if opt not in recent[-6:]:
                self._push(bucket, opt)
                return opt
        # rotate by hash if all recently used
        h = int(hashlib.md5(f"{bucket}|{self.market_key}".encode()).hexdigest()[:8], 16)
        return options[h % len(options)]


def derive_story_type(state: Any) -> StoryType:
    """Map semantic state → StoryType for family matrix."""
    from editorial_language_engine import EditorialEventKind

    sig = getattr(state, "signal_type", "") or ""
    flags = getattr(state, "event_flags", []) or []
    ek = getattr(state, "event_kind", EditorialEventKind.GENERIC_MOVE)
    sr = getattr(state, "subject_rank", 1)
    ch = getattr(state, "subject_change_pp", None) or 0.0
    dist = getattr(state, "distribution_shape", "") or ""
    ladder = getattr(state, "ladder", None) or []
    sp = float(getattr(state, "subject_prob", 50) or 50)
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    gap = getattr(state, "gap_to_leader_pp", None)
    ach = abs(float(ch))
    ekv = ek.value if hasattr(ek, "value") else str(ek or "")

    if sig == "THRESHOLD_CROSS" or ek == EditorialEventKind.LEADER_FLIP:
        return StoryType.LEADER_FLIP
    if ek == EditorialEventKind.VOLUME_SPIKE_NO_REORDER:
        return StoryType.VOLUME_SPIKE_WITHOUT_REORDERING
    if ek == EditorialEventKind.TAIL_EXPANSION:
        return StoryType.TAIL_EXPANSION
    if ek == EditorialEventKind.LEADER_DEFENSE:
        return StoryType.LEADER_DEFENSE
    if ek == EditorialEventKind.SECONDARY_STRENGTHENING:
        return StoryType.SECONDARY_STRENGTHENING
    if ek == EditorialEventKind.SHARP_MOVE_NO_FLIP:
        return StoryType.SHARP_MOVE_NO_FLIP
    if ekv == "broad_repricing":
        return StoryType.BROAD_COMPRESSION
    if sig == "NEW_LISTING" and vol < 8_000:
        return StoryType.LOW_INFORMATION_LISTING
    if vol > 0 and vol < 4_000 and ach < 8:
        return StoryType.LOW_LIQUIDITY_DISTORTION
    if len(ladder) < 2 and vol < 2_000:
        return StoryType.SPARSE_SIGNAL_MARKET
    if len(ladder) >= 3:
        sl = sorted(ladder, key=lambda x: -x[1])
        if sl[0][1] - sl[1][1] < 10:
            return StoryType.CROWDED_TOP
    if len(ladder) <= 1 and 45 <= sp <= 55 and ach < 6:
        return StoryType.BINARY_NEAR_EVEN
    if sp >= 84 and sr == 1:
        return StoryType.DOMINANT_OUTCOME_HOLD
    if sr == 1 and 3 <= ach < 8 and dist == "leader_intact":
        return StoryType.LEADER_SOFTENING_NO_FLIP
    if "gap_narrowing" in flags and sr > 1 and ach < 3:
        return StoryType.SPREAD_TIGHTENING_NO_REORDER
    if "gap_narrowing" in flags and sr > 1:
        return StoryType.GAP_NARROWING
    if sr > 1 and ach > 0 and ach < 5 and gap is not None and float(gap) > 22:
        return StoryType.WEAK_CHALLENGER_PRESSURE
    # Secondary path + move: matrix families A–F (leader unchanged at top)
    if sr > 1 and ch > 0:
        return StoryType.CHALLENGER_RISING
    if ek == EditorialEventKind.STRUCTURE_INTACT_AFTER_MOVE:
        return StoryType.STRUCTURE_INTACT_AFTER_MOVE
    if sr == 1 and 0.2 <= ach < 2.5 and dist == "leader_intact":
        return StoryType.SLOW_DRIFT
    if sr == 1 and ch > 0 and dist == "leader_intact":
        return StoryType.LEADER_UNCHANGED
    if sr == 1 and ch > 0:
        return StoryType.LEADER_DEFENSE
    if ach <= 0.12:
        return StoryType.FLAT_STABILIZATION
    if ach < 4 and "muted_volume" in flags:
        return StoryType.MUTED_REPRICING
    return StoryType.GENERIC


def map_category_to_note_kind(editorial_context: dict | None) -> EditorialNoteKind | None:
    if not editorial_context:
        return None
    ctx = editorial_context.get("_strategy_ctx")
    if ctx is None:
        return None
    try:
        cat = ctx.category.value if hasattr(ctx.category, "value") else str(ctx.category)
    except Exception:
        return None
    return _CATEGORY_TO_NOTE.get(cat)


def select_framing_from_routing(
    note_kind: EditorialNoteKind | None,
    seed: int,
    fallback: Any,
) -> Any:
    """Prefer routing frames; else fallback FramingMode."""
    from editorial_language_engine import FramingMode

    if note_kind is None or note_kind not in _NOTE_ROUTING:
        return fallback
    frames, _ = _NOTE_ROUTING[note_kind]
    pick = frames[seed % len(frames)]
    try:
        return FramingMode(pick)
    except ValueError:
        return fallback


def select_output_mode_from_routing(
    note_kind: EditorialNoteKind | None,
    seed: int,
    default: Any,
) -> Any:
    """Pick output mode from strategy routing (deterministic)."""
    from editorial_language_engine import OutputMode

    if note_kind is None or note_kind not in _NOTE_ROUTING:
        return default
    _, modes = _NOTE_ROUTING[note_kind]
    pick = modes[seed % len(modes)]
    try:
        return OutputMode(pick)
    except ValueError:
        return default


def _high_20s_phrase(p: float) -> str:
    """Soft band without inventing a false point estimate."""
    ip = int(round(p))
    if 25 <= ip <= 32:
        return "the high-20s"
    if 33 <= ip <= 40:
        return "the mid-30s"
    return f"near {ip}%"


def _safe_narrative_fallback(state: Any, rot: LexicalRotator, lane_index: int = 0) -> str:
    """Narrative-first fallback — lane rotation reduces semantic repetition over time."""
    sig = getattr(state, "signal_type", "") or ""
    sub = (getattr(state, "subject_outcome", "") or "This outcome")[:90]
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    p = int(round(getattr(state, "subject_prob", 50.0)))
    ch = getattr(state, "subject_change_pp", None)
    ch_i = int(round(ch)) if ch is not None else None
    li = int(lane_index) if lane_index is not None else 0

    if sig == "NEW_LISTING":
        lanes = [
            (
                f"Early participation is already visible on this listing, with pricing near {p}% "
                f"as the range finds an initial footing."
            ),
            (
                f"The contract opens with real turnover already in play, implied odds near {p}%, "
                f"still early in range discovery."
            ),
            (
                f"Opening trade is light but genuine, with the line near {p}% while participants "
                f"sketch a first read of the market."
            ),
            (
                f"Early pricing is clustered near {p}%, with activity building gradually rather than in a single burst."
            ),
        ]
        base = lanes[li % len(lanes)]
        if ch_i is not None and ch_i >= 5:
            base = base.rstrip(".") + " after a sharp shift in pricing over the past day."
        return base

    ek = getattr(state, "event_kind", None)
    ekv = ek.value if hasattr(ek, "value") else str(ek or "")
    verb = rot.pick_secondary_verb()

    if ekv == "structure_intact_after_move":
        lanes_si = [
            (
                f"Repricing toward {p}% on {sub} leaves the headline order unchanged, "
                f"even as the market digests the latest move."
            ),
            (
                f"The move in {sub} is visible near {p}%, but the broader hierarchy still reads the same at the top."
            ),
            (
                f"Prices shift toward {p}% on {sub} without resetting the board; the structure of the market holds."
            ),
        ]
        base = lanes_si[li % len(lanes_si)]
        if ch_i is not None and ch_i >= 5:
            base = base.rstrip(".") + " after a strong move over the past day."
        return base

    if lead and _norm_key(sub) != _norm_key(lead):
        lp = rot.pick_leader_phrase(lead)
        lanes_m = [
            (
                f"The {sub} path is {verb}, with pricing near {p}%. "
                f"{lp.capitalize()}, and the broader market structure is unchanged."
            ),
            (
                f"{sub} is moving on the board toward {p}%, while {lead} still anchors the top of the structure."
            ),
            (
                f"Odds on {sub} sit near {p}% in this pass, {lp}, without a full reorder at the lead."
            ),
        ]
        base = lanes_m[li % len(lanes_m)]
    else:
        lanes_s = [
            (
                f"The {sub} path is {verb}, with pricing near {p}% "
                f"while the broader structure remains stable."
            ),
            (
                f"Pricing on {sub} is near {p}%, with the ranking at the top still reading steady."
            ),
            (
                f"The line on {sub} sits near {p}%, and the market's broad shape is unchanged."
            ),
        ]
        base = lanes_s[li % len(lanes_s)]
    if ch_i is not None and ch_i >= 5:
        base = base.rstrip(".") + " after a sizable shift in pricing."
    return base


def _norm_key(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _families_challenger_leader_context(
    state: Any,
    fm: Any,
    om: Any,
    rot: LexicalRotator,
) -> list[tuple[str, str]]:
    """challenger_rising + leader still ahead — families A–F."""
    sub = (getattr(state, "subject_outcome", "") or "Outcome")[:90]
    lead = (getattr(state, "leader_outcome", "") or "Leader")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    lp = int(round(getattr(state, "leader_prob", 0)))
    gap = getattr(state, "gap_to_leader_pp", None)
    vol_note = _vol_note(state)
    verb = rot.pick_secondary_verb()
    lead_clause = rot.pick_leader_phrase(lead)
    band = _high_20s_phrase(getattr(state, "subject_prob", 50))

    out: list[tuple[str, str]] = []

    # A — single / compact / mini
    out.append(
        (
            "CR_A",
            f"The {sub} scenario is {verb}, with odds moving toward {val}%, {vol_note}, {lead_clause}.",
        )
    )
    # B — hierarchy
    out.append(
        (
            "CR_B",
            f"{lead} remains dominant, even as {sub} continues to climb toward {val}%.",
        )
    )
    # C — sharp challenger
    out.append(
        (
            "CR_C",
            f"A sharper move in {sub}, now approaching {val}%, but still short of a leadership change.",
        )
    )
    # D — structure
    sp = rot.pick_structure_phrase()
    out.append(
        (
            "CR_D",
            f"{sub} is advancing as a challenger, with pricing near {val}% and {sp}.",
        )
    )
    # E — two sentence (explicit)
    out.append(
        (
            "CR_E",
            f"{sub} is gaining ground. {lead.capitalize()} still leads, but the gap is beginning to narrow."
            if gap is not None and gap < 25
            else f"{sub} is gaining ground. {lead.capitalize()} still leads, with pricing near {val}%.",
        )
    )
    # F — compact social (natural rhythm, no artificial brevity)
    out.append(
        (
            "CR_F",
            f"{sub} is building momentum near {band}, {lead_clause}.",
        )
    )

    # Mode-specific ordering preference
    om_val = om.value if hasattr(om, "value") else str(om)
    if om_val == "two_sentence_editorial":
        out = [x for x in out if x[0] == "CR_E"] + [x for x in out if x[0] != "CR_E"]
    elif om_val == "compact_social":
        out = [x for x in out if x[0] == "CR_F"] + [x for x in out if x[0] != "CR_F"]
    return out


def _vol_note(state: Any) -> str:
    from editorial_language_engine import _vol_activity_phrase

    surge = getattr(state, "volume_vs_rolling_avg", None)
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    return _vol_activity_phrase(surge, vol)


def _families_leader_flip(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "Outcome")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    old_p = getattr(state, "old_price", None)
    op = int(round(float(old_p) * 100)) if old_p is not None else None
    a = (
        f"The priced path has crossed the midline: {sub} now sits near {val}%"
        + (f", up from about {op}%." if op is not None else ".")
    )
    b = (
        f"A threshold shift: {sub} is now near {val}% — the lead outcome has rotated."
    )
    c = (
        f"Leadership at the top of the board has changed hands: {sub} is now priced near {val}%"
        + (f", after trading closer to {op}% earlier." if op is not None else ".")
    )
    return [("LF_a", a), ("LF_b", b), ("LF_c", c)]


def _families_sharp_no_flip(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    ch = int(round(getattr(state, "subject_change_pp", 0) or 0))
    lc = rot.pick_leader_phrase(lead) if lead else "the top outcome still leads"
    return [
        (
            "SNF_a",
            f"A sharp repricing in {sub} — now near {val}% after about {ch}pp — {lc}.",
        ),
        (
            "SNF_b",
            f"{sub} moved quickly, but {rot.pick_structure_phrase()}; {lead or 'the leader'} remains ahead.",
        ),
    ]


def _families_volume_spike(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    q = (getattr(state, "market_question", "") or "")[:120]
    v = _fmt_money(float(getattr(state, "volume_24h_usd", 0) or 0))
    val = int(round(getattr(state, "subject_prob", 0)))
    return [
        (
            "VS_a",
            f"Flow is elevated on this market without reordering the top outcome — about {v} in 24h activity, pricing near {val}% on: {q}",
        ),
        (
            "VS_b",
            f"Heavier trading ({v} in 24h) is moving prices, but the leadership line-up is unchanged — consensus near {val}%.",
        ),
        (
            "VS_c",
            f"Turnover is running hot at roughly {v} over the past day, yet the top of the board still looks familiar, with pricing near {val}% on {q}.",
        ),
    ]


def _families_tail_expansion(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    return [
        (
            "TE_a",
            f"{sub} has moved to {val}%, gaining on the leading outcome.",
        ),
    ]


def _families_gap_narrowing(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    g = getattr(state, "gap_to_leader_pp", None)
    gs = f"roughly {int(round(g))} percentage points" if g is not None else "a narrower margin"
    return [
        (
            "GN_a",
            f"{sub} is gaining ground. {lead.capitalize()} still leads, but the move is narrowing the gap — now {gs} on the board.",
        ),
        (
            "GN_b",
            f"The distance to the lead is shrinking: {sub} firms while {lead} remains in front.",
        ),
    ]


def _families_structure_intact(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    sp = rot.pick_structure_phrase()
    return [
        (
            "SI_a",
            f"Repricing in {sub} toward {val}% leaves the top-level order intact — {sp}.",
        ),
        (
            "SI_b",
            f"The move in {sub} is visible at about {val}%, but {sp}, so the headline hierarchy still reads the same.",
        ),
    ]


def _families_leader_defense(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    lp = int(round(getattr(state, "leader_prob", 0)))
    ch = int(round(getattr(state, "subject_change_pp", 0) or 0))
    return [
        (
            "LD_a",
            f"{lead} defends the lead at about {lp}%, absorbing a {ch}pp move without losing the top slot.",
        ),
    ]


def _families_secondary_strengthen(state: Any, rot: LexicalRotator) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    v = rot.pick_secondary_verb()
    return [
        (
            "SS_a",
            f"{sub} is {v} as a secondary path, now near {val}%, while {lead} stays in front.",
        ),
    ]


_STORY_HANDLERS: dict[StoryType, Callable[[Any, LexicalRotator], list[tuple[str, str]]]] = {
    StoryType.LEADER_UNCHANGED: _families_leader_defense,
    StoryType.LEADER_FLIP: _families_leader_flip,
    StoryType.SHARP_MOVE_NO_FLIP: _families_sharp_no_flip,
    StoryType.VOLUME_SPIKE_WITHOUT_REORDERING: _families_volume_spike,
    StoryType.TAIL_EXPANSION: _families_tail_expansion,
    StoryType.GAP_NARROWING: _families_gap_narrowing,
    StoryType.STRUCTURE_INTACT_AFTER_MOVE: _families_structure_intact,
    StoryType.LEADER_DEFENSE: _families_leader_defense,
    StoryType.SECONDARY_STRENGTHENING: _families_secondary_strengthen,
}


def build_family_matrix_candidates(
    state: Any,
    story: StoryType,
    fm: Any,
    om: Any,
    rot: LexicalRotator,
) -> list[tuple[str, str]]:
    """Primary sentence-family generation for matrix."""
    from editorial_extended_families import EXTENDED_HANDLERS

    exh = EXTENDED_HANDLERS.get(story)
    if exh is not None:
        return exh(state, rot, om)

    # Challenger + non-leader uses rich matrix
    sr = getattr(state, "subject_rank", 1)
    if story == StoryType.CHALLENGER_RISING or (
        story == StoryType.GENERIC and sr > 1 and (getattr(state, "subject_change_pp", 0) or 0) > 0
    ):
        return _families_challenger_leader_context(state, fm, om, rot)

    handler = _STORY_HANDLERS.get(story)
    if handler:
        return handler(state, rot)

    return []


def _fmt_money(usd: float) -> str:
    if usd >= 1_000_000:
        return f"${usd/1_000_000:.1f}M"
    if usd >= 1000:
        return f"${int(round(usd/1000))}k"
    return f"${int(round(usd))}"
