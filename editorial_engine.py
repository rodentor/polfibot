from __future__ import annotations
"""
editorial_engine.py — Editorial Intelligence Layer
────────────────────────────────────────────────────
Botun "editöryal beyni". Ham Polymarket sinyallerini alır,
editoryal bağlam oluşturur ve AI prompt'larına enjekte eder.

Beş temel yetenek:
  1. Narrative Arc Tracker  — Aynı market için süreklilik takibi
  2. Thematic Clustering    — Benzer sinyalleri gruplandırma
  3. Editorial Calendar     — Gün içi ton ve strateji
  4. Contrarian Detection   — "Herkes böyle ama veriler farklı" sinyalleri
  5. Engagement Hooks       — Editoryal çengel rotasyonu
"""

import json
import os
import time
import datetime
from logger_config import bot_logger
import config as cfg

EDITORIAL_STATE_FILE      = cfg.EDITORIAL_STATE_FILE
ARCHIVE_FILE              = cfg.ARCHIVE_FILE

NARRATIVE_WINDOW_H        = cfg.NARRATIVE_WINDOW_H
CLUSTER_MIN_SIZE          = cfg.CLUSTER_MIN_SIZE
CLUSTER_SCORE_BOOST       = cfg.CLUSTER_SCORE_BOOST
HOOK_COOLDOWN_H           = cfg.HOOK_COOLDOWN_H


# ══════════════════════════════════════════════════════════════════
# 1. EDITORIAL STATE MANAGEMENT
# ══════════════════════════════════════════════════════════════════

_EDITORIAL_STATE_DEFAULT = {
    "narrative_history": {},
    "hook_history": [],
    "cluster_history": [],
    "last_time_bracket": "",
}


def _load_editorial_state() -> dict:
    """Loads editorial state from disk."""
    try:
        data = cfg.safe_json_load(EDITORIAL_STATE_FILE, default=lambda: dict(_EDITORIAL_STATE_DEFAULT))
        return data if isinstance(data, dict) else dict(_EDITORIAL_STATE_DEFAULT)
    except Exception as e:
        bot_logger.error(f"[Editorial] State load error: {e}")
        return dict(_EDITORIAL_STATE_DEFAULT)


def _save_editorial_state(state: dict):
    """Saves editorial state to disk (atomic write)."""
    try:
        cfg.atomic_json_write(EDITORIAL_STATE_FILE, state)
    except Exception as e:
        bot_logger.error(f"[Editorial] State save error: {e}")


def _market_key(event: dict) -> str:
    """Generates a stable key for market identity across events."""
    market = (event.get("market") or "").strip().lower()
    # Use first 60 chars as fingerprint (stable across small title changes)
    return market[:60]


# ══════════════════════════════════════════════════════════════════
# 2. NARRATIVE ARC TRACKER
# ══════════════════════════════════════════════════════════════════

def get_narrative_stage(event: dict, state: dict = None) -> dict:
    """
    Determines where this market is in its narrative arc.

    Returns:
        {
            "stage": "first_mention" | "follow_up" | "ongoing_watch",
            "mention_count": int,
            "previous_posts": [{"timestamp": str, "type": str}],
            "narrative_directive": str  # AI prompt'a eklenecek direktif
        }
    """
    if state is None:
        state = _load_editorial_state()

    key = _market_key(event)
    history = state.get("narrative_history", {}).get(key, [])

    # Filter to last 24h only
    cutoff = time.time() - (NARRATIVE_WINDOW_H * 3600)
    recent = [h for h in history if h.get("ts", 0) > cutoff]

    count = len(recent)

    # E2 — Narrative Depth Scale: mention_count drives editorial depth tier.
    # depth_tier determines S2 permissions and coverage instructions.
    if count == 0:
        return {
            "stage": "first_mention",
            "mention_count": 0,
            "depth_tier": "establish",
            "previous_posts": [],
            "narrative_directive": (
                "NARRATIVE — ESTABLISH: First coverage of this market. "
                "Report all available data: entity, probability, volume, time remaining. "
                "Include the news_context block if provided — it is the factual hook. "
                "A second sentence is permitted to add volume or time context."
            ),
        }
    elif count == 1:
        prev = recent[0]
        old_type = prev.get("type", "")
        prev_ts  = prev.get("ts", 0)
        hrs_ago  = round((time.time() - prev_ts) / 3600, 1) if prev_ts else "?"
        return {
            "stage": "follow_up",
            "mention_count": 1,
            "depth_tier": "update",
            "previous_posts": recent,
            "narrative_directive": (
                f"NARRATIVE — UPDATE: Follow-up to {old_type} posted {hrs_ago}h ago. "
                "The DELTA from that post IS the story — frame it as movement, not a fresh report. "
                "Do not repeat the entity introduction. Open with what changed. "
                "One additional data point (volume trend or time remaining) is permitted as S2."
            ),
        }
    elif count == 2:
        return {
            "stage": "deepening",
            "mention_count": count,
            "depth_tier": "context",
            "previous_posts": recent,
            "narrative_directive": (
                f"NARRATIVE — DEEPENING: Covered {count}x in 24h. "
                "Reader already knows the entity and current consensus. "
                "Add one deeper data point: volume velocity, time-to-resolution contrast, "
                "or comparative rank within its category. "
                "Use the news_context block if available to anchor the wider frame. "
                "Keep S1 as the delta; S2 as the context enrichment."
            ),
        }
    else:
        return {
            "stage": "ongoing_watch",
            "mention_count": count,
            "depth_tier": "concise",
            "previous_posts": recent,
            "narrative_directive": (
                f"NARRATIVE — POSITIONED: Covered {count}x in 24h. Reader is fully context-aware. "
                "Ultra-concise: the latest delta only. Entity name + current probability + what changed. "
                "S2 only if a new data signal (not previously reported) exists. "
                "Do not reintroduce context the reader already knows."
            ),
        }


# ══════════════════════════════════════════════════════════════════
# 3. EDITORIAL CALENDAR (Time-of-Day Framing)
# ══════════════════════════════════════════════════════════════════

# UTC global activity windows — EU + US overlap model
# Direktifler AI'a üç şey söyler: kim okuyacak, hangi saatte, nasıl çerçevelemeli.
_BRACKET_DIRECTIVES = {
    "eu_morning": (
        "AUDIENCE: European morning (06-13 UTC). Primary readers: UK, Germany, France, Netherlands — "
        "professionals scanning financial news before/during their workday. "
        "Style: FT/Reuters morning brief — data-forward, no-filler, crisp. "
        "Framing: emphasise what this means for European markets or geopolitical context. "
        "Do NOT use American sports references or US-domestic political framing."
    ),
    "transatlantic": (
        "AUDIENCE: Transatlantic peak (13-22 UTC). Mixed EU + US readers — both markets active. "
        "Style: Bloomberg terminal — direct, number-first, one-sentence core fact. "
        "Framing: global context works; US and European institutional references both valid. "
        "Priority: maximum information density. Readers are market-literate."
    ),
    "us_evening": (
        "AUDIENCE: US evening (22-02 UTC). Primary readers: East Coast + West Coast US — "
        "checking Twitter after work, high engagement window. "
        "Style: punchy, stakes-forward. Lead with the outcome that matters to a US reader. "
        "Framing: reference US political, financial, or sports context where relevant. "
        "Readers respond to stakes ('$X wagered', 'resolves in Xh') and surprise angles."
    ),
    "global_night": (
        "AUDIENCE: Global quiet period (02-06 UTC). Minimal traffic. "
        "Style: pure data, no editorial framing. Only the core number and entity."
    ),
    # FIX-7: Asya-Pasifik Sabahı Bracket
    "ap_morning": (
        "AUDIENCE: Asia-Pacific morning (02-06 UTC). Primary readers: crypto traders, "
        "Taiwan/Japan/Korea/Australia watchers — early risers checking overnight moves. "
        "Style: concise, crypto-forward, timezone-aware framing. "
        "Framing: reference AP market opens, crypto overnight moves, or APAC geopolitical context. "
        "Do NOT use US/EU political framing. Readers are crypto-literate and data-driven."
    ),
}


def get_time_bracket() -> str:
    """Returns the current editorial time bracket (UTC global windows)."""
    hour = cfg.now().hour

    if 13 <= hour < 22:
        return "transatlantic"
    elif 6 <= hour < 13:
        return "eu_morning"
    elif hour >= 22 or hour < 2:
        return "us_evening"
    else:
        # FIX-7: 02-06 UTC — AP topic içeren marketler ap_morning, diğerleri global_night
        # Bracket seçimi burada yapılır; main.py night mode filtresi bu bracket'ı bilir.
        return "global_night"   # Varsayılan; main.py AP topic kontrolü yapar


def get_time_directive() -> str:
    """Returns the editorial directive for the current time bracket."""
    bracket = get_time_bracket()
    return _BRACKET_DIRECTIVES.get(bracket, _BRACKET_DIRECTIVES["transatlantic"])


def is_night_mode(event: dict | None = None) -> bool:
    """
    Returns True during global quiet period (02:00–06:00 UTC).
    FIX-7: AP topic içeren marketler (kripto, taiwan, japonya vb.) gece modundan muaf.
    """
    bracket = get_time_bracket()
    if bracket != "global_night":
        return False
    if event:
        # AP topic kontrolü: ilgili keyword varsa gece modu uygulanmaz
        _ev_text = " ".join([
            (event.get("market") or ""),
            (event.get("description") or ""),
            (event.get("category") or ""),
        ]).lower()
        if any(kw.lower() in _ev_text for kw in cfg.AP_PEAK_TOPICS):
            return False
    return True


# ══════════════════════════════════════════════════════════════════
# 4. COMPARATIVE ANCHORING — Real Data Comparisons
# ══════════════════════════════════════════════════════════════════

def _compute_comparative(event: dict, all_events: list) -> dict | None:
    """
    Computes verifiable comparative data from the current cycle's events.
    Returns data fields (not editorial directives) that can be referenced in output.
    """
    if not all_events or len(all_events) < 2:
        return None

    ev_cat = event.get("category", "")
    ev_vol24 = float(event.get("volume24h") or 0)
    ev_change = abs(float(event.get("change") or 0))

    same_cat = [e for e in all_events if e.get("category") == ev_cat]

    result = {}

    # Rank by volume within category
    if same_cat and ev_vol24 > 0:
        vols = sorted(
            [float(e.get("volume24h") or 0) for e in same_cat],
            reverse=True
        )
        try:
            rank = vols.index(ev_vol24) + 1
        except ValueError:
            rank = len(vols)
        if rank == 1 and len(same_cat) >= 2:
            result["is_top_volume_in_category"] = True
            result["category_rank_label"] = f"highest volume {ev_cat} market this cycle"

    # Is this the largest mover across all events?
    if ev_change > 0:
        all_changes = [abs(float(e.get("change") or 0)) for e in all_events]
        max_change = max(all_changes) if all_changes else 0
        if ev_change >= max_change and ev_change >= 0.03:
            result["is_top_mover"] = True
            result["top_mover_label"] = "largest probability move this cycle"

    # Volume relative to category average
    if same_cat and ev_vol24 > 0:
        avg_vol = sum(float(e.get("volume24h") or 0) for e in same_cat) / len(same_cat)
        if avg_vol > 0:
            ratio = ev_vol24 / avg_vol
            if ratio >= 2.0:
                result["vol_vs_avg"] = round(ratio, 1)
                result["vol_vs_avg_label"] = f"{round(ratio, 1)}x category average volume"

    if not result:
        return None

    # Build a directive from real data only
    parts = []
    if result.get("is_top_mover"):
        parts.append(result["top_mover_label"])
    if result.get("is_top_volume_in_category"):
        parts.append(result["category_rank_label"])
    if result.get("vol_vs_avg"):
        parts.append(result["vol_vs_avg_label"])

    result["directive"] = (
        f"VERIFIABLE COMPARISON: {'; '.join(parts)}. "
        f"You may use these facts — they are computed from real cycle data."
    )

    return result


# ══════════════════════════════════════════════════════════════════
# 5. COMMUNITY SIGNAL — Collective Intelligence Metrics
# ══════════════════════════════════════════════════════════════════

_CATEGORY_VOLUME_BASELINES = cfg.CATEGORY_VOLUME_BASELINES


def _compute_community_signal(event: dict, all_events: list) -> dict | None:
    """
    Computes community-level metrics that reflect collective intelligence:
      - conviction_intensity: volume / spread ratio (high = active + decisive)
      - cross_discipline_signal: unusual volume for this category (community interest spike)
      - participation_trend: 24h volume vs weekly average (growing/shrinking engagement)
    """
    api_m = event.get("api_metrics") or {}
    vol24 = float(event.get("volume24h") or 0)
    category = event.get("category", "")

    if vol24 < 5_000:
        return None

    result = {}

    # Conviction intensity: how decisive is the community?
    spread = api_m.get("spread")
    if spread and spread > 0:
        intensity = vol24 / spread
        if intensity > 1_000_000:
            result["conviction"] = "strong"
            result["conviction_detail"] = (
                f"COMMUNITY: ${round(vol24/1000)}k volume with {round(spread*100, 1)}% spread "
                f"— active participation, strong consensus."
            )
        elif intensity > 200_000:
            result["conviction"] = "moderate"

    # Cross-discipline signal: is this category getting unusual attention?
    baseline = _CATEGORY_VOLUME_BASELINES.get(category, 50_000)
    if vol24 > baseline * 3:
        result["cross_discipline"] = True
        result["cross_discipline_detail"] = (
            f"COMMUNITY: {category} volume ${round(vol24/1000)}k — "
            f"{round(vol24/baseline, 1)}x typical for this category."
        )

    # Participation trend from API metrics
    vol_momentum = api_m.get("volume_momentum")
    if vol_momentum is not None:
        if vol_momentum >= 2.0:
            result["participation_trend"] = "accelerating"
            result["participation_detail"] = (
                f"COMMUNITY: Volume {vol_momentum}x daily average — growing participation."
            )
        elif vol_momentum <= 0.3:
            result["participation_trend"] = "declining"

    if not result:
        return None

    parts = [v for k, v in result.items() if k.endswith("_detail")]
    if parts:
        result["directive"] = " ".join(parts)

    return result


# ══════════════════════════════════════════════════════════════════
# 6. THEMATIC CLUSTERING
# ══════════════════════════════════════════════════════════════════

def detect_clusters(events: list) -> list:
    """
    Groups events by category when 2+ signals exist in the same category.

    Returns list of cluster dicts:
    [
        {
            "category": "Crypto",
            "events": [event1, event2, ...],
            "cluster_score": float,
            "cluster_directive": str,
        }
    ]
    """
    # Group by category
    cat_groups = {}
    for ev in events:
        cat = ev.get("category", "General")
        if cat not in cat_groups:
            cat_groups[cat] = []
        cat_groups[cat].append(ev)

    clusters = []
    for cat, group in cat_groups.items():
        if len(group) < CLUSTER_MIN_SIZE:
            continue

        # Calculate cluster score = avg individual score × boost
        scores = [ev.get("score", 0) for ev in group]
        avg_score = sum(scores) / len(scores) if scores else 0
        cluster_score = avg_score * CLUSTER_SCORE_BOOST

        # Build directive for AI
        market_names = [ev.get("market", "")[:40] for ev in group[:3]]
        summary = "; ".join(market_names)

        # E1 — Cluster directive rewritten to pass _sanitize_text cleanly.
        # Old: "Simultaneously, N markets moved" → stripped by _FABRICATED_PATTERNS.
        # New: data-note format the sanitizer does not match.
        _total_cluster_vol = sum(float(e.get("volume24h") or 0) for e in group)
        _vol_lbl = (
            f"${round(_total_cluster_vol/1_000_000, 1)}M"
            if _total_cluster_vol >= 1_000_000
            else f"${round(_total_cluster_vol/1000)}k"
        )
        clusters.append({
            "category": cat,
            "events": group,
            "cluster_score": round(cluster_score, 2),
            "cluster_directive": (
                f"CLUSTER CONTEXT: {len(group)} {cat} markets moved in the same direction this cycle. "
                f"Combined 24h volume: {_vol_lbl}. "
                f"You may reference this as '{len(group)} {cat} markets this cycle' if it genuinely enriches the sentence. "
                f"Never use the word 'Simultaneously'. Never fabricate a causal link between the markets."
            ),
        })

    if clusters:
        bot_logger.info(
            f"[Editorial] Clusters detected: "
            + ", ".join(f"{c['category']}({len(c['events'])})" for c in clusters)
        )

    return clusters


def find_cluster_for_event(event: dict, clusters: list) -> dict | None:
    """Finds the cluster this event belongs to, if any."""
    event_id = event.get("id") or event.get("raw_data", {}).get("id", "")
    for cluster in clusters:
        for cev in cluster["events"]:
            cev_id = cev.get("id") or cev.get("raw_data", {}).get("id", "")
            if cev_id == event_id:
                return cluster
    return None


# ══════════════════════════════════════════════════════════════════
# 5. CONTRARIAN SIGNAL DETECTION
# ══════════════════════════════════════════════════════════════════

def detect_contrarian(event: dict) -> dict | None:
    """
    Detects contrarian signals where consensus and capital flow diverge.

    Two patterns:
    1. INFLATED CONSENSUS: prob ≥ 75% but 24h volume < $20k → "thin consensus"
    2. UNDERDOG SURGE:     prob 20-35% but volume surging    → "underdog momentum"

    Returns:
        {"type": "inflated_consensus"|"underdog_surge", "directive": str} or None
    """
    price = float(
        event.get("curr_price")
        or event.get("new_price")
        or 0.5
    )
    vol24 = float(event.get("volume24h") or 0)

    # Pattern 1: High probability but low volume backing
    if price >= 0.75 and vol24 < 20_000:
        return {
            "type": "inflated_consensus",
            "directive": (
                f"DATA NOTE: Probability at {round(price * 100)}% but only "
                f"${round(vol24/1000)}k in 24h volume. "
                f"Include BOTH the probability AND the volume in your output."
            ),
        }

    # Pattern 2: Low probability but high volume
    if 0.20 <= price <= 0.35 and vol24 >= 100_000:
        return {
            "type": "underdog_surge",
            "directive": (
                f"DATA NOTE: Probability at {round(price * 100)}% with "
                f"${round(vol24/1_000_000, 1)}M in 24h volume — volume is high relative to probability. "
                f"Include BOTH the probability AND the volume in your output."
            ),
        }

    return None


# ══════════════════════════════════════════════════════════════════
# 6. ENGAGEMENT HOOKS — Editoryal Çengel Rotasyonu
# ══════════════════════════════════════════════════════════════════

_HOOK_DIRECTIVES = {
    "entity_lead": (
        "STRUCTURE: Lead with the named entity (person, party, asset, country) "
        "followed immediately by the probability."
    ),
    "delta_lead": (
        "STRUCTURE: Lead with the largest data change (pp move, volume multiplier) "
        "followed by the entity and current probability."
    ),
    "data_spotlight": (
        "STRUCTURE: Lead with the single most striking number "
        "(volume, pp change, or probability) then provide context."
    ),
    "stakes_lead": (
        "STRUCTURE: Lead with the financial stakes — the total amount wagered or 24h volume — "
        "then the entity and probability. "
        "Example pattern: '$7.4M positions taken on whether [outcome] — currently at X%.' "
        "This framing works because it signals community conviction to readers who are new to prediction markets. "
        "Use total_volume if available and >= $1M; otherwise use 24h volume."
    ),
}

# Standard rotation for most contexts
_HOOK_ROTATION = ["entity_lead", "delta_lead", "data_spotlight"]

# D2 — Category → preferred hook mapping.
# Keyed by ContentCategory.value strings to avoid circular import.
_CATEGORY_PREFERRED_HOOK: dict[str, str] = {
    "capital_flow":        "stakes_lead",      # Money IS the story
    "quick_pulse":         "data_spotlight",   # Fastest read: lead with the number
    "sentiment_narrative": "entity_lead",      # Who the crowd is betting on
    "pattern_discovery":   "delta_lead",       # The move/pattern is the hook
    "lateral_discovery":   "entity_lead",      # Cross-market: name the bridge entity
}


def _should_use_stakes_hook(event: dict) -> bool:
    """
    Returns True if the stakes_lead hook is appropriate for this event.
    Conditions (either):
      - Total volume >= $2M  (large market, stakes matter)
      - US evening bracket (22:00–02:00 UTC) + total_volume >= $500k
    """
    total_vol = float(event.get("total_volume") or 0)
    vol24     = float(event.get("volume24h") or 0)
    bracket   = get_time_bracket()

    if total_vol >= 2_000_000:
        return True
    if bracket == "us_evening" and total_vol >= 500_000:
        return True
    if bracket == "us_evening" and vol24 >= 200_000:
        return True
    return False


def _preferred_hook_for_market(event: dict) -> str | None:
    """
    Market tipine göre hangi hook'un tercih edilmesi gerektiğini belirler.

    Kural:
      - Tanınan entity varsa (kişi, kripto, ülke, takım) → entity_lead
        Gerekçe: Tanıdık isim timeline'da anında duraksatır.
      - Senaryo/olay marketi (savaş, karar, kriz, zaman çizelgesi) → delta_lead / data_spotlight
        Gerekçe: Entity belirsiz, verinin kendisi durdurucudur.
      - Eşik geçişi (THRESHOLD_CROSS) → delta_lead
        Gerekçe: Hareket IS the story — sayı öne geçmeli.

    Dönen değer hook_type string'i veya None (rotation'a bırak).
    """
    e_type    = event.get("type", "")
    archetype = event.get("market_type", "BINARY")
    entity    = event.get("entity_name", "")

    # Eşik geçişi — hareket her zaman öne
    if e_type == "THRESHOLD_CROSS":
        return "delta_lead"

    # Tanınan entity varsa (fetcher tarafından extract edilmiş)
    if entity and len(entity.strip()) >= 3:
        return "entity_lead"

    # Arketip bazlı: yarış/sıralama/spor → entity (leader/favorite) öne
    if archetype in ("CANDIDATE_RACE", "RANKING", "SPORTS_MATCH"):
        return "entity_lead"

    # Zaman çizelgesi / fiyat hedefi → veri öne
    if archetype in ("TIMELINE", "PRICE_TARGET", "QUANTITATIVE"):
        return "data_spotlight"

    # Senaryo sinyalleri — entity belirsiz
    if e_type in ("VOLUME_SURGE", "MOMENTUM_SHIFT", "MULTI_MARKET_CORRELATION"):
        return "delta_lead"

    return None  # rotation'a bırak


def select_engagement_hook(
    event: dict,
    state: dict = None,
    strategy_category: str | None = None,
) -> dict | None:
    """Selects an engagement hook.

    Öncelik sırası:
      1. Stakes override      — $2M+ veya US evening peak
      2. Market tipi          — entity varlığı ve arketip bazlı tercih
      2.5 Strategy category   — content_strategy kategorisi hook tercihini yönlendirir
                                (D2: category preferred hook, cooldown'a tabi)
      3. Cooldown rotation    — 6h rotasyon, son kullanılanı atla

    Args:
        event:             Signal event dict
        state:             Optional pre-loaded editorial state
        strategy_category: ContentCategory.value string (e.g. "capital_flow").
                           When provided, biases hook selection toward the
                           category's preferred hook type if not in cooldown.
                           Hook rotation can override if cooldown blocks the
                           category preference — strategy never breaks rotation.
    """
    if state is None:
        state = _load_editorial_state()

    # 1. Stakes hook override — always wins regardless of strategy
    if _should_use_stakes_hook(event):
        bot_logger.info("[Editorial] Selected hook: stakes_lead (override)")
        return {"hook_type": "stakes_lead", "directive": _HOOK_DIRECTIVES["stakes_lead"]}

    # 2. Market tipine göre tercih (entity, archetype)
    preferred = _preferred_hook_for_market(event)

    now = time.time()
    hook_history = state.get("hook_history", [])
    recent = [h for h in hook_history if h.get("ts", 0) > now - HOOK_COOLDOWN_H * 3600]
    recently_used = {h["hook_type"] for h in recent}

    # Tercih edilen hook müsaitse direkt kullan
    if preferred and preferred not in recently_used:
        bot_logger.info(f"[Editorial] Selected hook: {preferred} (market-type match)")
        return {"hook_type": preferred, "directive": _HOOK_DIRECTIVES[preferred]}

    # 2.5 D2 — Strategy category preferred hook
    if strategy_category:
        cat_hook = _CATEGORY_PREFERRED_HOOK.get(strategy_category)
        if cat_hook and cat_hook in _HOOK_DIRECTIVES and cat_hook not in recently_used:
            bot_logger.info(
                f"[Editorial] Selected hook: {cat_hook} "
                f"(strategy-category={strategy_category})"
            )
            return {"hook_type": cat_hook, "directive": _HOOK_DIRECTIVES[cat_hook]}

    # 3. Cooldown rotation — tercih müsait değilse sıradaki kullanılmamış hook
    for hook_type in _HOOK_ROTATION:
        if hook_type not in recently_used:
            bot_logger.info(f"[Editorial] Selected hook: {hook_type} (rotation)")
            return {"hook_type": hook_type, "directive": _HOOK_DIRECTIVES[hook_type]}

    return {"hook_type": "data_spotlight", "directive": _HOOK_DIRECTIVES["data_spotlight"]}


# ══════════════════════════════════════════════════════════════════
# 7. NEWS TIER CLASSIFIER — Pure Polymarket Data-Driven
# ══════════════════════════════════════════════════════════════════

# Tier definitions
TIER_1_BREAKING   = "TIER_1"   # 🔴 Breaking News
TIER_2_DEVELOPING = "TIER_2"   # 🟠 Developing Story
TIER_3_SIGNAL     = "TIER_3"   # 🟡 Market Signal
TIER_4_ROUTINE    = "TIER_4"   # 🔵 Routine Update

_TIER_LABELS = {
    TIER_1_BREAKING:   "BREAKING",
    TIER_2_DEVELOPING: "DEVELOPING",
    TIER_3_SIGNAL:     "MARKET SIGNAL",
    TIER_4_ROUTINE:    "ROUTINE",
}

_TIER_DIRECTIVES = {
    TIER_1_BREAKING: (
        "TIER: BREAKING. Sentence structure: lead with the delta or resolution outcome, "
        "then entity, probability, temporal context, volume. "
        "Pack maximum data into one sentence."
    ),
    TIER_2_DEVELOPING: (
        "TIER: DEVELOPING. Sentence structure: lead with the entity name, "
        "then probability, delta if available, temporal context, volume."
    ),
    TIER_3_SIGNAL: (
        "TIER: SIGNAL. Sentence structure: entity + probability + one supporting data point "
        "(volume or temporal context). Keep minimal."
    ),
    TIER_4_ROUTINE: (
        "TIER: ROUTINE. Sentence structure: entity + probability. "
        "Minimal — only the core data point."
    ),
}


def classify_news_tier(event: dict, narrative_stage: str = "first_mention") -> dict:
    """
    Classifies an event into a news tier based purely on Polymarket data.

    Decision matrix (all data from Polymarket API):
      - change (pp):    probability shift magnitude
      - volume24h ($):  how much capital backs this signal
      - surge_ratio:    volume spike multiplier
      - priority:       event type-based priority (1=highest)
      - event type:     THRESHOLD_CROSS, MARKET_SHOCK etc.
      - narrative_stage: follow-up events are capped at TIER_2

    Returns:
        {"tier": str, "label": str, "directive": str}
    """
    e_type   = event.get("type", "UNKNOWN")
    priority = event.get("priority", 99)
    change   = abs(float(event.get("change") or 0))
    vol24    = float(event.get("volume24h") or 0)
    surge    = float(event.get("surge_ratio") or 0)

    tier = TIER_4_ROUTINE  # default

    # ── TIER 1: BREAKING ─────────────────────────────────────────
    # Major probability shock (≥10pp)
    if change >= 0.10 and vol24 >= 50_000:
        tier = TIER_1_BREAKING
    # Volume explosion (≥5x spike with real capital)
    elif surge >= 5.0 and vol24 >= 100_000:
        tier = TIER_1_BREAKING
    # Threshold cross (majority flipped) with significant volume
    elif e_type == "THRESHOLD_CROSS" and vol24 >= 50_000:
        tier = TIER_1_BREAKING
    elif e_type == "WHALE_ALERT":
        tier = TIER_1_BREAKING
    elif e_type == "LIVE_SPORTS_SHOCK":
        tier = TIER_1_BREAKING

    # ── TIER 2: DEVELOPING ───────────────────────────────────────
    elif change >= 0.05 and vol24 >= 30_000:
        tier = TIER_2_DEVELOPING
    elif e_type == "BREAKING" and vol24 >= 30_000:  # Featured market
        tier = TIER_2_DEVELOPING
    elif e_type == "NEW_LISTING" and vol24 >= 50_000:
        tier = TIER_2_DEVELOPING
    elif surge >= 3.0 and vol24 >= 50_000:
        tier = TIER_2_DEVELOPING

    # ── TIER 2 (new signals) ──────────────────────────────────────
    elif e_type == "MOMENTUM_SHIFT" and vol24 >= 30_000:
        tier = TIER_2_DEVELOPING
    elif e_type == "MULTI_MARKET_CORRELATION":
        tier = TIER_2_DEVELOPING

    # ── TIER 3: MARKET SIGNAL ────────────────────────────────────
    elif change >= 0.02 and vol24 >= 10_000:
        tier = TIER_3_SIGNAL
    elif e_type == "VOLUME_SURGE":
        tier = TIER_3_SIGNAL
    elif e_type == "NEW_LISTING":
        tier = TIER_3_SIGNAL
    elif e_type == "EXPIRING_SOON":
        tier = TIER_3_SIGNAL
    elif e_type == "MOMENTUM_SHIFT":
        tier = TIER_3_SIGNAL

    # ── TIER 4: ROUTINE (default) ────────────────────────────────
    # MARKET_PULSE, CATEGORY_ROUNDUP

    # ── Narrative cap: follow-up stories max TIER_2 ──────────────
    if narrative_stage in ("follow_up", "ongoing_watch") and tier == TIER_1_BREAKING:
        # Don't break twice on the same story — downgrade to developing
        tier = TIER_2_DEVELOPING

    label = _TIER_LABELS[tier]
    directive = _TIER_DIRECTIVES[tier]

    _vol_label = f"${round(vol24/1_000_000, 1)}M" if vol24 >= 1_000_000 else f"${round(vol24/1000)}k"
    bot_logger.info(f"[Editorial] News Tier: {label} [{e_type}] vol={_vol_label} change={round(change*100)}pp")

    return {
        "tier": tier,
        "label": label,
        "directive": directive,
    }


# ══════════════════════════════════════════════════════════════════
# 7b. STRUCTURAL INTERPRETATION (numbers only — no new facts)
# ══════════════════════════════════════════════════════════════════


def _interpretation_fields(event: dict, narrative: dict) -> dict[str, str]:
    """Deterministic labels from existing event fields for ai_rewriter prompt depth."""
    mt = event.get("market_type") or "BINARY"
    poly = event.get("_poly_native") or {}
    mov = str(poly.get("move_type") or event.get("move_type") or "unknown")
    cp = float(event.get("curr_price") or event.get("new_price") or 0.5)
    ch = abs(float(event.get("change") or 0))
    if cp >= 0.72 or cp <= 0.28:
        dom = "polarized"
    elif 0.42 <= cp <= 0.58:
        dom = "tight"
    else:
        dom = "lean"
    if mt in ("PRICE_TARGET", "QUANTITATIVE"):
        mstruct = "ladder_or_levels"
    elif mt in ("BINARY", "SPORTS_MATCH"):
        mstruct = "binary"
    elif mt in ("CANDIDATE_RACE", "RANKING"):
        mstruct = "multi_outcome"
    else:
        mstruct = "other"
    if ch >= 0.10:
        mm = "sharp_repricing"
    elif ch >= 0.03:
        mm = "measurable_shift"
    else:
        mm = "quiet_drift"
    st = (narrative or {}).get("stage", "")
    if st in ("follow_up", "ongoing_watch", "developing"):
        ci = "continuation"
    else:
        ci = "establishing_or_fresh"
    summary = (
        f"structure={mstruct}; dominance={dom}; movement={mm}; "
        f"context={ci}; move_type={mov}"
    )
    return {
        "market_structure": mstruct,
        "dominance_pattern": dom,
        "movement_meaning": mm,
        "context_implication": ci,
        "interpretation_summary": summary,
    }


def _domain_editorial_directive(event: dict) -> str:
    lab = (event.get("category") or "").strip().lower()
    slug = ""
    for c in cfg.TRACKED_CATEGORIES:
        if c.get("label", "").lower() == lab:
            slug = str(c.get("slug") or "")
            break
    if slug == "politics":
        return (
            "Politics: emphasize race/decision/control and institutional stakes — "
            "use only stated probabilities; no invented polls or outcomes."
        )
    if slug == "finance":
        return (
            "Finance: emphasize pricing/expectations and repricing — "
            "use only stated numbers; no invented macro releases."
        )
    if slug == "geopolitics":
        return (
            "Geopolitics: emphasize risk/escalation framing — "
            "use only market-stated uncertainty; no invented geopolitical facts."
        )
    if slug == "sports":
        return (
            "Sports: emphasize matchup/edge and line-style movement — "
            "no invented scores or injuries."
        )
    return "Frame strictly from provided market data — no speculation beyond numbers."


# ══════════════════════════════════════════════════════════════════
# 8. PUBLIC API — Main Integration Points
# ══════════════════════════════════════════════════════════════════

def analyze(
    event: dict,
    all_events: list = None,
    strategy_category: str | None = None,
) -> dict:
    """
    Main entry point. Builds complete editorial context for a single event.

    Args:
        event:             The selected Polymarket event to publish
        all_events:        All candidate events in this cycle (for clustering)
        strategy_category: ContentCategory.value string (e.g. "capital_flow").
                           Passed through to select_engagement_hook() for D2
                           category-biased hook selection.

    Returns:
        editorial_context dict with all directives for AI prompt injection
    """
    state = _load_editorial_state()

    # 1. Narrative arc
    narrative = get_narrative_stage(event, state)

    # 2. News tier classification (depends on narrative stage)
    news_tier = classify_news_tier(event, narrative["stage"])

    # 3. Time bracket
    time_bracket = get_time_bracket()
    time_directive = get_time_directive()

    # 4. Clustering
    clusters = detect_clusters(all_events or [])
    cluster = find_cluster_for_event(event, clusters)

    # 5. Contrarian detection
    contrarian = detect_contrarian(event)

    # 6. Engagement hook — skip for TIER_1 (pure urgency) and TIER_4 (routine, minimal framing)
    hook = None
    if news_tier["tier"] not in (TIER_1_BREAKING, TIER_4_ROUTINE):
        hook = select_engagement_hook(event, state, strategy_category=strategy_category)

    # 7. Comparative anchoring — compute real data comparisons
    comparative = _compute_comparative(event, all_events or [])

    # 8. Community signal — collective intelligence metrics
    community = _compute_community_signal(event, all_events or [])

    _interp = _interpretation_fields(event, narrative)
    _ddir = _domain_editorial_directive(event)

    # Build context
    editorial_context = {
        "news_tier": news_tier,
        "narrative": narrative,
        "time_bracket": time_bracket,
        "time_directive": time_directive,
        "cluster": cluster,
        "contrarian": contrarian,
        "hook": hook,
        "comparative": comparative,
        "community": community,
        "is_night_mode": is_night_mode(),
        "_interpretation": _interp,
        "domain_editorial_directive": _ddir,
    }

    try:
        from semantic_layer_adapter import semantic_guard_prompt_block

        _sem = event.get("semantic")
        if isinstance(_sem, dict):
            _sg = semantic_guard_prompt_block(_sem)
            if _sg:
                editorial_context["_semantic_guard_directive"] = _sg
    except Exception as _sg_e:
        bot_logger.debug("[SemanticLayer] guard directive skipped: %s", _sg_e)

    bot_logger.info(
        f"[Editorial] Context built: "
        f"tier={news_tier['label']} "
        f"narrative={narrative['stage']} "
        f"bracket={time_bracket} "
        f"cluster={'yes' if cluster else 'no'} "
        f"contrarian={contrarian['type'] if contrarian else 'none'} "
        f"hook={hook['hook_type'] if hook else 'none'}"
    )

    return editorial_context


def extract_editorial_meaning(event: dict, editorial_context: dict) -> dict:
    """
    Layer 1 — Meaning extraction only (no tweet text).
    Produces 1–3 short editorial proposition strings + summary + strength.
    """
    propositions: list[str] = []
    narrative = (editorial_context.get("narrative") or {}).get("stage", "first_mention")
    ch = abs(float(event.get("change") or 0.0))
    vol = float(event.get("volume24h") or 0.0)
    price = float(
        event.get("curr_price")
        or event.get("new_price")
        or event.get("old_price")
        or 0.0
    )
    if price <= 0.0:
        price = 0.5

    if 0.40 <= price <= 0.60:
        propositions.append("narrow separation")
    if price <= 0.12 or price >= 0.88:
        propositions.append("one-sided pricing")
    if ch >= 0.10:
        propositions.append("repricing accelerating")
    elif ch >= 0.04:
        propositions.append("participation confirming move")
    if vol >= 80_000.0 and ch >= 0.02:
        propositions.append("liquidity-backed move")
    if narrative == "first_mention":
        propositions.append("early market taking shape")
    elif narrative in ("follow_up", "ongoing_watch"):
        propositions.append("ongoing narrative repricing")
    if ch >= 0.12:
        propositions.append("volatility spike")
    if 0.35 <= price <= 0.65 and ch < 0.06:
        propositions.append("direction forming")
    if ch >= 0.08 and len(propositions) >= 2:
        propositions.append("consensus breaking")
    contr = editorial_context.get("contrarian") or {}
    if isinstance(contr, dict) and contr.get("type") not in (None, "none", ""):
        propositions.append("fragmented field")

    if not propositions:
        propositions.append("uncertainty remains")

    # De-dup while preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for p in propositions:
        pl = p.strip().lower()
        if pl and pl not in seen:
            seen.add(pl)
            uniq.append(p.strip())
    propositions = uniq[:3]

    strength = 0.38 + min(len(propositions), 3) * 0.14 + min(ch * 3.5, 0.32)
    if vol >= 50_000:
        strength += 0.08
    if vol < 8_000:
        strength *= 0.82
    strength = max(0.15, min(1.0, strength))

    meaning_summary = "; ".join(propositions[:3])
    if strength < 0.42:
        meaning_summary = "Active positioning with " + meaning_summary.lower()

    return {
        "propositions": propositions,
        "meaning_summary": meaning_summary.strip(),
        "strength": round(float(strength), 3),
    }


def extract_alternate_meaning(event: dict, editorial_context: dict, attempt: int) -> dict:
    """
    Regeneration pass: rotate propositions / emphasis so realize_editorial_sentence
    can produce a different valid sentence (same pipeline, alternate angle).
    attempt is 1-based from regeneration loop (second try = 1).
    """
    base = extract_editorial_meaning(event, editorial_context)
    props = list(base.get("propositions") or [])
    a = max(1, int(attempt))
    if len(props) >= 2:
        rot = (a - 1) % len(props)
        props = props[rot:] + props[:rot]
    if a % 2 == 1 and "liquidity-backed move" not in props and float(event.get("volume24h") or 0) >= 40_000:
        props.insert(0, "liquidity-backed move")
    props = props[:3]
    meaning_summary = "; ".join(props) if props else base.get("meaning_summary", "")
    strength = min(1.0, float(base.get("strength") or 0.4) + 0.04 * min(a, 4))
    return {
        "propositions": props,
        "meaning_summary": meaning_summary.strip() or base.get("meaning_summary", ""),
        "strength": round(strength, 3),
    }


def record_published(event: dict, editorial_context: dict):
    """
    Records that an event was published, updating editorial state.
    Call this AFTER successful publication.
    """
    state = _load_editorial_state()
    now = time.time()

    # Update narrative history
    key = _market_key(event)
    if key not in state.get("narrative_history", {}):
        state.setdefault("narrative_history", {})[key] = []

    state["narrative_history"][key].append({
        "ts": now,
        "type": event.get("type", "UNKNOWN"),
        "stage": editorial_context.get("narrative", {}).get("stage", "first_mention"),
    })

    # Trim narrative history — keep only last 72h entries per market
    cutoff_72h = now - 72 * 3600
    for mk in list(state.get("narrative_history", {}).keys()):
        entries = state["narrative_history"][mk]
        state["narrative_history"][mk] = [e for e in entries if e.get("ts", 0) > cutoff_72h]
        if not state["narrative_history"][mk]:
            del state["narrative_history"][mk]

    # Update hook history
    hook = editorial_context.get("hook")
    if hook:
        state.setdefault("hook_history", []).append({
            "ts": now,
            "hook_type": hook["hook_type"],
        })
        # Keep only last 7 days of hook history
        cutoff_7d = now - 7 * 86400
        state["hook_history"] = [h for h in state["hook_history"] if h.get("ts", 0) > cutoff_7d]

    # Update time bracket
    state["last_time_bracket"] = editorial_context.get("time_bracket", "")

    _save_editorial_state(state)
    bot_logger.info(f"[Editorial] State updated after publishing [{event.get('type')}]")


# ══════════════════════════════════════════════════════════════════
# 8. PROMPT BUILDER — Converts editorial context to AI prompt text
# ══════════════════════════════════════════════════════════════════

def build_editorial_prompt_block(editorial_context: dict) -> str:
    """
    Converts the editorial context dict into a text block
    that can be appended to the AI prompt.

    This is the bridge between editorial_engine and ai_rewriter.
    """
    if not editorial_context:
        return ""

    blocks = []

    blocks.append("\n\n── DATA CONTEXT ──")

    # News tier (MOST IMPORTANT — sets the overall tone)
    news_tier = editorial_context.get("news_tier")
    tier_val = news_tier.get("tier") if news_tier else ""
    is_breaking = (tier_val == TIER_1_BREAKING)
    is_routine  = (tier_val == TIER_4_ROUTINE)

    if news_tier:
        blocks.append(news_tier.get("directive", ""))

    _sgd = editorial_context.get("_semantic_guard_directive")
    if _sgd:
        blocks.append(_sgd)

    # Time-of-day tone
    td = editorial_context.get("time_directive", "")
    if td:
        blocks.append(td)

    # Narrative arc — always included (first-mention / follow-up matters at all tiers)
    if not is_breaking:
        narrative = editorial_context.get("narrative", {})
        nd = narrative.get("narrative_directive", "")
        if nd:
            blocks.append(nd)

    # TIER_4 (ROUTINE): stop here — cluster, hooks, comparatives add noise not signal
    # TIER_1 (BREAKING): also stop here — pure urgency, no conceptual framing needed
    if not is_breaking and not is_routine:
        # Cluster context
        cluster = editorial_context.get("cluster")
        if cluster:
            blocks.append(cluster.get("cluster_directive", ""))

        # Contrarian signal
        contrarian = editorial_context.get("contrarian")
        if contrarian:
            blocks.append(contrarian.get("directive", ""))

        # Engagement hook
        hook = editorial_context.get("hook")
        if hook:
            blocks.append(hook.get("directive", ""))

        # Comparative anchoring
        comparative = editorial_context.get("comparative")
        if comparative:
            blocks.append(comparative.get("directive", ""))

        # Community signal — collective intelligence
        community = editorial_context.get("community")
        if community:
            blocks.append(community.get("directive", ""))

    # Polymarket-native intelligence (resolution / flow / family — no new facts)
    poly = editorial_context.get("_poly_native")
    if poly and isinstance(poly, dict):
        _bits = []
        if poly.get("market_family_id"):
            _bits.append(f"family={str(poly['market_family_id'])[:18]}")
        if poly.get("time_to_resolution_band"):
            _bits.append(f"resolution_band={poly['time_to_resolution_band']}")
        if poly.get("move_type"):
            _bits.append(f"move_type={poly['move_type']}")
        if poly.get("move_quality"):
            _bits.append(f"move_quality={poly['move_quality']}")
        if poly.get("cascade_flag"):
            _bits.append("cascade=1")
        if poly.get("bridge_market_ids"):
            _bits.append(f"bridge_peers={len(poly['bridge_market_ids'])}")
        if _bits:
            blocks.append(
                "POLYMARKET-NATIVE (editorial framing only, do not invent numbers): "
                + "; ".join(_bits)
            )

    _interp = editorial_context.get("_interpretation")
    if _interp and isinstance(_interp, dict):
        _lines = "\n".join(f"  • {k}: {v}" for k, v in _interp.items())
        blocks.append(
            "INTERPRETATION (from existing numbers only — no new facts):\n" + _lines
        )

    _ddir = editorial_context.get("domain_editorial_directive")
    if _ddir:
        blocks.append("DOMAIN EDITORIAL DIRECTIVE (single block):\n" + str(_ddir).strip())

    # ── Content Strategy directive (always last, overrides style only) ──────
    # Injected by content_strategy.select_strategy(). Gives AI its output
    # structure and category voice AFTER all data directives — so data rules
    # (tier, narrative, comparative) take precedence over style.
    strategy_directive = editorial_context.get("_strategy_directive")
    if strategy_directive:
        blocks.append(strategy_directive)

    blocks.append("── END DATA CONTEXT ──")

    return "\n\n".join(blocks)


def build_editorial_output(event: dict, editorial_context: dict | None = None):
    """
    Editorial Language Root-Fix Engine — deterministic narrative from structured state.
    Returns EditorialLanguageResult or None (caller falls back to template / AI in ai_rewriter).

    Pipeline position: after fetch + normalization, before final post text.

    Extended surface (sentence families, strategy routing, lexical rotation) lives in
    editorial_language_engine / editorial_language_families — re-exported below for audits.
    """
    if not getattr(cfg, "USE_EDITORIAL_LANGUAGE_ENGINE", True):
        return None
    try:
        from editorial_language_engine import build_editorial_language

        return build_editorial_language(event, editorial_context)
    except Exception as e:
        # Hard realization failures must propagate so the publish loop can skip
        # (do not fall back to template/AI and risk malformed output).
        try:
            from editorial_decision_engine import RealizationFailure

            if isinstance(e, RealizationFailure):
                raise
        except Exception:
            pass
        bot_logger.warning(f"[EditorialLanguage] build_editorial_output: {e}")
        return None


def editorial_language_registry_info() -> dict:
    """Inspectable snapshot: note routing, story types, lexical clusters (no secrets)."""
    try:
        from editorial_language_families import (
            EditorialNoteKind,
            StoryType,
            _NOTE_ROUTING,
            SECONDARY_RISING_VERBS,
            STRUCTURE_INTACT_PHRASES,
        )

        return {
            "note_kinds": [x.value for x in EditorialNoteKind],
            "story_types": [x.value for x in StoryType],
            "note_routing_keys": list(_NOTE_ROUTING.keys()),
            "secondary_rising_verbs_count": len(SECONDARY_RISING_VERBS),
            "structure_phrases_count": len(STRUCTURE_INTACT_PHRASES),
        }
    except Exception as e:
        return {"error": str(e)}


# ── Standalone test ──────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("  Editorial Engine — Standalone Test")
    print("=" * 60)

    sample_events = [
        {
            "type": "MARKET_SHOCK",
            "market": "Will Trump impose new tariffs on China by June 2026?",
            "category": "Politics",
            "change": 0.09,
            "new_price": 0.61,
            "volume24h": 150000,
            "score": 45.0,
            "id": "test_1",
            "raw_data": {"id": "test_1"},
        },
        {
            "type": "BREAKING",
            "market": "US Federal Reserve interest rate decision March 2026",
            "category": "Finance",
            "curr_price": 0.45,
            "volume24h": 320000,
            "score": 70.0,
            "id": "test_2",
            "raw_data": {"id": "test_2"},
        },
        {
            "type": "VOLUME_SURGE",
            "market": "Bitcoin to reach $150k by end of 2026?",
            "category": "Crypto",
            "curr_price": 0.28,
            "volume24h": 200000,
            "prev_vol24": 50000,
            "surge_ratio": 4.0,
            "score": 55.0,
            "id": "test_3",
            "raw_data": {"id": "test_3"},
        },
        {
            "type": "THRESHOLD_CROSS",
            "market": "Ethereum to flip Bitcoin by market cap?",
            "category": "Crypto",
            "old_price": 0.48,
            "new_price": 0.52,
            "volume24h": 80000,
            "score": 60.0,
            "id": "test_4",
            "raw_data": {"id": "test_4"},
        },
    ]

    print(f"\n  Current time bracket: {get_time_bracket()}")
    print(f"  Night mode: {is_night_mode()}")
    print(f"  Time directive: {get_time_directive()[:80]}...")

    print(f"\n{'─' * 60}")
    print("  Cluster Detection")
    print("─" * 60)
    clusters = detect_clusters(sample_events)
    for c in clusters:
        print(f"  Cluster: {c['category']} ({len(c['events'])} events, score={c['cluster_score']})")

    print(f"\n{'─' * 60}")
    print("  Contrarian Detection")
    print("─" * 60)
    # Test with edge cases
    inflated = {"curr_price": 0.82, "volume24h": 8000}
    underdog = {"curr_price": 0.28, "volume24h": 200000}
    normal   = {"curr_price": 0.50, "volume24h": 50000}
    print(f"  High prob/low vol: {detect_contrarian(inflated)}")
    print(f"  Low prob/high vol: {detect_contrarian(underdog)}")
    print(f"  Normal:            {detect_contrarian(normal)}")

    print(f"\n{'─' * 60}")
    print("  Full Editorial Context")
    print("─" * 60)
    ctx = analyze(sample_events[0], sample_events)
    print(f"  Narrative: {ctx['narrative']['stage']}")
    print(f"  Bracket:   {ctx['time_bracket']}")
    print(f"  Cluster:   {'yes — ' + ctx['cluster']['category'] if ctx['cluster'] else 'no'}")
    print(f"  Contrarian:{ctx['contrarian']['type'] if ctx['contrarian'] else 'none'}")
    print(f"  Hook:      {ctx['hook']['hook_type'] if ctx['hook'] else 'none'}")

    print(f"\n{'─' * 60}")
    print("  Generated Prompt Block")
    print("─" * 60)
    prompt_block = build_editorial_prompt_block(ctx)
    print(prompt_block)
