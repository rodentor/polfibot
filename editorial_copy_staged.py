"""
editorial_copy_staged.py — Staged copy pipeline: intent → draft → validate → repair → guard-ready.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe
from editorial_copy_contract import EditorialCopyContract, validate_and_repair_copy


@dataclass
class CopyIntent:
    tweet_role: str = "main"
    value_mode: str = ""
    story_stage: str = "first_mention"
    move_type: str = ""
    resolution_band: str = ""
    policy_flags: list[str] = field(default_factory=list)
    repricing_caution: bool = False


def build_copy_intent(
    event: dict,
    editorial_context: dict | None,
    strategy_contract: dict | None,
    policy_log: dict | None,
) -> dict[str, Any]:
    ec = editorial_context or {}
    sc = strategy_contract or {}
    pol = policy_log or {}
    nar = ec.get("narrative") or {}
    ins = event.get("editorial_insertion") or {}
    ins_active = bool(ins.get("active"))

    ccov = event.get("continuity_coverage") or {}
    c_elig = bool(ccov.get("eligible"))
    c_state = (event.get("continuity_state") or "").lower()
    tone = "standard"
    if c_elig:
        if c_state == "state_update":
            tone = "calm_observational"
        elif c_state == "context":
            tone = "contextual_background"
        elif c_state == "slow_developing":
            tone = "restrained_progress"
        elif c_state == "bridge_light":
            tone = "relational_soft"
        elif c_state == "low_resolution_watch":
            tone = "watch_not_alarm"
    return {
        "tweet_role": "main",
        "value_mode": (ec.get("news_tier") or {}).get("tier", ""),
        "story_stage": nar.get("stage", "first_mention"),
        "move_type": sc.get("move_type") or event.get("move_type") or "",
        "resolution_band": sc.get("time_to_resolution_band")
        or event.get("time_to_resolution_band")
        or "",
        "policy_flags": list(pol.get("flags") or []),
        "repricing_caution": "repricing_non_alarm" in (pol.get("flags") or []),
        "continuity_eligible": c_elig,
        "continuity_state": event.get("continuity_state"),
        "continuity_role_hint": event.get("continuity_role_hint"),
        "continuity_tone": tone,
        "macro_insertion": ins_active,
        "insertion_role": ins.get("role") if ins_active else None,
        "insertion_tone": (
            "macro_calm"
            if ins_active
            else "standard"
        ),
    }


@dataclass
class StructuredDraft:
    headline_core: str = ""
    body_core: str = ""
    context_line: str = ""
    comparison_line: str = ""
    raw: str = ""


def build_structured_draft(text: str) -> dict[str, Any]:
    """Split published string into parts (best-effort, preserves semantics)."""
    t = (text or "").strip()
    if "\n\n" in t:
        hl, rest = t.split("\n\n", 1)
        parts = [p.strip() for p in rest.split("\n") if p.strip()]
        body = parts[0] if parts else ""
        ctx = parts[1] if len(parts) > 1 else ""
        cmp_ = parts[2] if len(parts) > 2 else ""
        return {
            "headline_core": hl.strip(),
            "body_core": body,
            "context_line": ctx,
            "comparison_line": cmp_,
            "raw": t,
        }
    lines = [ln.strip() for ln in t.split("\n") if ln.strip()]
    return {
        "headline_core": lines[0] if lines else "",
        "body_core": lines[1] if len(lines) > 1 else "",
        "context_line": lines[2] if len(lines) > 2 else "",
        "comparison_line": lines[3] if len(lines) > 3 else "",
        "raw": t,
    }


def validate_draft_against_intent(
    draft: dict[str, Any],
    intent: dict[str, Any],
) -> list[str]:
    """Light validation: intent flags vs empty draft parts."""
    issues: list[str] = []
    if intent.get("repricing_caution") and not (draft.get("headline_core") or "").strip():
        issues.append("empty_headline_under_repricing_caution")
    return issues


def run_staged_copy_pipeline(
    raw_text: str,
    event: dict,
    editorial_context: dict | None,
    strategy_contract: dict | None,
    policy_log: dict | None,
    copy_contract_obj: EditorialCopyContract,
    *,
    role: str = "main",
) -> tuple[str, dict[str, Any]]:
    intent = build_copy_intent(event, editorial_context, strategy_contract, policy_log)
    draft = build_structured_draft(raw_text)
    val_issues = validate_draft_against_intent(draft, intent)
    repaired, repair_log = validate_and_repair_copy(raw_text, copy_contract_obj, role=role)

    # Preserve intent: repairs only touch surface (periods, duplicate parens)
    log = json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "stages": ["intent", "structured_draft", "validate", "repair", "guard_ready"],
            "intent": intent,
            "draft": draft,
            "validation_issues": val_issues,
            "repair_log": repair_log,
            "intent_preserved": True,
        }
    )
    return repaired, log
