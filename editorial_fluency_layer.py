"""
editorial_fluency_layer.py — Bounded editorial smoothing: flow and tone only.

Does not add facts, predictions, or psychological interpretation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# ── Part 1: safe narrative intent (decorate observable facts only) ───────────
SAFE_NARRATIVE_INTENT: dict[str, tuple[str, ...]] = {
    "movement_safe": (
        "continues to move",
        "has pushed higher",
        "has shifted upward",
        "has edged higher",
    ),
    "activity_safe": (
        "activity has picked up",
        "participation has increased",
        "trading has accelerated",
        "turnover has built",
    ),
    "structure_safe": (
        "the structure remains intact",
        "the hierarchy holds",
        "the market still centers around",
        "the lead remains unchanged",
    ),
}

# ── Part 3: bounded looseness (attach to observable states only) ──────────────
BOUNDED_LOOSENESS: dict[str, tuple[str, ...]] = {
    "settling_safe": (
        "is beginning to settle",
        "is stabilizing",
        "is firming",
        "is holding",
    ),
    "movement_soft_safe": (
        "has edged higher",
        "has moved closer",
        "has shifted upward",
    ),
}

# ── Part 4: semantic expansion guard (reject / penalize) ──────────────────────
_CONFIDENCE_LANG = re.compile(
    r"\b(confidence|comfortable|conviction|leaning|favoring|increasingly\s+likely)\b",
    re.I,
)
_PREDICTION_LANG = re.compile(
    r"\b(likely\s+to|expected\s+to|set\s+to|poised\s+to)\b",
    re.I,
)
_PSYCHOLOGICAL_LANG = re.compile(
    r"\bmarket\s+(?:believes|expects)\b|\btraders\s+see\b",
    re.I,
)

# ── Mechanical → fluent (meaning-preserving; digits preserved) ────────────────
_RE_IS_TOWARD_PCT = re.compile(
    r"\b(?:is|are)\s+toward\s+(\d{1,3})\s*%",
    re.I,
)
_RE_PP_MOVEMENT = re.compile(
    r"\bafter\s+about\s+(\d{1,3})\s*pp\s+of\s+movement\b",
    re.I,
)
_RE_PP_MOVEMENT_2 = re.compile(
    r"\bafter\s+(\d{1,3})\s*pp\s+of\s+movement\b",
    re.I,
)
_RE_ELEVATED_PART = re.compile(
    r"\bwith\s+elevated\s+participation\b",
    re.I,
)
_RE_ELEVATED_PART_2 = re.compile(
    r"\bwith\s+elevated\s+activity\b",
    re.I,
)
_RE_ACTIVITY_ELEVATED = re.compile(
    r"\bwith\s+activity\s+elevated\b",
    re.I,
)
# X after Y, with Z → After Y, X, with Z (single comma clause)
_RE_LEAD_AFTER_WITH = re.compile(
    r"^(.+?)\s+after\s+([^,]+),\s+(with\s+.+)$",
    re.I | re.S,
)

EMPHASIS_MODES = ("lead", "movement", "activity", "structure")


@dataclass
class FluencyResult:
    text: str
    applied: bool = False
    actions: list[str] = field(default_factory=list)


@dataclass
class FluencySafetyResult:
    should_reject: bool = False
    reasons: list[str] = field(default_factory=list)


def evaluate_semantic_expansion_guard(text: str) -> FluencySafetyResult:
    """Block interpretation / prediction / psychology (Part 4)."""
    res = FluencySafetyResult()
    if not text or not str(text).strip():
        return res
    t = text
    if _CONFIDENCE_LANG.search(t):
        res.should_reject = True
        res.reasons.append("confidence_language")
    if _PREDICTION_LANG.search(t):
        res.should_reject = True
        res.reasons.append("prediction_language")
    if _PSYCHOLOGICAL_LANG.search(t):
        res.should_reject = True
        res.reasons.append("psychological_language")
    return res


def _mandatory_preserved(before: str, after: str, mandatory_numbers: list[str]) -> bool:
    """No mandatory digit string may disappear after transformation."""
    for m in mandatory_numbers or []:
        ms = str(m).strip()
        if not ms:
            continue
        if ms in before and ms not in after:
            return False
    return True


def _pick(seed: int, *choices: str) -> str:
    if not choices:
        return ""
    return choices[abs(seed) % len(choices)]


def _emphasis_mode(seed: int) -> str:
    return EMPHASIS_MODES[abs(seed) % len(EMPHASIS_MODES)]


def _apply_mechanical_fluency(text: str, seed: int) -> tuple[str, list[str]]:
    """Part 5: replace mechanical strings with fluent editorial equivalents."""
    t = text
    actions: list[str] = []
    if _RE_IS_TOWARD_PCT.search(t):
        def _repl(m: re.Match[str]) -> str:
            return f"has moved toward {m.group(1)}%"

        t = _RE_IS_TOWARD_PCT.sub(_repl, t)
        actions.append("fluent_is_toward_pct")

    if _RE_PP_MOVEMENT.search(t):
        t = _RE_PP_MOVEMENT.sub(
            lambda m: f"after a sharp shift of about {m.group(1)}pp", t
        )
        actions.append("fluent_pp_movement")
    elif _RE_PP_MOVEMENT_2.search(t):
        t = _RE_PP_MOVEMENT_2.sub(
            lambda m: f"after a sharp shift of about {m.group(1)}pp", t
        )
        actions.append("fluent_pp_movement")

    if _RE_ELEVATED_PART.search(t):
        t = _RE_ELEVATED_PART.sub("as participation picked up", t)
        actions.append("fluent_elevated_participation")
    if _RE_ELEVATED_PART_2.search(t):
        repl = _pick(seed, "as activity picked up", "with activity picking up")
        t = _RE_ELEVATED_PART_2.sub(repl, t)
        actions.append("fluent_elevated_activity")

    if _RE_ACTIVITY_ELEVATED.search(t):
        repl = _pick(seed, "with activity picking up", "as activity picked up")
        t = _RE_ACTIVITY_ELEVATED.sub(repl, t)
        actions.append("fluent_activity_elevated")

    return t, actions


def _apply_safe_narrative_decorators(text: str, seed: int) -> tuple[str, list[str]]:
    """
    Part 1: minimal safe decorators (only when pattern matches exactly).
    """
    t = text
    actions: list[str] = []
    # "Activity is well above normal." → bounded activity-safe lead-in
    if re.search(r"(?m)^\s*Activity\s+is\s+well\s+above\s+normal\b", t, re.I):
        t = re.sub(
            r"(?m)^\s*Activity\s+is\s+well\s+above\s+normal\b",
            "Activity has picked up and is now well above normal",
            t,
            count=1,
            flags=re.I,
        )
        actions.append("safe_activity_decorator")

    # "The contract leads near X%." → continuity
    t2 = re.sub(
        r"\bThe contract leads near\b",
        "The contract continues to lead near",
        t,
        count=1,
        flags=re.I,
    )
    if t2 != t:
        t = t2
        actions.append("safe_leads_continues")

    return t, actions


def _apply_bounded_looseness(text: str, seed: int) -> tuple[str, list[str]]:
    """Part 3: strictly bounded looseness on matching stems."""
    t = text
    actions: list[str] = []
    if re.search(r"\bthe market is settling\b", t, re.I):
        rep = _pick(seed, *BOUNDED_LOOSENESS["settling_safe"])
        t = re.sub(
            r"\bthe market is settling\b",
            f"the market {rep}",
            t,
            count=1,
            flags=re.I,
        )
        actions.append("bounded_settling")

    return t, actions


def _apply_rhythm_reorder(text: str, seed: int) -> tuple[str, list[str]]:
    """
    Part 6: optional reorder — only when lead / after / with pattern matches.
    Emphasis rotation (Part 2): movement vs lead first.
    """
    t = text.strip()
    actions: list[str] = []
    mode = _emphasis_mode(seed)
    m = _RE_LEAD_AFTER_WITH.match(t)
    if not m:
        return text, actions
    lead, after_part, with_part = m.group(1).strip(), m.group(2).strip(), m.group(
        3
    ).strip()
    if mode in ("movement", "activity"):
        # After Y, X, with Z
        new = f"After {after_part}, {lead}, {with_part}"
        actions.append(f"rhythm_reorder_{mode}")
        return new, actions
    return text, actions


def _apply_fluency_inner(
    before: str,
    mandatory_numbers: list[str],
    seed: int,
    memory_data: dict[str, Any] | None,
    live_sports: bool = False,
) -> FluencyResult:
    """Fluency transforms on a single block (typically body)."""
    all_actions: list[str] = []

    if evaluate_semantic_expansion_guard(before).should_reject:
        return FluencyResult(text=before, applied=False, actions=["skip_unsafe_input"])

    t = before
    if not live_sports:
        t, a = _apply_mechanical_fluency(t, seed)
        all_actions.extend(a)
    else:
        all_actions.append("skip_mechanical_fluency_live_sports")
    t, a = _apply_safe_narrative_decorators(t, seed)
    all_actions.extend(a)
    t, a = _apply_bounded_looseness(t, seed)
    all_actions.extend(a)
    t, a = _apply_rhythm_reorder(t, seed)
    all_actions.extend(a)

    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.])", r"\1", t)
    t = t.strip()

    if t == before:
        return FluencyResult(text=before, applied=False, actions=[])

    if not _mandatory_preserved(before, t, mandatory_numbers):
        return FluencyResult(text=before, applied=False, actions=["revert_mandatory"])

    if evaluate_semantic_expansion_guard(t).should_reject:
        return FluencyResult(text=before, applied=False, actions=["revert_safety"])

    if memory_data is not None:
        record_emphasis_rotation(memory_data, _emphasis_mode(seed))

    return FluencyResult(text=t, applied=True, actions=all_actions)


def apply_controlled_fluency(
    text: str,
    mandatory_numbers: list[str],
    *,
    seed: int,
    memory_data: dict[str, Any] | None = None,
    live_sports: bool = False,
) -> FluencyResult:
    """
    Bounded editorial fluency. On any safety failure, returns original text.
    Two-block posts: transforms apply to body only (headline discipline).
    When live_sports=True, skip mechanical toward-% / pp substitutions (line-centric continuity).
    """
    if not text or not str(text).strip():
        return FluencyResult(text=text or "")
    before_full = text.strip()
    if "\n\n" in before_full:
        hl, body = before_full.split("\n\n", 1)
        inner = _apply_fluency_inner(
            body.strip(), mandatory_numbers, seed, memory_data, live_sports
        )
        if not inner.applied:
            return FluencyResult(text=before_full, applied=False, actions=[])
        combined = hl.strip() + "\n\n" + inner.text
        if not _mandatory_preserved(before_full, combined, mandatory_numbers):
            return FluencyResult(text=before_full, applied=False, actions=["revert_mandatory"])
        if evaluate_semantic_expansion_guard(combined).should_reject:
            return FluencyResult(text=before_full, applied=False, actions=["revert_safety"])
        return FluencyResult(text=combined, applied=True, actions=inner.actions)
    return _apply_fluency_inner(
        before_full, mandatory_numbers, seed, memory_data, live_sports
    )


def evaluate_fluency_semantic_safety(
    text: str,
    *,
    mandatory_numbers: list[str],
    baseline_text: str,
) -> FluencySafetyResult:
    """Part 8: post-fluency validation."""
    res = evaluate_semantic_expansion_guard(text)
    if res.should_reject:
        return res
    if not _mandatory_preserved(baseline_text, text, mandatory_numbers):
        res.should_reject = True
        res.reasons.append("mandatory_number_dropped")
    return res


def fluency_bonus_for_scoring(text: str) -> float:
    """Reward natural connectors and smooth rhythm (Part 9)."""
    if not text:
        return 0.0
    bon = 0.0
    tl = text.lower()
    if re.search(r"\b(after|while|as)\s+.+\s*,", text, re.I):
        bon += 0.15
    if "continues to" in tl or "has moved toward" in tl:
        bon += 0.12
    if "picked up" in tl and "elevated" not in tl:
        bon += 0.1
    return min(bon, 0.55)


def fluency_penalty_for_scoring(text: str) -> float:
    """Penalize mechanical scaffolding (Part 9)."""
    if not text:
        return 0.0
    pen = 0.0
    if _RE_IS_TOWARD_PCT.search(text):
        pen += 0.45
    if re.search(r"\bpp\s+of\s+movement\b", text, re.I):
        pen += 0.35
    if re.search(r"\bwith\s+elevated\s+participation\b", text, re.I):
        pen += 0.3
    return min(pen, 2.0)


def record_emphasis_rotation(memory_data: dict[str, Any], mode: str, cap: int = 80) -> None:
    memory_data.setdefault("emphasis_rotation", []).append(mode)
    memory_data["emphasis_rotation"] = (memory_data.get("emphasis_rotation") or [])[
        -cap:
    ]
