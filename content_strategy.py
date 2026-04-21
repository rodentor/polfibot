"""
content_strategy.py — Editorial Content Strategy Engine

Implements time-of-day category rotation, structural variation, and lateral
discovery chaining for polfiBOT's social posts.

Strategy flow (per publish cycle):
  1. select_strategy(event, all_events) → StrategyContext
  2. StrategyContext is merged into editorial_context before AI polish
  3. build_strategy_directive(ctx) → text block injected into AI prompt
  4. After publish, record_strategy_used(ctx) to update rotation state

Category definitions (inspired by AIXBT prompt methodology):
  QUICK_PULSE        morning    Surface surprising signals, open questions
  SENTIMENT_NARRATIVE midday    Bull vs bear framing, narrative tension
  PATTERN_DISCOVERY  afternoon  Anomalies, divergences, sentiment-price gaps
  CAPITAL_FLOW       evening    Volume, position size, capital concentration
  LATERAL_DISCOVERY  night      Adjacent narratives, wider-frame context
"""

from __future__ import annotations
import json
import os
import re
import random
import datetime
from dataclasses import dataclass, asdict, field
from enum import Enum
from typing import Optional

import config as cfg
from editorial_contracts import json_safe
from editorial_event_routing import is_event_risk_candidate, routing_log_fields
from logger_config import bot_logger

# ── State file ────────────────────────────────────────────────────
STRATEGY_STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "strategy_state.json"
)

# ─────────────────────────────────────────────────────────────────
# Content categories
# ─────────────────────────────────────────────────────────────────

class ContentCategory(str, Enum):
    QUICK_PULSE         = "quick_pulse"
    SENTIMENT_NARRATIVE = "sentiment_narrative"
    PATTERN_DISCOVERY   = "pattern_discovery"
    CAPITAL_FLOW        = "capital_flow"
    LATERAL_DISCOVERY   = "lateral_discovery"


class OutputStructure(str, Enum):
    SINGLE_SENTENCE = "single_sentence"   # Everything in one tight line
    STAT_LED        = "stat_led"          # Open with the biggest number
    QUESTION_END    = "question_end"      # Close with an open question
    DECLARATIVE     = "declarative"       # Plain declarative, no flourish
    CONTEXT_NOTE    = "context_note"      # S1 = data; S2 = wider context
    EVENT_LED       = "event_led"         # Lead with real-world stake / risk (global routing)


# ─────────────────────────────────────────────────────────────────
# D1 — Signal natural category matrix
# ─────────────────────────────────────────────────────────────────
# Maps signal type → "natural" ContentCategory.
# select_strategy() biases toward this category for the given signal
# (still round-robin constrained — if the natural category ran last
# in this slot, fallback to time-slot priority list as normal).

_SIGNAL_NATURAL_CATEGORY: dict[str, ContentCategory] = {
    "WHALE_ALERT":              ContentCategory.CAPITAL_FLOW,
    "LIVE_SPORTS_SHOCK":        ContentCategory.QUICK_PULSE,
    "MARKET_SHOCK":             ContentCategory.QUICK_PULSE,
    "THRESHOLD_CROSS":          ContentCategory.SENTIMENT_NARRATIVE,
    "BREAKING":                 ContentCategory.QUICK_PULSE,
    "VOLUME_SURGE":             ContentCategory.CAPITAL_FLOW,
    "MOMENTUM_SHIFT":           ContentCategory.PATTERN_DISCOVERY,
    "MULTI_MARKET_CORRELATION": ContentCategory.PATTERN_DISCOVERY,
    "NEW_LISTING":              ContentCategory.LATERAL_DISCOVERY,
    "EXPIRING_SOON":            ContentCategory.SENTIMENT_NARRATIVE,
    "MARKET_PULSE":             ContentCategory.CAPITAL_FLOW,
    "CATEGORY_ROUNDUP":         ContentCategory.LATERAL_DISCOVERY,
}

# D1 — Signal-aware broad/narrow mode override
# Narrow: high-data precision signals — every number counts, no framing noise
# Broad:  discovery/new signals — open framing reveals context AI may not have
_ALWAYS_NARROW_SIGNALS: frozenset[str] = frozenset({
    "WHALE_ALERT",
    "LIVE_SPORTS_SHOCK",
    "MARKET_SHOCK",
})
_ALWAYS_BROAD_SIGNALS: frozenset[str] = frozenset({
    "NEW_LISTING",
    "CATEGORY_ROUNDUP",
    "LATERAL_DISCOVERY",
})

# ─────────────────────────────────────────────────────────────────
# Time-of-day slot → category priority list
# ─────────────────────────────────────────────────────────────────

# Maps editorial_engine time brackets → ordered category candidates
# First item = primary, rest = fallbacks for round-robin avoidance
_SLOT_CATEGORIES: dict[str, list[ContentCategory]] = {
    "eu_morning":    [
        ContentCategory.QUICK_PULSE,
        ContentCategory.SENTIMENT_NARRATIVE,
        ContentCategory.PATTERN_DISCOVERY,
    ],
    "transatlantic": [
        ContentCategory.SENTIMENT_NARRATIVE,
        ContentCategory.PATTERN_DISCOVERY,
        ContentCategory.CAPITAL_FLOW,
    ],
    "us_evening": [
        ContentCategory.CAPITAL_FLOW,
        ContentCategory.LATERAL_DISCOVERY,
        ContentCategory.SENTIMENT_NARRATIVE,
    ],
    "global_night": [
        ContentCategory.LATERAL_DISCOVERY,
        ContentCategory.QUICK_PULSE,
        ContentCategory.CAPITAL_FLOW,
    ],
}

# ─────────────────────────────────────────────────────────────────
# Category specifications
# ─────────────────────────────────────────────────────────────────

@dataclass
class CategorySpec:
    category: ContentCategory
    directive: str
    structures: list[OutputStructure]
    broad_prompt: str         # Open-ended — surface unexpected patterns
    narrow_prompt: str        # Specific — constraints applied
    cluster_label: str        # Reader cluster this targets
    constraints: list[str] = field(default_factory=list)  # Filters active in narrow mode
    iterative_followup: str = ""   # Follow-up pivot question for lateral/deep chaining


_CATEGORY_SPECS: dict[ContentCategory, CategorySpec] = {
    ContentCategory.QUICK_PULSE: CategorySpec(
        category=ContentCategory.QUICK_PULSE,
        directive=(
            "CONTENT STRATEGY — QUICK PULSE: Surface the sharpest, most unexpected signal. "
            "Open with the single most surprising fact. Leave one question open for the reader. "
            "Do NOT explain everything — let the number speak and invite interpretation."
        ),
        structures=[
            OutputStructure.QUESTION_END,
            OutputStructure.STAT_LED,
            OutputStructure.SINGLE_SENTENCE,
        ],
        broad_prompt="What is the most surprising probability or volume signal in today's Polymarket data?",
        narrow_prompt=(
            "Which market shows the largest probability shift (≥10pp) relative to 24h volume? "
            "Focus on markets that opened above $50k today."
        ),
        cluster_label="traders",
        constraints=[
            "Probability shift ≥10pp in 24h — lower moves lack surprise value",
            "Minimum $50k 24h volume — thin markets have insufficient signal",
            "Prioritize markets where the move is against the prior trend direction",
        ],
        iterative_followup=(
            "The above shows the biggest surprise in today's data. "
            "Now zoom in: which single data point (probability, volume, or time remaining) "
            "is the weakest link in the current consensus? "
            "Reference only the surge_ratio and volume24h fields — do not invent context."
        ),
    ),

    ContentCategory.SENTIMENT_NARRATIVE: CategorySpec(
        category=ContentCategory.SENTIMENT_NARRATIVE,
        directive=(
            "CONTENT STRATEGY — SENTIMENT NARRATIVE: Frame this as a live narrative. "
            "Who is winning, who is losing? If the numbers show bull-vs-bear tension, make it explicit. "
            "Use the change DIRECTION as the story frame, not just the current level. "
            "Compare now vs. where the market was — the delta IS the news."
        ),
        structures=[
            OutputStructure.DECLARATIVE,
            OutputStructure.CONTEXT_NOTE,
            OutputStructure.QUESTION_END,
        ],
        broad_prompt="What is the dominant sentiment narrative across Polymarket categories today?",
        narrow_prompt=(
            "Which markets show a sentiment mismatch — high volume but probability near 50%, "
            "or low volume but a decisive move? Exclude markets with under $10k 24h volume."
        ),
        cluster_label="analysts",
        constraints=[
            "Exclude markets with under $10k 24h volume — thin consensus carries no narrative weight",
            "Sentiment mismatch = probability 45-55% with volume >$100k (undecided but active)",
            "High conviction = probability >70% AND volume >$50k (decisive community)",
        ],
        iterative_followup=(
            "With the above narrative in mind, frame the bull-vs-bear tension explicitly: "
            "who is winning by how many probability points, and does the volume confirm or contradict? "
            "Use only the change, curr_price, and volume24h fields — no invented macro context."
        ),
    ),

    ContentCategory.PATTERN_DISCOVERY: CategorySpec(
        category=ContentCategory.PATTERN_DISCOVERY,
        directive=(
            "CONTENT STRATEGY — PATTERN DISCOVERY: Lead with the anomaly. "
            "What is moving that should not be? What is NOT moving that should be? "
            "Connect volume and probability signals — are they telling the same story? "
            "If they diverge, the divergence IS the headline."
        ),
        structures=[
            OutputStructure.STAT_LED,
            OutputStructure.DECLARATIVE,
            OutputStructure.CONTEXT_NOTE,
        ],
        broad_prompt="What divergence or anomaly is most visible in today's Polymarket data?",
        narrow_prompt=(
            "Which markets have volume ≥3× their 7-day average but probability unchanged (±2pp)? "
            "Or probability moved ≥15pp on below-average volume? Minimum $25k 24h volume."
        ),
        cluster_label="builders",
        constraints=[
            "Volume divergence = surge_ratio ≥3× with probability change ≤2pp",
            "Reverse divergence = probability shift ≥15pp on below-average volume",
            "Minimum $25k 24h volume to qualify as a meaningful pattern",
        ],
        iterative_followup=(
            "Having identified the divergence, zoom in one level: "
            "is the volume-price gap narrowing or widening compared to prior cycle data? "
            "Reference the surge_ratio and cumulative_change fields if available — "
            "do not infer causality or assign a reason the data does not explicitly provide."
        ),
    ),

    ContentCategory.CAPITAL_FLOW: CategorySpec(
        category=ContentCategory.CAPITAL_FLOW,
        directive=(
            "CONTENT STRATEGY — CAPITAL FLOW: Make the money the protagonist. "
            "Lead with volume, position size, or multiplier. "
            "The dollar amount is S1 — context follows. "
            "Who is putting capital at risk, and why now? Let the numbers answer."
        ),
        structures=[
            OutputStructure.STAT_LED,
            OutputStructure.SINGLE_SENTENCE,
            OutputStructure.DECLARATIVE,
        ],
        broad_prompt="Where is capital concentrating on Polymarket right now?",
        narrow_prompt=(
            "Which markets have the highest 24h volume relative to total liquidity? "
            "Include only markets with >$100k total volume and >$20k 24h volume."
        ),
        cluster_label="VCs",
        constraints=[
            "Only markets with >$100k total volume AND >$20k 24h volume qualify",
            "Surge ratio 5x–9x: flag as significant capital concentration",
            "Surge ratio 10x+: flag as anomalous — include exact multiplier in output",
        ],
        iterative_followup=(
            "Capital is concentrating here. The follow-up for the reader: "
            "relative to this market's volume range, is this a new pattern or confirmation of momentum? "
            "Use only the surge_ratio and volume24h to support the framing — "
            "do not invent macro catalysts or news context."
        ),
    ),

    ContentCategory.LATERAL_DISCOVERY: CategorySpec(
        category=ContentCategory.LATERAL_DISCOVERY,
        directive=(
            "CONTENT STRATEGY — LATERAL DISCOVERY: Step back from the immediate signal. "
            "What broader trend does this market represent? "
            "Connect it to an adjacent narrative already visible in the data — "
            "but only use numbers already present. Widen the frame without inventing context."
        ),
        structures=[
            OutputStructure.CONTEXT_NOTE,
            OutputStructure.QUESTION_END,
            OutputStructure.DECLARATIVE,
        ],
        broad_prompt="What narrative revival or adjacent trend is emerging across Polymarket categories?",
        narrow_prompt=(
            "Which markets have recovered ≥20pp from a recent low, or are repricing "
            "a narrative that was dismissed last week? Focus on cross-category correlation."
        ),
        cluster_label="general",
        constraints=[
            "Adjacent narrative = markets that recovered ≥20pp from a recent low",
            "Cross-category signal = same topic cluster with correlated volume moves",
            "Only reference data fields present in the current event — no external citation",
        ],
        iterative_followup=(
            "This market is a thread to pull. Give the reader the thread — not the interpretation. "
            "What adjacent narrative does it belong to, and is it early or late stage? "
            "Use only the probability, volume24h, and hours_left fields to support the frame — "
            "the wider context is the reader's job."
        ),
    ),
}

# ─────────────────────────────────────────────────────────────────
# Output structure directives (injected into AI prompt)
# ─────────────────────────────────────────────────────────────────

_STRUCTURE_DIRECTIVES: dict[OutputStructure, str] = {
    OutputStructure.SINGLE_SENTENCE: (
        "OUTPUT STRUCTURE: Compress all key facts into exactly one tight sentence. "
        "No second sentence. No padding. Entity + number + context in one shot."
    ),
    OutputStructure.STAT_LED: (
        "OUTPUT STRUCTURE: Open with the most striking number (dollar amount, pp change, or multiplier). "
        "Entity and context follow the number — never before it."
    ),
    OutputStructure.QUESTION_END: (
        "OUTPUT STRUCTURE: End with a single punchy open question that the data raises. "
        "S1 = the fact. S2 = the question. Do NOT answer the question — leave it open."
    ),
    OutputStructure.DECLARATIVE: (
        "OUTPUT STRUCTURE: Clean declarative statement. No question. No exclamation. "
        "Number-led, active voice, direct subject-verb-object."
    ),
    OutputStructure.CONTEXT_NOTE: (
        "OUTPUT STRUCTURE: S1 = the core data point (number + entity + move). "
        "S2 = a brief context note that places the number in a wider frame "
        "using ONLY data already present — no invented context."
    ),
    OutputStructure.EVENT_LED: (
        "OUTPUT STRUCTURE: EVENT-LED. Lead with the real-world stake, timing, or outcome risk "
        "implied by the market — not activity, range, or 'settling' commentary. "
        "Numbers (probability, volume, pp) support the event; they must not dominate the opening."
    ),
}

# ─────────────────────────────────────────────────────────────────
# StrategyContext — output of select_strategy()
# ─────────────────────────────────────────────────────────────────

@dataclass
class StrategyContext:
    category: ContentCategory
    structure: OutputStructure
    time_slot: str
    prompt_mode: str          # "broad" | "narrow"
    cluster_label: str
    category_directive: str   # Injected into AI system prompt
    structure_directive: str  # Injected into AI system prompt
    lateral_pivot_market: Optional[str] = None  # For chaining lateral discovery
    active_question: str = ""                   # The selected broad/narrow prompt question
    constraints: list[str] = field(default_factory=list)  # Narrow mode data filters
    iterative_followup: str = ""               # Follow-up pivot question for chaining
    editorial_routing_mode: str = "stat_led"   # "event_led" | "stat_led" (global event/risk routing)
    event_risk_detected: bool = False
    routing_reason: str = ""


def build_strategy_directive(ctx: StrategyContext) -> str:
    """Builds the complete strategy text block for AI prompt injection."""
    parts = [
        f"═══ CONTENT STRATEGY [{ctx.category.value.upper()}] ═══",
        ctx.category_directive,
        "",
        ctx.structure_directive,
    ]
    if ctx.lateral_pivot_market:
        parts.append(
            f"\nLATERAL PIVOT: The previous post covered '{ctx.lateral_pivot_market}'. "
            f"If this market is thematically adjacent, draw a brief connection "
            f"using only the numbers already in the Draft — never invent the link."
        )
    parts.append(f"\nTarget reader: {ctx.cluster_label}")
    return "\n".join(parts)


# ─────────────────────────────────────────────────────────────────
# State persistence
# ─────────────────────────────────────────────────────────────────

def _load_strategy_state() -> dict:
    try:
        with open(STRATEGY_STATE_FILE, "r") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {
            "usage_counts": {c.value: 0 for c in ContentCategory},
            "last_category_per_slot": {},
            "last_structure": None,
            "lateral_pivot_market": None,
            "publish_count": 0,
        }


def _save_strategy_state(state: dict) -> None:
    try:
        tmp = STRATEGY_STATE_FILE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(state, fh, indent=2)
        os.replace(tmp, STRATEGY_STATE_FILE)
    except Exception as e:
        bot_logger.warning(f"[Strategy] State save failed: {e}")


# ─────────────────────────────────────────────────────────────────
# Category selection — round-robin within slot, usage-balanced
# ─────────────────────────────────────────────────────────────────

def _select_category(
    time_slot: str,
    state: dict,
    signal_type: str = "",
) -> ContentCategory:
    """
    Picks a category for the current time slot.

    Priority order:
      1. Periodic LATERAL_DISCOVERY injection (every 8 publishes)
      2. D1 Signal natural category — strong bias toward the signal's
         natural category, as long as it hasn't run last in this slot
         (round-robin still applies — avoids consecutive repeats)
      3. Time-slot priority list — ordered by canonical slot preference,
         filtered to avoid last-slot repeat, tie-broken by least global usage
    """
    publish_count = state.get("publish_count", 0)
    last_in_slot  = state.get("last_category_per_slot", {}).get(time_slot)

    # 1. Periodic lateral discovery injection
    if publish_count > 0 and publish_count % 8 == 0:
        return ContentCategory.LATERAL_DISCOVERY

    # 2. D1 — Signal natural category bias
    if signal_type:
        natural = _SIGNAL_NATURAL_CATEGORY.get(signal_type)
        if natural and natural.value != last_in_slot:
            return natural

    # 3. Time-slot ordered fallback with usage-count tie-breaking
    candidates   = _SLOT_CATEGORIES.get(time_slot, list(ContentCategory))
    usage_counts = state.get("usage_counts", {})

    preferred  = [c for c in candidates if c.value != last_in_slot]
    pool       = preferred if preferred else candidates
    pool_sorted = sorted(pool, key=lambda c: usage_counts.get(c.value, 0))
    return pool_sorted[0]


def _select_structure(category: ContentCategory, state: dict) -> OutputStructure:
    """
    Picks an output structure for this category.
    Avoids repeating the last structure used.
    """
    spec = _CATEGORY_SPECS[category]
    last = state.get("last_structure")
    candidates = [s for s in spec.structures if s.value != last]
    if not candidates:
        candidates = spec.structures
    return random.choice(candidates)


def _select_prompt_mode(state: dict, signal_type: str = "") -> str:
    """
    Alternates broad/narrow. Starts broad, then narrows on next publish.
    D1 — Signal-aware override:
      - _ALWAYS_NARROW_SIGNALS: precision-first, data-dense → always narrow
      - _ALWAYS_BROAD_SIGNALS:  discovery/new signals → always broad
    Falls back to publish_count parity for unlisted signals.
    """
    if signal_type in _ALWAYS_NARROW_SIGNALS:
        return "narrow"
    if signal_type in _ALWAYS_BROAD_SIGNALS:
        return "broad"
    count = state.get("publish_count", 0)
    return "narrow" if count % 2 == 1 else "broad"


# ─────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────

def select_strategy(
    event: dict,
    all_events: list | None = None,
    time_slot: str | None = None,
    signal_type: str | None = None,
) -> StrategyContext:
    """
    Selects a content strategy for the current publish cycle.

    Args:
        event:       The selected event about to be published
        all_events:  All candidate events this cycle (for lateral pivot detection)
        time_slot:   Override for testing; if None, auto-detected from UTC time
        signal_type: Event signal type (e.g. "WHALE_ALERT") for D1 biasing.
                     If None, auto-extracted from event["type"].

    Returns:
        StrategyContext with all directives ready for AI prompt injection
    """
    from editorial_engine import get_time_bracket

    if time_slot is None:
        time_slot = get_time_bracket()

    if signal_type is None:
        signal_type = event.get("type", "") or ""

    state = _load_strategy_state()

    # D1 — signal-aware category + prompt mode
    category    = _select_category(time_slot, state, signal_type=signal_type)
    structure   = _select_structure(category, state)
    prompt_mode = _select_prompt_mode(state, signal_type=signal_type)
    spec        = _CATEGORY_SPECS[category]

    event_risk, route_reason = is_event_risk_candidate(event)
    rl = routing_log_fields(event_risk, route_reason)
    if event_risk:
        structure = OutputStructure.EVENT_LED
    bot_logger.info(
        "[EditorialRouting] %s",
        json.dumps(json_safe(rl), ensure_ascii=False),
    )

    # E3 — Semantic lateral pivot validation
    # Only carry the pivot when the topic clusters are compatible.
    # HOT categories are cross-linkable with each other; others require exact match.
    lateral_pivot = None
    if category == ContentCategory.LATERAL_DISCOVERY:
        raw_pivot    = state.get("lateral_pivot_market")
        current_cat  = (event.get("category") or "").lower()
        _hot_cats    = frozenset(getattr(cfg, "HOT_TOPIC_CATEGORIES", []))

        if isinstance(raw_pivot, dict):
            pivot_title = raw_pivot.get("title", "")
            pivot_cat   = raw_pivot.get("category", "")
            # Allow chain if: same category, OR both are hot-topic categories
            if pivot_title and (
                pivot_cat == current_cat
                or (pivot_cat in _hot_cats and current_cat in _hot_cats)
            ):
                lateral_pivot = pivot_title
            else:
                bot_logger.debug(
                    f"[Strategy] E3 lateral pivot suppressed: "
                    f"pivot_cat={pivot_cat!r} ≠ current_cat={current_cat!r}"
                )
        elif isinstance(raw_pivot, str):
            # Legacy string format (no category metadata) — accept without validation
            lateral_pivot = raw_pivot if raw_pivot else None

    ctx = StrategyContext(
        category=category,
        structure=structure,
        time_slot=time_slot,
        prompt_mode=prompt_mode,
        cluster_label=spec.cluster_label,
        category_directive=spec.directive,
        structure_directive=_STRUCTURE_DIRECTIVES[structure],
        lateral_pivot_market=lateral_pivot,
        active_question=spec.narrow_prompt if prompt_mode == "narrow" else spec.broad_prompt,
        constraints=list(spec.constraints) if prompt_mode == "narrow" else [],
        iterative_followup=spec.iterative_followup,
        editorial_routing_mode=rl["editorial_routing_mode"],
        event_risk_detected=rl["event_risk_detected"],
        routing_reason=route_reason,
    )

    bot_logger.info(
        f"[Strategy] signal={signal_type} category={category.value} "
        f"structure={structure.value} mode={prompt_mode} slot={time_slot} "
        f"routing={ctx.editorial_routing_mode}"
    )
    return ctx


def record_strategy_used(
    ctx: StrategyContext,
    published_market: str | None = None,
    published_category: str | None = None,
) -> None:
    """
    Called after a successful publish. Updates rotation state.

    Args:
        ctx:                The StrategyContext that was used
        published_market:   Market title of what was just posted (for lateral chaining)
        published_category: Polymarket category slug of the published market
                            (e.g. "crypto", "politics") — used for E3 semantic
                            lateral pivot validation in the next cycle.
    """
    state = _load_strategy_state()

    state["usage_counts"][ctx.category.value] = (
        state["usage_counts"].get(ctx.category.value, 0) + 1
    )
    state["last_category_per_slot"][ctx.time_slot] = ctx.category.value
    state["last_structure"] = ctx.structure.value
    state["publish_count"]  = state.get("publish_count", 0) + 1

    if published_market:
        # E3 — Store structured pivot: {title, category} for semantic validation
        state["lateral_pivot_market"] = {
            "title":    published_market[:120],
            "category": (published_category or "").lower(),
        }

    _save_strategy_state(state)
    bot_logger.debug(f"[Strategy] State updated. Total publishes: {state['publish_count']}")


def validate_output_structure(text: str, structure: "OutputStructure") -> tuple[bool, str]:
    """
    Validates that generated text conforms to the selected output structure.
    Returns (is_valid, reason). Called from ai_rewriter after AI polish.

    Rules:
      QUESTION_END   — body must end with a '?'
      STAT_LED       — body must start with '$' or a digit
      SINGLE_SENTENCE — body may contain at most 2 terminal punctuation marks
      DECLARATIVE / CONTEXT_NOTE — no hard structural constraint (voice only)
    """
    # Strip URL block (always after \n\n) before structural checks
    body = text.strip().split("\n\n")[0].strip()

    if structure == OutputStructure.QUESTION_END:
        if not body.endswith("?"):
            return False, "QUESTION_END: body does not end with a question mark"

    elif structure == OutputStructure.STAT_LED:
        if not re.match(r'^[\$\d]', body):
            return False, "STAT_LED: body does not open with a number or dollar sign"

    elif structure == OutputStructure.SINGLE_SENTENCE:
        terminals = len(re.findall(r'[.!?]', body))
        if terminals > 2:
            return False, f"SINGLE_SENTENCE: {terminals} terminal punctuation marks in body"

    # DECLARATIVE, CONTEXT_NOTE, EVENT_LED: no hard structural gate
    return True, "ok"


def get_strategy_stats() -> dict:
    """Returns rotation stats for --status display."""
    state = _load_strategy_state()
    raw_pivot = state.get("lateral_pivot_market")
    # E3 — normalize pivot display (handle both dict and legacy str format)
    if isinstance(raw_pivot, dict):
        pivot_display = raw_pivot.get("title", "")
        pivot_cat     = raw_pivot.get("category", "")
        pivot_str     = f"{pivot_display} [{pivot_cat}]" if pivot_cat else pivot_display
    else:
        pivot_str = raw_pivot or ""
    return {
        "publish_count": state.get("publish_count", 0),
        "usage_counts": state.get("usage_counts", {}),
        "last_slot_categories": state.get("last_category_per_slot", {}),
        "last_structure": state.get("last_structure"),
        "lateral_pivot": pivot_str,
    }


# Thread reply strategies live in editorial_reply_language (build_editorial_reply_note).
EDITORIAL_REPLY_STRATEGY_KEYS = frozenset({
    "listing_snapshot",
    "listing_structure_followup",
    "listing_activity_followup",
    "listing_range_followup",
    "listing_continuation",
    "generic_snapshot",
    "generic_structure",
    "generic_activity",
    "generic_range",
    "generic_continuity",
})
