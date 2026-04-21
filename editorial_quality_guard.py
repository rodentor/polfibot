"""
editorial_quality_guard.py — Presentation quality enforcement (no semantic changes).

Hard vs soft regressions: hard patterns cannot publish; multiple soft regressions reject.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from editorial_presentation import presentation_regression_hits
from editorial_style_bible import style_regression_hits

# ── Ticker-style single-line compression (mirrors engine heuristic) ─────────
_TICKERISH_LINE = re.compile(
    r"^\s*[^.!?]+\([+-]?\d+\s*pp\)\s+on\s+\d+\.?\d*x\s+volume\.?\s*$",
    re.I,
)


class StyleGuardSeverity(str, Enum):
    NONE = "none"
    WARN = "warn"
    REJECT = "reject"


@dataclass
class StyleGuardResult:
    regression_hits: list[str] = field(default_factory=list)
    hard_forbidden_hits: list[str] = field(default_factory=list)
    severity: StyleGuardSeverity = StyleGuardSeverity.NONE
    should_reject: bool = False
    warnings: list[str] = field(default_factory=list)


def _merge_unique_ordered(a: list[str], b: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in a + b:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _unique_keys(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def hard_forbidden_hits(text: str) -> list[str]:
    """
    Immediate-reject structural patterns (dashboard / ticker / raw metric lines).
    """
    from editorial_publish_guard import legacy_pattern_hits

    if not text or not str(text).strip():
        return []
    hits: list[str] = []
    leg = legacy_pattern_hits(text)
    hits.extend(leg)

    pres = presentation_regression_hits(text)
    for k in ("label_colon_metric", "parens_metric_block", "metadata_label_opener"):
        if k in pres:
            hits.append(k)

    sty = style_regression_hits(text)
    if "colon_metric_prefix" in sty:
        hits.append("colon_metric_prefix")

    if _TICKERISH_LINE.match(text.strip()):
        hits.append("ticker_compressed_line")

    # Dash-compressed "terminal" feel: many em-dashes in one block
    if len(re.findall(r"[—–]", text)) >= 3:
        hits.append("dash_compressed_block")

    hl = text.split("\n\n")[0].strip() if "\n\n" in text else ""
    if hl:
        if re.match(r"^(volume|consensus|odds|price|state|snapshot)\s*:\s*", hl, re.I):
            hits.append("metadata_headline_label")

    return _unique_keys(hits)


def soft_regression_hits(text: str) -> list[str]:
    """Presentation + style hits that count toward multi-hit rejection."""
    pres = presentation_regression_hits(text)
    sty = style_regression_hits(text)
    # Hard keys already covered in selection — still list for diagnostics
    hard_keys = {
        "label_colon_metric",
        "parens_metric_block",
        "metadata_label_opener",
    }
    soft_pres = [p for p in pres if p not in hard_keys]
    merged = _merge_unique_ordered(soft_pres, sty)
    return merged


def evaluate_style_guard(text: str, *, role: str = "body") -> StyleGuardResult:
    """
    Policy:
    - any hard forbidden hit -> reject
    - else if >= 2 soft regression hits -> reject
    - else if 1 soft hit -> warn (candidate may still win via score penalties upstream)
    """
    hard = hard_forbidden_hits(text)
    if hard:
        return StyleGuardResult(
            regression_hits=soft_regression_hits(text),
            hard_forbidden_hits=hard,
            severity=StyleGuardSeverity.REJECT,
            should_reject=True,
            warnings=[f"hard_forbidden:{h}" for h in hard],
        )

    soft = soft_regression_hits(text)
    if len(soft) >= 2:
        return StyleGuardResult(
            regression_hits=soft,
            hard_forbidden_hits=[],
            severity=StyleGuardSeverity.REJECT,
            should_reject=True,
            warnings=[f"multi_soft:{s}" for s in soft],
        )

    if len(soft) == 1:
        return StyleGuardResult(
            regression_hits=soft,
            hard_forbidden_hits=[],
            severity=StyleGuardSeverity.WARN,
            should_reject=False,
            warnings=[f"soft:{soft[0]}"],
        )

    return StyleGuardResult(
        regression_hits=[],
        hard_forbidden_hits=[],
        severity=StyleGuardSeverity.NONE,
        should_reject=False,
        warnings=[],
    )


def reply_opener_too_close(main_text: str, reply_text: str) -> bool:
    """True if reply mirrors main opening (hard reject for pair policy)."""
    mw = [w.lower() for w in re.findall(r"[A-Za-z]+", main_text)[:6]]
    rw = [w.lower() for w in re.findall(r"[A-Za-z]+", reply_text)[:6]]
    if len(mw) >= 3 and len(rw) >= 3 and mw[:3] == rw[:3]:
        return True
    if not mw or not rw:
        return False
    sa, sb = set(mw[:5]), set(rw[:5])
    u = sa | sb
    if not u:
        return False
    j = len(sa & sb) / len(u)
    return j >= 0.55


def evaluate_pair_reply_guard(main_text: str, reply_text: str) -> StyleGuardResult:
    """Pair-level guard: no mirrored opener; no duplicate semantic lanes."""
    from editorial_semantic_memory import main_reply_semantic_hard_overlap

    if main_reply_semantic_hard_overlap(main_text, reply_text):
        return StyleGuardResult(
            regression_hits=["main_reply_semantic_overlap"],
            hard_forbidden_hits=["main_reply_semantic_overlap"],
            severity=StyleGuardSeverity.REJECT,
            should_reject=True,
            warnings=["same_meaning_different_words"],
        )
    if reply_opener_too_close(main_text, reply_text):
        return StyleGuardResult(
            regression_hits=["reply_opener_overlap"],
            hard_forbidden_hits=["reply_opener_overlap"],
            severity=StyleGuardSeverity.REJECT,
            should_reject=True,
            warnings=["reply_repeats_main_opener"],
        )
    return StyleGuardResult()


def evaluate_narrative_quality_guard(
    text: str,
    *,
    output_mode: Any = None,
    signal_type: str = "",
) -> StyleGuardResult:
    """Severe numeric compression or hedge stacking — cannot publish."""
    from editorial_hedge_guard import extreme_hedge_stacking
    from editorial_numeric_guard import severe_numeric_compression

    hits: list[str] = []
    if severe_numeric_compression(text):
        hits.append("severe_numeric_compression")
    if extreme_hedge_stacking(text):
        hits.append("extreme_hedge_stacking")
    if hits:
        return StyleGuardResult(
            regression_hits=hits,
            hard_forbidden_hits=hits,
            severity=StyleGuardSeverity.REJECT,
            should_reject=True,
            warnings=[f"narrative:{h}" for h in hits],
        )
    return StyleGuardResult()


def style_guard_score_penalty(result: StyleGuardResult) -> float:
    """Extra penalty for WARN tier (stack with score_candidate)."""
    if result.severity == StyleGuardSeverity.WARN:
        return 0.35 * max(1, len(result.regression_hits))
    return 0.0


def story_family_label_bonus(story: Any, candidate_label: str | None) -> float:
    """Prefer matrix labels aligned with classified story type."""
    if not candidate_label:
        return 0.0
    try:
        from editorial_language_families import StoryType
    except Exception:
        return 0.0

    story_val = story.value if hasattr(story, "value") else str(story)
    mapping: dict[str, tuple[str, ...]] = {
        StoryType.CHALLENGER_RISING.value: ("CR_",),
        StoryType.LEADER_FLIP.value: ("LF_",),
        StoryType.SHARP_MOVE_NO_FLIP.value: ("SNF_",),
        StoryType.VOLUME_SPIKE_WITHOUT_REORDERING.value: ("VS_",),
        StoryType.GAP_NARROWING.value: ("GN_",),
        StoryType.STRUCTURE_INTACT_AFTER_MOVE.value: ("SI_",),
        StoryType.SECONDARY_STRENGTHENING.value: ("SS_",),
        StoryType.LEADER_UNCHANGED.value: ("LD_",),
        StoryType.LEADER_DEFENSE.value: ("LD_",),
        StoryType.TAIL_EXPANSION.value: ("TE_",),
        StoryType.SLOW_DRIFT.value: ("SMF_",),
        StoryType.MUTED_REPRICING.value: ("SMF_",),
        StoryType.FLAT_STABILIZATION.value: ("SMF_",),
        StoryType.BINARY_NEAR_EVEN.value: ("BN_",),
        StoryType.DOMINANT_OUTCOME_HOLD.value: ("DH_",),
        StoryType.CROWDED_TOP.value: ("CT_",),
        StoryType.LOW_LIQUIDITY_DISTORTION.value: ("TL_",),
        StoryType.WEAK_CHALLENGER_PRESSURE.value: ("WC_",),
        StoryType.LOW_INFORMATION_LISTING.value: ("LI_",),
        StoryType.SPARSE_SIGNAL_MARKET.value: ("SP_",),
        StoryType.BROAD_COMPRESSION.value: ("BC_",),
        StoryType.SPREAD_TIGHTENING_NO_REORDER.value: ("ST_",),
        StoryType.LEADER_SOFTENING_NO_FLIP.value: ("LS_",),
    }
    for prefix in mapping.get(story_val, ()):
        if candidate_label.startswith(prefix):
            return 0.5
    return 0.0
