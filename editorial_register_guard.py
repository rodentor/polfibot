"""
editorial_register_guard.py — Terminal / desk / quant register control (tone only).

Facts unchanged: detection and penalties are phrasing-level, not probability edits.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ── Microstructure / desk clichés (semantic clusters for memory + scoring) ─
MICROSTRUCTURE_COMMENTARY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bagainst the tape\b", "against_the_tape"),
    (r"\bthe tape\b", "tape_reference"),
    (r"\bbook thickens\b", "book_thickens"),
    (r"\border book\b", "order_book"),
    (r"\bbook builds\b", "book_builds"),
    (r"\bbook deepens\b", "book_deepens"),
    (r"\bliquidity deepens\b", "liquidity_deepens"),
    (r"\bmarket thickens\b", "market_thickens"),
    (r"\btape firms\b", "tape_firms"),
    (r"\btape pressure\b", "tape_pressure"),
    (r"\bstrike against the tape\b", "strike_against_tape"),
    (r"\bat the tape\b", "at_the_tape"),
    (r"\bthrough the level\b", "through_the_level"),
    (r"\bprints through\b", "prints_through"),
    (r"\bprinting at\b", "printing_at"),
)

TURNOVER_SUMMARY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bturnover leads the story\b", "turnover_leads_story"),
    (r"\bflow leads the story\b", "flow_leads_story"),
    (r"\bactivity leads the story\b", "activity_leads_story"),
    (r"\bvolume is the story\b", "volume_is_story"),
    (r"\bturnover is the main\b", "turnover_main_feature"),
)

DESK_REPRICING_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\babsorb(?:s|ing)?\s+(?:a\s+)?\d+\s*pp\b", "absorb_pp"),
    (r"\babsorb(?:s|ing)?\s+a\s+move\b", "absorb_move"),
    (r"\btakes a move\b", "takes_move"),
    (r"\breprices through\b", "reprices_through"),
    (r"\brunning about\s+\d", "running_x_above"),
    (r"\brunning\s+\d+\.?\d*x\s+above\b", "running_mult_above"),
    (r"\b\d+\s*pp\s+of movement\b", "pp_of_movement"),
    (r"\b\d+\s*pp\s+move\b", "pp_move_desk"),
)

class RegisterSeverity(str, Enum):
    NONE = "none"
    WARN = "warn"
    REJECT = "reject"


@dataclass
class RegisterGuardResult:
    microstructure_hits: list[str] = field(default_factory=list)
    jargon_hits: list[str] = field(default_factory=list)
    ticker_hits: list[str] = field(default_factory=list)
    duplicate_soft_hits: list[str] = field(default_factory=list)
    turnover_cluster_hits: list[str] = field(default_factory=list)
    desk_repricing_hits: list[str] = field(default_factory=list)
    severity: RegisterSeverity = RegisterSeverity.NONE
    should_reject: bool = False
    warnings: list[str] = field(default_factory=list)


# Ticker-style sentence opening (arrow / symbol-led level)
_RE_TICKER_OPEN = re.compile(
    r"(?m)^\s*[↓↑]\s*[\$]?[\d,.]+[kKmM]?(?:\s|$|,|\.)",
)
_RE_TICKER_DOLLAR_LEAD = re.compile(
    r"(?m)^\s*\$\s*[\d,.]+[kKmM]?\s+(?:is|toward|towards|to|at)\s",
    re.I,
)

# Duplicate soft number: same % repeated in parens or redundant near X% (near X%)
_RE_DUP_SOFT_1 = re.compile(
    r"(\d{1,3})\s*%[^\n(]{0,120}?\(\s*(?:near|about|around)?\s*\1\s*%",
    re.I,
)
_RE_DUP_SOFT_2 = re.compile(
    r"(?:near|about|around)\s+(\d{1,3})\s*%[^\n(]{0,80}?\(\s*(?:near|about|around)\s+\1\s*%",
    re.I,
)
_RE_DUP_SOFT_3 = re.compile(
    r"implied odds sit near\s+(\d{1,3})\s*%,\s*with[^\n]{0,40}?(?:near|about)\s+\1\s*%",
    re.I,
)


def duplicate_soft_number_hit(text: str) -> list[str]:
    """Detect redundant probability phrasing (editorial breakage)."""
    if not text or not str(text).strip():
        return []
    hits: list[str] = []
    t = text
    if _RE_DUP_SOFT_1.search(t):
        hits.append("dup_pct_paren_same")
    if _RE_DUP_SOFT_2.search(t):
        hits.append("dup_near_near_paren")
    if _RE_DUP_SOFT_3.search(t):
        hits.append("dup_implied_near_repeat")
    return hits


def ticker_symbol_opening_hit(text: str) -> list[str]:
    """Symbol / arrow led line openings (terminal aesthetics)."""
    hits: list[str] = []
    if not text:
        return hits
    for line in text.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        if _RE_TICKER_OPEN.match(line):
            hits.append("arrow_led_level")
        if _RE_TICKER_DOLLAR_LEAD.match(line):
            hits.append("dollar_strike_lead")
        break
    return hits


def _scan_patterns(text: str, patterns: tuple[tuple[str, str], ...]) -> list[str]:
    tl = text or ""
    found: list[str] = []
    for rx, key in patterns:
        if re.search(rx, tl, re.I):
            found.append(key)
    return found


def reply_metric_load_score(text: str) -> float:
    """
    Higher = more metric + jargon dense (reply-specific). Used for penalty.
    """
    from editorial_numeric_guard import (
        exact_percent_count,
        dollar_notional_hits,
        x_multiple_count,
        soft_percent_phrase_count,
    )

    t = text or ""
    if not t.strip():
        return 0.0
    # Count desk jargon clusters
    mj = len(_scan_patterns(t, MICROSTRUCTURE_COMMENTARY_PATTERNS))
    tj = len(_scan_patterns(t, TURNOVER_SUMMARY_PATTERNS))
    dj = len(_scan_patterns(t, DESK_REPRICING_PATTERNS))
    pct = exact_percent_count(t) + soft_percent_phrase_count(t)
    dol = dollar_notional_hits(t)
    xm = x_multiple_count(t)
    return (
        pct * 1.1
        + dol * 1.25
        + xm * 1.4
        + mj * 1.5
        + tj * 1.8
        + dj * 1.2
        + (1.0 if duplicate_soft_number_hit(t) else 0.0) * 3.0
    )


def evaluate_register_guard(
    text: str,
    *,
    role: str = "body",
    signal_type: str = "",
) -> RegisterGuardResult:
    """
    role: body | reply — replies use stricter overload / jargon rejection.
    """
    t = text or ""
    res = RegisterGuardResult()

    res.microstructure_hits = _scan_patterns(t, MICROSTRUCTURE_COMMENTARY_PATTERNS)
    res.turnover_cluster_hits = _scan_patterns(t, TURNOVER_SUMMARY_PATTERNS)
    res.desk_repricing_hits = _scan_patterns(t, DESK_REPRICING_PATTERNS)
    res.duplicate_soft_hits = duplicate_soft_number_hit(t)
    res.ticker_hits = ticker_symbol_opening_hit(t)
    res.jargon_hits = sorted(
        set(res.turnover_cluster_hits) | set(res.desk_repricing_hits)
    )

    # Severity
    hard = bool(res.ticker_hits) or bool(res.duplicate_soft_hits)
    cluster_score = (
        len(set(res.microstructure_hits))
        + len(set(res.turnover_cluster_hits))
        + len(set(res.desk_repricing_hits))
    )

    if hard:
        res.severity = RegisterSeverity.REJECT
        res.should_reject = True
        res.warnings.extend(res.ticker_hits + res.duplicate_soft_hits)
    elif role == "reply":
        rml = reply_metric_load_score(t)
        if rml >= 12.0 or (cluster_score >= 2 and rml >= 7.0):
            res.severity = RegisterSeverity.REJECT
            res.should_reject = True
            res.warnings.append(f"reply_metric_overload:{rml:.1f}")
        elif cluster_score >= 2 or rml >= 8.0:
            res.severity = RegisterSeverity.WARN
            res.warnings.append(f"reply_register_heavy:{rml:.1f}")
    else:
        # main body
        if cluster_score >= 3 and len(res.microstructure_hits) >= 2:
            res.severity = RegisterSeverity.REJECT
            res.should_reject = True
            res.warnings.append("desk_cluster_stack")
        elif cluster_score >= 2:
            res.severity = RegisterSeverity.WARN
    # Story-type nuance: NEW_LISTING — extra rejection for tape/book heavy
    if signal_type == "NEW_LISTING" and (
        "tape_reference" in res.microstructure_hits or "order_book" in res.microstructure_hits
    ):
        if len(res.microstructure_hits) >= 1:
            res.severity = RegisterSeverity.REJECT
            res.should_reject = True
            res.warnings.append("new_listing_terminal_opening_flow")

    return res


def register_penalty_for_scoring(
    text: str,
    *,
    role: str = "body",
    signal_type: str = "",
) -> float:
    """Positive float = subtract from candidate score."""
    rg = evaluate_register_guard(text, role=role, signal_type=signal_type)
    pen = 0.0
    pen += 0.9 * len(set(rg.microstructure_hits))
    pen += 1.2 * len(set(rg.turnover_cluster_hits))
    pen += 1.0 * len(set(rg.desk_repricing_hits))
    pen += 2.2 * len(rg.duplicate_soft_hits)
    pen += 2.8 * len(rg.ticker_hits)
    if rg.severity == RegisterSeverity.WARN:
        pen += 0.55
    if role == "reply":
        pen += 0.35 * max(0.0, reply_metric_load_score(text) - 6.0)
    return min(pen, 14.0)


def firm_editorial_register_bonus(text: str) -> float:
    """Small reward for clean editorial prose (no desk clusters, single soft anchor)."""
    rg = evaluate_register_guard(text, role="body", signal_type="")
    if rg.should_reject or rg.severity == RegisterSeverity.WARN:
        return 0.0
    if (
        not rg.microstructure_hits
        and not rg.turnover_cluster_hits
        and not rg.desk_repricing_hits
        and not rg.duplicate_soft_hits
    ):
        return 0.55
    return 0.0


def register_cluster_ids_for_memory(text: str) -> list[str]:
    """For semantic memory: track desk-register repetition across posts."""
    ids: list[str] = []
    for k in _scan_patterns(text or "", MICROSTRUCTURE_COMMENTARY_PATTERNS):
        ids.append(f"ms_{k}")
    for k in _scan_patterns(text or "", TURNOVER_SUMMARY_PATTERNS):
        ids.append(f"to_{k}")
    for k in _scan_patterns(text or "", DESK_REPRICING_PATTERNS):
        ids.append(f"dr_{k}")
    return ids


def record_register_clusters_for_text(memory_data: dict[str, Any], text: str, cap: int = 200) -> None:
    for cid in register_cluster_ids_for_memory(text):
        memory_data.setdefault("register_clusters", []).append(cid)
    memory_data["register_clusters"] = (memory_data.get("register_clusters") or [])[-cap:]


def register_repetition_penalty_recent(
    memory_data: dict[str, Any], text: str, *, window: int = 48
) -> float:
    ids = register_cluster_ids_for_memory(text)
    recent = list(memory_data.get("register_clusters") or [])[-window:]
    pen = 0.0
    for cid in ids:
        n = recent.count(cid)
        if n >= 3:
            pen += 0.85 + 0.2 * (n - 3)
        elif n == 2:
            pen += 0.5
        elif n == 1:
            pen += 0.18
    return min(pen, 3.0)
