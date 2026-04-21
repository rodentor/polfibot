"""
editorial_text_structure.py — Structural text helpers (root fixes)

1. Semantic decomposition of binary "Will X?" titles into a natural likelihood clause.
2. Grammar-safe truncation (word/sentence boundaries) instead of raw character slicing.
3. Time horizon awareness (prefix by hours_to_resolution).
4. Resolution-criterion cues from description (orgs / sources) — no hallucination.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

# ── Madde 3: bilinen kurum / kaynak kalıpları (news_context / description) ──
_CUE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bUnited Nations\b", re.I), "the United Nations"),
    (re.compile(r"\bUN\b(?!\w)", re.I), "the UN"),
    (re.compile(r"\bWorld Health Organization\b", re.I), "the WHO"),
    (re.compile(r"\bWHO\b(?!\w)", re.I), "the WHO"),
    (re.compile(r"\bAssociated Press\b", re.I), "the Associated Press"),
    (re.compile(r"\bReuters\b", re.I), "Reuters"),
    (re.compile(r"\bBloomberg\b", re.I), "Bloomberg"),
    (re.compile(r"\bWhite House\b", re.I), "the White House"),
    (re.compile(r"\bFederal Reserve\b", re.I), "the Federal Reserve"),
    (re.compile(r"\bthe Fed\b", re.I), "the Fed"),
    (re.compile(r"\bSEC\b(?!\w)", re.I), "the SEC"),
    (re.compile(r"\bCongress\b", re.I), "Congress"),
    (re.compile(r"\bSupreme Court\b", re.I), "the Supreme Court"),
    (re.compile(r"\bEuropean Commission\b", re.I), "the European Commission"),
    (re.compile(r"\bNATO\b(?!\w)", re.I), "NATO"),
    (re.compile(r"\bIMF\b(?!\w)", re.I), "the IMF"),
    (re.compile(r"\bWorld Bank\b", re.I), "the World Bank"),
    (re.compile(r"\bCNN\b(?!\w)", re.I), "CNN"),
    (re.compile(r"\bBBC\b(?!\w)", re.I), "the BBC"),
    (re.compile(r"\bESPN\b(?!\w)", re.I), "ESPN"),
)

# Verb → gerund for "likelihood of NP …" inner phrases
_VERB_GERUND: dict[str, str] = {
    "return": "returning",
    "resume": "resuming",
    "fall": "falling",
    "rise": "rising",
    "reach": "reaching",
    "go": "going",
    "come": "coming",
    "stay": "staying",
    "remain": "remaining",
    "leave": "leaving",
    "enter": "entering",
    "invade": "invading",
    "hit": "hitting",
    "break": "breaking",
    "pass": "passing",
    "occur": "occurring",
    "happen": "happening",
    "win": "winning",
    "lose": "losing",
}


def smart_truncate(text: str, max_chars: int, ellipsis: str = "…") -> str:
    """
    Truncate at sentence or word boundaries; avoid cutting mid-word or after dangling
    conjunctions. Falls back to word-safe slice only if needed.
    """
    if not text:
        return ""
    t = text.strip()
    if max_chars <= 0:
        return ellipsis if len(ellipsis) <= max_chars else ""
    if len(t) <= max_chars:
        return t

    budget = max_chars - len(ellipsis)
    if budget < 8:
        return (t[: max(0, max_chars - len(ellipsis))] + ellipsis).strip()

    cut = t[:budget]

    # Prefer complete sentence if we retain at least ~40% of the budget slice
    for sep in (". ", "! ", "? "):
        idx = cut.rfind(sep)
        if idx >= budget * 0.35 and idx >= 12:
            return cut[: idx + 1].strip() + ellipsis

    # Word boundary
    words = cut.split()
    acc: list[str] = []
    for w in words:
        cand = " ".join(acc + [w])
        if len(cand) > budget:
            break
        acc.append(w)

    bad_end = frozenset(
        "and or but the a an with in of for to at on as if".split()
    )
    while acc and acc[-1].lower().rstrip(",;:") in bad_end:
        acc.pop()

    if not acc:
        return cut.rstrip() + ellipsis

    tail = " ".join(acc).rstrip(",;:-")
    return tail + ellipsis


def decompose_binary_will_question(title: str) -> dict:
    """
    Parse common binary "Will …?" titles into a noun phrase + gerund phrase for
    English likelihood framing.

    Returns:
        ok: bool
        inner: str | None — phrase after "The likelihood of …" (no leading article duplication)
        pattern: str — which regex matched (for tests/debug)
    """
    raw = (title or "").strip()
    t = raw.rstrip("?").strip()
    if len(t) < 8:
        return {"ok": False, "inner": None, "pattern": None}

    # Will X return to Y?  →  X returning to Y
    m = re.match(r"^Will\s+(.+?)\s+return\s+to\s+(.+)$", t, re.I | re.DOTALL)
    if m:
        np = m.group(1).strip()
        tail = m.group(2).strip()
        inner = f"{np} returning to {tail}"
        return {"ok": True, "inner": inner, "pattern": "will_return_to"}

    # Will X <verb> to/below/above Y
    m = re.match(
        r"^Will\s+(.+?)\s+(return|fall|rise|reach|go|come|stay|remain)\s+"
        r"(?:to|toward|towards|below|above|beyond|before|within|by)\s+(.+)$",
        t,
        re.I | re.DOTALL,
    )
    if m:
        np = m.group(1).strip()
        vb = m.group(2).lower()
        tail = m.group(3).strip()
        ger = _VERB_GERUND.get(vb, vb + "ing")
        return {"ok": True, "inner": f"{np} {ger} to {tail}", "pattern": "will_verb_to"}

    # Will X <verb> (no trailing prep) — e.g. "Will Trump win?"
    m = re.match(
        r"^Will\s+(.+?)\s+(win|lose|pass|fail|leave|enter|resign)\??$",
        t,
        re.I | re.DOTALL,
    )
    if m:
        np = m.group(1).strip()
        vb = m.group(2).lower()
        ger = _VERB_GERUND.get(vb, vb + "ing")
        return {"ok": True, "inner": f"{np} {ger}", "pattern": "will_verb_bare"}

    return {"ok": False, "inner": None, "pattern": None}


def build_binary_likelihood_core(
    inner: str,
    yes_pct: int,
    *,
    leading_prefix: str = "",
) -> str:
    """
    Main clause: 'The likelihood of … currently stands at N%'.
    If leading_prefix is set (time horizon), lowercase the article after the comma.
    """
    inner = re.sub(r"\s+", " ", inner.strip())
    core = f"The likelihood of {inner} currently stands at {yes_pct}%"
    lp = (leading_prefix or "").strip()
    if not lp:
        return core
    if not lp.endswith(","):
        lp = lp.rstrip() + ", "
    return f"{lp}{core[0].lower()}{core[1:]}"


# ── Madde 2: zaman ufku ───────────────────────────────────────────────────────


def hours_to_resolution(event: dict[str, Any]) -> float | None:
    """Saat cinsinden kapanışa kalan süre; yoksa endDate'den türetilir."""
    h = event.get("hours_left")
    try:
        if h is not None and h != "":
            hf = float(h)
            if hf > 0:
                return hf
    except (TypeError, ValueError):
        pass
    end = event.get("end_date") or (event.get("raw_data") or {}).get("endDate") or ""
    if isinstance(end, str) and len(end) >= 10:
        try:
            end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
            delta = (end_dt - now).total_seconds() / 3600.0
            if delta > 0:
                return delta
        except Exception:
            pass
    return None


def time_horizon_bucket(hours: float | None) -> str:
    if hours is None or hours <= 0:
        return "unknown"
    if hours <= 12:
        return "imminent"
    if hours <= 72:
        return "short"
    if hours <= 168:
        return "medium"
    if hours <= 720:
        return "long"
    return "extended"


def time_horizon_leading_prefix(event: dict[str, Any], seed: int) -> str:
    """
    İkili likelihood cümlesinden önce eklenecek kısa zaman çerçevesi (virgülle biter).
    Boş string = ekleme yok (bilinmeyen ufuk).
    """
    hrs = hours_to_resolution(event)
    bucket = time_horizon_bucket(hrs)
    if bucket == "unknown":
        return ""

    imminent = [
        "With the settlement window closing soon",
        "As resolution draws near",
        "With the outcome imminent",
    ]
    short_h = [
        "Over the next few days",
        "In the near term",
        "Across a compressed timeline",
    ]
    medium = [
        "Across the coming week",
        "In the medium term",
        "With weeks still on the calendar",
    ]
    long_h = [
        "Despite a long-dated settlement horizon",
        "With months still on the clock",
        "Across a multi-week outlook",
    ]
    extended = [
        "As a long-horizon market",
        "With an extended settlement timeline",
        "Across a distant resolution date",
    ]

    table: dict[str, list[str]] = {
        "imminent": imminent,
        "short": short_h,
        "medium": medium,
        "long": long_h,
        "extended": extended,
    }
    arr = table.get(bucket, [])
    if not arr:
        return ""
    phrase = arr[abs(seed) % len(arr)]
    return phrase


# ── Madde 3: çözüm kriteri ipuçları ───────────────────────────────────────────


def extract_resolution_criterion_cues(text: str, max_cues: int = 2) -> list[str]:
    """
    Açıklama metninden bilinen kurum/kaynak adları; sırayla, tekrarsız.
    """
    if not text or not text.strip():
        return []
    seen: set[str] = set()
    out: list[str] = []
    for rx, label in _CUE_PATTERNS:
        if rx.search(text) and label not in seen:
            seen.add(label)
            out.append(label)
            if len(out) >= max_cues:
                break
    return out


def format_resolution_cue_fragment(cues: list[str]) -> str:
    """Tek kısa cümle; boş liste -> ''."""
    if not cues:
        return ""
    if len(cues) == 1:
        return f"Official confirmation from {cues[0]} may still shape the outcome."
    return f"Official confirmation from {cues[0]} and {cues[1]} may still shape the outcome."


def merge_news_context_with_cues(
    primary_sentence: str,
    full_context: str,
    *,
    max_total_chars: int = 120,
) -> str:
    """
    İlk cümleye, tam metinde yoksa kurum ipucu cümlesini ekle; smart_truncate ile sınırla.
    """
    primary_sentence = (primary_sentence or "").strip()
    if not (full_context or "").strip():
        return primary_sentence
    cues = extract_resolution_criterion_cues(full_context, max_cues=2)
    frag = format_resolution_cue_fragment(cues)
    if not frag:
        return primary_sentence
    pl = primary_sentence.lower()
    for c in cues:
        key = re.sub(r"^the\s+", "", c.lower()).strip()
        if len(key) >= 4 and key in pl:
            return primary_sentence
    merged = primary_sentence.rstrip(". ") + " " + frag
    if len(merged) <= max_total_chars:
        return merged
    return smart_truncate(merged, max_total_chars, ellipsis="…")
