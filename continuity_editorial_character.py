"""
continuity_editorial_character.py — Character-lock for continuity prose (HOW it sounds).

Runs after archetype + template pick, before controlled fluency; re-validates after fluency.
Does not replace continuity_editorial_layer detection/classification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from editorial_contracts import json_safe

# ── Character Rule 1 — not headline / not escalation ─────────────────────────
_HEADLINE_ESCALATION = (
    re.compile(r"\bthe market is turning\b", re.I),
    re.compile(r"\ba major shift\b", re.I),
    re.compile(r"\bthis signals\b", re.I),
    re.compile(r"\bthe outcome is moving toward\b", re.I),
    re.compile(r"\bbreaking\s+(news|move|development)\b", re.I),
    re.compile(r"\bmajor\s+(reversal|break|breakthrough)\b", re.I),
)

# ── Character Rule 2 — interpretation / psychology clusters ───────────────────
_CHARACTER_WORDS = re.compile(
    r"\b(confidence|comfortable|conviction|likely|expected|favoring|leaning|poised|"
    r"prediction|predict|certain|definitely|psychology|panic)\b",
    re.I,
)
_CHARACTER_PHRASES = (
    "market believes",
    "market expects",
    "leaning toward",
    "will win",
    "going to",
    "guarantee",
    "crash incoming",
)

# ── Character Rule 4 — direction-first (structure over direction) ─────────────
_DIRECTION_FIRST = re.compile(
    r"\b(is|are)\s+(moving|heading)\s+(to|toward|towards)\b|"
    r"\bpoints\s+to\b|"
    r"\bis\s+moving\s+toward\b|"
    r"\bheading\s+to\b",
    re.I,
)

# ── Character Rule 6 — harsh / alarm verbs (observational calm preferred) ────
# Exclude gerund "breaking" after "without" (e.g. "without breaking the range").
_HARSH_VERBS = re.compile(
    r"\b(surges?|surging|jumps?|jumping|"
    r"\bsignals?\b|signalling|signaling|"
    r"\bconfirms?\b|confirming|"
    r"\baccelerat\w*|"
    r"\bbreaks\b)\b",
    re.I,
)

# Short “Label: body” headline opener (aligned with continuity_editorial_layer)
_FORBIDDEN_HEADLINE_COLON = re.compile(r"^.{1,28}:\s")

# Multi-sentence (Rule 3): period + space + capital letter = second sentence
_MULTI_SENTENCE = re.compile(r"\.\s+[A-Z]")


@dataclass
class ContinuityCharacterResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)

    def to_log(self) -> dict:
        return json_safe({"character_pass": self.ok, "character_reasons": self.reasons})


def evaluate_continuity_character(text: str) -> ContinuityCharacterResult:
    """
    Full character gate for continuity output. All rules must pass.
    """
    reasons: list[str] = []
    if not text or not str(text).strip():
        return ContinuityCharacterResult(ok=False, reasons=["empty"])

    t = str(text).strip()
    tl = t.lower()

    if _MULTI_SENTENCE.search(t):
        reasons.append("multi_sentence")

    if _FORBIDDEN_HEADLINE_COLON.search(t):
        reasons.append("colon_headline_opener")

    for rx in _HEADLINE_ESCALATION:
        if rx.search(t):
            reasons.append("headline_escalation_pattern")

    if _CHARACTER_WORDS.search(t):
        reasons.append("interpretation_language")

    if re.search(r"\bset\s+to\b", tl):
        reasons.append("set_to_phrase")

    for p in _CHARACTER_PHRASES:
        if p in tl:
            reasons.append(f"banned_phrase:{p.strip()}")

    if _DIRECTION_FIRST.search(t):
        reasons.append("direction_first_phrasing")

    if _HARSH_VERBS.search(t):
        reasons.append("harsh_or_alarm_verb")

    # Lightweight budget: avoid heavy metric stacking
    if tl.count("%") > 1:
        reasons.append("heavy_metrics")
    if t.count(".") > 2:
        reasons.append("too_many_periods")

    return ContinuityCharacterResult(ok=len(reasons) == 0, reasons=reasons)


# ── Live sports continuity — domain drift (listing / band / financial register) ─
_LIVE_SPORTS_LISTING_BAND = (
    re.compile(r"\bopening\s+range\b", re.I),
    re.compile(r"\binitial\s+shape\b", re.I),
    re.compile(r"\bearly\s+structure\b", re.I),
    re.compile(r"\bmid[- ]?0s\b", re.I),
    re.compile(r"\blow[- ]?10s\b", re.I),
    re.compile(r"\bmid[- ]0s\b", re.I),
    re.compile(r"\blow[- ]10s\b", re.I),
    re.compile(r"\btoward\s+100\s*%", re.I),
    re.compile(r"\baround\s+98\s*%", re.I),
    re.compile(r"\btaking\s+shape\b", re.I),
    re.compile(r"\bsketching\b", re.I),
    re.compile(r"\bfirst\s+draft\b", re.I),
    re.compile(r"\bnew\s+listing\b", re.I),
    re.compile(r"\bmarkets\s+listing\b", re.I),
    re.compile(r"\bmore\s+markets\b", re.I),
    re.compile(r"\b0s\s+territory\b", re.I),
    re.compile(r"\b10s\s+territory\b", re.I),
)
_LIVE_FINANCIAL_REGISTER = (
    re.compile(r"\byield\s+curve\b", re.I),
    re.compile(r"\bfed\s+funds\b", re.I),
    re.compile(r"\bbasis\s+points\b", re.I),
    re.compile(r"\bfutures\s+curve\b", re.I),
)


def evaluate_live_sports_continuity(text: str) -> ContinuityCharacterResult:
    """
    Extra gate for in-play sports continuity: block listing/band language and metric stacking.
    """
    reasons: list[str] = []
    if not text or not str(text).strip():
        return ContinuityCharacterResult(ok=False, reasons=["empty"])
    t = str(text).strip()
    tl = t.lower()

    for rx in _LIVE_SPORTS_LISTING_BAND:
        if rx.search(t):
            reasons.append("live_listing_or_band_language")
    for rx in _LIVE_FINANCIAL_REGISTER:
        if rx.search(t):
            reasons.append("live_financial_register")

    if "%" in t and "pp" in tl:
        reasons.append("live_prob_pp_stack")

    if tl.count("%") > 1:
        reasons.append("live_heavy_probability")

    return ContinuityCharacterResult(ok=len(reasons) == 0, reasons=reasons)


def apply_fluency_with_character_revert(
    baseline: str,
    *,
    seed: int,
    live_sports: bool = False,
    outcome_anchor: str | None = None,
) -> tuple[str, dict]:
    """
    Run editorial_fluency_layer; if output fails character, revert to baseline.
    If live_sports, also revert on live-sports domain drift (listing/band/financial).
    If outcome_anchor set, revert when fluency moves the outcome off sentence start.
    """
    from editorial_fluency_layer import apply_controlled_fluency
    from outcome_emphasis_layer import outcome_leads_sentence

    fr = apply_controlled_fluency(
        baseline, [], seed=seed, memory_data=None, live_sports=live_sports
    )
    out = (fr.text or "").strip()
    if not out:
        out = baseline
    ce = evaluate_continuity_character(out)
    log: dict = {
        "fluency_applied": fr.applied,
        "fluency_actions": list(fr.actions or []),
        "character_after_fluency": ce.to_log(),
    }
    if not ce.ok:
        log["character_revert"] = True
        log["revert_reasons"] = ce.reasons
        return baseline, log
    if outcome_anchor and not outcome_leads_sentence(out, outcome_anchor):
        log["outcome_emphasis_revert"] = True
        log["outcome_anchor"] = outcome_anchor
        return baseline, log
    if live_sports:
        ls = evaluate_live_sports_continuity(out)
        log["live_sports_after_fluency"] = ls.to_log()
        if not ls.ok:
            log["live_sports_revert"] = True
            log["live_sports_revert_reasons"] = ls.reasons
            return baseline, log
    return out, log


def finalize_continuity_sentence(
    base_sentence: str,
    *,
    seed: int,
    live_sports: bool = False,
    outcome_anchor: str | None = None,
) -> tuple[str, dict]:
    """
    Template (already character-valid) → controlled fluency → revert if fluency breaks character.
    """
    base = (base_sentence or "").strip()
    out, flog = apply_fluency_with_character_revert(
        base,
        seed=seed,
        live_sports=live_sports,
        outcome_anchor=outcome_anchor,
    )
    return out, {"character_pass": True, "pre_fluency_pass": True, "fluency": flog}
