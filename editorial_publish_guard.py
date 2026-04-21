"""
editorial_publish_guard.py — Publish-time detection of legacy ticker / metric-dump phrasing.

Logs only; editorial path uses this to re-rank or replace candidates before publish.
"""

from __future__ import annotations

import re
from typing import Any

from editorial_presentation import presentation_regression_hits
from editorial_quality_guard import evaluate_style_guard
from editorial_style_bible import style_regression_hits
import config as cfg

# Patterns that indicate internal-summary / terminal style, not editorial notes
_LEGACY_RES: list[tuple[str, re.Pattern]] = [
    ("current_consensus_colon", re.compile(r"Current consensus:\s*", re.I)),
    ("new_listing_drawing_flow", re.compile(r"New listing drawing flow:\s*", re.I)),
    ("paren_volume_label", re.compile(r"\(\s*Volume:\s*", re.I)),
    ("daily_avg_phrase", re.compile(r"\bdaily avg\b", re.I)),
    ("notional_24h", re.compile(r"\b24h notional\b", re.I)),
    ("metric_dump_colon", re.compile(r":\s*\d{1,3}%\s*\(\s*Volume\s*:", re.I)),
    ("near_pct_notional_line", re.compile(r"near\s+\d{1,3}\s*%.*\bnotional\b", re.I)),
    ("raw_consensus_line", re.compile(r"^\s*consensus\s*:", re.I | re.M)),
]


def legacy_pattern_hits(text: str) -> list[str]:
    """Return list of matched legacy pattern keys (empty if clean)."""
    if not text or not str(text).strip():
        return []
    hits: list[str] = []
    for key, pat in _LEGACY_RES:
        if pat.search(text):
            hits.append(key)
    return hits


def is_legacy_publish_style(text: str) -> tuple[bool, list[str]]:
    """True if text matches legacy ticker-style policy violations."""
    h = legacy_pattern_hits(text)
    return (len(h) > 0, h)


class PublishGuardStatus:
    PASS = "pass"
    REPAIRED = "repaired"
    SOFT_FAIL = "soft_fail"
    HARD_FAIL = "hard_fail"


def evaluate_publish_guard_structured(
    text: str,
    *,
    copy_repair_applied: bool = False,
) -> dict[str, Any]:
    """
    Structured guard outcome for pipeline integrity (static analysis).
    Controller / X posting may still add further rewrites — log separately.
    """
    # TEMP DEBUG ONLY — disable before production
    if getattr(cfg, "FORCE_DEBUG_PUBLISH", False):
        return {
            "status": PublishGuardStatus.PASS,
            "legacy_hits": [],
            "presentation_hits": [],
            "style_regression_hits": [],
            "style_guard_reject": False,
            "reasons": ["force_debug_publish"],
            "passed": True,
            "blocked": False,
            "reason": "force_debug_publish",
        }
    bad, legacy_hits = is_legacy_publish_style(text)
    guard = evaluate_style_guard(text)
    pres = presentation_regression_hits(text)
    sty = style_regression_hits(text)

    reasons: list[str] = []
    if copy_repair_applied:
        reasons.append("copy_contract_repair_pre_guard")
    if bad:
        reasons.append(f"legacy_style:{legacy_hits}")
    if pres:
        reasons.append(f"presentation:{pres}")
    if sty:
        reasons.append(f"style_regression:{sty}")
    if guard.should_reject:
        reasons.append(f"style_guard:{guard.hard_forbidden_hits or guard.regression_hits}")
        status = PublishGuardStatus.HARD_FAIL
    elif copy_repair_applied:
        status = PublishGuardStatus.REPAIRED
    elif bad or pres or sty:
        status = PublishGuardStatus.SOFT_FAIL
    else:
        status = PublishGuardStatus.PASS

    return {
        "status": status,
        "legacy_hits": legacy_hits,
        "presentation_hits": pres,
        "style_regression_hits": sty,
        "style_guard_reject": guard.should_reject,
        "reasons": reasons,
    }


def audit_final_text(
    text: str,
    source_label: str,
    *,
    logger: Any = None,
) -> None:
    """Log warning if final text still looks legacy (all paths)."""
    # TEMP DEBUG ONLY — disable before production
    if getattr(cfg, "FORCE_DEBUG_PUBLISH", False):
        return None
    bad, hits = is_legacy_publish_style(text)
    if bad and logger:
        logger.warning(
            f"[PublishGuard] legacy_style_detected source={source_label} "
            f"hits={hits} preview={text[:160]!r}"
        )
    pres = presentation_regression_hits(text)
    if pres and logger:
        logger.warning(
            f"[PublishGuard] presentation_regression source={source_label} "
            f"hits={pres} preview={text[:160]!r}"
        )
    sty = style_regression_hits(text)
    if sty and logger:
        logger.warning(
            f"[PublishGuard] style_regression source={source_label} "
            f"hits={sty} preview={text[:160]!r}"
        )
    guard = evaluate_style_guard(text)
    if guard.should_reject and logger:
        logger.warning(
            f"[PublishGuard] style_guard_reject source={source_label} "
            f"severity={guard.severity.value} hard={guard.hard_forbidden_hits} "
            f"regressions={guard.regression_hits} preview={text[:160]!r}"
        )
