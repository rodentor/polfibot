"""
editorial_polish_pass.py — Final surface polish: soft numbers, ratios, slots, grammar.

Presentation-only: does not alter probability logic or widen interpretation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# ── Opening-shape cluster (overlap with semantic_memory.opening_shape) ───────
OPENING_SHAPE_PHRASES: tuple[str, ...] = (
    "taking shape",
    "early shape",
    "forming",
    "settling",
    "finding its level",
    "establishing range",
    "initial shape",
    "finding level",
    "opening activity",
    "early range",
    "settling into",
    "opening structure",
)

OPENING_SHAPE_ALTERNATIVES: tuple[str, ...] = (
    "gaining ground",
    "holding structure",
    "narrowing",
    "clustering",
    "stabilizing",
    "firming",
)

# ── Ratio / terminal phrasing (rewrite preference, not semantics) ───────────
_RATIO_MULT_ABOVE = re.compile(
    r"\b\d+\.?\d*\s*x\s+above\b(?:\s+(?:a\s+)?(?:typical|normal)\s+session)?",
    re.I,
)
_RATIO_TIMES_ABOVE = re.compile(r"\b\d+\s*times\s+above\b", re.I)
_RATIO_RUNNING = re.compile(
    r"\brunning\s+(?:about\s+)?\d+\.?\d*x\s+above\b", re.I
)
_RATIO_SESSION = re.compile(
    r"\b\d+\.?\d*x\s+of\s+typical\s+session\b", re.I
)

# ── Single-token / microstructure desk leakage ─────────────────────────────
_SINGLE_TAPE = re.compile(r"(?<![Tt]he )\btape\b")
_SINGLE_BOOK = re.compile(r"(?<![Oo]rder )\bbook\b")
_PRINTS_DESK = re.compile(r"\bprints\b(?=\s+(?:through|at|on)\b)", re.I)
_FLOW_LEADS = re.compile(r"\bflow\s+leads\b", re.I)
_REPORTED_SIZE = re.compile(r"\breported\s+size\b", re.I)
_BLOCK_TRADE_TONE = re.compile(r"\bblock\s+trade\b", re.I)

# ── Soft number / slot collisions ───────────────────────────────────────────
_RE_AROUND_NEAR = re.compile(r"\b(?:around|about)\s+(?:near|about)\s+", re.I)
_RE_NEAR_THEN_BAND = re.compile(
    r"\b(?:near|about|around)\s+(\d{1,3})\s*%,\s*(in\s+the\s+(?:low|mid|high)-\d+s)\b",
    re.I,
)
_RE_NEAR_DUP_PAREN = re.compile(
    r"(\b(?:near|about|around)\s+\d{1,3}\s*%)\s*\(\s*(?:near|about|around)\s+\d{1,3}\s*%\s*\)",
    re.I,
)
# near X% ... in the X% area (redundant)
_RE_NEAR_PCT_AREA = re.compile(
    r"\b(?:near|about|around)\s+(\d{1,3})\s*%,\s*in\s+the\s+\1%\s*area\b",
    re.I,
)

# Headline: Label: metric
_HEADLINE_COLON_METRIC = re.compile(
    r"^[^\n:]{1,120}:\s*(?:[\$€£]\s*[\d,.]+|[\d,.]+\s*[kKmM]?\b|\d{1,3}\s*%)",
    re.I,
)
_HEADLINE_VOLUME_LEAD = re.compile(
    r"^(?:volume|turnover|flow|heavy\s+flow)\s*:\s*\S",
    re.I,
)

# Grammar (agreement only)
_GRAMMAR_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bprobability\s+sit\b", re.I), "probability sits"),
    (re.compile(r"\bprobabilities\s+sit\b", re.I), "probabilities sit"),
    (re.compile(r"\bimplied\s+odds\s+sit\b", re.I), "implied odds sit"),
    (re.compile(r"\bmarket\s+settle\b", re.I), "market settles"),
    (re.compile(r"\bmarkets\s+settle\b", re.I), "markets settle"),
    (re.compile(r"\bpricing\s+align\b(?!\s+with)\b", re.I), "pricing aligns"),
)

# Information budget: headline line (first block) should avoid dense metrics
_RE_HEADLINE_METRIC = re.compile(
    r"[\$€£]\s*[\d,.]+|\d{1,3}\s*%|\d+\.?\d*x\b",
)


@dataclass
class PolishPassResult:
    text: str
    actions: list[str] = field(default_factory=list)


@dataclass
class PolishGuardResult:
    should_reject: bool = False
    reasons: list[str] = field(default_factory=list)
    penalties: dict[str, float] = field(default_factory=dict)
    ratio_hits: list[str] = field(default_factory=list)
    slot_hits: list[str] = field(default_factory=list)
    micro_hits: list[str] = field(default_factory=list)
    headline_hits: list[str] = field(default_factory=list)
    budget_hits: list[str] = field(default_factory=list)


def light_grammar_sanity_pass(text: str) -> tuple[str, list[str]]:
    """Subject–verb agreement fixes only."""
    if not text:
        return text, []
    t = text
    actions: list[str] = []
    for rx, rep in _GRAMMAR_FIXES:
        n = len(rx.findall(t))
        if n:
            t = rx.sub(rep, t)
            actions.append("grammar_sanity")
    return t, actions


def _rewrite_ratio_expressions(text: str) -> tuple[str, list[str]]:
    t = text
    actions: list[str] = []
    if _RATIO_MULT_ABOVE.search(t):
        t = _RATIO_MULT_ABOVE.sub("well above normal", t)
        actions.append("ratio_rewrite_mult_above")
    if _RATIO_TIMES_ABOVE.search(t):
        t = _RATIO_TIMES_ABOVE.sub("well above normal", t)
        actions.append("ratio_rewrite_times_above")
    if _RATIO_RUNNING.search(t):
        t = _RATIO_RUNNING.sub("running well above recent norms", t)
        actions.append("ratio_rewrite_running")
    if _RATIO_SESSION.search(t):
        t = _RATIO_SESSION.sub("elevated activity", t)
        actions.append("ratio_rewrite_session")
    # Residual "Xx" terminal feel in middle of sentence
    t2 = re.sub(
        r"\bActivity\s+is\s+\d+\.?\d*x\s+—\s*",
        "Activity is elevated — ",
        t,
        flags=re.I,
    )
    if t2 != t:
        actions.append("ratio_rewrite_activity_prefix")
        t = t2
    return t, actions


def normalize_soft_number_collisions(text: str) -> tuple[str, list[str]]:
    """Resolve stacked soft anchors and 'around near' collisions."""
    if not text:
        return text, []
    t = text
    actions: list[str] = []

    if _RE_AROUND_NEAR.search(t):
        t = _RE_AROUND_NEAR.sub("near ", t)
        actions.append("around_near_collision")

    t2 = _RE_NEAR_THEN_BAND.sub(r"\2", t)
    if t2 != t:
        actions.append("probability_anchor_dedup_band_pref")
        t = t2

    t2 = _RE_NEAR_DUP_PAREN.sub(r"\1", t)
    if t2 != t:
        actions.append("probability_anchor_dedup_paren")
        t = t2

    t2 = _RE_NEAR_PCT_AREA.sub(r"in the \1% area", t)
    if t2 != t:
        actions.append("near_pct_area_dedup")
        t = t2

    # Second pass: collapse "in the low-50s, near 52%" → prefer band (strip trailing near)
    t = re.sub(
        r"(in\s+the\s+(?:low|mid|high)-\d+s),\s*(?:near|about|around)\s+\d{1,3}\s*%",
        r"\1",
        t,
        flags=re.I,
    )

    return t, actions


def slot_collision_detection(text: str) -> list[str]:
    """Duplicate informational slots: band phrasing + near X% in the same sentence."""
    hits: list[str] = []
    if not text:
        return hits
    for sent in re.split(r"(?<=[.!?])\s+", text):
        s = sent.strip()
        if not s:
            continue
        has_band = bool(
            re.search(r"(?:the\s+)?(?:low|mid|high)-\d+s", s, re.I)
        )
        has_near = bool(
            re.search(r"(?:near|about|around)\s+\d{1,3}\s*%", s)
        )
        if has_band and has_near:
            hits.append("slot_band_near_same_sentence")
    return hits


def band_exact_duplication_penalty(text: str) -> float:
    """Penalty when band and exact/near % both present (post-normalization check)."""
    return 0.85 * len(slot_collision_detection(text))


def ratio_expression_detection(text: str) -> list[str]:
    hits: list[str] = []
    if not text:
        return hits
    t = text
    if _RATIO_MULT_ABOVE.search(t):
        hits.append("ratio_mult_above")
    if _RATIO_TIMES_ABOVE.search(t):
        hits.append("ratio_times_above")
    if _RATIO_RUNNING.search(t):
        hits.append("ratio_running_above")
    if _RATIO_SESSION.search(t):
        hits.append("ratio_typical_session")
    if re.search(r"\b\d+\.?\d*x\s+above\b", t, re.I):
        hits.append("ratio_x_above_residual")
    return hits


def ratio_expression_penalty(text: str) -> float:
    return min(5.0, 1.15 * len(ratio_expression_detection(text)))


def single_token_microstructure_hits(text: str) -> list[str]:
    hits: list[str] = []
    if not text:
        return hits
    if _SINGLE_TAPE.search(text):
        hits.append("single_token_tape")
    if _SINGLE_BOOK.search(text):
        hits.append("single_token_book")
    if _PRINTS_DESK.search(text):
        hits.append("prints_desk")
    if _FLOW_LEADS.search(text):
        hits.append("flow_leads")
    if _REPORTED_SIZE.search(text):
        hits.append("reported_size_desk")
    if _BLOCK_TRADE_TONE.search(text):
        hits.append("block_trade_tone")
    if re.search(r"\bagainst\s+the\s+tape\b", text, re.I):
        hits.append("against_the_tape")
    if re.search(r"\bbook\s+thickens\b", text, re.I):
        hits.append("book_thickens")
    if re.search(r"\btape\s+stead(?:y|ies)\b", text, re.I):
        hits.append("tape_steadies")
    return hits


def microstructure_single_penalty(text: str) -> float:
    return min(6.0, 1.4 * len(single_token_microstructure_hits(text)))


def headline_colon_metric_detection(text: str) -> bool:
    """First block (headline) must not be Label: $metric / % / number-led."""
    if not text or "\n\n" not in text:
        first = (text or "").strip().split("\n")[0]
    else:
        first = text.split("\n\n", 1)[0].strip()
    if not first:
        return False
    line = first.split("\n")[0].strip()
    if _HEADLINE_VOLUME_LEAD.match(line):
        return True
    if ":" in line:
        return bool(_HEADLINE_COLON_METRIC.match(line))
    return False


def soft_number_collision_guard(text: str) -> list[str]:
    """Post-normalization residual collision flags (sentence-scoped)."""
    hits: list[str] = []
    if re.search(r"\b(?:around|about)\s+near\b", text, re.I):
        hits.append("around_near_residual")
    for sent in re.split(r"(?<=[.!?])\s+", text or ""):
        s = sent.strip()
        if not s:
            continue
        if re.search(r"(?:near|about|around)\s+\d{1,3}\s*%", s) and re.search(
            r"(?:low|mid|high)-\d+s", s, re.I
        ):
            hits.append("near_pct_plus_band_residual")
            break
    return hits


def info_budget_violations(text: str, *, role: str) -> list[str]:
    """Headline no metrics (two-block posts only); body density soft check."""
    hits: list[str] = []
    if not text:
        return hits
    if role not in ("body", "main"):
        return hits
    if "\n\n" in text:
        hl, body = text.split("\n\n", 1)
        hl_line = hl.strip().split("\n")[0] if hl.strip() else ""
        if _RE_HEADLINE_METRIC.search(hl_line):
            hits.append("headline_budget_metric")
        b = body or ""
    else:
        b = text
    n_pct = len(re.findall(r"\d{1,3}\s*%", b))
    n_dol = len(re.findall(r"[\$€£]\s*[\d,.]+[kKmM]?", b))
    if n_pct + n_dol > 3:
        hits.append("main_budget_dense")
    return hits


def reply_metric_count(text: str) -> int:
    """
    Count distinct metric families: $ / % / ratio-style multiplier.
    Reply should stay at 0–1 total for editorial note feel.
    """
    if not text or not str(text).strip():
        return 0
    t = text
    families = 0
    if re.search(r"[\$€£]\s*[\d,.]+|\d+\s*[kKmM]\b", t, re.I):
        families += 1
    if re.search(r"\b\d{1,3}\s*%", t):
        families += 1
    if re.search(r"\b\d+\.?\d*\s*x\s+", t, re.I) or re.search(
        r"\b\d+\s*times\s+", t, re.I
    ):
        families += 1
    return families


def reply_dual_sentences_both_metrics(text: str) -> bool:
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    parts = [p for p in parts if p.strip()]
    if len(parts) < 2:
        return False

    def _m(s: str) -> bool:
        return bool(
            re.search(r"\d{1,3}\s*%|[\$€£]\s*\d", s)
        )

    return _m(parts[0]) and _m(parts[1])


REPLY_METRIC_HARD_LIMIT = 1


def evaluate_reply_polish_guard(text: str) -> PolishGuardResult:
    """Stricter limits for thread replies."""
    res = PolishGuardResult()
    t = text or ""
    rc = reply_metric_count(t)
    res.penalties["reply_metric_count"] = float(rc)
    if rc > REPLY_METRIC_HARD_LIMIT:
        res.should_reject = True
        res.reasons.append("reply_metric_hard_limit")
    if ratio_expression_detection(t):
        res.should_reject = True
        res.reasons.append("reply_ratio_expression")
        res.ratio_hits.extend(ratio_expression_detection(t))
    if reply_dual_sentences_both_metrics(t):
        res.should_reject = True
        res.reasons.append("reply_dual_metric_sentences")
    if single_token_microstructure_hits(t):
        res.should_reject = True
        res.reasons.extend(single_token_microstructure_hits(t))
    # $ + % + ratio already in count; explicit combo
    has_d = bool(re.search(r"[\$€£]\s*[\d,.]+", t))
    has_p = bool(re.search(r"\d{1,3}\s*%", t))
    if has_d and has_p and re.search(r"\bx\s+", t, re.I):
        res.should_reject = True
        res.reasons.append("reply_dollar_pct_ratio_combo")
    return res


def opening_shape_hits_in_text(text: str) -> list[str]:
    tl = (text or "").lower()
    return [p for p in OPENING_SHAPE_PHRASES if p in tl]


def opening_shape_repetition_penalty(memory_data: dict[str, Any], text: str) -> float:
    recent = list(memory_data.get("opening_shape_hits") or [])[-36:]
    hits = opening_shape_hits_in_text(text)
    pen = 0.0
    for h in hits:
        n = recent.count(h)
        if n >= 2:
            pen += 0.55 + 0.15 * (n - 2)
        elif n == 1:
            pen += 0.2
    return min(pen, 2.5)


def record_opening_shape_for_text(memory_data: dict[str, Any], text: str, cap: int = 120) -> None:
    for h in opening_shape_hits_in_text(text):
        memory_data.setdefault("opening_shape_hits", []).append(h)
    memory_data["opening_shape_hits"] = (memory_data.get("opening_shape_hits") or [])[-cap:]


def apply_editorial_polish_pass(
    text: str,
    *,
    role: str = "body",
    memory_data: dict[str, Any] | None = None,
) -> PolishPassResult:
    """
    Deterministic surface repairs: grammar, soft numbers, ratio wording.
    """
    if not text:
        return PolishPassResult(text=text)
    actions: list[str] = []
    t = text
    t, gacts = light_grammar_sanity_pass(t)
    actions.extend(gacts)
    t, sacts = normalize_soft_number_collisions(t)
    actions.extend(sacts)
    t, racts = _rewrite_ratio_expressions(t)
    actions.extend(racts)
    # Rotate one opening-shape phrase if same phrase in recent memory (optional soft nudge)
    if memory_data and role == "body":
        recent = memory_data.get("opening_shape_hits") or []
        for phrase in OPENING_SHAPE_PHRASES:
            if phrase in t.lower() and recent.count(phrase) >= 2:
                alt = OPENING_SHAPE_ALTERNATIVES[
                    hash(phrase + str(len(recent))) % len(OPENING_SHAPE_ALTERNATIVES)
                ]
                # only replace first occurrence, case-insensitive
                t, n = re.subn(
                    re.escape(phrase),
                    alt,
                    t,
                    count=1,
                    flags=re.I,
                )
                if n:
                    actions.append("opening_shape_rotation")
                break
    return PolishPassResult(text=t.strip(), actions=actions)


def evaluate_polish_guard(
    text: str,
    *,
    role: str = "body",
    memory_data: dict[str, Any] | None = None,
) -> PolishGuardResult:
    """Reject / penalize remaining artifacts after normalization."""
    res = PolishGuardResult()
    if not text or not str(text).strip():
        return res
    t = text

    if role in ("body", "main"):
        if headline_colon_metric_detection(t):
            res.should_reject = True
            res.headline_hits.append("headline_colon_metric")
            res.reasons.append("headline_colon_metric_reject")
        for v in info_budget_violations(t, role="body"):
            res.budget_hits.append(v)
            if v == "headline_budget_metric":
                res.should_reject = True
                res.reasons.append("headline_info_budget")

    sh = soft_number_collision_guard(t)
    if sh:
        res.should_reject = True
        res.reasons.extend(sh)

    slots = slot_collision_detection(t)
    if slots:
        res.slot_hits.extend(slots)
        res.should_reject = True
        res.reasons.append("slot_collision")

    ratios = ratio_expression_detection(t)
    if ratios:
        res.ratio_hits.extend(ratios)
        res.should_reject = True
        res.reasons.append("ratio_expression_residual")

    micro = single_token_microstructure_hits(t)
    if micro:
        res.micro_hits.extend(micro)
        res.should_reject = True
        res.reasons.extend(micro)

    if memory_data is not None and role in ("body", "main"):
        osh = opening_shape_hits_in_text(t)
        recent = list(memory_data.get("opening_shape_hits") or [])[-24:]
        for h in osh:
            if recent.count(h) >= 3:
                res.penalties["opening_shape_cluster"] = opening_shape_repetition_penalty(
                    memory_data, t
                )
                break

    res.penalties["band_exact_dup"] = band_exact_duplication_penalty(t)
    return res


def polish_penalty_for_scoring(
    text: str,
    *,
    role: str = "body",
    memory_data: dict[str, Any] | None = None,
) -> float:
    """Positive = subtract from score."""
    pen = 0.0
    pen += ratio_expression_penalty(text)
    pen += band_exact_duplication_penalty(text)
    pen += microstructure_single_penalty(text)
    if soft_number_collision_guard(text):
        pen += 2.0
    if headline_colon_metric_detection(text):
        pen += 3.0
    for v in info_budget_violations(text, role=role if role != "reply" else "body"):
        if v == "headline_budget_metric":
            pen += 1.2
        elif v == "main_budget_dense":
            pen += 0.9
    if memory_data is not None:
        pen += opening_shape_repetition_penalty(memory_data, text)
    if role == "reply":
        pen += 1.4 * max(0, reply_metric_count(text) - 1)
    return min(pen, 14.0)


def polish_bonus_for_scoring(
    text: str,
    *,
    role: str = "body",
) -> float:
    """Small reward for clean single-anchor feel."""
    bon = 0.0
    if role == "reply" and reply_metric_count(text) <= 1 and not ratio_expression_detection(
        text
    ):
        bon += 0.35
    if role in ("body", "main"):
        if (
            not slot_collision_detection(text)
            and not ratio_expression_detection(text)
            and not single_token_microstructure_hits(text)
        ):
            bon += 0.4
    return bon
