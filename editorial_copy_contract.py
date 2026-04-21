"""
editorial_copy_contract.py — Language contract between strategy and final copy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe


@dataclass
class EditorialCopyContract:
    headline_style: str = "no_trailing_period"
    sentence_count_range: tuple[int, int] = (1, 4)
    punctuation_rules: str = "terminal_sentence_end_only"
    parenthetical_rules: str = "no_duplicate_probability_band"
    reply_one_liner: bool = True
    repricing_caution: bool = False
    contract_version: int = CONTRACT_SCHEMA_VERSION


def build_copy_contract(
    event: dict,
    strategy_contract: dict[str, Any] | None,
) -> EditorialCopyContract:
    sc = strategy_contract or {}
    mt = (sc.get("move_type") or "").lower()
    mq = (sc.get("move_quality") or "").lower()
    caution = mt == "repricing" or mq in ("thin", "uncertain", "low")
    return EditorialCopyContract(
        repricing_caution=caution,
    )


_RE_DUP_PAREN_PROB = re.compile(
    r"(\d{1,3})\s*%[^\n(]{0,100}?\(\s*(?:near|about|around)?\s*\1\s*%",
    re.I,
)


def _strip_redundant_probability_paren(text: str) -> tuple[str, bool]:
    try:
        from editorial_register_guard import duplicate_soft_number_hit
    except Exception:
        duplicate_soft_number_hit = lambda _t: []  # type: ignore
    if not duplicate_soft_number_hit(text):
        return text, False
    t2 = re.sub(
        r"\(\s*(?:near|about|around)\s+\d{1,3}\s*%\s*\)",
        "",
        text,
        count=1,
        flags=re.I,
    )
    t2 = re.sub(r"\s{2,}", " ", t2).strip()
    return (t2, t2 != text)


def repair_headline_trailing_period(text: str) -> tuple[str, bool]:
    """First line (headline) should not end with '.' for social presentation."""
    if "\n\n" not in text:
        return text, False
    hl, body = text.split("\n\n", 1)
    hl = hl.strip()
    if hl.endswith("."):
        return hl[:-1].rstrip() + "\n\n" + body, True
    return text, False


def repair_duplicate_soft_probability(text: str) -> tuple[str, bool]:
    return _strip_redundant_probability_paren(text)


def validate_and_repair_copy(
    text: str,
    contract: EditorialCopyContract,
    *,
    role: str = "main",
) -> tuple[str, dict[str, Any]]:
    """
    Stages: validate → repair → log.
    Returns (final_text, copy_contract_log).
    """
    violations: list[str] = []
    repairs: list[str] = []
    t = text or ""

    if "\n\n" in t:
        hl = t.split("\n\n", 1)[0].strip()
        if hl.endswith("."):
            violations.append("headline_trailing_period")

    if _RE_DUP_PAREN_PROB.search(t):
        violations.append("duplicate_soft_probability_paren")

    t2, r1 = repair_headline_trailing_period(t)
    if r1:
        repairs.append("stripped_headline_trailing_period")
    t3, r2 = repair_duplicate_soft_probability(t2)
    if r2:
        repairs.append("collapsed_duplicate_probability_paren")

    final_status = "pass"
    if violations and repairs:
        final_status = "repaired"
    elif violations and not repairs:
        final_status = "soft_fail"

    log = {
        "schema_version": contract.contract_version,
        "contract_version": CONTRACT_SCHEMA_VERSION,
        "role": role,
        "repricing_caution": contract.repricing_caution,
        "initial_violations": violations,
        "repair_actions": repairs,
        "final_status": final_status,
    }
    return t3, json_safe(log)
