"""
editorial_presentation.py — Editorial polish: headlines, punctuation, cadence, soft numbers.

Does not change factual anchors (mandatory numbers remain in full text).
"""

from __future__ import annotations

import re
from typing import Any

# ── Policy: presentation regressions (for guard + scoring) ─────────────────

_LABEL_COLON_METRIC = re.compile(
    r"(?:^|\s)(?:volume|consensus|odds|price|notional)\s*:\s*[\d$%]",
    re.I,
)
_PARENS_METRIC = re.compile(
    r"\(\s*(?:Volume|volume|24h|notional|avg)[^)]{0,80}\)"
)
_QUICK_READ_COLON = re.compile(r"^(Quick read|State of play|Where things stand)\s*:\s*", re.I | re.M)


def presentation_regression_hits(text: str) -> list[str]:
    """Non-legacy presentation failures: dashboard feel, compression, clutter."""
    if not text or not str(text).strip():
        return []
    hits: list[str] = []
    t = text
    if _LABEL_COLON_METRIC.search(t):
        hits.append("label_colon_metric")
    if _PARENS_METRIC.search(t):
        hits.append("parens_metric_block")
    if len(re.findall(r"[—–]", t)) >= 3:
        hits.append("dash_heavy")
    if _QUICK_READ_COLON.search(t):
        hits.append("metadata_label_opener")
    return hits


def score_presentation_quality(text: str) -> float:
    """
    Small adjustment for candidate ranking: higher = better presentation.
    """
    from editorial_style_bible import cadence_score, style_regression_hits

    adj = 0.0
    tl = (text or "").lower()
    if ", though" in tl or ", while" in tl:
        adj += 0.25
    if re.search(r"[.!?]\s+[A-Z]", text or ""):
        adj += 0.2  # clean sentence boundary
    hits = presentation_regression_hits(text)
    adj -= 0.55 * len(hits)
    if len(re.findall(r"[—–]", text or "")) == 1:
        adj -= 0.15
    if len(re.findall(r"[—–]", text or "")) >= 2:
        adj -= 0.45
    # Balanced length (not one mega-sentence only)
    sents = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    sents = [s for s in sents if s.strip()]
    if len(sents) == 2 and 12 <= len(sents[0].split()) <= 42:
        adj += 0.3
    adj += 0.45 * cadence_score(text)
    for _ in style_regression_hits(text):
        adj -= 0.32
    return adj


def _stem_overlap(a: str, b: str, n_words: int = 6) -> float:
    wa = [w.lower() for w in re.findall(r"[A-Za-z]+", a)[:n_words]]
    wb = [w.lower() for w in re.findall(r"[A-Za-z]+", b)[:n_words]]
    if not wa or not wb:
        return 0.0
    sa, sb = set(wa), set(wb)
    inter = len(sa & sb)
    union = len(sa | sb)
    return inter / union if union else 0.0


def polish_surface_text(text: str, *, is_reply: bool = False) -> str:
    """
    Commas over em dashes, trim label openers, collapse clutter.
    Preserves newlines for headline/body blocks.
    """
    if not text:
        return text
    lines = text.split("\n")
    out_lines: list[str] = []
    for i, line in enumerate(lines):
        s = line
        # Em / en dash between clauses → comma (keep paragraph breaks)
        s = re.sub(r"\s*[—–]\s*", ", ", s)
        s = re.sub(r",\s*,", ",", s)
        s = re.sub(r"\s{2,}", " ", s).strip()
        out_lines.append(s)
    text = "\n".join(out_lines)
    if is_reply:
        text = _QUICK_READ_COLON.sub("", text)
        text = re.sub(r"^(State of play|Where things stand)\s+", "", text, flags=re.I)
    # Strip isolated parenthetical metric dumps
    text = _PARENS_METRIC.sub("", text)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"\s+\.", ".", text)
    return text.strip()


def _has_display_prob(text: str, state: Any) -> bool:
    sub_int = str(int(round(getattr(state, "subject_prob", 0))))
    sp = getattr(state, "subject_prob", 0)
    if sub_int in text or str(round(sp, 1)) in text:
        return True
    if re.search(rf"\b{sub_int}\s*%", text):
        return True
    # Soft bands cover implied level without repeating exact point
    if re.search(
        r"\b(?:low|mid|high)-(?:[2-9][0-9]|80)s\b|around\s+\d{1,3}\s*%|near\s+\d{1,3}\s*%",
        text,
        re.I,
    ):
        return True
    return False


def compose_headline_and_body(
    primary: str,
    state: Any,
    mode: Any,
    seed: int,
) -> str:
    """
    Optional headline + body for mini_brief / two_sentence_editorial (house style).
    Headline from editorial_style_bible by story type; body de-overlapped when needed.
    """
    from editorial_language_families import derive_story_type
    from editorial_style_bible import (
        headline_body_overlap_penalty,
        pick_headline_for_state,
        should_apply_headline_block,
    )

    primary = polish_surface_text(primary, is_reply=False)

    if not should_apply_headline_block(state, mode):
        return primary

    try:
        from editorial_sparse_mode import should_suppress_headline

        if should_suppress_headline(state, primary):
            return primary
    except Exception:
        pass

    story = derive_story_type(state)
    headline = pick_headline_for_state(state, story, seed)
    if not headline:
        return primary

    parts = re.split(r"(?<=[.!?])\s+", primary.strip())
    parts = [p.strip() for p in parts if p.strip()]

    if not parts:
        return primary

    first = parts[0]
    ov = _stem_overlap(headline, first)
    if ov > 0.42 and len(parts) >= 2:
        body = " ".join(parts[1:])
    elif ov > 0.5:
        return primary
    else:
        body = primary

    ov2 = _stem_overlap(headline, body[: min(len(body), 120)])
    if ov2 > 0.45:
        return primary

    if headline_body_overlap_penalty(headline, body) >= 1.0:
        return primary

    hl = headline.rstrip(".")
    candidate = f"{hl}\n\n{body}"
    if not _has_display_prob(candidate, state):
        return primary
    return candidate


def apply_main_post_presentation(
    text: str,
    mode: Any,
    state: Any,
    *,
    seed: int = 0,
) -> str:
    """Full main-post path: surface polish + optional headline layout."""
    out = compose_headline_and_body(text, state, mode, seed)
    return polish_surface_text(out, is_reply=False)


def apply_reply_presentation(text: str) -> str:
    """Reply: no headline, lighter surface; continuation tone."""
    return polish_surface_text(text, is_reply=True)
