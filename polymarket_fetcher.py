from __future__ import annotations
"""
polymarket_fetcher.py — Polymarket OSINT — Events API tabanlı versiyon.

Temel felsefe: "Topluluğun nerede olduğu, haber oradadır."
  • Keyword listesi YOK — Polymarket'in kendi tag/category sistemi kullanılır.
  • Veri kaynağı: /events endpoint (embedded markets + featured/new bayrakları).

Sinyal tipleri (öncelik sırasıyla):
  BREAKING        → featured=true olaylar (Polymarket editöryal seçimi)         [P1]
  WHALE_ALERT     → büyük hacim spike'ı + trade doğrulaması                     [P1]
  MARKET_SHOCK    → 5%+ fiyat değişimi                                          [P2]
  THRESHOLD_CROSS → %50 eşiği geçişi (topluluk görüşü döndü)                  [P3]
  NEW_LISTING     → son 48 saatte açılan yeni eventler                          [P3]
  EXPIRING_SOON   → 24-72 saat içinde kapanacak, belirsiz marketler             [P4]
  VOLUME_SURGE    → önceki döneme göre ani hacim artışı                         [P5]
  OVERNIGHT_LEADER→ son dönemin en büyük fiyat hareketi                         [P6]
  MARKET_PULSE    → kategori başına en yüksek hacimli event (heartbeat)         [P8]
  CATEGORY_ROUNDUP→ dönen kategori özeti (mutlak fallback)                      [P9]
"""

import requests
import json
import time
import os
import re
import math
import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from logger_config import bot_logger
import config as cfg
try:
    import analytics_fetcher as _af
    _ANALYTICS_AVAILABLE = True
except ImportError:
    _af = None
    _ANALYTICS_AVAILABLE = False

api_session = requests.Session()

def _api_get(url: str, params: dict = None, timeout: int = 15, retries: int = 3):
    """Safe API GET with retries and error handling."""
    for i in range(retries):
        try:
            resp = api_session.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as e:
            if i == retries - 1:
                raise e
            time.sleep(1 * (i + 1))
    return None

GAMMA_API_URL = cfg.GAMMA_API_URL
DATA_API_URL  = cfg.DATA_API_URL

TRACKED_CATEGORIES  = cfg.TRACKED_CATEGORIES
EVENTS_PER_CATEGORY = cfg.EVENTS_PER_CATEGORY

SHOCK_THRESHOLD    = cfg.SHOCK_THRESHOLD
THRESHOLD_CROSS_P  = cfg.THRESHOLD_CROSS_P
PROB_GATE_LO       = cfg.PROB_GATE_LO
PROB_GATE_HI       = cfg.PROB_GATE_HI

MIN_VOLUME_24H         = cfg.MIN_VOLUME_24H
MIN_VOLUME_TIER_2      = cfg.MIN_VOLUME_TIER_2
MIN_VOLUME_NEW_LISTING = cfg.MIN_VOLUME_NEW_LISTING
MIN_VOLUME_HOT_NEW_LISTING = cfg.MIN_VOLUME_HOT_NEW_LISTING
HOT_TOPIC_CATEGORIES = cfg.HOT_TOPIC_CATEGORIES
TIER_1_CATEGORIES      = cfg.TIER_1_CATEGORIES
TIER_2_CATEGORIES      = cfg.TIER_2_CATEGORIES
MIN_VOLUME_PULSE       = cfg.MIN_VOLUME_PULSE
ALWAYS_RELEVANT_TOPICS = cfg.ALWAYS_RELEVANT_TOPICS
TOPIC_VOLUME_DISCOUNT  = cfg.TOPIC_VOLUME_DISCOUNT

EXPIRING_SOON_MAX_H    = cfg.EXPIRING_SOON_MAX_H
EXPIRING_SOON_MIN_H    = cfg.EXPIRING_SOON_MIN_H
EXPIRING_UNCERTAIN_LO  = cfg.EXPIRING_UNCERTAIN_LO
EXPIRING_UNCERTAIN_HI  = cfg.EXPIRING_UNCERTAIN_HI

VOLUME_SURGE_RATIO     = cfg.VOLUME_SURGE_RATIO
WHALE_TRADE_MIN        = cfg.WHALE_TRADE_MIN
ROUNDUP_INTERVAL_S     = cfg.ROUNDUP_INTERVAL_S

MOMENTUM_MIN_CYCLES    = cfg.MOMENTUM_MIN_CYCLES
MOMENTUM_MIN_CUMUL     = cfg.MOMENTUM_MIN_CUMUL
CORRELATION_MIN_EVENTS = cfg.CORRELATION_MIN_EVENTS

_SIGNAL_PUBLISH_TIER   = cfg.SIGNAL_PUBLISH_TIER


# ─────────────────────────────────────────────────────────────
# Domain narrowing (root-fix integration — same rules as main.py gate)
# ─────────────────────────────────────────────────────────────

def _domain_cat_slug_from_signal(obj: dict) -> str:
    raw = obj.get("raw_data")
    if raw:
        return (_get_event_category(raw).get("slug") or "general").lower()
    lab = (obj.get("category") or "").strip()
    for c in TRACKED_CATEGORIES:
        if c.get("label", "").lower() == lab.lower():
            return (c.get("slug") or "general").lower()
    return "general"


def domain_signal_allowed(obj: dict) -> tuple[bool, str]:
    """
    Allowed domains: politics, finance, geopolitics, sports (soccer + US sports heuristics).
    Returns (allowed, reason_code).
    """
    if not getattr(cfg, "DOMAIN_NARROWING_ENABLED", True):
        return True, "domain_narrowing_disabled"
    slug = _domain_cat_slug_from_signal(obj)
    allowed = getattr(cfg, "ALLOWED_DOMAIN_SLUGS", frozenset())
    if slug not in allowed:
        return False, f"domain_slug:{slug}"
    if slug != "sports":
        return True, "ok"
    title = (obj.get("market") or "").lower()
    for kw in getattr(cfg, "SPORTS_DENYLIST_KEYWORDS", ()):
        if kw.lower() in title:
            return False, f"sports_deny:{kw[:24]}"
    for kw in getattr(cfg, "SPORTS_ALLOWLIST_KEYWORDS", ()):
        if kw.lower() in title:
            return True, "ok_sports_kw"
    if re.search(
        r"\b(nfl|nba|mlb|nhl|mls|ncaa|ncaaf|ncaab|cfb|super bowl|world cup|"
        r"champions league|premier league|epl|bundesliga|la liga|serie a|uefa|fifa|mls cup)\b",
        title,
        re.I,
    ):
        return True, "ok_sports_regex"
    return False, "sports_not_allowlisted"


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def _get_event_url(event: dict) -> str:
    slug = event.get("slug", "")
    return f"https://polymarket.com/event/{slug}" if slug else ""


def _get_event_category(event: dict) -> dict:
    tags = event.get("tags") or []
    tag_slugs  = {(t.get("slug")  or "").lower() for t in tags}
    tag_labels = {(t.get("label") or "").lower() for t in tags}
    for cat in TRACKED_CATEGORIES:
        if cat["slug"] in tag_slugs or cat["slug"] in tag_labels:
            return cat
    if tags:
        first = tags[0]
        return {"slug": (first.get("slug") or "general").lower(),
                "label": first.get("label") or "General", "emoji": "📊"}
    return {"slug": "general", "label": "General", "emoji": "📊"}


def _parse_prices(obj: dict) -> list:
    raw = obj.get("outcomePrices", [])
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    try:
        return [float(p) for p in raw]
    except Exception:
        return []


def _event_main_price(event: dict) -> float:
    markets = event.get("markets") or []
    if not markets:
        p = _parse_prices(event)
        return p[0] if p else 0.5
    best = max(markets, key=lambda m: float(m.get("volume24hr") or 0), default=markets[0])
    p = _parse_prices(best)
    return p[0] if p else 0.5


def _extract_outcome_ladder(event: dict) -> tuple[list[str], list[float]]:
    """
    Build a sorted (outcome_name, yes_price 0-1) ladder for any event type.

    Priority:
      1. Multi-outcome (CANDIDATE_RACE / RANKING / TIMELINE): markets[].groupItemTitle + outcomePrices
      2. PRICE_TARGET / QUANTITATIVE: markets[].groupItemTitle (numeric labels) + outcomePrices
      3. BINARY fallback: event-level outcomes[] + outcomePrices[]

    Returns (names_list, prices_0_to_1_list) sorted by price descending.
    Empty lists when data is unavailable.
    """
    markets = event.get("markets") or []

    if len(markets) >= 2:
        out: list[tuple[str, float]] = []
        for m in markets:
            if m.get("closed") or m.get("resolved"):
                continue
            # Candidate / option name
            name = (m.get("groupItemTitle") or "").strip().rstrip("?")
            if not name:
                # Try to extract meaningful name from question
                q = (m.get("question") or "").strip().rstrip("?")
                # "Will Ricardo Belmont win?" → "Ricardo Belmont"
                q = re.sub(r"^Will\s+", "", q, flags=re.I)
                q = re.sub(r"\s+win\b.*$", "", q, flags=re.I).strip()
                q = re.sub(r"\s+be\s+elected\b.*$", "", q, flags=re.I).strip()
                if q and q.lower() not in ("yes", "no", ""):
                    name = q
            if not name or name.lower() in ("yes", "no"):
                continue

            prices_raw = _parse_prices(m)
            if not prices_raw:
                continue
            yes_p = prices_raw[0]
            if yes_p < 0.005:   # skip near-zero outcomes
                continue

            out.append((name, yes_p))

        if out:
            out.sort(key=lambda x: -x[1])
            return [n for n, _ in out], [p for _, p in out]

    # BINARY fallback: event-level outcomes / outcomePrices
    outcomes_raw = event.get("outcomes") or []
    prices_raw = _parse_prices(event)
    if outcomes_raw and prices_raw and len(outcomes_raw) == len(prices_raw):
        pairs = sorted(zip(outcomes_raw, prices_raw), key=lambda x: -x[1])
        return [str(n) for n, _ in pairs], [p for _, p in pairs]

    return [], []


def _event_leading_outcome(event: dict) -> str | None:
    """
    Extract the leading outcome name for an event.
    For multi-outcome markets (elections, multi-choice), the real outcome name
    lives in groupItemTitle or question of the sub-market, not in outcomes
    which is typically just ["Yes", "No"].
    """
    markets = event.get("markets") or []

    if not markets:
        prices = _parse_prices(event)
        outcomes = event.get("outcomes") or []
        if prices and outcomes:
            max_idx = prices.index(max(prices))
            return outcomes[max_idx] if max_idx < len(outcomes) else None
        return None

    # Multi-outcome market: find the sub-market with highest "Yes" price
    best_sub = None
    best_price = -1.0
    for m in markets:
        prices = _parse_prices(m)
        yes_price = prices[0] if prices else 0.0
        if yes_price > best_price:
            best_price = yes_price
            best_sub = m

    if not best_sub:
        return None

    # The real outcome name for multi-outcome markets
    name = (
        best_sub.get("groupItemTitle")
        or best_sub.get("question")
        or ""
    ).strip().rstrip("?")

    if name and name.lower() not in ("yes", "no"):
        return name

    # Fallback to outcomes array
    outcomes = best_sub.get("outcomes") or []
    prices = _parse_prices(best_sub)
    if prices and outcomes:
        max_idx = prices.index(max(prices))
        return outcomes[max_idx] if max_idx < len(outcomes) else None
    return None


def _event_biggest_mover(event: dict, prev_sub_prices: dict | None = None) -> tuple[str | None, float, float, float]:
    """
    For CANDIDATE_RACE / RANKING markets: find the sub-market with the largest
    absolute price change vs previous state.

    Returns (name, curr_price, prev_price, raw_change).
    Falls back to leading outcome (highest current probability) when no prev state.

    This ensures that `leading_outcome`, `curr_price`, and `change` always come
    from the SAME sub-market — preventing the name/probability mismatch bug.

    Args:
        event:           Full Polymarket event dict (must contain markets[]).
        prev_sub_prices: Optional dict {sub_market_id -> previous_yes_price}
                         from state tracking. When provided, enables delta detection.
    """
    markets = event.get("markets") or []
    if not markets:
        return None, 0.5, 0.5, 0.0

    best_name   = None
    best_curr   = 0.0
    best_prev   = 0.0
    best_change = 0.0

    for m in markets:
        if m.get("closed") or m.get("resolved"):
            continue
        prices = _parse_prices(m)
        curr_p = prices[0] if prices else 0.0
        if curr_p < 0.02 or curr_p > 0.98:  # skip near-settled outcomes
            continue

        name = (
            m.get("groupItemTitle") or m.get("question") or ""
        ).strip().rstrip("?")
        if not name or name.lower() in ("yes", "no"):
            continue

        sub_id = str(m.get("id") or m.get("conditionId") or "")
        prev_p = float((prev_sub_prices or {}).get(sub_id, curr_p))
        delta  = curr_p - prev_p

        if abs(delta) > abs(best_change):
            best_change = delta
            best_curr   = curr_p
            best_prev   = prev_p
            best_name   = name

    # Fallback: no delta found → return probability leader
    if best_name is None:
        ranked = sorted(
            [
                m for m in markets
                if not m.get("closed") and not m.get("resolved")
            ],
            key=lambda m: (_parse_prices(m) or [0.0])[0],
            reverse=True,
        )
        for m in ranked:
            prices = _parse_prices(m)
            curr_p = prices[0] if prices else 0.0
            if 0.02 <= curr_p <= 0.98:
                best_name = (
                    m.get("groupItemTitle") or m.get("question") or ""
                ).strip().rstrip("?")
                best_curr = curr_p
                best_prev = curr_p
                break

    return best_name, best_curr, best_prev, best_change


def _extract_opponent_spread(event: dict, leader_name: str) -> tuple[str | None, float]:
    """
    Finds the runner-up's name and the probability spread (gap) between the leader and the runner-up.
    For CANDIDATE_RACE / RANKING / SPORTS_MATCH markets.
    """
    markets = event.get("markets") or []
    if not markets or not leader_name:
        return None, 0.0

    leader_price = 0.0
    runner_up_name = None
    runner_up_price = -1.0

    # 1. Find the leader's price
    for m in markets:
        if m.get("closed") or m.get("resolved"):
            continue
        name = (m.get("groupItemTitle") or m.get("question") or "").strip().rstrip("?")
        if name == leader_name:
            prices = _parse_prices(m)
            leader_price = prices[0] if prices else 0.0
            break

    # 2. Find the highest price among everyone else
    for m in markets:
        if m.get("closed") or m.get("resolved"):
            continue
        name = (m.get("groupItemTitle") or m.get("question") or "").strip().rstrip("?")
        if not name or name.lower() in ("yes", "no") or name == leader_name:
            continue
        
        prices = _parse_prices(m)
        curr_p = prices[0] if prices else 0.0
        
        if curr_p > runner_up_price:
            runner_up_price = curr_p
            runner_up_name = name

    if runner_up_name and runner_up_price >= 0:
        spread = leader_price - runner_up_price
        return runner_up_name, spread
    
    return None, 0.0


# ── Archetype Detection (Structural, Deductive) ─────────────────
# Instead of regex on titles, we inspect the API's actual data topology:
# sub-market count + groupItemTitle content patterns → deterministic archetype.

_ARCH_MONTH_RE = re.compile(
    r'\b(?:January|February|March|April|May|June|July|August|'
    r'September|October|November|December)\b', re.I
)
_ARCH_SPORTS_RE = re.compile(r'\b(?:Spread|O/U|Over/Under|Total|Moneyline)\b', re.I)
_ARCH_ARROW_CURRENCY_RE = re.compile(r'[↑↓$€£]')
_ARCH_PURE_NUMBER_RE = re.compile(
    r'^\s*[<>≤≥]?\s*\d[\d,]*(?:\s*[–+\-]\s*\d[\d,]*)?(?:\s*\(.*\))?\s*\+?\s*$'
)

_MONTH_ORDER = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}

_ELECTION_KW = frozenset({
    "winner", "election", "nominee", "primary", "presidential",
    "parliamentary", "governor", "mayor", "senate", "congress",
    "caucus", "runoff",
})


def _detect_archetype(event: dict) -> str:
    """
    Structural market archetype detection from API data topology.

    Decision tree:
      len(markets) <= 1                       → BINARY
      groupItemTitles have ↑/$/ arrows        → PRICE_TARGET
      groupItemTitles have month names         → TIMELINE
      groupItemTitles have Spread/O-U          → SPORTS_MATCH
      groupItemTitles are pure numbers/ranges  → (title context) PRICE_TARGET | QUANTITATIVE
      groupItemTitles are proper nouns + election kw → CANDIDATE_RACE
      else                                    → RANKING
    """
    markets = event.get("markets") or []

    if len(markets) <= 1:
        return "BINARY"

    titles = [
        (m.get("groupItemTitle") or "").strip()
        for m in markets
        if (m.get("groupItemTitle") or "").strip()
    ]
    if not titles:
        return "BINARY"

    total = len(titles)

    # Phase 1 — strong structural signals
    if sum(1 for t in titles if _ARCH_ARROW_CURRENCY_RE.search(t)) > total * 0.3:
        return "PRICE_TARGET"

    if sum(1 for t in titles if _ARCH_MONTH_RE.search(t)) > total * 0.4:
        return "TIMELINE"

    if any(_ARCH_SPORTS_RE.search(t) for t in titles):
        return "SPORTS_MATCH"

    # Phase 2 — pure-numeric titles need title context
    if sum(1 for t in titles if _ARCH_PURE_NUMBER_RE.match(t)) > total * 0.4:
        title_lower = (event.get("title") or event.get("question") or "").lower()
        if "how many" in title_lower or "how often" in title_lower:
            return "QUANTITATIVE"
        if re.search(r'\b(above|below|hit|reach|price|worth)\b', title_lower):
            return "PRICE_TARGET"
        return "QUANTITATIVE"

    # Phase 3 — proper-noun titles
    event_title = (event.get("title") or event.get("question") or "").lower()
    if any(w in event_title for w in _ELECTION_KW):
        return "CANDIDATE_RACE"

    return "RANKING"


def _clean_market_title(title: str) -> str:
    """
    Strip resolution criteria text that Polymarket sometimes appends to event titles.
    Examples removed:
      "Will X happen? (named sources or leaks will not qualify)"
      "Will Y occur? — for this market to resolve Yes, official confirmation required"
    Returns the clean title; falls back to original if stripping leaves nothing useful.
    """
    if not title:
        return title
    clean = re.sub(
        r'\s*\([^)]*(?:qualify|resolve|criteria|unless|except|count as|defined as|'
        r'official confirm|named sources|leaks will)[^)]*\)',
        '', title, flags=re.I
    ).strip()
    clean = re.sub(
        r'\s*[—–]\s*(?:named|for this market|sources|official|unless)[^?]*$',
        '', clean, flags=re.I
    ).strip()
    # Re-add ? if it was present after the main question but before any criteria suffix
    had_question = clean.endswith('?')
    clean = clean.rstrip('?').strip()
    if had_question:
        clean += '?'
    return clean if len(clean) >= 5 else title


def _detect_content_tag(event: dict) -> str | None:
    """Semantic content tag for framing decisions (especially BINARY markets)."""
    combined = (
        (event.get("title") or event.get("question") or "") + " " +
        (event.get("description") or "")
    ).lower()

    checks = [
        ("REFERENDUM",      r'\b(referendum|ballot\s+measure|plebiscite|proposition|initiative)\b'),
        ("MONETARY_POLICY", r'\b(rate\s+cuts?|rate\s+hikes?|interest\s+rates?|fed\s+fund)\b'),
        ("POLICY",          r'\b(ceasefire|treaty|sanctions?|tariffs?|legislation|bill|act)\b'),
        ("MILITARY",        r'\b(invade|invasion|attack|strike|military|forces\s+enter|war)\b'),
    ]
    for tag, pattern in checks:
        if re.search(pattern, combined):
            return tag
    return None


# ── Archetype Data Packages ──────────────────────────────────────

def _build_archetype_data(event: dict, archetype: str) -> dict:
    """
    Build archetype-specific structured data package.
    Every downstream consumer gets a uniform dict with fields relevant
    to the archetype — leader/runner_up, deadlines, thresholds, etc.
    """
    markets = event.get("markets") or []
    result = {"archetype": archetype}

    if archetype == "BINARY":
        p = _parse_prices(event)
        result["probability"] = p[0] if p else 0.5
        return result
    # SPORTS_MATCH: team names come from the event title — can proceed even without sub-markets.
    # Other multi-outcome archetypes need ranked sub-markets; bail early if none.
    if not markets and archetype != "SPORTS_MATCH":
        return result

    # Rank sub-markets by "Yes" price (descending)
    # Skip resolved or closed sub-markets — we never report on settled outcomes
    ranked = []
    for m in markets:
        if m.get("closed") or m.get("resolved"):
            continue
        prices = _parse_prices(m)
        yes_p = prices[0] if prices else 0.0
        # Filter out near-certain outcomes (>95% or <5%) to focus on news-worthy movements
        # Exceptions: if there's only one market, we keep it.
        if len(markets) > 1 and (yes_p > 0.95 or yes_p < 0.05):
            continue
        git = (m.get("groupItemTitle") or m.get("question") or "").strip().rstrip("?")
        ranked.append({
            "title": git,
            "prob": yes_p,
            "volume24hr": float(m.get("volume24hr") or 0),
            "delta_1d": m.get("oneDayPriceChange"),
            "spread": float(m.get("spread") or 0),
        })
    # Fallback: if all were filtered out, re-include the most uncertain one
    if not ranked and markets:
        for m in markets:
            prices = _parse_prices(m)
            yes_p = prices[0] if prices else 0.0
            git = (m.get("groupItemTitle") or m.get("question") or "").strip().rstrip("?")
            ranked.append({
                "title": git, "prob": yes_p, 
                "volume24hr": float(m.get("volume24hr") or 0),
                "delta_1d": m.get("oneDayPriceChange"),
                "spread": float(m.get("spread") or 0)
            })

    ranked.sort(key=lambda x: x["prob"], reverse=True)

    if archetype in ("CANDIDATE_RACE", "RANKING"):
        leader = ranked[0] if ranked else {}
        runner = ranked[1] if len(ranked) > 1 else {}
        result.update({
            "leader": leader.get("title", ""),
            "leader_prob": leader.get("prob", 0),
            "runner_up": runner.get("title", ""),
            "runner_up_prob": runner.get("prob", 0),
            "gap_pp": round((leader.get("prob", 0) - runner.get("prob", 0)) * 100),
            "field_size": len(ranked),
            "total_volume": _event_total_volume(event),
        })

    elif archetype == "TIMELINE":
        most_likely = ranked[0] if ranked else {}

        def _cal_key(item):
            for month, order in _MONTH_ORDER.items():
                if month in item.get("title", "").lower():
                    day_m = re.search(r'\d+', item["title"])
                    return order * 100 + (int(day_m.group()) if day_m else 15)
            return 9999

        by_date = sorted(ranked, key=_cal_key)
        nearest = by_date[0] if by_date else most_likely
        result.update({
            "nearest_deadline": nearest.get("title", ""),
            "nearest_prob": nearest.get("prob", 0),
            "highest_prob_deadline": most_likely.get("title", ""),
            "highest_prob": most_likely.get("prob", 0),
            "n_deadlines": len(ranked),
            "total_volume": _event_total_volume(event),
        })

    elif archetype == "PRICE_TARGET":
        nearest_50 = min(ranked, key=lambda x: abs(x["prob"] - 0.5)) if ranked else {}
        highest = ranked[0] if ranked else {}
        result.update({
            "nearest_threshold": nearest_50.get("title", ""),
            "nearest_prob": nearest_50.get("prob", 0),
            "highest_prob_threshold": highest.get("title", ""),
            "highest_prob": highest.get("prob", 0),
            "n_thresholds": len(ranked),
            "total_volume": _event_total_volume(event),
        })

    elif archetype == "QUANTITATIVE":
        top = ranked[0] if ranked else {}
        second = ranked[1] if len(ranked) > 1 else {}
        result.update({
            "top_outcome": top.get("title", ""),
            "top_prob": top.get("prob", 0),
            "second_outcome": second.get("title", ""),
            "second_prob": second.get("prob", 0),
            "n_options": len(ranked),
            "total_volume": _event_total_volume(event),
        })

    elif archetype == "SPORTS_MATCH":
        event_title = event.get("title") or event.get("question") or ""
        vs_match = re.match(r'^(.+?)\s+vs\.?\s+(.+?)$', event_title, re.I)
        def _clean_team(s: str) -> str:
            """Strip trailing event context: 'Darderi: 2025 Barcelona Open' → 'Darderi'."""
            s = re.sub(r'\s*[:\(].+$', '', s).strip()   # ": Tournament Name" or "(context)"
            s = re.sub(r'\s+\d{4}\s*$', '', s).strip()  # trailing year
            return s
        team_a = _clean_team(vs_match.group(1).strip()) if vs_match else ""
        team_b = _clean_team(vs_match.group(2).strip()) if vs_match else ""

        moneyline, spread_line, total_line = None, None, None
        for r in ranked:
            tl = r["title"].lower()
            if re.search(r'\bspread\b', tl) and not spread_line:
                spread_line = r["title"]
            elif re.search(r'\b(o/u|over|under|total)\b', tl) and not total_line:
                total_line = r["title"]
            elif not moneyline:
                if "vs" in tl or (team_a and team_a.lower()[:8] in tl):
                    moneyline = r

        if not moneyline:
            non_prop = [r for r in ranked
                        if not re.search(r'\b(spread|o/u|over|under|total)\b', r["title"].lower())]
            if non_prop:
                moneyline = max(non_prop, key=lambda x: x["volume24hr"])

        fav_prob = moneyline.get("prob", 0.5) if moneyline else 0.5
        result.update({
            "team_a": team_a,
            "team_b": team_b,
            "favorite": team_a if fav_prob >= 0.5 else team_b,
            "fav_prob": fav_prob,
            "spread_line": spread_line,
            "total_line": total_line,
            "total_volume": _event_total_volume(event),
        })

    return result


# ── API Metrics (direct from Polymarket, no state dependency) ────

def _extract_api_metrics(event: dict) -> dict:
    """
    Extract API-provided metrics that supplement or replace state-computed values.
    These come directly from the Polymarket API and require no local state.
    """
    markets = event.get("markets") or []
    if not markets:
        return {}

    best = max(markets, key=lambda m: float(m.get("volume24hr") or 0), default=markets[0])

    def _sf(v):
        try:
            return float(v) if v is not None else None
        except (ValueError, TypeError):
            return None

    metrics = {}

    for key, field in [
        ("delta_1d", "oneDayPriceChange"),
        ("delta_1h", "oneHourPriceChange"),
        ("delta_1w", "oneWeekPriceChange"),
        ("spread", "spread"),
        ("best_bid", "bestBid"),
        ("best_ask", "bestAsk"),
    ]:
        val = _sf(best.get(field))
        if val is not None:
            metrics[key] = val

    vol_1wk = _sf(best.get("volume1wk"))
    vol_24h = float(best.get("volume24hr") or 0)
    if vol_1wk and vol_1wk > 0 and vol_24h > 0:
        daily_avg = vol_1wk / 7
        if daily_avg > 0:
            metrics["volume_momentum"] = round(vol_24h / daily_avg, 2)

    return metrics


# ── Entity Extraction ─────────────────────────────────────────
def _extract_entity_name(event: dict) -> str | None:
    """
    Extracts a human-readable entity name from market metadata.
    Prioritizes: description proper nouns > title parsing > leading_outcome.
    """
    title = event.get("title") or event.get("question") or ""
    description = event.get("description") or ""

    # Strategy 1: Extract reform/bill/person name from description
    # Look for named items in quotes or after "concerning" / "related to"
    name_patterns = [
        re.compile(r'\(([A-Z][a-zA-Z\s]+(?:Reform|Act|Bill|Amendment|Plan))\)', re.I),
        re.compile(r'(?:called|known\s+as|named)\s+(?:the\s+)?["\']?([A-Z][a-zA-Z\s]+?)["\']?(?:\s*[,.]|\s+referendum|\s+reform)', re.I),
        re.compile(r'(?:Nordio|Biden|Trump|Meloni|Macron|Netanyahu|Erdogan|Modi|Scholz|Starmer|Milei)\s*\w*', re.I),
    ]

    for pat in name_patterns:
        m = pat.search(description)
        if m:
            name = m.group(0).strip().rstrip(".,;")
            if len(name) >= 3:
                return name

    # Strategy 2: For elections, the leading_outcome IS the entity
    # (already handled by _event_leading_outcome for multi-outcome markets)

    # Strategy 3: Extract "Subject + verb + Object" from titles like
    # "US forces enter Iran by..?" → "US forces enter Iran"
    # "Trump impose tariffs on China" → "Trump tariffs on China"
    clean_title = re.sub(
        r'^(Will|Does|Is|Are|Has|Have|Can|Should|Would)\s+', '', title, flags=re.I
    )
    clean_title = re.sub(r'\?$', '', clean_title).strip()
    clean_title = re.sub(r'\s+by\s*\.{2,}.*$', '', clean_title).strip()
    clean_title = re.sub(r'\s+by\s+(end\s+of\s+)?\d{4}.*$', '', clean_title, flags=re.I).strip()
    clean_title = re.sub(r'\s+by\s+(January|February|March|April|May|June|July|August|September|October|November|December).*$', '', clean_title, flags=re.I).strip()

    # For "X verb Y" patterns, try to extract the full meaningful phrase
    svo_match = re.match(
        r'^([A-Z][\w\s]+?)\s+'
        r'(enter|invade|attack|strike|visit|impose|announce|reach|hit|flip|pass|win|leave|join|fall|seize)\w*\s+'
        r'(.+?)$',
        clean_title, re.I
    )
    if svo_match:
        subject = svo_match.group(1).strip()
        verb = svo_match.group(2).strip()
        obj = svo_match.group(3).strip().rstrip(".,;?")
        candidate = f"{subject} {verb} {obj}"
        if len(candidate) <= 50:
            return candidate

    # Fallback: Extract leading proper nouns
    lead_entity = re.match(r'^([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,2})', clean_title)
    if lead_entity:
        candidate = lead_entity.group(1).strip()
        stopwords = {
            "The", "This", "That", "There", "What", "How", "Yes", "No", "New",
            "Where", "When", "Which", "Who", "Whom", "Whether", "Number", "Price",
        }
        if candidate not in stopwords and len(candidate) >= 3:
            return candidate

    return None


def _extract_asset_entity(title: str) -> str | None:
    """
    Extracts financial asset or instrument name from PRICE_TARGET market titles.
    Examples: 'What price will Bitcoin hit' → 'Bitcoin'
              'What will Crude Oil settle at' → 'Crude Oil'
              'SpaceX IPO Closing Market Cap' → 'SpaceX IPO'
    """
    # Known assets — checked first for reliability
    _KNOWN_ASSETS = [
        "Bitcoin", "Ethereum", "Solana", "BNB", "XRP", "Cardano", "Dogecoin",
        "Avalanche", "Polygon", "Chainlink", "Uniswap", "Litecoin",
        "Crude Oil", "Natural Gas", "Gold", "Silver", "Copper", "Wheat",
        "S&P 500", "NASDAQ", "Dow Jones", "Fed rate", "Fed funds rate",
        "SpaceX", "Tesla", "Apple", "NVIDIA", "Microsoft", "Amazon",
    ]
    title_lower = title.lower()
    for asset in _KNOWN_ASSETS:
        if asset.lower() in title_lower:
            return asset

    # Pattern: "What price will X hit" / "What will X settle/reach/close"
    m = re.search(
        r'(?:price\s+will|will\s+)([A-Z][a-zA-Z\s]{2,20}?)\s+'
        r'(?:hit|reach|settle|close|be\s+at|trade)',
        title, re.I
    )
    if m:
        candidate = m.group(1).strip()
        if len(candidate) >= 2:
            return candidate

    # Pattern: "X Closing/Opening/Daily Market Cap"
    m2 = re.match(r'^([A-Z][a-zA-Z\s]{2,30}?)\s+(?:Closing|Opening|Daily|Market Cap|IPO)', title)
    if m2:
        candidate = m2.group(1).strip()
        if len(candidate) >= 3:
            return candidate

    return None


def _extract_quantitative_entity(title: str) -> str | None:
    """
    Returns a clean subject for QUANTITATIVE markets by stripping question prefixes.
    'Where will 2026 rank among hottest years' → '2026 temperature ranking'
    'How many Fed rate cuts in 2026' → 'Fed rate cuts in 2026'
    'Number of TSA passengers March 29' → 'TSA passengers March 29'
    """
    clean = re.sub(r'^(Where will|How many|How much|What will|Number of|How often)\s+', '', title, flags=re.I).strip()
    clean = re.sub(r'\s*\?$', '', clean).strip()
    # Capitalise first letter
    if clean:
        return clean[0].upper() + clean[1:] if len(clean) > 1 else clean.upper()
    return None


def _event_volume24(event: dict) -> float:
    try:
        return float(event.get("volume24hr") or 0)
    except Exception:
        return 0.0


def _event_total_volume(event: dict) -> float:
    try:
        return float(event.get("volume") or 0)
    except Exception:
        return 0.0


def _hours_until_end(event: dict) -> float | None:
    end_str = event.get("endDate") or ""
    if not end_str:
        return None
    try:
        end_dt = datetime.datetime.fromisoformat(end_str.replace("Z", "+00:00"))
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        return (end_dt - now_dt).total_seconds() / 3600
    except Exception:
        return None


def _is_expired(event: dict) -> bool:
    h = _hours_until_end(event)
    # Give a tiny buffer (e.g., -0.5 hours) to consider it firmly closed
    if h is not None and h < 0:
        return True
    return False


def _is_recently_created(event: dict, hours: int = 48) -> bool:
    s = event.get("createdAt") or event.get("startDate") or ""
    if not s:
        return False
    try:
        dt  = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        age = datetime.datetime.now(datetime.timezone.utc) - dt
        return age.total_seconds() < hours * 3600
    except Exception:
        return False


def _should_skip_settled(event: dict) -> bool:
    p = _event_main_price(event)
    return p > 0.98 or p < 0.02


def _is_spammy_market(event: dict) -> bool:
    title = (event.get("title") or event.get("question") or "").lower()
    
    # 1. Filter repetitive short-term crypto/price action markets
    if re.search(r'\b(5 min|10 min|5m|10m|15m|15 min|hourly)\b', title):
        return True
    if "up or down" in title or "up/down" in title or "down/up" in title:
        return True
        
    # 2. Filter niche sports & esports (focus strictly on football & American sports)
    niche_sports = [
        "lol", "league of legends", "cs2", "dota", "valorant", "esports", "emea masters", 
        "tennis", "cricket", "rugby", "table tennis", "snooker", "darts", "golf"
    ]
    if any(re.search(rf'\b{ns}\b', title) for ns in niche_sports):
        return True

    return False


def _is_relevant_topic(event: dict) -> bool:
    """Returns True if the event matches ALWAYS_RELEVANT_TOPICS keywords.
    Used for TOPIC_VOLUME_DISCOUNT: lower the volume bar for globally relevant subjects.
    """
    text = " ".join([
        (event.get("title") or event.get("question") or ""),
        (event.get("description") or ""),
    ]).lower()
    return any(kw in text for kw in ALWAYS_RELEVANT_TOPICS)


def _fmt_vol(v: float) -> str:
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"${round(v / 1000)}k"
    return f"${round(v)}"


# ─────────────────────────────────────────────────────────────
# B1 — News Context Extractor
# Strips resolution criteria from Polymarket's description field
# and returns the factual news context suitable for AI enrichment.
# ─────────────────────────────────────────────────────────────

# Patterns that indicate resolution criteria (not news context)
_CRITERIA_SENTENCE_PATTERNS = [
    re.compile(r'[^.!?]*\bwill\s+(?:not\s+)?resolve\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\bresolution\s+(?:criteria|source|date)\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\bfor\s+this\s+market\s+to\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\bnamed\s+(?:sources?|officials?)\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\b(?:qualify|count\s+as|defined\s+as)\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\bthis\s+market\s+(?:resolves?|will|is\s+intended)\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\bresolve\s+to\s+["\']?(?:Yes|No)["\']?\b[^.!?]*[.!?]?', re.I),
    re.compile(r'[^.!?]*\bthe\s+market\s+(?:settles?|closes?|expires?)\b[^.!?]*[.!?]?', re.I),
]

# Boilerplate openers Polymarket adds that carry no editorial value
_BOILERPLATE_OPENERS = re.compile(
    r'^(?:This\s+market\s+(?:will\s+)?resolves?.*?[.!?]\s*|'
    r'Polymarket\s+market\s+.*?[.!?]\s*)',
    re.I | re.S
)


def _extract_news_context(event: dict) -> str:
    """
    B1: Extracts factual news background from Polymarket's description field.

    Strips:
      - Resolution criteria sentences
      - "This market resolves to..." boilerplate
      - URLs
      - Markdown artifacts

    Returns a clean string (max 500 chars) suitable for AI NEWS ANCHOR injection,
    or "" if the description is too short or purely criteria text.
    """
    raw = (event.get("description") or "").strip()
    if not raw or len(raw) < 40:
        return ""

    cleaned = raw

    # 1. Strip resolution criteria sentences
    for pat in _CRITERIA_SENTENCE_PATTERNS:
        cleaned = pat.sub("", cleaned)

    # 2. Strip boilerplate openers
    cleaned = _BOILERPLATE_OPENERS.sub("", cleaned)

    # 3. Strip URLs
    cleaned = re.sub(r'https?://\S+', '', cleaned)

    # 4. Strip Markdown artifacts (bold, links, headers)
    cleaned = re.sub(r'\*{1,2}([^*]+)\*{1,2}', r'\1', cleaned)
    cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned)
    cleaned = re.sub(r'^#+\s+', '', cleaned, flags=re.M)

    # 5. Normalise whitespace
    cleaned = re.sub(r'\s{2,}', ' ', cleaned).strip()
    cleaned = re.sub(r'^\s*[.,:;]\s*', '', cleaned)

    if len(cleaned) < 30:
        return ""

    # 6. Cap at 500 chars, break cleanly on sentence boundary
    if len(cleaned) > 500:
        trunc = cleaned[:500]
        # Try to end on a full sentence
        last_stop = max(trunc.rfind('.'), trunc.rfind('!'), trunc.rfind('?'))
        if last_stop > 200:
            cleaned = trunc[:last_stop + 1]
        else:
            cleaned = trunc.rsplit(' ', 1)[0] + '…'

    return cleaned


def _extract_article_headlines(event: dict) -> list[str]:
    """
    B2: Extracts related news headline strings from the 'articles' field.
    Polymarket occasionally attaches linked news items to events.
    Returns up to 3 headline strings, or [].
    """
    articles = event.get("articles") or []
    headlines = []
    for a in articles:
        title = (a.get("title") or a.get("headline") or "").strip()
        if title and len(title) >= 10:
            headlines.append(title)
        if len(headlines) >= 3:
            break
    return headlines


# ─────────────────────────────────────────────────────────────
# API FETCH HELPERS
# ─────────────────────────────────────────────────────────────

def _fetch_events(params: dict, label: str = "") -> list:
    base = {"active": "true", "closed": "false", "ascending": "false"}
    base.update(params)
    try:
        r = _api_get(f"{GAMMA_API_URL}/events", params=base, timeout=20)
        if not r: return []
        r.raise_for_status()
        data = r.json()
        if label:
            bot_logger.debug(f"[events/{label}] {len(data)} events")
        return data
    except Exception as e:
        bot_logger.error(f"Error fetching events ({label}): {e}")
        return []


def fetch_featured_events(limit: int = 20) -> list:
    return _fetch_events({"featured": "true", "limit": limit}, "featured")


def fetch_new_events(limit: int = 20) -> list:
    return _fetch_events({"new": "true", "limit": limit, "order": "startDate"}, "new")


def fetch_category_events(tag_slug: str, limit: int = EVENTS_PER_CATEGORY) -> list:
    return _fetch_events({"tag_slug": tag_slug, "limit": limit, "order": "volume24hr"}, tag_slug)


def fetch_category_events_recent(tag_slug: str, limit: int = 10) -> list:
    """Kategori içinde en son listelenen marketleri çeker (startDate sıralaması)."""
    return _fetch_events({"tag_slug": tag_slug, "limit": limit, "order": "startDate"}, f"{tag_slug}_recent")


def fetch_expiring_events(limit: int = 30) -> list:
    """Yakında kapanacak active eventleri çeker (endDate'e göre artan sıra)."""
    return _fetch_events({"limit": limit, "order": "endDate", "ascending": "true"}, "expiring")


def fetch_resolved_events(limit: int = 20, max_age_hours: int = 6) -> list:
    """
    FIX-2: Son MAX_AGE_HOURS içinde kapanan/çözümlenen eventleri çeker.
    Gamma API closed=true + endDate sıralamasıyla son kapananlar listelenir.
    """
    cutoff_ts = time.time() - max_age_hours * 3600
    results = []
    try:
        r = _api_get(
            f"{GAMMA_API_URL}/events",
            params={
                "closed": "true",
                "limit": limit,
                "order": "endDate",
                "ascending": "false",   # En son kapananlar önce
            },
            timeout=20,
        )
        if not r:
            return []
        r.raise_for_status()
        data = r.json()
        for ev in data:
            # endDate alanı mevcut ve son MAX_AGE_HOURS içinde kapandıysa al
            end_str = ev.get("endDate") or ev.get("closeTime") or ""
            if not end_str:
                continue
            try:
                end_str_clean = end_str.replace("Z", "+00:00")
                end_dt = datetime.datetime.fromisoformat(end_str_clean)
                end_ts = end_dt.timestamp()
                if end_ts >= cutoff_ts:
                    results.append(ev)
            except Exception:
                pass  # parse edilemeyen tarih → atla
        bot_logger.debug(f"[events/resolved] {len(results)} recent resolved events (within {max_age_hours}h)")
    except Exception as e:
        bot_logger.warning(f"fetch_resolved_events error (non-critical): {e}")
    return results


def verify_whale_trade(condition_id: str, min_usd: float = WHALE_TRADE_MIN) -> dict | None:
    try:
        r = _api_get(f"{DATA_API_URL}/trades",
                       params={"market": condition_id, "limit": 20}, timeout=10)
        if not r: return None
        r.raise_for_status()
        for t in r.json():
            val = float(t.get("size", 0)) * float(t.get("price", 0))
            if val >= min_usd:
                # Awareness Upgrade: Include the proxy/user address for profile verification
                return {
                    "amount": val, "outcome": t.get("outcome"),
                    "side": t.get("side"), "timestamp": t.get("match_time"),
                    "user": t.get("proxy") or t.get("signer")
                }
    except Exception as e:
        bot_logger.error(f"Whale verify error ({condition_id}): {e}")
    return None


# ── PILLAR 2: SOCIAL WISDOM (Comments) ──────────────────────────
def fetch_comments(event_id: str, limit: int = 10) -> list:
    """Pull recent user comments for an event to gauge sentiment/glitch reports."""
    try:
        # Gamma API /comments endpoint
        r = _api_get(f"{GAMMA_API_URL}/comments", params={"event_id": event_id, "limit": limit}, timeout=10)
        if not r: return []
        r.raise_for_status()
        data = r.json()
        comments = []
        for c in data:
            comment_text = c.get("comment", "").strip()
            if comment_text:
                comments.append(comment_text)
        return comments
    except Exception as e:
        bot_logger.debug(f"Comments fetch skipped ({event_id}): {e}")
        return []


# ── PILLAR 3: WHALE IDENTITY (Smart Money) ──────────────────────
def verify_whale_profile(proxy_address: str) -> dict | None:
    """Check a whale's historical portfolio/positions to see if they are 'Smart Money'."""
    if not proxy_address: return None
    try:
        # Data API /positions endpoint
        r = _api_get(f"{DATA_API_URL}/positions", params={"user": proxy_address}, timeout=10)
        if not r: return None
        r.raise_for_status()
        positions = r.json()
        
        total_p_usd = 0.0
        for p in positions:
            total_p_usd += float(p.get("initial_value", 0))
            
        # Success indicator: simple proxy based on position count and total depth
        return {
            "is_legend": total_p_usd > 100_000, # Large active exposure
            "total_positions": len(positions),
            "profile_summary": f"{len(positions)} active positions, ${round(total_p_usd/1000)}k exposure"
        }
    except Exception as e:
        bot_logger.debug(f"Whale profile check skipped ({proxy_address}): {e}")
        return None


# ── PILLAR 4: ORDERBOOK DEPTH (Tactical Walls) ──────────────────
def fetch_orderbook(condition_id: str) -> dict | None:
    """Check for buy/sell 'walls' (resistance/support) using the CLOB API."""
    if not condition_id: return None
    try:
        # CLOB API /book endpoint
        r = _api_get(f"https://clob.polymarket.com/book", params={"token_id": condition_id}, timeout=10)
        if not r: return None
        r.raise_for_status()
        data = r.json()
        
        bids = data.get("bids", [])
        asks = data.get("asks", [])
        
        # Calculate wall sizes (volume at best levels)
        buy_wall = sum(float(b.get("size", 0)) for b in bids[:3])
        sell_wall = sum(float(a.get("size", 0)) for a in asks[:3])
        
        return {
            "buy_wall_usd": buy_wall,
            "sell_wall_usd": sell_wall,
            "is_resistance": sell_wall > buy_wall * 2,
            "is_support": buy_wall > sell_wall * 2
        }
    except Exception as e:
        bot_logger.debug(f"Orderbook depth check skipped ({condition_id}): {e}")
        return None


# ─────────────────────────────────────────────────────────────
# STATE TRACKING
# ─────────────────────────────────────────────────────────────

STATE_FILE   = cfg.STATE_FILE
ROUNDUP_FILE = cfg.ROUNDUP_FILE


def _load_state() -> dict:
    return cfg.safe_json_load(STATE_FILE, default=dict)


def _save_state(state: dict):
    try:
        # TTL cleanup: market ID'leri (string key, dict value) 30 günden eskiyse sil.
        # _seen_market_ids_ listesine dokunma — sadece market state dict'lerini temizle.
        _cutoff_30d = time.time() - 30 * 86400
        keys_to_drop = [
            k for k, v in state.items()
            if k != "_seen_market_ids_"
            and isinstance(v, dict)
            and float(v.get("last_posted_ts") or v.get("last_ts") or 0) < _cutoff_30d
            and float(v.get("last_posted_ts") or v.get("last_ts") or 0) > 0
        ]
        for k in keys_to_drop:
            del state[k]
        if keys_to_drop:
            bot_logger.debug(f"[MarketState] TTL cleanup: removed {len(keys_to_drop)} stale market entries.")
        cfg.atomic_json_write(STATE_FILE, state, indent=0)
    except Exception as e:
        bot_logger.error(f"State save error: {e}")


def _load_roundup_state() -> dict:
    return cfg.safe_json_load(ROUNDUP_FILE, default=dict)


def _save_roundup_state(state: dict):
    try:
        cfg.atomic_json_write(ROUNDUP_FILE, state)
    except Exception as e:
        bot_logger.error(f"Roundup state save error: {e}")


# ─────────────────────────────────────────────────────────────
# CATEGORY ROUNDUP — dönen kategori özeti
# ─────────────────────────────────────────────────────────────

def _build_category_roundup(cat: dict, events: list) -> dict | None:
    """Bir kategori için en fazla 3 event'i özetleyen CATEGORY_ROUNDUP event'i üretir."""
    if not events:
        return None
    # Filter out near-certainty outcomes (>95% or <5%) to keep roundup informative
    # Exception: if it's the only one, we keep it.
    informative = [e for e in events if 0.05 < _event_main_price(e) < 0.95]
    source = informative if informative else events
    
    top3 = sorted(source, key=lambda e: _event_volume24(e), reverse=True)[:3]
    items = []
    for ev in top3:
        p = round(_event_main_price(ev) * 100)
        title = (ev.get("title") or ev.get("question") or "").strip().rstrip("?")
        items.append({"title": title, "prob": p, "vol24": _event_volume24(ev)})

    return {
        "type":       "CATEGORY_ROUNDUP",
        "priority":   9,
        "category":   cat["label"],
        "cat_emoji":  cat["emoji"],
        "cat_slug":   cat["slug"],
        "market":     f"{cat['label']}: {items[0]['title'][:60].rstrip('?')}",
        "url":        f"https://polymarket.com/{cat['slug']}",
        "items":      items,
        "volume24h":  sum(i["vol24"] for i in items),
        "id":         f"roundup_{cat['slug']}",
        "raw_data":   {"id": f"roundup_{cat['slug']}"},
    }


def _pick_roundup_category(category_events: dict, force: bool = False) -> dict | None:
    """
    En uzun süre roundup yapılmamış kategoriyi seçer.
    Böylece her kategori sırayla tanıtılır.

    force=True (acil durum): Hem global hem per-kategori cooldown atlanır.
    En eski timestamp'e sahip kategori seçilir — rotasyon korunur.
    """
    rs = _load_roundup_state()
    now = time.time()

    # [GLOBAL COOLDOWN] — normal modda herhangi bir roundup son ROUNDUP_INTERVAL_S içinde
    # gönderildiyse dur. force=True (hiç sinyal yok) → bu engeli atla.
    global_last = float(rs.get("_GLOBAL_", 0))
    if not force and (now - global_last) < ROUNDUP_INTERVAL_S:
        return None

    best_cat  = None
    best_slug = None
    oldest_ts = now  # en eski timestamp

    for cat in TRACKED_CATEGORIES:
        slug = cat["slug"]
        if not category_events.get(slug):
            continue
        last = float(rs.get(slug, 0))
        if force:
            # Fix 3: force modda per-kategori cooldown da atlanır.
            # Tek kriter: en uzun süre roundup yapılmamış kategori (rotasyon korunur).
            if last < oldest_ts:
                oldest_ts = last
                best_cat  = cat
                best_slug = slug
        else:
            # Normal mod: per-kategori cooldown geçerliliğini korur.
            if (now - last) >= ROUNDUP_INTERVAL_S and last < oldest_ts:
                oldest_ts = last
                best_cat  = cat
                best_slug = slug

    return best_cat


# ─────────────────────────────────────────────────────────────
# CORE ANALYSIS
# ─────────────────────────────────────────────────────────────

def _compute_score(event: dict) -> float:
    """
    Dinamik sinyal skoru — ne kadar yüksekse o kadar öncelikli.

    Üç faktörün çarpımı:
      base      → event tipine göre taban ağırlık
      vol       → 24h hacim (log ölçeği, $10k–$1M arası normalize)
      uncertain → olasılığın %50'ye yakınlığı (0.0–1.0)
      magnitude → fiyat hareketi veya hacim patlaması büyüklüğü
    """
    e_type = event.get("type", "")

    base = {
        "MARKET_SHOCK":             90,
        "EXPIRING_SOON":            95,
        "THRESHOLD_CROSS":          85,
        "VOLUME_SURGE":             80,
        "BREAKING":                 70,
        "MOMENTUM_SHIFT":           75,
        "MULTI_MARKET_CORRELATION": 72,
        "NEW_LISTING":              50,
        "MARKET_PULSE":             20,
        "CATEGORY_ROUNDUP":         10,
    }.get(e_type, 10)

    # Hacim faktörü — log ölçeği, $10k → 0.33, $100k → 0.67, $1M → 1.0
    vol24h = float(event.get("volume24h") or 0)
    if vol24h >= 10_000:
        vol_factor = min(math.log10(vol24h) / math.log10(1_000_000), 1.0)
    else:
        vol_factor = 0.1

    # Belirsizlik faktörü — %50'ye ne kadar yakın?
    price = float(
        event.get("curr_price")
        or event.get("new_price")
        or 0.5
    )
    uncertainty = max(1.0 - abs(price - 0.5) * 2, 0.1)

    # Büyüklük faktörü — harekete özgü
    magnitude = 1.0
    if e_type == "MARKET_SHOCK":
        change = abs(float(event.get("change") or 0))
        magnitude = min(change / 0.05, 3.0)   # 5% = 1x, 15% = 3x (cap)
    elif e_type == "THRESHOLD_CROSS":
        change = abs(float(event.get("change") or 0))
        magnitude = min(change / 0.03, 2.0)   # 3% = 1x, 6%+ = 2x (cap)
    elif e_type == "VOLUME_SURGE":
        surge = float(event.get("surge_ratio") or 1.0)
        magnitude = min(surge / 3.0, 2.0)     # 3x = 1x, 6x+ = 2x (cap)


    score = base * vol_factor * uncertainty * magnitude

    # ── PILLAR 5: STRATEGIC WEIGHTING (Finance Boost & Esports Penalty) ──
    cat_label = (event.get("category") or "").lower()
    title = (event.get("market") or "").lower()
    
    # 1. Finance Priority (+20 pts)
    if cat_label == "finance":
        score += cfg.FINANCE_SCORE_BOOST
        
    # 2. Esports Thinning (FIX-9: koşullu penaltı)
    # Düşük hacimli esports marketlere -30 penaltı; büyük turnuva finalleri ($50k+) muaf.
    if cat_label == "sports":
        if any(kw in title for kw in cfg.ESPORTS_KEYWORDS):
            _esports_vol = float(event.get("volume24h") or event.get("volume") or 0)
            if _esports_vol < cfg.ESPORTS_HIGH_VOL_THRESHOLD:
                score += cfg.ESPORTS_SCORE_PENALTY
            # $50k+ esports: penaltı yok — büyük turnuva finale kitle var

    return round(score, 3)


def analyze_events(
    featured:         list,
    new_events:       list,
    expiring_events:  list,
    category_events:  dict,           # {slug: [events]}
    resolved_events:  list | None = None,  # FIX-2: son kapanan marketler
) -> list:
    previous_state = _load_state()
    new_state      = {}
    news_events    = []
    seen_ids       = set()
    _domain_dropped = 0

    def _add(obj: dict):
        nonlocal _domain_dropped
        # Suppressed signal types never enter the pipeline — drop at production source.
        if obj.get("type") in cfg.SUPPRESS_SIGNAL_TYPES:
            return
        _ok_dom, _dom_reason = domain_signal_allowed(obj)
        if not _ok_dom:
            _domain_dropped += 1
            return
        eid = str(obj.get("id") or obj.get("raw_data", {}).get("id") or "")
        key = f"{eid}_{obj['type']}"
        if key in seen_ids:
            return
        
        # ── Significance Filter (Deduplication against previous posts) ──
        # Avoid re-posting routine updates for minor 1-2% fluctuations.
        # Exceptions: MARKET_SHOCK (high urgency) bypasses the change threshold.
        now = time.time()
        prev = previous_state.get(eid, {})
        last_ts = float(prev.get("last_posted_ts", 0))
        last_p = float(prev.get("last_posted_prob", -1))
        curr_p = obj.get("curr_price") or obj.get("new_price") or 0.0
        
        if last_ts > 0 and obj["type"] not in ("CATEGORY_ROUNDUP", "MARKET_PULSE", "WHALE_ALERT"):
            # Fix 1: MARKET_PULSE heartbeat sinyali — cooldown'dan muaf.
            # Cooldown main.py katmanında (posted_events.json 24h + routine score penalty) yönetilir.
            time_gap = now - last_ts
            prob_diff = abs(curr_p - last_p)

            # [DYNAMIC COOLDOWN]
            # 1. Büyük hareket (15pp+): her zaman geçer — gerçek gelişme
            if prob_diff >= 0.15:
                pass
            # 2. BREAKING — Başlık 6: cooldown muafiyeti kaldırıldı, 3h cooldown eklendi
            #    Aynı market gerçek hareket olmadan 3 saatten önce tekrar BREAKING olamaz
            elif obj["type"] == "BREAKING":
                if time_gap < (3 * 3600):
                    return
            # 3. Routine: 6h cooldown
            elif time_gap < (6 * 3600):
                return

        seen_ids.add(key)
        
        # Mark as posted in new_state
        if eid not in new_state: new_state[eid] = {}
        new_state[eid]["last_posted_ts"] = now
        new_state[eid]["last_posted_prob"] = curr_p

        raw = obj.get("raw_data", {})

        # Temporal and volume context
        if raw and "end_date" not in obj:
            obj["end_date"] = raw.get("endDate", "")
            obj["hours_left"] = _hours_until_end(raw)
            obj["total_volume"] = _event_total_volume(raw)

        # Guard: ensure leading_outcome is never empty/whitespace
        lo = obj.get("leading_outcome")
        if lo is not None and not lo.strip():
            obj["leading_outcome"] = None

        # ── Archetype detection (structural, deductive) ──
        if "market_type" not in obj:
            obj["market_type"] = _detect_archetype(raw) if raw else "BINARY"

        # ── Content tag (semantic) ──
        if "content_tag" not in obj and raw:
            obj["content_tag"] = _detect_content_tag(raw)

        # ── Archetype data package ──
        if "archetype_data" not in obj and raw:
            obj["archetype_data"] = _build_archetype_data(raw, obj["market_type"])

        # ── API metrics (direct from Polymarket API) ──
        if "api_metrics" not in obj and raw:
            obj["api_metrics"] = _extract_api_metrics(raw)

        # ── PILLAR 2, 3, 4: DEEP AWARENESS ENRICHMENT ──
        # Only enrich high-priority signals (P1-P3) to preserve API performance
        sig_type = obj.get("type", "")
        mtype = obj.get("market_type", "BINARY")
        
        # A. Comments (Social Wisdom) for Shocks and Breaking news
        if sig_type in ("BREAKING", "MARKET_SHOCK", "LIVE_SPORTS_SHOCK") and raw:
            event_id = str(raw.get("id", ""))
            if event_id:
                obj["comments"] = fetch_comments(event_id, limit=5)

        # B. Whale Identity for Whale Alerts (Smart Money)
        if sig_type == "WHALE_ALERT":
            proxy_addr = obj.get("whale_user") or obj.get("user")
            if proxy_addr:
                obj["whale_profile"] = verify_whale_profile(proxy_addr)

        # C. Orderbook Depth (Tactical Walls) for Shocks and Crosses
        if sig_type in ("MARKET_SHOCK", "THRESHOLD_CROSS") and raw:
            # Need a marker/token id from one of the markets
            m_list = raw.get("markets") or []
            if m_list:
                m_id = m_list[0].get("conditionId") or m_list[0].get("id")
                if m_id:
                    obj["orderbook_depth"] = fetch_orderbook(m_id)

        # ── Entity extraction (archetype-aware) ──
        if "entity_name" not in obj:
            ad = obj.get("archetype_data", {})
            mtype = obj["market_type"]
            market_title = obj.get("market", "")

            if mtype in ("CANDIDATE_RACE", "RANKING") and ad.get("leader"):
                # Use the leading candidate name directly
                obj["entity_name"] = ad["leader"]

            elif mtype == "SPORTS_MATCH" and ad.get("favorite"):
                # Use the match-up: favourite team name
                obj["entity_name"] = ad["favorite"]

            elif mtype == "PRICE_TARGET":
                # Try dedicated asset extractor first
                asset = _extract_asset_entity(market_title)
                if not asset and raw:
                    asset = _extract_asset_entity(raw.get("title", "") or "")
                obj["entity_name"] = asset or _extract_entity_name({"title": market_title})

            elif mtype == "QUANTITATIVE":
                # Clean the question prefix to get a meaningful subject
                q_entity = _extract_quantitative_entity(market_title)
                obj["entity_name"] = q_entity or _extract_entity_name({"title": market_title})

            elif raw:
                entity = _extract_entity_name(raw)
                if not entity:
                    entity = _extract_entity_name({"title": market_title})
                obj["entity_name"] = entity

            else:
                obj["entity_name"] = _extract_entity_name({"title": market_title})

        # ── Signal publish tier (A/B/C) ──
        obj["publish_tier"] = _SIGNAL_PUBLISH_TIER.get(obj.get("type", ""), "C")

        # ── B1/B2: Attach factual news context from Polymarket description ──
        # raw = the original event dict (if accessible via obj["raw_data"])
        _raw_ev = obj.get("raw_data") or {}
        _news_ctx = _extract_news_context(_raw_ev)
        if _news_ctx:
            obj["news_context"] = _news_ctx
        _article_heads = _extract_article_headlines(_raw_ev)
        if _article_heads:
            obj["article_headlines"] = _article_heads

        obj["score"] = _compute_score(obj)
        news_events.append(obj)

    # ── 1. BREAKING ────────────────────────────────────────────────────────
    for ev in featured:
        if _should_skip_settled(ev) or _is_expired(ev) or _is_spammy_market(ev):
            continue
        cat   = _get_event_category(ev)
        price = _event_main_price(ev)
        vol24 = _event_volume24(ev)
        # Probability gate: sadece gerçek belirsizlik içeren marketler
        if not (PROB_GATE_LO <= price <= PROB_GATE_HI):
            continue
        # Minimum hacim: düşük hacimli marketler haber değeri taşımaz
        # Tiered volume gate: ensure we only report on significant events based on category
        # Determine the volume threshold based on Tiered Strategy
        cat_labels = [c.get("label", "").lower() for c in (ev.get("categories", []) or [])]
        is_t1 = any(l in cfg.TIER_1_CATEGORIES for l in cat_labels)
        is_t2 = any(l in cfg.TIER_2_CATEGORIES for l in cat_labels)
        is_t3 = any(l in cfg.TIER_3_CATEGORIES for l in cat_labels)
        
        if is_t1:
            threshold = cfg.MIN_VOLUME_TIER_1
        elif is_t2:
            threshold = cfg.MIN_VOLUME_TIER_2
        elif is_t3:
            threshold = cfg.MIN_VOLUME_TIER_3
        else:
            threshold = cfg.MIN_VOLUME_24H # default fallback

        # Topic relevance discount: globally relevant subjects clear a lower bar
        if _is_relevant_topic(ev):
            threshold = int(threshold * cfg.TOPIC_VOLUME_DISCOUNT)

        # Sub-market aware: use best market's own ID for deduplication
        markets = ev.get("markets") or []
        best_m = max(markets, key=lambda m: float(m.get("volume24hr") or 0), default=None) if markets else None
        sub_id = str(best_m.get("id") or best_m.get("conditionId") or ev.get("id", "")) if best_m else str(ev.get("id", ""))

        if vol24 < threshold:
            # Check if it was already posted (we update it regardless of threshold if it moves a lot)
            prev_state_for_sub_id = previous_state.get(sub_id, {})
            if not (sub_id in previous_state and abs(price - float(prev_state_for_sub_id.get("last_posted_prob", -1))) > 0.15):
                continue
        
        sub_question = (best_m.get("question") or "") if best_m else ""
        _brk_oc_names, _brk_oc_prices = _extract_outcome_ladder(ev)
        _brk_sig = {
            "type":       "BREAKING",
            "priority":   1,
            "category":   cat["label"],
            "cat_emoji":  cat["emoji"],
            "market":     ev.get("title") or ev.get("question", ""),
            "sub_market": sub_question,
            "url":        _get_event_url(ev),
            "curr_price": price,
            "volume24h":  vol24,
            "featured":   True,
            "id":         sub_id,
            "raw_data":   ev,
            "leading_outcome": _event_leading_outcome(ev),
            "outcomes":   _brk_oc_names,
            "prices":     _brk_oc_prices,
            "outcome_count": len(_brk_oc_names) if _brk_oc_names else None,
        }
        _nc = _extract_news_context(ev)
        if _nc: _brk_sig["news_context"] = _nc
        _ah = _extract_article_headlines(ev)
        if _ah: _brk_sig["article_headlines"] = _ah
        _add(_brk_sig)

    # ── 3. NEW_LISTING ─────────────────────────────────────────────────
    for ev in new_events:
        if not _is_recently_created(ev, hours=48):
            continue
        if _should_skip_settled(ev) or _is_expired(ev) or _is_spammy_market(ev):
            continue

        vol24 = _event_volume24(ev)
        cat   = _get_event_category(ev)
        # Tiered volume gate: hot categories (politics, crypto, etc.) use lower threshold
        cat_slug = cat.get("slug", "").lower()
        vol_threshold = MIN_VOLUME_HOT_NEW_LISTING if cat_slug in HOT_TOPIC_CATEGORIES else MIN_VOLUME_NEW_LISTING
        # Topic relevance discount
        if _is_relevant_topic(ev):
            vol_threshold = int(vol_threshold * TOPIC_VOLUME_DISCOUNT)
        if vol24 < vol_threshold:
            continue

        # EF-3: Esports NEW_LISTING volume gate
        # Run log: CS:GO MIBR vs EYEBALLERS ilk tweet oldu — $50k altı esports new listing skip
        _nl_title = (ev.get("title") or ev.get("question") or "").lower()
        if cat_slug == "sports" and any(kw in _nl_title for kw in cfg.ESPORTS_KEYWORDS):
            if vol24 < cfg.ESPORTS_NEW_LISTING_MIN_VOL:
                _log.debug(f"[EF-3] Esports NEW_LISTING skip (vol ${vol24:,.0f} < ${cfg.ESPORTS_NEW_LISTING_MIN_VOL:,}): {ev.get('title','')[:60]}")
                continue
        e_id  = str(ev.get("id", ""))
        price = _event_main_price(ev)
        # Probability gate
        if not (PROB_GATE_LO <= price <= PROB_GATE_HI):
            continue
        _nl_oc_names, _nl_oc_prices = _extract_outcome_ladder(ev)
        _nl_sig = {
            "type":       "NEW_LISTING",
            "priority":   3,
            "category":   cat["label"],
            "cat_emoji":  cat["emoji"],
            "market":     ev.get("title") or ev.get("question", ""),
            "url":        _get_event_url(ev),
            "curr_price": price,
            "volume24h":  _event_volume24(ev),
            "id":         e_id,
            "raw_data":   ev,
            "leading_outcome": _event_leading_outcome(ev),
            "outcomes":   _nl_oc_names,
            "prices":     _nl_oc_prices,
            "outcome_count": len(_nl_oc_names) if _nl_oc_names else None,
        }
        _nc = _extract_news_context(ev)
        if _nc: _nl_sig["news_context"] = _nc
        _ah = _extract_article_headlines(ev)
        if _ah: _nl_sig["article_headlines"] = _ah
        _add(_nl_sig)

    # ── 4. EXPIRING_SOON ───────────────────────────────────────────────
    for ev in expiring_events:
        if _is_spammy_market(ev):
            continue
        h = _hours_until_end(ev)
        if h is None:
            continue
        if not (EXPIRING_SOON_MIN_H <= h <= EXPIRING_SOON_MAX_H):
            continue
        price = _event_main_price(ev)
        if not (EXPIRING_UNCERTAIN_LO <= price <= EXPIRING_UNCERTAIN_HI):
            continue  # zaten belirsiz değil
        cat  = _get_event_category(ev)
        e_id = str(ev.get("id", ""))
        _exp_oc_names, _exp_oc_prices = _extract_outcome_ladder(ev)
        _exp_sig = {
            "type":        "EXPIRING_SOON",
            "priority":    4,
            "category":    cat["label"],
            "cat_emoji":   cat["emoji"],
            "market":      ev.get("title") or ev.get("question", ""),
            "url":         _get_event_url(ev),
            "curr_price":  price,
            "hours_left":  round(h, 1),
            "volume24h":   _event_volume24(ev),
            "id":          e_id,
            "raw_data":    ev,
            "leading_outcome": _event_leading_outcome(ev),
            "outcomes":    _exp_oc_names,
            "prices":      _exp_oc_prices,
            "outcome_count": len(_exp_oc_names) if _exp_oc_names else None,
        }
        _nc = _extract_news_context(ev)
        if _nc: _exp_sig["news_context"] = _nc
        _ah = _extract_article_headlines(ev)
        if _ah: _exp_sig["article_headlines"] = _ah
        _add(_exp_sig)

    # ── 4b. RESOLUTION — FIX-2: Son kapanan marketler ─────────────────────
    # Market çözüme kavuştuğu an prediction feed'inin en güçlü anlatı momentidir.
    # fetch_resolved_events() ile son 6 saatte kapanan marketler alınır.
    # make_event_id: {raw_id}_RESOLUTION — market yalnızca bir kez çözümlenir.
    for ev in (resolved_events or []):
        e_id = str(ev.get("id", ""))
        if not e_id:
            continue
        title = ev.get("title") or ev.get("question") or ""
        if not title:
            continue
        cat  = _get_event_category(ev)
        vol  = _event_volume24(ev)
        # Düşük hacimli çözümlenen marketleri filtrele — sadece topluluk davranışı olan
        if vol < cfg.MIN_VOLUME_NEW_LISTING:
            continue
        # Kazanan outcome'u belirle
        markets = ev.get("markets") or []
        winning_outcome = None
        winning_price   = 0.0
        for m in markets:
            if m.get("closed") or m.get("resolved"):
                prices = _parse_prices(m)
                # Çözümlenen market: kazanan taraf 1.0'a (veya 0.0'a) yakın
                if prices:
                    if prices[0] >= 0.95:
                        winning_outcome = (m.get("outcomes") or ["Yes"])[0]
                        winning_price   = prices[0]
                        break
                    elif prices[0] <= 0.05 and len(prices) > 1:
                        winning_outcome = (m.get("outcomes") or ["No"])[1] if len((m.get("outcomes") or [])) > 1 else "No"
                        winning_price   = 1.0 - prices[0]
                        break
        # Sub-market yoksa event seviyesinde kontrol
        if not winning_outcome:
            ev_prices = _parse_prices(ev)
            if ev_prices:
                if ev_prices[0] >= 0.95:
                    winning_outcome = (ev.get("outcomes") or ["Yes"])[0]
                    winning_price   = ev_prices[0]
                elif ev_prices[0] <= 0.05:
                    winning_outcome = (ev.get("outcomes") or ["No", "No"])[1] if len(ev.get("outcomes") or []) > 1 else "No"
                    winning_price   = 1.0 - ev_prices[0]
        _res_sig = {
            "type":             "RESOLUTION",
            "priority":         1,   # Tier A — Her zaman yayınla
            "category":         cat["label"],
            "cat_emoji":        cat["emoji"],
            "market":           title,
            "url":              _get_event_url(ev),
            "curr_price":       winning_price,
            "winning_outcome":  winning_outcome,
            "volume24h":        vol,
            "id":               e_id,
            "raw_data":         ev,
            "leading_outcome":  winning_outcome,
        }
        _nc = _extract_news_context(ev)
        if _nc: _res_sig["news_context"] = _nc
        _ah = _extract_article_headlines(ev)
        if _ah: _res_sig["article_headlines"] = _ah
        _add(_res_sig)
        bot_logger.debug(f"[RESOLUTION] '{title[:60]}' → {winning_outcome or 'unknown'} ({winning_price:.0%})")

    # ── 5. Category events — state-based signals ───────────────────────
    # Başlık 7: First-seen market tracking — daha önce hiç görülmemiş market → anında NEW_LISTING
    _SEEN_KEY = "_seen_market_ids_"
    _prev_seen_ids = set(previous_state.get(_SEEN_KEY) or [])
    _new_seen_ids  = set()

    # Deduplicate across categories
    seen_cat_ids = set()
    unique_cat   = []
    for slug, events in category_events.items():
        for ev in events:
            if _should_skip_settled(ev) or _is_expired(ev) or _is_spammy_market(ev):
                continue

            # Require at least some volume for routine updates
            if _event_volume24(ev) < MIN_VOLUME_PULSE:
                continue

            eid = str(ev.get("id", ""))
            if eid not in seen_cat_ids:
                seen_cat_ids.add(eid)
                unique_cat.append((slug, ev))

            # Başlık 7: ilk kez görülen market → anında NEW_LISTING sinyali
            if eid and eid not in _prev_seen_ids and eid not in _new_seen_ids:
                _new_seen_ids.add(eid)
                cat_for_new = _get_event_category(ev)
                price_for_new = _event_main_price(ev)
                vol_for_new   = _event_volume24(ev)
                # EF-3: first-seen esports NEW_LISTING için de volume gate
                _fs_cat_slug = cat_for_new.get("slug", "")
                _fs_title    = (ev.get("title") or ev.get("question") or "").lower()
                if (_fs_cat_slug == "sports"
                        and any(kw in _fs_title for kw in cfg.ESPORTS_KEYWORDS)
                        and vol_for_new < cfg.ESPORTS_NEW_LISTING_MIN_VOL):
                    _log.debug(f"[EF-3] First-seen esports NEW_LISTING skip (vol ${vol_for_new:,.0f}): {ev.get('title','')[:60]}")
                    continue
                # Sadece geçerli fiyat aralığı ve minimum hacim
                if (PROB_GATE_LO <= price_for_new <= PROB_GATE_HI
                        and not _is_spammy_market(ev)):
                    cat_slug = cat_for_new.get("slug", "")
                    # Popüler kategorilerde yüksek öncelik, diğerlerinde normal
                    new_priority = 2 if cat_slug in TIER_1_CATEGORIES else 4
                    _fs_oc_names, _fs_oc_prices = _extract_outcome_ladder(ev)
                    _add({
                        "type":        "NEW_LISTING",
                        "priority":    new_priority,
                        "category":    cat_for_new["label"],
                        "cat_emoji":   cat_for_new["emoji"],
                        "market":      _clean_market_title(ev.get("title") or ev.get("question", "")),
                        "url":         _get_event_url(ev),
                        "curr_price":  price_for_new,
                        "volume24h":   vol_for_new,
                        "id":          eid,
                        "raw_data":    ev,
                        "leading_outcome": _event_leading_outcome(ev),
                        "outcomes":    _fs_oc_names,
                        "prices":      _fs_oc_prices,
                        "outcome_count": len(_fs_oc_names) if _fs_oc_names else None,
                        "first_seen":  True,
                    })

    pulse_pool   = []   # MARKET_PULSE candidates

    for slug, ev in unique_cat:
        e_id   = str(ev.get("id", ""))
        cat    = _get_event_category(ev)
        url    = _get_event_url(ev)
        title  = _clean_market_title(ev.get("title") or ev.get("question", ""))
        price  = _event_main_price(ev)
        vol24  = _event_volume24(ev)
        vol_t  = _event_total_volume(ev)

        # Safe defaults — overridden below if prev state exists.
        # Prevents UnboundLocalError when `if not prev: continue` fires
        # before the real assignments at prev_price/prev_vol24/prev_vol_t.
        prev_price = price
        prev_vol24 = vol24
        prev_vol_t = vol_t

        prev       = previous_state.get(e_id, {})
        # Preserving history: carry over last_posted_ts and other tracking keys
        new_state[e_id] = {**prev, "price": price, "vol24": vol24, "vol_t": vol_t, "ts": time.time()}

        _oc_names, _oc_prices = _extract_outcome_ladder(ev)
        base_obj = {
            "category":      cat["label"],
            "cat_emoji":     cat["emoji"],
            "market":        title,
            "url":           url,
            "id":            e_id,
            "raw_data":      ev,
            "leading_outcome": _event_leading_outcome(ev),
            # Full sorted ladder — prevents editorial engine from falling back to "Yes"/"No"
            "outcomes":      _oc_names,
            "prices":        _oc_prices,
            "outcome_count": len(_oc_names) if _oc_names else None,
        }

        # ── Multi-Outcome data-binding fix (CANDIDATE_RACE, QUANTITATIVE, PRICE_TARGET) ─
        # For all markets with multiple choices/brackets, price/change/outcome MUST
        # all come from the same specific sub-market.
        _archetype_for_binding = _detect_archetype(ev)
        if _archetype_for_binding in ("CANDIDATE_RACE", "RANKING", "QUANTITATIVE", "PRICE_TARGET"):
            # Build sub-market previous-price lookup from state
            _prev_sub = {}
            for _m in (ev.get("markets") or []):
                _sid = str(_m.get("id") or _m.get("conditionId") or "")
                if _sid and _sid in previous_state:
                    _prev_sub[_sid] = float(previous_state[_sid].get("price", 0))
            
            # _event_biggest_mover returns the specific bracket (e.g. "$1B - $2.5B")
            _bm_name, _bm_curr, _bm_prev, _bm_delta = _event_biggest_mover(ev, _prev_sub)
            if _bm_name:
                base_obj["leading_outcome"] = _bm_name
                price     = _bm_curr          # override: use this specific bracket's price
                prev_price = _bm_prev         # override: same bracket's prev price
                raw_change = _bm_delta        # override: same bracket's delta
                bot_logger.debug(
                    f"[Binding] '{title[:50]}' bound to outcome '{_bm_name}' "
                    f"curr={_bm_curr:.2f} prev={_bm_prev:.2f} Δ={_bm_delta:+.3f}"
                )
                
                # Opponent spread extraction (Makas)
                _ru_name, _ru_spread = _extract_opponent_spread(ev, _bm_name)
                if _ru_name and _ru_spread >= 0.0:
                    base_obj["runner_up_name"] = _ru_name
                    base_obj["runner_up_spread"] = _ru_spread
                    bot_logger.debug(f"[Spread] Runner-up: {_ru_name} (Spread: {round(_ru_spread*100)}pp)")

        if not prev:
            # Final Calibration: Filter out 'dead data' (<5% or >95%) for pulse/digest noise reduction
            if 0.05 <= price <= 0.95:
                _pulse_nc = _extract_news_context(ev)
                _pulse_entry = {**base_obj,
                    "type": "MARKET_PULSE", "priority": 8,
                    "curr_price": price, "volume24h": vol24}
                if _pulse_nc:
                    _pulse_entry["news_context"] = _pulse_nc
                pulse_pool.append((vol24, _pulse_entry))
            continue

        if _should_skip_settled(ev):
            continue

        prev_price = float(prev.get("price", price))
        prev_vol24 = float(prev.get("vol24", vol24))
        prev_vol_t = float(prev.get("vol_t", vol_t))

        # Layer 1 Coordination: Dynamic cooldown based on category and volume
        # Tier 1 / High Vol (>$500k) = 1h, General = 6h
        cat_slug = ev.get("category", "general").lower()
        is_tier_1 = cat_slug in cfg.TIER_1_CATEGORIES
        is_high_vol = vol24 >= 500_000
        cooldown_h = 1.0 if (is_tier_1 or is_high_vol) else 6.0

        last_posted = float(prev.get("last_posted_ts", 0))
        hours_since_post = (time.time() - last_posted) / 3600
        raw_change = price - prev_price
        is_big_move = abs(raw_change) >= 0.15

        # If already posted within cooldown and move is not massive, we suppress further ACTIVE signals
        signal_stop = (last_posted > 0 and hours_since_post < cooldown_h and not is_big_move)

        def _add_guarded(ev_obj):
            if signal_stop:
                # Suppress signal generation at Layer 1
                return
            _add(ev_obj)

        # LIVE_SPORTS_SHOCK — Canlı spor maçı %15+ fiyat değişimi (Tier A, P1)
        # Başlık 1: endDate 0-3 saat içindeyse market canlı sayılır
        if slug == "sports" and abs(raw_change) >= cfg.LIVE_SPORTS_SHOCK_THRESHOLD:
            hours_left = _hours_until_end(ev)
            if hours_left is not None and 0 <= hours_left <= cfg.LIVE_SPORTS_WINDOW_H:
                _add({**base_obj,
                    "type":       "LIVE_SPORTS_SHOCK",
                    "priority":   1,
                    "change":     raw_change,
                    "old_price":  prev_price,
                    "new_price":  price,
                    "volume24h":  vol24,
                    "is_live":    True,
                    "hours_left": round(hours_left, 2),
                })
                continue  # LIVE_SPORTS_SHOCK verildi, diğer detektörleri atla

        # MARKET_SHOCK — 5%+
        if abs(raw_change) >= SHOCK_THRESHOLD:
            _add_guarded({**base_obj,
                "type":      "MARKET_SHOCK",
                "priority":  2,
                "change":    raw_change,
                "old_price": prev_price,
                "new_price": price,
                "volume24h": vol24,
            })
            if not signal_stop: continue # Skip other detectors if shock added

        # THRESHOLD_CROSS — %50 sınırı geçildi
        crossed_50 = (prev_price < THRESHOLD_CROSS_P <= price) or \
                     (prev_price > THRESHOLD_CROSS_P >= price)
        if crossed_50 and abs(raw_change) >= 0.01:
            direction = "above" if price >= THRESHOLD_CROSS_P else "below"
            _add_guarded({**base_obj,
                "type":       "THRESHOLD_CROSS",
                "priority":   3,
                "direction":  direction,
                "old_price":  prev_price,
                "new_price":  price,
                "volume24h":  vol24,
            })
            if not signal_stop: continue

        # WHALE_ALERT — yüksek hacimli markette CLOB'dan büyük bireysel trade tespiti
        # Koşul: vol24 >= $100k VE son 20 tradede min_usd+ tek pozisyon
        if vol24 >= 100_000:
            _markets = ev.get("markets") or []
            _cid = None
            if _markets:
                _best = max(_markets, key=lambda m: float(m.get("volume") or 0), default=None)
                if _best:
                    _cid = str(_best.get("conditionId") or _best.get("id") or "")
            if not _cid:
                _cid = str(ev.get("conditionId") or ev.get("id") or e_id)
            if _cid:
                whale = verify_whale_trade(_cid, min_usd=WHALE_TRADE_MIN)
                if whale:
                    # Falcon API: enrich with trader credibility (non-blocking, fast timeout)
                    _cred: dict = {}
                    _whale_wallet = whale.get("user", "")
                    if _ANALYTICS_AVAILABLE and _af and _whale_wallet:
                        try:
                            _cred = _af.whale_credibility(_whale_wallet) or {}
                        except Exception:
                            pass
                    _add({**base_obj,
                        "type":               "WHALE_ALERT",
                        "priority":           1,
                        "curr_price":         price,
                        "volume24h":          vol24,
                        "whale_amount":       whale["amount"],
                        "whale_outcome":      whale.get("outcome", ""),
                        "whale_side":         whale.get("side", ""),
                        "whale_ts":           whale.get("timestamp", ""),
                        "whale_wallet":       _whale_wallet,
                        "whale_smart_money":  _cred.get("is_smart_money", False),
                        "whale_roi_pct":      _cred.get("roi_pct", ""),
                        "whale_winrate_pct":  _cred.get("winrate_pct", ""),
                        "whale_pnl_str":      _cred.get("pnl_str", ""),
                    })

        # VOLUME_SURGE — prev_vol24 > 0 ve 3x+ artış
        if prev_vol24 > 0 and vol24 >= prev_vol24 * VOLUME_SURGE_RATIO and vol24 >= 50_000:
            _add_guarded({**base_obj,
                "type":        "VOLUME_SURGE",
                "priority":    5,
                "curr_price":  price,
                "volume24h":   vol24,
                "prev_vol24":  prev_vol24,
                "surge_ratio": round(vol24 / prev_vol24, 1),
            })
            if not signal_stop: continue

        # MOMENTUM_SHIFT — same-direction movement over multiple cycles
        prev_history = prev.get("price_history", [])
        if len(prev_history) >= MOMENTUM_MIN_CYCLES - 1:
            directions = []
            prices_seq = prev_history + [price]
            for i in range(1, len(prices_seq)):
                diff = prices_seq[i] - prices_seq[i - 1]
                if diff > 0.005:
                    directions.append(1)
                elif diff < -0.005:
                    directions.append(-1)
                else:
                    directions.append(0)
            recent_dirs = directions[-(MOMENTUM_MIN_CYCLES - 1):]
            if recent_dirs and all(d == recent_dirs[0] for d in recent_dirs) and recent_dirs[0] != 0:
                cumul = abs(price - prev_history[-(MOMENTUM_MIN_CYCLES - 1)])
                if cumul >= MOMENTUM_MIN_CUMUL:
                    direction_label = "upward" if recent_dirs[0] > 0 else "downward"
                    _add_guarded({**base_obj,
                        "type":        "MOMENTUM_SHIFT",
                        "priority":    3,
                        "direction":   direction_label,
                        "cumulative_change": round(cumul, 4),
                        "consecutive_moves": len(recent_dirs),
                        "old_price":   prev_history[-(MOMENTUM_MIN_CYCLES - 1)],
                        "new_price":   price,
                        "curr_price":  price,
                        "volume24h":   vol24,
                    })

        # Update price history in new_state
        history = prev.get("price_history", [])
        history.append(price)
        history = history[-10:]  # keep last 10 cycles
        new_state[e_id]["price_history"] = history

        # PULSE pool: Filter out 'dead data' (<5% or >95%) for pulse/digest noise reduction
        if 0.05 <= price <= 0.95:
            _pulse_nc2 = _extract_news_context(ev)
            _pulse_entry2 = {**base_obj,
                "type": "MARKET_PULSE", "priority": 8,
                "curr_price": price, "volume24h": vol24}
            if _pulse_nc2:
                _pulse_entry2["news_context"] = _pulse_nc2
            pulse_pool.append((vol24, _pulse_entry2))

    # ── 6. MARKET_PULSE pool (routed through _add for full enrichment) ──
    pulse_pool.sort(key=lambda x: x[0], reverse=True)
    added_cat_pulse = set()
    pulse_count     = 0
    for vol24, pev in pulse_pool:
        # PULSE now repeatable (Main.py handles variety & cooldown)
        cat_lbl = pev["category"]
        if cat_lbl not in added_cat_pulse or pulse_count < 30:
            before = len(news_events)
            _add(pev)
            # Fix 2: Kategori slotunu sadece _add() gerçekten event eklediyse tüket.
            # _add() seen_ids çakışması nedeniyle erken dönerse, aynı kategoriden
            # bir sonraki (daha düşük hacimli) market deneme hakkı kazanır.
            if len(news_events) > before:
                added_cat_pulse.add(cat_lbl)
                pulse_count += 1

    # ── 7. MULTI_MARKET_CORRELATION — same category, same direction ──
    cat_moves = {}  # category -> [(event_obj, direction)]
    for ev_obj in news_events:
        if ev_obj["type"] in ("MARKET_SHOCK", "THRESHOLD_CROSS", "MOMENTUM_SHIFT"):
            cat_label = ev_obj.get("category", "General")
            chg = float(ev_obj.get("change", 0) or ev_obj.get("cumulative_change", 0) or 0)
            direction = 1 if chg > 0 else -1
            cat_moves.setdefault(cat_label, []).append((ev_obj, direction))

    for cat_label, moves in cat_moves.items():
        if len(moves) < CORRELATION_MIN_EVENTS:
            continue
        up_count = sum(1 for _, d in moves if d > 0)
        down_count = sum(1 for _, d in moves if d < 0)
        dominant = max(up_count, down_count)
        if dominant >= CORRELATION_MIN_EVENTS:
            direction = "bullish" if up_count > down_count else "bearish"
            corr_markets = [m.get("market", "")[:40] for m, _ in moves[:3]]
            cat_emoji = moves[0][0].get("cat_emoji", "\U0001f4ca")
            avg_vol = sum(float(m.get("volume24h", 0)) for m, _ in moves) / len(moves)
            # NW velocity fix: use the largest individual move across correlated signals
            # Without this, change=0 → _velocity()=0 → NW score unfairly penalized
            max_change = max(
                abs(float(m.get("change", 0) or m.get("cumulative_change", 0) or 0))
                for m, _ in moves
            )
            _add({
                "type":              "MULTI_MARKET_CORRELATION",
                "priority":          3,
                "category":          cat_label,
                "cat_emoji":         cat_emoji,
                "market":            f"{cat_label} Sector Correlation: {dominant} markets moving {direction}",
                "url":               "",
                "correlated_markets": corr_markets,
                "direction":         direction,
                "event_count":       len(moves),
                "volume24h":         avg_vol,
                "curr_price":        0.5,
                "change":            max_change if up_count > down_count else -max_change,
                "max_change":        max_change,
                "id":                f"correlation_{cat_label.lower()}",
                "raw_data":          {"id": f"correlation_{cat_label.lower()}"},
            })

    # ── 8. CATEGORY_ROUNDUP — dönen fallback ──────────────────────────
    # Mutlak garantör: Eğer hiç haber yoksa cooldown'u zorla del.
    force_roundup = (not news_events)
    best_cat = _pick_roundup_category(category_events, force=force_roundup)
    if best_cat:
        events_for_cat = category_events.get(best_cat["slug"], [])
        roundup = _build_category_roundup(best_cat, events_for_cat)
        if roundup:
            _add(roundup)
            # Roundup state'ini hemen güncelle (bu kategoriyi başarıyla listeye ekledik)
            rs = _load_roundup_state()
            now = time.time()
            rs[best_cat["slug"]] = now
            rs["_GLOBAL_"] = now
            _save_roundup_state(rs)

    # State kaydet — Başlık 7: first-seen ID'lerini de kaydet
    updated_seen = list(_prev_seen_ids | _new_seen_ids)
    if len(updated_seen) > 100_000:
        updated_seen = updated_seen[-100_000:]  # boyut sınırı
    final_state = {**previous_state, **new_state}
    final_state[_SEEN_KEY] = updated_seen
    _save_state(final_state)

    all_types = [
        "RESOLUTION", "LIVE_SPORTS_SHOCK", "WHALE_ALERT",
        "BREAKING", "MARKET_SHOCK", "THRESHOLD_CROSS", "VOLUME_SURGE",
        "MOMENTUM_SHIFT", "MULTI_MARKET_CORRELATION",
        "NEW_LISTING", "EXPIRING_SOON",
        "MARKET_PULSE", "CATEGORY_ROUNDUP",
    ]
    bot_logger.info(
        f"Signals: "
        + " | ".join(
            f"{t}={sum(1 for e in news_events if e['type']==t)}"
            for t in all_types
            if sum(1 for e in news_events if e["type"] == t) > 0
        )
    )
    if _domain_dropped > 0:
        bot_logger.info("[DomainNarrowing] fetcher_signals_dropped=%s", _domain_dropped)
    try:
        if getattr(cfg, "DEBUG_PUBLISH_FLOW", False):
            from publish_debug_visibility import log_publish_debug

            log_publish_debug(
                {
                    "stage": "market_fetch",
                    "event_id": None,
                    "domain_narrowing_dropped_in_fetcher": int(_domain_dropped),
                    "signals_after_domain": len(news_events),
                }
            )
    except Exception:
        pass
    return news_events


# ─────────────────────────────────────────────────────────────
# MAIN ENTRY POINT
# ─────────────────────────────────────────────────────────────

def fetch_polymarket_intelligence() -> list:
    bot_logger.info("Polling Polymarket Events API (parallel)...")

    is_weekend = cfg.now().weekday() in (5, 6)
    SPORTS_WEEKEND_LIMIT = 15

    results: dict = {}

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {}
        futures[pool.submit(fetch_featured_events, 20)] = "featured"
        futures[pool.submit(fetch_new_events, 20)] = "new"
        futures[pool.submit(fetch_expiring_events, 30)] = "expiring"

        for cat in TRACKED_CATEGORIES:
            slug = cat["slug"]
            lim = SPORTS_WEEKEND_LIMIT if (slug == "sports" and is_weekend) else EVENTS_PER_CATEGORY
            futures[pool.submit(fetch_category_events, slug, lim)] = f"cat_{slug}"
            # Başlık 2: her kategori için ek startDate fetch (yeni listeler)
            futures[pool.submit(fetch_category_events_recent, slug, 10)] = f"cat_recent_{slug}"

        for future in as_completed(futures):
            key = futures[future]
            try:
                results[key] = future.result()
            except Exception as e:
                bot_logger.error(f"Parallel fetch error ({key}): {e}")
                results[key] = []

    featured = results.get("featured", [])
    new_evs  = results.get("new", [])
    expiring = results.get("expiring", [])

    cat_events: dict = {}
    for cat in TRACKED_CATEGORIES:
        slug = cat["slug"]
        vol_events    = results.get(f"cat_{slug}", [])
        recent_events = results.get(f"cat_recent_{slug}", [])
        # Başlık 2: volume + startDate merge, dedup by event id
        merged = {str(e.get("id", "")): e for e in vol_events}
        for e in recent_events:
            eid = str(e.get("id", ""))
            if eid and eid not in merged:
                merged[eid] = e
        cat_events[slug] = list(merged.values())

    total_cat = sum(len(v) for v in cat_events.values())
    weekend_tag = " [WEEKEND SPORTS BOOST]" if is_weekend else ""

    # FIX-2: Son 6 saatte kapanan marketleri çek → RESOLUTION sinyali
    try:
        resolved = fetch_resolved_events(limit=20, max_age_hours=6)
    except Exception as _re:
        bot_logger.warning(f"fetch_resolved_events error (non-critical): {_re}")
        resolved = []

    bot_logger.info(
        f"  fetched: featured={len(featured)} new={len(new_evs)} "
        f"expiring={len(expiring)} resolved={len(resolved)} category={total_cat}{weekend_tag}"
    )

    return analyze_events(featured, new_evs, expiring, cat_events, resolved_events=resolved)


if __name__ == "__main__":
    signals = fetch_polymarket_intelligence()
    print(f"\nFound {len(signals)} signals:\n")
    for s in sorted(signals, key=lambda x: x["priority"]):
        emoji = s.get("cat_emoji", "📊")
        print(f"  P{s['priority']} [{s['type']:16}] {emoji} {s.get('category',''):14} | {s.get('market','')[:70]}")
