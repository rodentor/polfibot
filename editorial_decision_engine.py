"""
editorial_decision_engine.py — Clean, simple, always-valid editorial sentence generation.

Design rules:
  1. Always produces output — never blocks a publish cycle
  2. One clear sentence: 5W1H-style context when data allows (WHAT/who in title;
     WHY from description; WHEN/where from API), then odds + volume
  3. Reply always has a fallback (date, context, or safe prose)
  4. No jargon. Numbers support the story — they do not replace it.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import config as cfg
from editorial_labeling import naturalize_polymarket_label
from editorial_text_structure import (
    build_binary_likelihood_core,
    decompose_binary_will_question,
    merge_news_context_with_cues,
    smart_truncate,
    time_horizon_leading_prefix,
)
from logger_config import bot_logger


# ─────────────────────────────────────────────────────────────────────────────
# Exception
# ─────────────────────────────────────────────────────────────────────────────


class RealizationFailure(RuntimeError):
    """Raised when valid output cannot be produced (title incomplete etc.)."""


# ─────────────────────────────────────────────────────────────────────────────
# Compatibility dataclasses (imported by editorial_language_engine, etc.)
# ─────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StructuralSignals:
    leader_outcome: str = ""
    leader_probability: float = 50.0
    runner_up_outcome: str = ""
    runner_up_probability: float | None = None
    probability_gap: float | None = None
    outcome_count: int = 2
    probability_change: float = 0.0
    listing_age_days: float = 30.0
    cluster_density: float = 0.0
    volume_context: str = ""


@dataclass(frozen=True)
class MarketInterpretation:
    market_type: str = "binary_odds"
    structure_type: str = "stable_structure"
    context_type: str = "stable_hold"
    implication_type: str = "structure_unsettled"


# ─────────────────────────────────────────────────────────────────────────────
# Utilities
# ─────────────────────────────────────────────────────────────────────────────


def _fmt_money(v: float) -> str:
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M"
    if v >= 1000:
        return f"${int(round(v / 1000))}k"
    return f"${int(round(v))}"


def symbol_prefix_guard(text: str) -> str:
    """Strip leading bot-style symbols; preserve currency and comparison operators."""
    t = (text or "").lstrip()
    t = re.sub(r"^[^\w\d$€£¥₿<>≤≥]+", "", t, flags=re.UNICODE).lstrip()
    return t


def structure_preserving_filter(text: str) -> str:
    """Passthrough — kept for import compatibility."""
    return (text or "").strip()


def _json_safe(obj: Any) -> Any:
    try:
        if isinstance(obj, (str, int, float, bool)) or obj is None:
            return obj
        if isinstance(obj, dict):
            return {str(k): _json_safe(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [_json_safe(x) for x in obj]
        return str(obj)
    except Exception:
        return str(obj)


def _fmt_money_vol(event: dict) -> str:
    vol = float(event.get("volume24h") or 0.0)
    if vol <= 0:
        return ""
    return f" on {_fmt_money(vol)}"


def _listing_age_days(event: dict) -> float:
    raw = event.get("raw_data") or {}
    created = raw.get("createdAt") or raw.get("startDate") or ""
    if isinstance(created, str) and len(created) >= 10:
        try:
            cdt = datetime.fromisoformat(created.replace("Z", "+00:00"))
            return max(0.0, (datetime.now(timezone.utc) - cdt).total_seconds() / 86400.0)
        except Exception:
            pass
    return 30.0


def _seed(event: dict) -> int:
    mid = str(event.get("id") or (event.get("raw_data") or {}).get("id") or event.get("market") or "")
    return int.from_bytes(hashlib.sha256(mid.encode()).digest()[:4], "big")


# ─────────────────────────────────────────────────────────────────────────────
# News context helpers
# ─────────────────────────────────────────────────────────────────────────────


def _title_why_token_overlap_ratio(title: str, why: str) -> float:
    """Share of title content tokens (3+ alnum) that also appear in why — detects title echo."""
    if not title or not why:
        return 0.0

    def _tok(s: str) -> set[str]:
        return {w for w in re.findall(r"\b[a-z0-9]{3,}\b", s.lower())}

    tw = _tok(title)
    wy = _tok(why)
    if not tw:
        return 0.0
    return len(tw & wy) / len(tw)


def _news_why_clause(event: dict, max_chars: int = 120) -> str:
    """WHY: best sentence from description — prefers lines that do not restate the market title."""
    nc = (event.get("news_context") or "").strip()
    if not nc:
        return ""
    title = (event.get("market") or event.get("title") or "").strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", nc) if s.strip()]
    if not sentences:
        return ""

    scored: list[tuple[float, str]] = []
    for raw in sentences:
        s = raw.strip().rstrip(".!?,;").strip()
        if len(s) < 15:
            continue
        ratio = _title_why_token_overlap_ratio(title, s) if title else 0.0
        scored.append((ratio, s))

    if not scored:
        return ""

    scored.sort(key=lambda x: x[0])
    _ratio, first = scored[0]
    # All sentences mostly repeat the title (e.g. "2028 election" in both) — drop WHY
    if _title_why_token_overlap_ratio(title, first) > 0.55:
        return ""

    if len(first) > max_chars:
        first = smart_truncate(first, max_chars, ellipsis="…")
        first = re.sub(r"\s+\b(and|or|but|the|a|an|with|in|of|for|to|-)$", "", first, flags=re.I).strip()
    # Madde 3: UN / WHO / Reuters vb. çözüm kriteri ipuçları (halüsinasyon yok — sadece eşleşme)
    first = merge_news_context_with_cues(first, nc, max_total_chars=max_chars)
    return first if len(first) >= 15 else ""


# Plain-English scope (WHERE / domain) from category slug — not a label dump
# NOT: "politics" → "U.S. politics" değil "politics" — Macaristan, Peru gibi
# US-dışı olaylar yanlış coğrafi etiket alıyordu. Başlıkta zaten lokasyon var.
_SCOPE_BY_CATEGORY: dict[str, str] = {
    "politics": "politics",
    "finance": "finance",
    "geopolitics": "geopolitics",
    "sports": "sports",
    "crypto": "crypto",
    "world": "global affairs",
    "science": "science",
    "entertainment": "entertainment",
    "pop-culture": "pop culture",
    "business": "business",
}

# US-odaklı market başlıklarında hâlâ "U.S. politics" kullanılır
_US_POLITICS_KEYWORDS = frozenset([
    "trump", "congress", "senate", "house", "biden", "fed", "federal reserve",
    "white house", "u.s.", "us ", "american", "washington", "democrat", "republican",
    "tariff", "immigration", "inflation", "irs", "sec ", "doge",
])


def _category_scope_phrase(event: dict) -> str:
    c = (event.get("category") or event.get("cat_slug") or "").strip().lower()
    base = _SCOPE_BY_CATEGORY.get(c, "")
    # politics kategorisinde: başlık/description US içeriyorsa "U.S. politics" yap
    if base == "politics":
        title_lower = (event.get("market") or event.get("title") or "").lower()
        desc_lower = (event.get("news_context") or "").lower()[:120]
        combined = title_lower + " " + desc_lower
        if any(kw in combined for kw in _US_POLITICS_KEYWORDS):
            return "U.S. politics"
    return base


def _format_resolution_timing(event: dict) -> str:
    """
    WHEN: short resolution window for readers (hours_left or end date).
    Returns a fragment like 'in about 6 hours', 'by Apr 12, 2026' — no leading cap.
    """
    h = event.get("hours_left")
    try:
        hf = float(h) if h is not None else None
    except (TypeError, ValueError):
        hf = None
    if hf is not None and 0 < hf <= 48:
        hrs = max(1, int(round(hf)))
        return f"in about {hrs} hours"
    if hf is not None and 48 < hf <= 168:
        days = max(1, int(round(hf / 24)))
        return f"within about {days} days"

    end = event.get("end_date") or (event.get("raw_data") or {}).get("endDate") or ""
    if isinstance(end, str) and len(end) >= 10:
        try:
            end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
            return end_dt.strftime("by %b %d, %Y")
        except Exception:
            pass
    return ""


def _timing_redundant(why: str, timing: str, event: dict) -> bool:
    """True if repeating WHEN adds nothing (already implied in WHY or TITLE or same date)."""
    if not timing:
        return False
    w = (why or "").lower()
    t = timing.lower()
    title = (event.get("market") or event.get("title") or "").lower()
    search_space = title + " " + w
    if t in search_space:
        return True
    raw = (event.get("end_date") or (event.get("raw_data") or {}).get("endDate") or "")
    if isinstance(raw, str) and len(raw) >= 10 and raw[:10] in search_space.replace(" ", ""):
        return True
    for token in re.findall(r"[a-z]{3,}|\d{4}", t, re.I):
        if token.lower() in search_space:
            return True
    return False


def _editorial_5w1h_lead(event: dict, max_chars: int = 145) -> str:
    """
    One readable clause before odds: 5W1H coverage from live fields.

    - WHAT / WHO: carried by the market title in the outer sentence; this lead adds WHY/WHEN/WHERE.
    - WHY: news_context (Polymarket description / GDELT), first sentence.
    - WHEN: hours_left or endDate.
    - WHERE: category → short domain phrase.
    - HOW: implied (prediction-market pricing) — not spelled out to avoid filler.

    If there is no WHY, only WHERE+WHEN are added so we do not repeat the title.
    """
    why = _news_why_clause(event, max_chars=92)
    timing = _format_resolution_timing(event)
    scope = _category_scope_phrase(event)

    title_clean = _clean_title(event, max_chars=200)
    title_low = title_clean.lower()
    why_check = why.lower().strip(".!? ")
    # Prevent repetitive duplication if description is just the title
    if why_check and (why_check in title_low or title_low in why_check):
        why = ""
    elif why_check and title_clean and _title_why_token_overlap_ratio(title_clean, why) > 0.55:
        why = ""

    if timing and why and _timing_redundant(why, timing, event):
        timing = ""

    if why:
        lead_parts: list[str] = []
        if scope and scope.lower() not in why.lower():
            # No leading em dash — parent templates already use "Title — …"
            lead_parts.append(f"In {scope}, ")
        lead_parts.append(why)
        base = "".join(lead_parts)
        if timing:
            s = base.rstrip()
            if not s.endswith((".", "?", "!", "…")):
                s += "."
            out = f"{s} ({timing})"
        else:
            out = base if base.endswith((".", "?", "!", "…")) else base + "."
    else:
        # No description: do not restate the title — only domain + resolution window
        bits: list[str] = []
        if scope:
            # str.capitalize() breaks "U.S. politics" → "U.s. politics"
            if scope.upper().startswith("U.S."):
                bits.append(f"{scope} market")
            else:
                bits.append(f"{scope.capitalize()} market")
        if timing:
            bits.append(f"resolves {timing}")
        if not bits:
            return ""
        out = ", ".join(bits) + "."

    out = re.sub(r"\s+", " ", out).strip()
    out = re.sub(r"\.{2,}", ".", out)
    if len(out) > max_chars:
        out = smart_truncate(out, max_chars, ellipsis="…")
    return out if len(out) >= 12 else ""


def _news_reply_context(event: dict, max_chars: int = 420) -> str:
    """Full Neden context for reply (up to 2 sentences, X Premium friendly)."""
    nc = (event.get("news_context") or "").strip()
    if not nc:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", nc)
    out = ""
    for s in sentences[:2]:
        s = s.strip()
        if not s:
            continue
        candidate = (out + " " + s).strip() if out else s
        if len(candidate) > max_chars:
            # İlk cümle max_chars'ı aşıyorsa: önceki out boşsa truncate et, doluysa dur
            if not out:
                out = smart_truncate(candidate, max_chars, ellipsis="…")
            break
        out = candidate
    out = out.strip().rstrip(",;")
    if out and not out.endswith((".", "!", "?", "…")):
        out += "."
    return out if len(out) >= 20 else ""


# ─────────────────────────────────────────────────────────────────────────────
# Ladder extraction
# ─────────────────────────────────────────────────────────────────────────────


def _is_strike_like(label: str) -> bool:
    s = (label or "").strip().lower()
    s = re.sub(r"^[^\w\d]+", "", s).strip()
    if re.search(r"\b(above|below|over|under|at least|at most)\b", s):
        return True
    if re.search(r"[$€£]\s*\d", s):
        return True
    if re.search(r"\d{2,}(?:[,\s]\d{3})+", s) or re.search(r"\b\d{2,}\b", s):
        return True
    return False


def _extract_ladder(event: dict) -> list[tuple[str, float]]:
    """Sorted (outcome, prob_percent 0-100) desc."""
    poly = event.get("_poly_native") or {}
    lad = poly.get("ladder") or event.get("ladder") or []
    if isinstance(lad, list) and lad and isinstance(lad[0], (list, tuple)) and len(lad[0]) == 2:
        out = []
        for n, p in lad:
            try:
                out.append((str(n), float(p)))
            except Exception:
                continue
        out.sort(key=lambda x: -x[1])
        return out

    outcomes = event.get("outcomes") or []
    prices = event.get("prices") or []
    _explicit_oc = event.get("outcome_count")
    _is_truly_binary = _explicit_oc is None or int(_explicit_oc) <= 2
    _all_binary_labels = outcomes and all(str(o).lower() in ("yes", "no") for o in outcomes)
    if (
        isinstance(outcomes, list)
        and isinstance(prices, list)
        and len(outcomes) == len(prices)
        and outcomes
        and (not _all_binary_labels or _is_truly_binary)
    ):
        out = []
        for o, pr in zip(outcomes, prices):
            try:
                out.append((str(o), float(pr) * 100.0))
            except Exception:
                continue
        out.sort(key=lambda x: -x[1])
        if out:
            return out

    _raw_outcomes = (event.get("raw_data") or {}).get("outcomes") or []
    _raw_prices_e = event.get("prices") or (event.get("raw_data") or {}).get("outcomePrices") or []
    if (
        isinstance(_raw_outcomes, list)
        and isinstance(_raw_prices_e, list)
        and len(_raw_outcomes) == len(_raw_prices_e)
        and _raw_outcomes
    ):
        out = []
        for o, pr in zip(_raw_outcomes, _raw_prices_e):
            try:
                out.append((str(o), float(pr) * 100.0))
            except Exception:
                continue
        out.sort(key=lambda x: -x[1])
        if out:
            return out

    # Sub-market fallback (TIMELINE / multi-outcome)
    raw_markets = (event.get("raw_data") or {}).get("markets") or []
    if len(raw_markets) >= 2:
        out = []
        for m in raw_markets:
            prices_raw = m.get("outcomePrices") or []
            try:
                yes_p = float(prices_raw[0]) * 100.0
            except (IndexError, TypeError, ValueError):
                continue
            label = m.get("groupItemTitle") or m.get("question") or m.get("id", "")
            label = re.sub(r"^.*?\bby\s+", "by ", str(label), count=1, flags=re.I).strip()
            label = re.sub(r"\?+$", "", label).strip()
            label = naturalize_polymarket_label(label, max_chars=88)
            out.append((label, yes_p))
        if out:
            out.sort(key=lambda x: -x[1])
            return out

    return []


# ─────────────────────────────────────────────────────────────────────────────
# Title helpers
# ─────────────────────────────────────────────────────────────────────────────


def is_title_complete(event: dict) -> tuple[bool, str]:
    t = (event.get("market") or event.get("title") or "").strip()
    low = t.lower()
    if len(t) < 14:
        return False, "title_too_short"
    if "___" in t or "__" in t:
        return False, "title_placeholder"
    if low.endswith(" vs") or low.endswith(" vs."):
        return False, "title_truncated_vs"
    if low.endswith("-") or low.endswith(":"):
        return False, "title_trailing_punct"
    return True, "ok"


def _clean_title(event: dict, max_chars: int = 80, strip_will: bool = False) -> str:
    """Clean market title: strip trailing ?, ..., 'by when', placeholder artifacts, etc."""
    t = (event.get("market") or "").strip()
    t = t.rstrip("?!").strip()
    # Strip Polymarket placeholder artifacts: hit__, reach__, touch__, by.:
    t = re.sub(r"\s+(?:hit|reach|touch)__\b.*", "", t, flags=re.I).strip()
    t = re.sub(r"\bby\.\:.*", "", t, flags=re.I).strip()
    # Strip trailing "by..." patterns common in TIMELINE titles
    t = re.sub(r"\s+by[\s.…?]*$", "", t, flags=re.I).strip()
    t = re.sub(r"\.{2,}$", "", t).strip()
    if strip_will:
        t = re.sub(r"^Will\s+", "", t, flags=re.I).strip()
    if not t:
        return ""
    return smart_truncate(t, max_chars, ellipsis="…")


# ─────────────────────────────────────────────────────────────────────────────
# Signal hooks — journalistic "Neden / Nasıl" opening context
# ─────────────────────────────────────────────────────────────────────────────


def _a_or_an_money(amt_str: str) -> str:
    """'A' vs 'An' before amounts like $18k (eighteen → an)."""
    m = re.match(r"^\$([0-9]+)([kKmM])?$", (amt_str or "").replace(" ", ""))
    if not m:
        return "A"
    n = int(m.group(1))
    suf = (m.group(2) or "").lower()
    if suf == "k":
        pass
    elif suf == "m":
        n = int(round(n * 1000))
    s = str(n)
    if s.startswith("8") or s == "18":
        return "An"
    return "A"


def _signal_hook(event: dict) -> str:
    """
    Returns a signal-specific opening phrase that answers WHY this matters NOW.
    Uses array rotation to limit repetition.
    """
    e_type = (event.get("type") or "").upper()
    s_id = _seed(event)

    if e_type == "WHALE_ALERT":
        amt = float(event.get("whale_amount") or 0)
        outcome_raw = (event.get("whale_outcome") or event.get("whale_side") or "").strip()
        outcome = outcome_raw if outcome_raw.lower() not in ("yes", "no", "") else ""
        if amt >= 1_000_000:
            amt_str = f"${round(amt / 1_000_000, 1)}M"
        elif amt >= 1000:
            amt_str = f"${int(round(amt / 1000))}k"
        else:
            amt_str = ""
        _aa = _a_or_an_money(amt_str)
        arr = []
        if amt_str and outcome:
            arr = [
                f"{_aa} {amt_str} '{outcome}' bet entered —",
                f"Heavy {amt_str} flow on '{outcome}' —",
                f"Whale action: {amt_str} on '{outcome}' —",
            ]
        elif amt_str:
            arr = [
                f"{_aa} {amt_str} position entered —",
                f"Large {amt_str} order placed —",
                f"Volume alert: {amt_str} block —",
            ]
        else:
            arr = ["A large position entered —", "Heavy flow detected —", "Block trade entered —"]
        return arr[s_id % len(arr)]

    if e_type == "MARKET_SHOCK":
        change = float(event.get("change") or 0)
        pts = abs(int(round(change * 100)))
        direction = "jumped" if change > 0 else "dropped"
        if pts >= 5:
            arr = [f"Markets {direction} {pts}pp —", f"Sharp {pts}pp move —", f"Prices {direction} {pts}pp —"]
            return arr[s_id % len(arr)]
        return ["Prediction markets repriced —", "Market movement:", "Odds shifting:"][s_id % 3]

    if e_type == "THRESHOLD_CROSS":
        change = float(event.get("change") or 0)
        direction = "crossed above" if change > 0 else "fell below"
        arr = [f"Market {direction} 50% —", f"Odds flipped: {direction} 50% —", "Midline crossed —"]
        return arr[s_id % len(arr)]

    if e_type == "NEW_LISTING":
        arr = ["New prediction market:", "Just listed:", "New market live:"]
        return arr[s_id % len(arr)]

    if e_type == "BREAKING":
        arr = ["Featured market:", "Key market:", "Market watch:", "Major movement:"]
        return arr[s_id % len(arr)]

    if e_type == "LIVE_SPORTS_SHOCK":
        change = float(event.get("change") or 0)
        pts = abs(int(round(change * 100)))
        direction = "surged" if change > 0 else "dropped"
        if pts >= 5:
            arr = [f"Live: odds {direction} {pts}pp mid-match —", f"In-play shift: {pts}pp move —"]
        else:
            arr = ["Live: market repriced mid-match —", "In-play odds update —"]
        return arr[s_id % len(arr)]

    if e_type == "VOLUME_SURGE":
        ratio = float(event.get("surge_ratio") or 0)
        if ratio >= 2.0:
            arr = [f"Volume {int(round(ratio))}x above normal —", f"Heavy trading flow ({int(round(ratio))}x) —"]
        else:
            arr = ["Volume spike —", "Elevated activity —"]
        return arr[s_id % len(arr)]

    # MARKET_PULSE, EXPIRING_SOON, MOMENTUM_SHIFT, CATEGORY_ROUNDUP etc. — no hook prefix
    return ""


def _prob_frame(pct: int, event: dict = None) -> str:
    """
    Plain-English gloss on the YES price (suffix). Uses deterministic array rotation.
    """
    s_id = _seed(event) if event else 0
    if pct <= 12:
        arr = [" — very unlikely in this market", " — heavily discounted", " — priced as a remote scenario"]
    elif pct <= 25:
        arr = [" — still a long shot, not written off", " — clearly the underdog path", " — an outside chance"]
    elif pct <= 40:
        arr = [" — an underdog yes, but live", " — gaining some traction", " — a live but lagging path"]
    elif pct <= 48:
        arr = [" — no still leads; yes is in play", " — highly contested", " — trailing slightly"]
    elif pct <= 55:
        arr = [" — roughly even odds", " — a coin flip right now", " — virtually deadlocked"]
    elif pct <= 65:
        arr = [" — yes narrowly leads; it is close", " — edging ahead", " — a moderate advantage for yes"]
    elif pct <= 80:
        arr = [" — traders lean toward yes", " — a clear favorite", " — strongly positioned"]
    else:
        arr = [" — priced as very likely", " — overwhelmingly favored", " — nearly priced in"]
    return arr[s_id % len(arr)]


# ─────────────────────────────────────────────────────────────────────────────
# Validation (simplified — 4 rules only)
# ─────────────────────────────────────────────────────────────────────────────


_JARGON_PHRASES: tuple[str, ...] = (
    "distribution is tight",
    "level-centered",
    "tail expansion",
    "crowded top",
    "structure unsettled",
    "headline price is near",
    "probability mass",
    "repricing event anchors",
    "the ladder reads",
    "ladder reads spread",
)


def validate_editorial_output(
    text: str,
    event: dict,
    *,
    mode: str,
    main_text: str | None = None,
) -> tuple[bool, str]:
    t = (text or "").strip()
    if not t:
        return False, "empty"
    if not re.match(r"^[A-Za-z0-9$€£<>≤≥]", t):
        return False, "leading_symbol"
    # Min 4 tokens — allows short but valid date sentences
    if len(t.split()) < 4:
        return False, "too_short"
    # Must have a number OR a predicate verb
    _has_data = bool(re.search(r"\d+%|\$\d|\d+pp|\d{1,3}k|\d+\.\d+[MmKk]|\b\d{4}\b", t))
    _has_verb = bool(re.search(
        r"\b(?:is|are|was|were|sits?|leads?|holds?|stands?|prices?|resolves?|trades?|"
        r"vs|at|ahead|have|has|had|said|announced|reached|agreed|signed|rejected|"
        r"approved|resumed|entered|stalled|failed|started|ended|set|tied|"
        r"head(?:s|ed)?|push(?:es|ed)?|signals?|suggests?|marks?|reflects?|shows?|"
        r"confirms?|crosses?|settl(?:es|ed)?|closes?|moves?|shifts?|jumps?|drops?|"
        r"priced|leans?|assign|assigns?|backdrop|fight|timing|weigh)\b",
        t, re.I,
    ))
    if not _has_data and not _has_verb:
        return False, "missing_data_and_predicate"
    # Jargon check
    t_lower = t.lower()
    for phrase in _JARGON_PHRASES:
        if phrase in t_lower:
            return False, f"jargon:{phrase}"
    # Near-title copy check (reply only)
    if mode == "reply" and main_text:
        r = difflib.SequenceMatcher(None, t.lower(), main_text.lower()).ratio()
        if r >= 0.75:
            return False, "reply_too_similar_to_main"
    return True, "ok"


# ─────────────────────────────────────────────────────────────────────────────
# Market classifier (simplified — only used for backward compat)
# ─────────────────────────────────────────────────────────────────────────────


def market_classifier(event: dict) -> tuple[str, StructuralSignals]:
    ladder = _extract_ladder(event)
    _explicit_count = event.get("outcome_count")
    outcome_count = int(_explicit_count) if _explicit_count is not None else (len(ladder) if ladder else 0)
    leader_outcome = ladder[0][0] if ladder else (event.get("subject_outcome") or event.get("market") or "")
    leader_prob = float(ladder[0][1]) if ladder else float(event.get("curr_price") or 0.5) * 100.0
    second_prob = float(ladder[1][1]) if ladder and len(ladder) >= 2 else None
    runner_outcome = str(ladder[1][0]) if ladder and len(ladder) >= 2 else ""
    gap = abs(leader_prob - second_prob) if second_prob is not None else None
    prob_change = abs(float(event.get("change") or 0.0)) * 100.0
    age_days = _listing_age_days(event)
    vol = float(event.get("volume24h") or 0.0)
    surge = float(event.get("surge_ratio") or 0.0)
    vol_ctx = f" on {_fmt_money(vol)}" if vol > 0 else ""

    sigs = StructuralSignals(
        leader_outcome=str(leader_outcome)[:120],
        leader_probability=max(0.0, min(100.0, leader_prob)),
        runner_up_outcome=runner_outcome[:120],
        runner_up_probability=second_prob,
        probability_gap=gap,
        outcome_count=max(0, int(outcome_count)),
        probability_change=max(0.0, min(100.0, prob_change)),
        listing_age_days=max(0.0, age_days),
        cluster_density=0.0,
        volume_context=vol_ctx,
    )

    _pgap = gap if gap is not None else 0.0
    if prob_change >= 10.0:
        return "repricing_event", sigs
    if outcome_count == 2:
        if _pgap <= 8.0:
            return "tight_two_way", sigs
        if leader_prob >= 70.0 and _pgap >= 20.0:
            return "dominant_outcome", sigs
        return "binary_leader", sigs
    if ladder and len(ladder) >= 3:
        strike_hits = sum(1 for n, _p in ladder[:6] if _is_strike_like(str(n)))
        if strike_hits >= 3:
            return "level_market", sigs
    if age_days <= 1.2:
        return "new_listing", sigs
    if outcome_count >= 4:
        return "multi_cluster", sigs
    return "binary_leader", sigs


# Compatibility stubs
def interpret_market(event: dict, sigs: StructuralSignals, editorial_context: dict | None = None) -> MarketInterpretation:
    return MarketInterpretation()


def narrative_selector(market_type: str) -> str:
    return "leadership narrative"


def context_layer(event: dict, sigs: StructuralSignals, editorial_context: dict | None) -> str:
    return "stable_structure"


def implication_layer(market_type: str, sigs: StructuralSignals, ctx: str) -> str:
    return "structure_firm"


def validate_structural_metrics(event: dict, sigs: StructuralSignals) -> tuple[bool, dict]:
    return True, {"metrics_sanitized": False, "sanitized_reason": None}


def diversity_guard(text: str, event: dict) -> str:
    return (text or "").strip()


# ─────────────────────────────────────────────────────────────────────────────
# CORE: generate_editorial_text
# ─────────────────────────────────────────────────────────────────────────────


def generate_editorial_text(
    event: dict,
    editorial_context: dict | None = None,
    *,
    strict: bool = False,
) -> str:
    """
    Always returns a valid editorial sentence.
    Lead clause: 5W1H-grounded context (description + category + resolution window),
    then odds and volume. Title carries the core WHAT; this lead adds WHY/WHEN/WHERE.
    """
    ok_title, t_reason = is_title_complete(event)
    if not ok_title:
        raise RealizationFailure(f"title_incomplete:{t_reason}")

    _fetcher_mtype = (event.get("market_type") or "").upper()
    ladder = _extract_ladder(event)
    vol_ctx = "" if strict else _fmt_money_vol(event)

    hook = _signal_hook(event)

    # ── TIMELINE ─────────────────────────────────────────────────────────────
    if _fetcher_mtype == "TIMELINE" and ladder:
        title = _clean_title(event, max_chars=80)
        _lead_tl = _editorial_5w1h_lead(event)
        lead_lbl = re.sub(r"^by\s+", "", ladder[0][0], flags=re.I).strip()
        lead_lbl = naturalize_polymarket_label(symbol_prefix_guard(lead_lbl), max_chars=40)
        lead_pct = int(round(ladder[0][1]))

        if len(ladder) >= 2:
            sec_lbl = re.sub(r"^by\s+", "", ladder[1][0], flags=re.I).strip()
            sec_lbl = naturalize_polymarket_label(symbol_prefix_guard(sec_lbl), max_chars=40)
            sec_pct = int(round(ladder[1][1]))
            _body = f"{lead_lbl} at {lead_pct}%, {sec_lbl} at {sec_pct}%{vol_ctx}."
            if _lead_tl and hook and title:
                out = f"{hook} {title} — {_lead_tl} Key dates on the board: {_body}"
            elif _lead_tl and title:
                out = f"{title} — {_lead_tl} Key dates on the board: {_body}"
            elif hook and title:
                out = f"{hook} {title}: {_body}"
            elif title:
                out = f"{title}: {_body}"
            else:
                out = _body
        else:
            _body = f"{lead_lbl} leads at {lead_pct}%{vol_ctx}."
            if _lead_tl and hook and title:
                out = f"{hook} {title} — {_lead_tl} {_body}"
            elif _lead_tl and title:
                out = f"{title} — {_lead_tl} {_body}"
            elif hook and title:
                out = f"{hook} {title}: {_body}"
            elif title:
                out = f"{title}: {_body}"
            else:
                out = _body

        out = re.sub(r"\s+", " ", out.strip())
        valid, reason = validate_editorial_output(out, event, mode="primary")
        if not valid:
            raise RealizationFailure(f"timeline_invalid:{reason}")
        _log_det("TIMELINE(fetcher)", out)
        return out

    # ── CANDIDATE_RACE ───────────────────────────────────────────────────────
    if _fetcher_mtype == "CANDIDATE_RACE" and ladder:
        lead = naturalize_polymarket_label(symbol_prefix_guard(ladder[0][0]), max_chars=50)
        lead = re.sub(r"\s+", " ", lead).strip().replace("'", "")
        lead_pct = int(round(ladder[0][1]))
        # Context: market title answers WHERE/WHAT (e.g. "Peru Presidential Election")
        _race_ctx = _clean_title(event, max_chars=60)
        _lead_cr = _editorial_5w1h_lead(event)

        if len(ladder) >= 2:
            runner = naturalize_polymarket_label(symbol_prefix_guard(ladder[1][0]), max_chars=50)
            runner = re.sub(r"\s+", " ", runner).strip().replace("'", "")
            runner_pct = int(round(ladder[1][1]))
            _gap_txt = f" ({int(round(abs(lead_pct - runner_pct)))}pp gap)" if abs(lead_pct - runner_pct) <= 10 else ""
            if _race_ctx and _lead_cr:
                out = (
                    f"{_race_ctx} — {_lead_cr} {lead} leads at {lead_pct}%{_gap_txt}, "
                    f"{runner} at {runner_pct}%{vol_ctx}."
                )
            elif _race_ctx:
                out = f"{_race_ctx}: {lead} leads at {lead_pct}%{_gap_txt}, {runner} at {runner_pct}%{vol_ctx}."
            else:
                out = f"{lead} leads at {lead_pct}%{_gap_txt}, {runner} at {runner_pct}%{vol_ctx}."
        else:
            if _race_ctx and _lead_cr:
                out = f"{_race_ctx} — {_lead_cr} {lead} leads at {lead_pct}%{vol_ctx}."
            elif _race_ctx:
                out = f"{_race_ctx}: {lead} leads at {lead_pct}%{vol_ctx}."
            else:
                out = f"{lead} leads at {lead_pct}%{vol_ctx}."

        out = re.sub(r"\s+", " ", out.strip())
        valid, reason = validate_editorial_output(out, event, mode="primary")
        if not valid:
            raise RealizationFailure(f"candidate_race_invalid:{reason}")
        _log_det("CANDIDATE_RACE(fetcher)", out)
        return out

    # ── All other types: use ladder + title ──────────────────────────────────
    mtype, sigs = market_classifier(event)

    if not ladder:
        # No data at all — fallback to price field
        lp = int(round(float(event.get("curr_price") or 0.5) * 100))
        title = _clean_title(event, strip_will=True)
        _pf = _prob_frame(lp, event)
        _lead_nl = _editorial_5w1h_lead(event)
        if _lead_nl and hook and title:
            out = f"{hook} {title} — {_lead_nl} Probability is currently priced at {lp}%{_pf}{vol_ctx}."
        elif _lead_nl and title:
            out = f"{title} — {_lead_nl} Priced at {lp}%{_pf}{vol_ctx}."
        elif hook and title:
            out = f"{hook} {title} at {lp}%{_pf}{vol_ctx}."
        elif title:
            out = f"{title} is priced at {lp}%{_pf}{vol_ctx}."
        else:
            out = f"Market priced at {lp}%{vol_ctx}."
        out = re.sub(r"\s+", " ", out.strip())
        valid, reason = validate_editorial_output(out, event, mode="primary")
        if not valid:
            raise RealizationFailure(f"no_ladder:{reason}")
        return out

    leader_raw = ladder[0][0]
    lead_pct = int(round(ladder[0][1]))
    _is_yes_no = leader_raw.strip().lower() in ("yes", "no")

    if _is_yes_no:
        # BINARY — semantic likelihood clause when "Will …?" decomposes cleanly; else title + odds
        raw_title = (event.get("market") or "").strip()
        title = _clean_title(event, strip_will=False, max_chars=90)
        # Always show YES probability
        yes_pct = None
        for o, p in ladder:
            if o.strip().lower() == "yes":
                yes_pct = int(round(p))
                break
        if yes_pct is None:
            yes_pct = 100 - lead_pct if leader_raw.strip().lower() == "no" else lead_pct
        prob_change = abs(float(event.get("change") or 0.0)) * 100.0
        _pf = _prob_frame(yes_pct, event)
        _mov = f", up {int(round(prob_change))}pp" if mtype == "repricing_event" and prob_change >= 5 else ""
        _lead_bin = _editorial_5w1h_lead(event)

        decomp = decompose_binary_will_question(raw_title)
        inner = decomp.get("inner") if decomp.get("ok") else None
        if inner and len(inner) > 130:
            inner = smart_truncate(inner, 130, ellipsis="…")

        arr = ["Odds point to", "Current pricing puts the probability at", "Market implies a"]
        v_prefix = arr[_seed(event) % len(arr)]

        if inner:
            th_pre = time_horizon_leading_prefix(event, _seed(event))
            likelihood_core = build_binary_likelihood_core(
                inner, yes_pct, leading_prefix=th_pre
            )
            if _lead_bin and hook:
                out = f"{hook} {_lead_bin} {likelihood_core}{_pf}{_mov}{vol_ctx}."
            elif _lead_bin:
                out = f"{_lead_bin} {likelihood_core}{_pf}{_mov}{vol_ctx}."
            elif hook:
                out = f"{hook} {likelihood_core}{_pf}{_mov}{vol_ctx}."
            else:
                out = f"{likelihood_core}{_pf}{_mov}{vol_ctx}."
        elif _lead_bin and hook and title:
            out = f"{hook} {title} - {_lead_bin} {v_prefix} {yes_pct}%{_pf}{_mov}{vol_ctx}."
        elif _lead_bin and title:
            out = f"{title} - {_lead_bin} {v_prefix} {yes_pct}%{_pf}{_mov}{vol_ctx}."
        elif hook and title:
            out = f"{hook} {title} priced at {yes_pct}%{_pf}{_mov}{vol_ctx}."
        elif title:
            out = f"{title}: {yes_pct}%{_pf}{_mov}{vol_ctx}."
        else:
            out = f"Market at {yes_pct}%{_pf}{vol_ctx}."
    else:
        # Named outcomes
        leader = naturalize_polymarket_label(symbol_prefix_guard(leader_raw), max_chars=80)
        leader = re.sub(r"\s+", " ", leader).strip().replace("'", "")
        _title_named = _clean_title(event, strip_will=False, max_chars=85)
        _lead_nm = _editorial_5w1h_lead(event)
        if len(ladder) >= 2:
            runner_raw = ladder[1][0]
            _runner_is_yes_no = runner_raw.strip().lower() in ("yes", "no", "other")
            if not _runner_is_yes_no:
                runner = naturalize_polymarket_label(symbol_prefix_guard(runner_raw), max_chars=60)
                runner = re.sub(r"\s+", " ", runner).strip().replace("'", "")
                runner_pct = int(round(ladder[1][1]))
                gap = int(round(abs(ladder[0][1] - ladder[1][1])))
                if _lead_nm and hook and _title_named:
                    out = (
                        f"{hook} {_title_named} — {_lead_nm} {leader} leads at {lead_pct}%, "
                        f"{runner} at {runner_pct}% ({gap}pp apart){vol_ctx}."
                    )
                elif _lead_nm and _title_named:
                    out = (
                        f"{_title_named} — {_lead_nm} {leader} leads at {lead_pct}%, "
                        f"{runner} at {runner_pct}% ({gap}pp apart){vol_ctx}."
                    )
                elif hook:
                    out = f"{hook} {leader} at {lead_pct}%, {runner} at {runner_pct}% ({gap}pp apart){vol_ctx}."
                else:
                    out = f"{leader} leads at {lead_pct}%, {runner} at {runner_pct}% ({gap}pp apart){vol_ctx}."
            else:
                out = f"{hook} {leader} at {lead_pct}%{vol_ctx}." if hook else f"{leader} leads at {lead_pct}%{vol_ctx}."
        else:
            if _lead_nm and hook and _title_named:
                out = f"{hook} {_title_named} — {_lead_nm} {leader} leads at {lead_pct}%{vol_ctx}."
            elif _lead_nm and _title_named:
                out = f"{_title_named} — {_lead_nm} {leader} leads at {lead_pct}%{vol_ctx}."
            else:
                out = f"{hook} {leader} at {lead_pct}%{vol_ctx}." if hook else f"{leader} leads at {lead_pct}%{vol_ctx}."

    out = re.sub(r"\s+", " ", out.strip())
    valid, reason = validate_editorial_output(out, event, mode="primary")
    if not valid:
        raise RealizationFailure(f"primary_invalid:{reason}")
    _log_det(mtype, out)
    return out


def _log_det(mtype: str, out: str) -> None:
    try:
        bot_logger.info("[DetEditorial] type=%s preview=%s", mtype, out[:80])
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Reply generation
# ─────────────────────────────────────────────────────────────────────────────


def _is_price_level(s: str) -> bool:
    t = s.strip()
    if re.match(r"^[↑↓±~]?\s*\$[\d.,]+", t):
        return True
    if re.match(r"^\$[\d.,]+", t):
        return True
    if re.match(r"^[↑↓]\s*\d", t):
        return True
    if re.match(r"^\d+(\s*\(|$)", t):
        return True
    if re.match(r"^\d+[\-–]\d+%", t) or re.match(r"^\d+%", t):
        return True
    return False


def _build_reply_candidate_strings(
    event: dict,
    sigs: StructuralSignals,
    ladder: list,
    *,
    dens_note: str = "",
    lp: int = 50,
    gap: int | None = None,
    leader: str = "",
    vol_suffix: str = "",
) -> list[str]:
    """
    Reply candidate pool — always includes at least one fallback.

    Priority order:
      P0 — Neden: news_context full sentences
      P1 — Ne Zaman: resolution date
      P2 — 3rd/4th named outcomes
      P3 — Runner-up gap
      P4 — Total volume
      P5 — 24h volume (when not already in main)
    """
    cands: list[str] = []

    # P0 — Neden
    _ctx = _news_reply_context(event)
    if _ctx:
        cands.append(_ctx)

    # Resolution date
    _res_date = ""
    try:
        raw = event.get("raw_data") or {}
        end_d = (
            raw.get("endDate")
            or raw.get("end_date_iso")
            or event.get("end_date_iso")
            or event.get("endDate")
            or ""
        )
        if end_d and len(str(end_d)) >= 10:
            dt = datetime.fromisoformat(str(end_d)[:10])
            _res_date = dt.strftime("%b %-d")
    except Exception:
        pass

    # P1 — Ne Zaman (5 tokens — passes validator)
    if _res_date:
        cands.append(f"Market resolves on {_res_date}.")

    # Named 3rd / 4th outcomes
    third = ""
    third_p = None
    fourth = ""
    fourth_p = None
    if ladder and len(ladder) >= 3:
        third = naturalize_polymarket_label(symbol_prefix_guard(ladder[2][0]), max_chars=60)
        third = re.sub(r"\s+", " ", third).strip().replace("'", "")[:60]
        third_p = int(round(ladder[2][1]))
    if ladder and len(ladder) >= 4:
        fourth = naturalize_polymarket_label(symbol_prefix_guard(ladder[3][0]), max_chars=60)
        fourth = re.sub(r"\s+", " ", fourth).strip().replace("'", "")[:60]
        fourth_p = int(round(ladder[3][1]))

    # Runner-up from sigs (fallback)
    runner = ""
    runner_p = None
    if ladder and len(ladder) >= 2:
        runner = naturalize_polymarket_label(symbol_prefix_guard(ladder[1][0]), max_chars=60)
        runner = re.sub(r"\s+", " ", runner).strip().replace("'", "")[:60]
        runner_p = int(round(ladder[1][1]))
    if not runner and sigs.runner_up_outcome:
        _rr = sigs.runner_up_outcome.strip()
        if _rr.lower() not in ("yes", "no", ""):
            runner = naturalize_polymarket_label(symbol_prefix_guard(_rr), max_chars=60)
            if sigs.runner_up_probability is not None:
                runner_p = int(round(sigs.runner_up_probability))

    # P2 — 3rd/4th
    if third and third_p is not None and third.lower() not in ("yes", "no", "other"):
        if fourth and fourth_p is not None and fourth.lower() not in ("yes", "no", "other"):
            if _is_price_level(third) or _is_price_level(fourth):
                cands.append(f"{third} at {third_p}%, {fourth} at {fourth_p}%.")
            else:
                cands.append(f"{third} at {third_p}%, {fourth} at {fourth_p}% — third and fourth.")
        else:
            if _is_price_level(third):
                cands.append(f"{third} at {third_p}%.")
            else:
                cands.append(f"{third} sits third at {third_p}%.")

    # P3 — Runner-up gap
    if runner and runner_p is not None and runner.lower() not in ("yes", "no", "other"):
        if gap is not None:
            cands.append(f"{leader} at {lp}% vs {runner} at {runner_p}% — {gap}pp gap.")
        else:
            cands.append(f"{runner} is second at {runner_p}%.")

    # P4 — Total volume
    _total_vol = float((event.get("raw_data") or {}).get("volume") or event.get("total_volume") or 0)
    if _total_vol >= 100_000:
        _start_raw = (event.get("raw_data") or {}).get("startDate") or event.get("startDate", "") or ""
        _opened_str = ""
        if _start_raw and len(str(_start_raw)) >= 10:
            try:
                _sd = datetime.fromisoformat(str(_start_raw)[:10])
                _opened_str = f", open since {_sd.strftime('%b %Y')}"
            except Exception:
                pass
        cands.append(f"{_fmt_money(_total_vol)} traded in total{_opened_str}.")

    # P5 — 24h volume
    vol = float(event.get("volume24h") or 0)
    if vol >= 1000 and not sigs.volume_context:
        cands.append(f"{_fmt_money(vol)} traded in the last 24 hours.")

    # P5b — Kripto bağlamı: Fear & Greed + coin fiyatı (intelligence_fetcher tarafından enjekte edildi)
    try:
        from intelligence_fetcher import build_crypto_reply_context
        _crypto_ctx = build_crypto_reply_context(event)
        if _crypto_ctx:
            cands.append(_crypto_ctx)
    except Exception:
        pass

    # P6 — Signal-specific guaranteed fallback (sinyal ne anlama geliyor?)
    _SIGNAL_REPLY_FALLBACK: dict[str, str] = {
        "WHALE_ALERT": "A large position signals strong conviction on this outcome.",
        "MARKET_SHOCK": "The sharp move suggests new information has entered the market.",
        "NEW_LISTING": "This contract is newly listed — initial pricing may still be settling.",
        "THRESHOLD_CROSS": "Crossing 50% marks a shift from unlikely to likely in market consensus.",
        "BREAKING": "This is a featured market on Polymarket, reflecting high editorial interest.",
        "LIVE_SPORTS_SHOCK": "Live match odds can shift rapidly as events unfold.",
        "EXPIRING_SOON": "This market resolves soon — late pricing reflects final consensus.",
        "VOLUME_SURGE": "Volume spike suggests a surge in trader interest for this outcome.",
        "MARKET_PULSE": "This is among the most actively traded markets on Polymarket right now.",
        "MOMENTUM_SHIFT": "Consecutive moves in the same direction suggest growing conviction.",
        "MULTI_MARKET_CORRELATION": "Multiple related markets are moving together — watch for correlation.",
        "RESOLUTION": "This market has now closed.",
    }
    _e_type = (event.get("type") or "").upper()
    _sig_fallback = _SIGNAL_REPLY_FALLBACK.get(_e_type, "")
    if _sig_fallback:
        cands.append(_sig_fallback)

    # Deduplicate
    seen: set[str] = set()
    uniq: list[str] = []
    for x in cands:
        x = re.sub(r"\s+", " ", x).strip()
        xl = x.lower()
        if xl not in seen and x:
            seen.add(xl)
            uniq.append(x)
    return uniq


def generate_reply_text(
    event: dict,
    main_sentence: str | None = None,
    *,
    regen_offset: int = 0,
) -> str:
    """
    Always returns a non-empty reply. Falls back to build_safe_url_reply if needed.
    """
    mtype, sigs = market_classifier(event)
    ladder = _extract_ladder(event)

    leader = naturalize_polymarket_label(symbol_prefix_guard(sigs.leader_outcome), max_chars=96)
    leader = re.sub(r"\s+", " ", leader).strip().replace("'", "")[:96]
    lp = int(round(sigs.leader_probability))
    gap = int(round(sigs.probability_gap)) if sigs.probability_gap is not None else None

    pool = _build_reply_candidate_strings(
        event, sigs, ladder, lp=lp, gap=gap, leader=leader, vol_suffix=""
    )
    if not pool:
        pool = [build_safe_url_reply(event, seed=_seed(event))]

    n = len(pool)
    ro = int(regen_offset) % max(n, 1)
    order = [pool[(ro + i) % n] for i in range(n)]

    _rl: dict[str, Any] = {
        "realization_attempted": True,
        "realization_valid": False,
        "validation_reason": None,
        "metrics_sanitized": False,
        "title_complete": True,
        "reply_skipped_due_to_invalid_output": False,
        "fallback_regeneration_attempted": bool(regen_offset),
        "regen_offset": int(regen_offset),
    }

    last_why = ""
    for out in order:
        ok, why = validate_editorial_output(out, event, mode="reply", main_text=main_sentence)
        last_why = why
        if ok:
            _rl["realization_valid"] = True
            _rl["validation_reason"] = "ok"
            try:
                bot_logger.info("[EditorialRealizationReply] %s", json.dumps(_json_safe(_rl), ensure_ascii=False))
            except Exception:
                pass
            return out

    # Absolute fallback — always succeeds
    safe = build_safe_url_reply(event, seed=_seed(event))
    _rl["fallback_regeneration_attempted"] = True
    _rl["validation_reason"] = f"safe_fallback:{last_why}"
    try:
        bot_logger.info("[EditorialRealizationReply] %s", json.dumps(_json_safe(_rl), ensure_ascii=False))
    except Exception:
        pass
    return safe


# ─────────────────────────────────────────────────────────────────────────────
# Safe URL reply (Stage B)
# ─────────────────────────────────────────────────────────────────────────────


_FALLBACK_REPLY_TEMPLATES: tuple[str, ...] = (
    "The full contract terms, live odds, and order book for this market are available on Polymarket at the link below.",
    "Resolution criteria and current pricing for this outcome are documented on Polymarket at the link below.",
    "You can review the complete rule text and current market depth on Polymarket at the link below.",
)


def validate_fallback_reply(text: str, event: dict) -> tuple[bool, str]:
    t = (text or "").strip()
    if not t:
        return False, "empty"
    if not re.match(r"^[A-Za-z0-9]", t):
        return False, "leading_symbol"
    if len(t.split()) < 8:
        return False, "too_short"
    return True, "ok"


def build_safe_url_reply(event: dict, *, seed: int = 0) -> str:
    n = len(_FALLBACK_REPLY_TEMPLATES)
    for i in range(n):
        cand = _FALLBACK_REPLY_TEMPLATES[(int(seed) + i) % n]
        ok, _ = validate_fallback_reply(cand, event)
        if ok:
            return cand
    return _FALLBACK_REPLY_TEMPLATES[0]
