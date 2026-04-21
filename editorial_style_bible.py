"""
editorial_style_bible.py — House style: voice, punctuation, headline families, pair scoring.

Semantic facts come from the engine; this module only shapes presentation and identity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

# ── Story-type keys for headline pools (aligned with StoryType + extensions) ─
STORY_HEADLINE_KEY_NEW_LISTING = "new_listing"
STORY_HEADLINE_KEY_ROTATION = "rotation"


@dataclass(frozen=True)
class HouseStyleRules:
    """Structured policy (documentation + programmatic checks)."""

    headline_no_final_period: bool = True
    headline_no_parentheses: bool = True
    headline_minimal_exact_pct: bool = True
    headline_sentence_case: bool = True
    body_narrative_first: bool = True
    body_max_sentences_default: int = 2
    reply_no_headline_default: bool = True
    reply_continuation_tone: bool = True
    prefer_soft_bands: bool = True
    prefer_commas_over_em_dash: bool = True
    colon_metadata_avoid: bool = True


RULES = HouseStyleRules()

# Headline pools: short, no period in template; {title}, {sub}, {lead} only
HEADLINE_POOLS: dict[str, list[str]] = {
    STORY_HEADLINE_KEY_NEW_LISTING: [
        "Early activity builds in {title}",
        "The market begins to take shape in {title}",
        "Strong opening interest in {title}",
        "{title} starts to find an early range",
        "Opening trading firms up in {title}",
        "First-day flow takes focus in {title}",
    ],
    "challenger_rising": [
        "{sub} firms as the market shifts",
        "Challenger path gains ground on {title}",
        "Secondary outcome moves on {title}",
        "Pricing tilts toward {sub} on {title}",
    ],
    "leader_unchanged": [
        "{lead} stays in front on {title}",
        "Top path holds while {sub} moves",
        "Leader intact as {sub} firms",
        "The lead outcome still leads on {title}",
    ],
    "leader_flip": [
        "The line crosses at the threshold on {title}",
        "Consensus shifts through the middle on {title}",
        "Pricing moves through the split on {title}",
    ],
    "structure_intact": [
        "Market structure stays intact on {title}",
        "Hierarchy holds despite the move on {title}",
        "Ranking stable after the latest shift",
    ],
    "sharp_move_no_flip": [
        "Sharp repricing without a lead change on {title}",
        "Big move, same top outcome on {title}",
        "Volatility without a reorder at the top",
    ],
    "gap_narrowing": [
        "The gap begins to narrow on {title}",
        "Leader advantage tightens on {title}",
        "Secondary closes distance on {title}",
    ],
    "volume_spike": [
        "Turnover picks up sharply on {title}",
        "Heavy flow without a reorder on {title}",
        "Activity jumps across this market",
    ],
    "secondary_strengthening": [
        "{sub} strengthens behind the lead on {title}",
        "Secondary path firms on {title}",
        "Back-marker pricing advances on {title}",
    ],
    "distribution_shift": [
        "Pricing spreads across more outcomes on {title}",
        "Tail outcomes gain weight on {title}",
        "Long-shot paths draw more interest on {title}",
    ],
    "rotation": [
        "Market reprices on {title}",
        "Odds shift on {title}",
        "The line moves on {title}",
    ],
    "slow_drift": [
        "The line drifts quietly on {title}",
        "Small moves add up on {title}",
        "Incremental repricing on {title}",
    ],
    "flat_stabilization": [
        "The tape steadies on {title}",
        "Pricing holds its band on {title}",
        "Little change at the top on {title}",
    ],
    "broad_compression": [
        "The board reprices together on {title}",
        "Wide realignment on {title}",
        "Several paths move at once on {title}",
    ],
    "dominant_outcome_hold": [
        "A firm lead remains on {title}",
        "Control stays at the top on {title}",
        "The front-runner still sets the tone on {title}",
    ],
    "crowded_top_distribution": [
        "Top outcomes are closely priced on {title}",
        "No breakaway yet on {title}",
        "Top cluster tightens on {title}",
    ],
    "tail_expansion": [
        "Long shots draw more weight on {title}",
        "The tail firms on {title}",
        "Peripheral paths move on {title}",
    ],
}


def _short(s: str, n: int = 90) -> str:
    t = (s or "").strip().rstrip("?")
    return t[:n] if t else "this market"


def _story_type_to_headline_key(story: Any) -> str:
    """Map editorial_language_families.StoryType to pool key."""
    from editorial_language_families import StoryType

    if not hasattr(story, "value"):
        return STORY_HEADLINE_KEY_ROTATION
    v = story.value
    mapping = {
        StoryType.CHALLENGER_RISING.value: "challenger_rising",
        StoryType.LEADER_UNCHANGED.value: "leader_unchanged",
        StoryType.LEADER_FLIP.value: "leader_flip",
        StoryType.SHARP_MOVE_NO_FLIP.value: "sharp_move_no_flip",
        StoryType.VOLUME_SPIKE_WITHOUT_REORDERING.value: "volume_spike",
        StoryType.TAIL_EXPANSION.value: "tail_expansion",
        StoryType.GAP_NARROWING.value: "gap_narrowing",
        StoryType.STRUCTURE_INTACT_AFTER_MOVE.value: "structure_intact",
        StoryType.LEADER_DEFENSE.value: "leader_unchanged",
        StoryType.SECONDARY_STRENGTHENING.value: "secondary_strengthening",
        StoryType.SLOW_DRIFT.value: "slow_drift",
        StoryType.MUTED_REPRICING.value: "slow_drift",
        StoryType.FLAT_STABILIZATION.value: "flat_stabilization",
        StoryType.BINARY_NEAR_EVEN.value: "rotation",
        StoryType.DOMINANT_OUTCOME_HOLD.value: "dominant_outcome_hold",
        StoryType.CROWDED_TOP.value: "crowded_top_distribution",
        StoryType.LOW_LIQUIDITY_DISTORTION.value: "rotation",
        StoryType.WEAK_CHALLENGER_PRESSURE.value: "challenger_rising",
        StoryType.LOW_INFORMATION_LISTING.value: STORY_HEADLINE_KEY_NEW_LISTING,
        StoryType.SPARSE_SIGNAL_MARKET.value: "rotation",
        StoryType.BROAD_COMPRESSION.value: "broad_compression",
        StoryType.SPREAD_TIGHTENING_NO_REORDER.value: "gap_narrowing",
        StoryType.LEADER_SOFTENING_NO_FLIP.value: "leader_unchanged",
        StoryType.GENERIC.value: STORY_HEADLINE_KEY_ROTATION,
    }
    return mapping.get(v, STORY_HEADLINE_KEY_ROTATION)


def _signal_to_headline_key(sig: str) -> str | None:
    if sig == "NEW_LISTING":
        return STORY_HEADLINE_KEY_NEW_LISTING
    if sig == "THRESHOLD_CROSS":
        return "leader_flip"
    if sig == "VOLUME_SURGE":
        return "volume_spike"
    return None


def pick_headline_for_state(state: Any, story: Any, seed: int) -> str | None:
    """Deterministic headline line (no trailing period). Returns None if pools missing."""
    sig = getattr(state, "signal_type", "") or ""
    key = _signal_to_headline_key(sig)
    if key is None:
        key = _story_type_to_headline_key(story)
    pool = HEADLINE_POOLS.get(key) or HEADLINE_POOLS[STORY_HEADLINE_KEY_ROTATION]
    if not pool:
        return None
    title = _short(getattr(state, "market_question", "") or "", 100)
    sub = _short(getattr(state, "subject_outcome", "") or "Outcome", 40)
    lead = _short(getattr(state, "leader_outcome", "") or "Leader", 40)
    pick = pool[seed % len(pool)]
    line = pick.format(title=title, sub=sub, lead=lead)
    line = line.rstrip().rstrip(".")
    if "(" in line or ")" in line:
        line = re.sub(r"\([^)]*\)", "", line).strip()
    return line or None


def should_apply_headline_block(state: Any, mode: Any) -> bool:
    mode_val = mode.value if hasattr(mode, "value") else str(mode)
    if mode_val not in ("mini_brief", "two_sentence_editorial"):
        return False
    sig = getattr(state, "signal_type", "") or ""
    if sig in ("RESOLUTION",):
        return False
    try:
        from editorial_sparse_mode import should_use_sparse_mode

        if should_use_sparse_mode(state):
            return False
    except Exception:
        pass
    return True


def triad_cluster_penalty(headline: str | None, body: str, reply: str) -> float:
    """Penalize same semantic lane repeated across headline, body, reply."""
    try:
        from editorial_semantic_memory import detect_semantic_clusters
    except Exception:
        return 0.0
    h = set(detect_semantic_clusters(headline or ""))
    b = set(detect_semantic_clusters(body))
    r = set(detect_semantic_clusters(reply))
    triple = h & b & r
    return min(1.8, len(triple) * 0.55)


def triad_progression_bonus(headline: str | None, body: str, reply: str) -> float:
    """Reward differentiated lanes across triad."""
    try:
        from editorial_semantic_memory import detect_semantic_clusters
    except Exception:
        return 0.0
    h = set(detect_semantic_clusters(headline or ""))
    b = set(detect_semantic_clusters(body))
    r = set(detect_semantic_clusters(reply))
    if not (h | b | r):
        return 0.0
    if len(h & b & r) == 0 and len(h | b | r) >= 2:
        return 0.4
    return 0.0


def headline_body_overlap_penalty(headline: str, body: str) -> float:
    """Higher = worse duplication between headline and body opening."""
    if not headline or not body:
        return 0.0
    h = headline.lower().split()[:8]
    b = body.lower().split()[:14]
    if not h or not b:
        return 0.0
    sh, sb = set(h), set(b)
    inter = len(sh & sb)
    union = len(sh | sb)
    j = inter / union if union else 0.0
    if j > 0.55:
        return 1.4
    if j > 0.38:
        return 0.75
    return 0.0


def _opener_phrase_overlap(main: str, reply: str, n: int = 5) -> float:
    wm = [w.lower() for w in re.findall(r"[A-Za-z]+", main)[:n]]
    wr = [w.lower() for w in re.findall(r"[A-Za-z]+", reply)[:n]]
    if not wm or not wr:
        return 0.0
    sa, sb = set(wm), set(wr)
    return len(sa & sb) / len(sa | sb) if (sa | sb) else 0.0


def classify_main_framing(main_lower: str) -> str:
    if re.search(r"\b(early activity|opening|flow picks|first-day)\b", main_lower):
        return "momentum"
    if re.search(r"\b(structure|hierarchy|ranking|settling|range|level)\b", main_lower):
        return "structure"
    return "mixed"


def pair_score_main_reply(main_text: str, reply_text: str) -> float:
    """
    Pair-aware adjustment: reward complementary angles, penalize mirrored openers.
    Used to rank reply candidates (higher is better).
    """
    m = (main_text or "").lower()
    r = (reply_text or "").lower()
    score = 0.0
    ov = _opener_phrase_overlap(main_text, reply_text, n=6)
    if ov > 0.45:
        score -= 2.0
    elif ov > 0.28:
        score -= 1.0
    else:
        score += 0.6

    mf = classify_main_framing(m)
    if mf == "momentum" and re.search(
        r"\b(settling|range|structure|level|still early|opening range)\b", r
    ):
        score += 0.85
    if mf == "structure" and re.search(
        r"\b(turnover|flow|traded|participation|activity)\b", r
    ):
        score += 0.75
    if mf == "mixed" and ov < 0.3:
        score += 0.35

    if re.search(r"^(early activity|early flow)\b", m) and re.search(
        r"^(early activity|early flow)\b", r
    ):
        score -= 1.5
    try:
        from editorial_semantic_memory import detect_semantic_clusters

        cm = set(detect_semantic_clusters(main_text))
        cr = set(detect_semantic_clusters(reply_text))
        if cm and cr and not (cm & cr):
            score += 0.45
    except Exception:
        pass
    return score


def cadence_score(text: str) -> float:
    """Light bonus for readable 1–2 sentence rhythm; penalty for overload."""
    if not text:
        return 0.0
    sents = re.split(r"(?<=[.!?])\s+", text.strip())
    sents = [s for s in sents if s.strip()]
    if not sents:
        return 0.0
    w0 = len(sents[0].split())
    adj = 0.0
    if len(sents) == 1 and w0 > 52:
        adj -= 0.5
    if len(sents) == 2 and 10 <= w0 <= 40:
        adj += 0.35
    comm = sents[0].count(",")
    if comm >= 5:
        adj -= 0.35
    return adj


def style_consistency_bonus(text: str) -> float:
    """Reward clean headline + body layout (cadence scored in presentation layer)."""
    return 0.2 if text.count("\n\n") == 1 else 0.0


def count_exact_pct_tokens(text: str) -> int:
    return len(re.findall(r"\b\d{1,3}\s*%", text or ""))


def soft_number_penalty(text: str, max_exact: int = 2) -> float:
    """Penalize exact % overload in one block (presentation, not semantic change)."""
    n = count_exact_pct_tokens(text)
    if n > max_exact:
        return 0.25 * (n - max_exact)
    return 0.0


def style_regression_hits(text: str, role: str = "body") -> list[str]:
    """
    Identity / layout regressions (log + candidate penalty).
    role: 'headline' | 'body' | 'reply'
    """
    if not text or not str(text).strip():
        return []
    hits: list[str] = []
    t = text.strip()
    headline_line = t.split("\n\n")[0].strip() if "\n\n" in t else ""

    # Data-annotation parentheses patterns — do NOT flag these as style regressions.
    # Examples: "(0 bps)", "(25 bps)", "(18 percentage points apart)", "(3pp apart)"
    _DATA_PAREN_RE = re.compile(
        r'\(\d+\s*bps?\)'              # (0 bps), (25 bps), (100 bps)
        r'|\(\d+\s*pp\s*(?:apart)?\)'  # (3pp apart), (18pp)
        r'|\(\d+\s*percentage points?\s*apart\)'  # (18 percentage points apart)
        r'|\(\d[\d.,]*[MkK]?\)'        # ($1.5M), pure numeric: (42)
        , re.I
    )

    if headline_line:
        if headline_line.endswith("."):
            hits.append("headline_trailing_period")
        _hl_parens_stripped = _DATA_PAREN_RE.sub('', headline_line)
        if "(" in _hl_parens_stripped or ")" in _hl_parens_stripped:
            hits.append("headline_parentheses")
        if re.match(r"^(volume|consensus|odds|price)\s*:", headline_line, re.I):
            hits.append("label_style_headline")

    if re.search(r":\s*\d{1,3}\s*%", t):
        hits.append("colon_metric_prefix")
    if len(re.findall(r"[—–]", t)) >= 3:
        hits.append("excessive_dash")
    if len(re.findall(r"\b\d{1,3}\s*%\b", t)) >= 4:
        hits.append("numeric_cluster")
    return hits
