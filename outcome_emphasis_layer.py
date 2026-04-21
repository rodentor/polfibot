"""
outcome_emphasis_layer.py — Outcome-first rendering when a market has a dominant outcome.

Does not change detection or scoring. Rewrites prose so the leading outcome anchors the sentence.
Runs before fluency (callers); fluency must not move the outcome off the lead position.
"""

from __future__ import annotations

import re
from typing import Any

import config as cfg

# Template/AI path: do not replace data-dense copy (whale $, pp moves, multi-metric).
_DEFAULT_EXCLUDE_PUBLISH = frozenset(
    {
        "WHALE_ALERT",
        "MARKET_SHOCK",
        "THRESHOLD_CROSS",
        "VOLUME_SURGE",
        "EXPIRING_SOON",
        "NEW_LISTING",
        "LIVE_SPORTS_SHOCK",
        "BREAKING",
        "MULTI_MARKET_CORRELATION",
        "CATEGORY_ROUNDUP",
    }
)


def _preserve_numeric_payload(before: str, after: str) -> bool:
    """If emphasis would drop dollar amounts, pp, or stacked %, reject transform."""
    if not before or not after:
        return False
    if "$" in before and "$" not in after:
        return False
    if re.search(r"\bpp\b", before, re.I) and not re.search(r"\bpp\b", after, re.I):
        return False
    if before.count("%") >= 2 and after.count("%") < before.count("%"):
        return False
    return True


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def _format_anchor(anchor: str) -> str:
    a = anchor.strip()
    if not a:
        return a
    if a.upper() in ("YES", "NO"):
        return a.upper()
    if len(a) <= 4 and a.lower() in ("yes", "no"):
        return a.upper()
    return a[0].upper() + a[1:] if len(a) > 1 else a.upper()


def dominance_from_semantic_state(
    state: Any,
    event: dict[str, Any] | None = None,
) -> tuple[bool, str, str]:
    """
    Returns (dominant, anchor_label, domain_hint) using SemanticMarketState (0–100 ladder).
    """
    ladder = sorted(state.ladder, key=lambda x: -x[1]) if getattr(state, "ladder", None) else []
    if len(ladder) >= 2:
        p1, p2 = ladder[0][1], ladder[1][1]
        gap = p1 - p2
        dominant = p1 >= float(
            getattr(cfg, "OUTCOME_DOMINANCE_MIN_PCT", 55.0)
        ) and gap >= float(getattr(cfg, "OUTCOME_DOMINANCE_GAP_PP", 6.0))
        anchor = str(ladder[0][0]).strip()
    else:
        p1 = float(getattr(state, "leader_prob", 0) or 0)
        dominant = p1 >= float(getattr(cfg, "OUTCOME_DOMINANCE_MIN_PCT", 55.0))
        anchor = str(
            getattr(state, "leader_outcome", None)
            or getattr(state, "subject_outcome", "")
            or ""
        ).strip()

    domain = "general"
    q = (getattr(state, "market_question", None) or "").lower()
    if "over" in q and "under" in q:
        domain = "sports_total"
    elif getattr(state, "subject_label_type", "") == "yes_no":
        domain = "binary"
    if event:
        cat = (event.get("category") or event.get("cat_slug") or "").lower()
        mk = (event.get("market") or "").lower()
        if cat == "sports":
            domain = "sports"
        if "over" in mk or "under" in mk or "o/u" in mk:
            domain = "sports_total"
        elif cat in ("finance", "crypto"):
            domain = "finance"

    return dominant, anchor, domain


def dominance_from_event(event: dict[str, Any]) -> tuple[bool, str, str]:
    """Dominance + anchor for pipeline events (continuity, template path)."""
    try:
        from editorial_language_engine import build_outcome_ladder
    except Exception:
        build_outcome_ladder = lambda _raw: []  # type: ignore

    raw = event.get("raw_data") if isinstance(event.get("raw_data"), dict) else {}
    ladder = build_outcome_ladder(raw)
    ladder = sorted(ladder, key=lambda x: -x[1]) if ladder else []

    if len(ladder) >= 2:
        p1, p2 = ladder[0][1], ladder[1][1]
        gap = p1 - p2
        dominant = p1 >= float(
            getattr(cfg, "OUTCOME_DOMINANCE_MIN_PCT", 55.0)
        ) and gap >= float(getattr(cfg, "OUTCOME_DOMINANCE_GAP_PP", 6.0))
        anchor = str(ladder[0][0]).strip()
    else:
        cp = float(event.get("curr_price") or event.get("new_price") or 0.5)
        p1 = round(cp * 100.0, 1)
        dominant = p1 >= float(getattr(cfg, "OUTCOME_DOMINANCE_MIN_PCT", 55.0))
        anchor = str(event.get("leading_outcome") or "").strip()
        if not anchor:
            anchor = "Yes" if cp >= 0.5 else "No"

    cat = (event.get("category") or event.get("cat_slug") or "").lower()
    domain = "general"
    if cat == "sports":
        domain = "sports"
    elif cat in ("finance", "crypto"):
        domain = "finance"
    mk = (event.get("market") or "").lower()
    if "over" in mk or "under" in mk or "o/u" in mk:
        domain = "sports_total"

    return dominant, anchor, domain


def outcome_leads_sentence(text: str, anchor: str) -> bool:
    """True if the sentence opens with the outcome (flexible match)."""
    if not text or not anchor:
        return True
    t = _norm(text)
    a = anchor.strip()
    if not a:
        return True
    tl = t.lower()
    al = a.lower()
    if tl.startswith(al):
        return True
    # "Over 9.5" style
    if al in tl[: min(len(tl), len(al) + 12)]:
        idx = tl.find(al)
        if idx == 0 or (idx < 3 and t[:idx].strip() in ('"', "'")):
            return True
    fmt = _format_anchor(a)
    if tl.startswith(fmt.lower()):
        return True
    return False


# Deterministic rewrites (burying → anchor-first)
_REWRITE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?i)^the hierarchy remains intact, with\s+(.+?)\s+still\s+leading",
        ),
        r"\1 still leads, with the hierarchy unchanged",
    ),
    (
        re.compile(
            r"(?i)^the market still favors\s+(\w+)\b",
        ),
        r"\1 still leads",
    ),
    (
        re.compile(r"(?i)^pricing leans toward\s+(\w+)\b"),
        r"\1 still leads",
    ),
    (
        re.compile(r"(?i)^the market leans toward\s+(\w+)\b"),
        r"\1 still leads",
    ),
    (
        re.compile(r"(?i)^(.+?)\s+remains the controlling price\b"),
        r"\1 still leads",
    ),
    (
        re.compile(r"(?i)^(.+?)\s+remains the controlling priced outcome\b"),
        r"\1 still leads",
    ),
]


def apply_outcome_emphasis_transform(
    text: str,
    anchor: str,
    *,
    domain: str = "general",
) -> str:
    """
    Rewrite so anchor leads when possible. Caller ensures dominance is True.
    Avoids 'comfortably' (continuity character conflict).
    """
    if not text or not anchor:
        return text
    orig = text
    t = _norm(text)
    if outcome_leads_sentence(t, anchor):
        return t

    for rx, repl in _REWRITE_PATTERNS:
        if rx.search(t):
            t2 = rx.sub(repl, t, count=1)
            if t2 != t:
                t = _norm(t2)
                if outcome_leads_sentence(t, anchor) and _preserve_numeric_payload(orig, t):
                    return t

    # Tail: preserve clause after last em-dash or ", with "
    tail = ""
    m = re.search(r"(?i),\s*with\s+(.+)$", t)
    if m:
        tail = m.group(1).strip().rstrip(".")
    elif "—" in t:
        parts = t.split("—", 1)
        if len(parts) == 2:
            tail = parts[1].strip().rstrip(".")

    fa = _format_anchor(anchor)
    if domain == "sports_total" and fa.lower().startswith("over"):
        if tail:
            cand = f"{fa} is heavily priced now, with {tail}."
        else:
            cand = f"{fa} is heavily priced now, with the total stabilizing."
        if _preserve_numeric_payload(orig, cand):
            return cand
        return orig
    if domain == "finance":
        if tail:
            cand = f"{fa} remains the focal level, with {tail}."
        else:
            cand = f"{fa} remains the focal level, with pricing clustered nearby."
        if _preserve_numeric_payload(orig, cand):
            return cand
        return orig

    if tail:
        cand = f"{fa} still leads, with {tail}."
    else:
        cand = f"{fa} still leads, with alternatives trailing."
    if _preserve_numeric_payload(orig, cand):
        return cand
    return orig


def apply_outcome_emphasis_continuity(
    text: str,
    event: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Continuity editorial: outcome → structure → context."""
    if not getattr(cfg, "USE_OUTCOME_EMPHASIS_LAYER", True):
        return text, {"applied": False}

    dom, anchor, domain = dominance_from_event(event)
    meta: dict[str, Any] = {
        "applied": False,
        "dominant": dom,
        "anchor": anchor,
        "domain": domain,
    }
    if not dom or not anchor:
        return text, meta

    out = apply_outcome_emphasis_transform(text, anchor, domain=domain)
    if not _preserve_numeric_payload(text, out):
        return text, {**meta, "applied": False, "skipped": "payload"}
    meta["applied"] = out != text or outcome_leads_sentence(out, anchor)
    meta["outcome_emphasis"] = True
    return out, meta


def verify_outcome_after_fluency(
    baseline: str,
    after: str,
    anchor: str | None,
) -> bool:
    """If anchor set, fluency must keep outcome at sentence start."""
    if not anchor or not getattr(cfg, "USE_OUTCOME_EMPHASIS_LAYER", True):
        return True
    if outcome_leads_sentence(after, anchor):
        return True
    return outcome_leads_sentence(baseline, anchor)


def apply_outcome_emphasis_for_publish(
    text: str,
    event: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Template / AI polish path: emphasize outcome before content guard."""
    if not getattr(cfg, "USE_OUTCOME_EMPHASIS_LAYER", True):
        return text, {"applied": False}
    et = str(event.get("type") or "").upper()
    excl = getattr(
        cfg,
        "OUTCOME_EMPHASIS_EXCLUDE_PUBLISH_TYPES",
        _DEFAULT_EXCLUDE_PUBLISH,
    )
    if et in excl:
        return text, {"applied": False, "skipped": "signal_type"}
    dom, anchor, domain = dominance_from_event(event)
    meta: dict[str, Any] = {"applied": False, "dominant": dom, "anchor": anchor}
    if not dom or not anchor:
        return text, meta
    out = apply_outcome_emphasis_transform(text, anchor, domain=domain)
    if not _preserve_numeric_payload(text, out):
        return text, {**meta, "applied": False, "skipped": "payload"}
    meta["applied"] = out != text or outcome_leads_sentence(out, anchor)
    return out, meta
