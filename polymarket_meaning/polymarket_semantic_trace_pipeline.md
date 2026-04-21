# Polymarket Semantic Trace Pipeline
## Architecture + Schema + Pseudo Code + Explanation

---

## OVERVIEW

This is a **semantic debugging and editorial safety layer**, not a trading system.
Its sole job is to answer one question: *"What does this Polymarket market actually signal, and how confidently can we say it?"*

It does not generate news. It does not speculate causality. It does not assert certainty.
It produces a single machine-readable + human-auditable **TRACE JSON** per market.

---

## 1. ARCHITECTURE

```
┌──────────────────────────────────────────────────────────────────────────┐
│                   POLYMARKET SEMANTIC TRACE PIPELINE                     │
│                                                                          │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 0 — SOURCE                                                   │ │
│  │  Polymarket CLOB REST API (api.polymarket.com)                      │ │
│  │  • /markets/{conditionId}        → market metadata                  │ │
│  │  • /book?tokenID={tokenId}       → live orderbook                   │ │
│  │  • /last-trade-price?tokenID={}  → last execution price             │ │
│  │  • /midpoint?tokenID={}          → midpoint snapshot                 │ │
│  └──────────────────────────┬──────────────────────────────────────────┘ │
│                             │                                            │
│                             ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 1 — RAW SNAPSHOT CAPTURE                                     │ │
│  │  Inputs: market_id, token_id_yes, token_id_no                       │ │
│  │  Outputs: Section A of TRACE JSON (raw, uninterpreted)              │ │
│  │                                                                     │ │
│  │  • Pull orderbook for YES token  → best_bid_yes, best_ask_yes       │ │
│  │  • Pull orderbook for NO token   → best_bid_no, best_ask_no         │ │
│  │  • Compute midpoint_yes = (best_bid_yes + best_ask_yes) / 2         │ │
│  │  • Compute spread_yes   = best_ask_yes - best_bid_yes               │ │
│  │  • Compute orderbook_depth_yes  = Σ(qty at top N levels)            │ │
│  │  • Fetch last_trade_price_yes from trade history                    │ │
│  │  NOTE: Prices are in USDC cents-per-share (0.00–1.00)               │ │
│  └──────────────────────────┬──────────────────────────────────────────┘ │
│                             │                                            │
│                             ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 2 — SIGNAL EXTRACTION ENGINE                                 │ │
│  │  Inputs: Section A raw snapshot                                     │ │
│  │  Outputs: priced_probability, probability_source                    │ │
│  │                                                                     │ │
│  │  PROBABILITY SELECTION LOGIC:                                       │ │
│  │  IF spread_yes > 0.10:                                              │ │
│  │      → use last_trade_price_yes as priced_probability               │ │
│  │      → probability_source = "last_trade"                            │ │
│  │      → REASON: wide spread means midpoint is unreliable;            │ │
│  │                last execution is the only real market signal         │ │
│  │  ELSE:                                                              │ │
│  │      → use midpoint_price_yes as priced_probability                 │ │
│  │      → probability_source = "midpoint"                              │ │
│  │      → REASON: tight spread = reliable midpoint                     │ │
│  │                                                                     │ │
│  │  SPREAD REGIME CLASSIFICATION:                                      │ │
│  │  spread < 0.04  → "tight"                                           │ │
│  │  spread < 0.10  → "moderate"                                        │ │
│  │  spread >= 0.10 → "wide"                                            │ │
│  └──────────────────────────┬──────────────────────────────────────────┘ │
│                             │                                            │
│                             ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 3 — CONFIDENCE EVALUATION MODULE                             │ │
│  │  Inputs: spread, depth, last_trade recency, trade_count             │ │
│  │  Outputs: liquidity_confidence, market_structure_confidence,        │ │
│  │           probability_confidence, volatility_regime,                │ │
│  │           trade_activity_level, uncertainty_flag                    │ │
│  │                                                                     │ │
│  │  LIQUIDITY CONFIDENCE LOGIC:                                        │ │
│  │  IF depth < LOW_THRESHOLD AND spread == "wide"  → "low"            │ │
│  │  IF depth >= MED_THRESHOLD                      → "medium"          │ │
│  │  IF spread == "tight" AND depth >= HIGH_THRESHOLD → "high"          │ │
│  │                                                                     │ │
│  │  MARKET STRUCTURE CONFIDENCE:                                       │ │
│  │  Composite score (0.0–1.0) from:                                    │ │
│  │    - spread_score   (inverse of spread size)                        │ │
│  │    - depth_score    (normalized depth vs. threshold)                │ │
│  │    - activity_score (recent trade count normalization)              │ │
│  │  → rounds to: low / medium / high                                   │ │
│  │                                                                     │ │
│  │  UNCERTAINTY FLAG:                                                  │ │
│  │  → true if: spread > 0.12 OR depth < CRITICAL_THRESHOLD            │ │
│  │             OR last_trade age > 6 hours                             │ │
│  └──────────────────────────┬──────────────────────────────────────────┘ │
│                             │                                            │
│                             ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 4 — EDITORIAL SAFETY LAYER                                   │ │
│  │  Inputs: all computed signals + confidence scores                   │ │
│  │  Outputs: Section C of TRACE JSON                                   │ │
│  │                                                                     │ │
│  │  • certainty_language_block = ALWAYS true                           │ │
│  │    → downstream systems MUST NOT use: "will", "certain",            │ │
│  │      "definitely", "guaranteed", "confirmed"                        │ │
│  │                                                                     │ │
│  │  • causality_allowed = ALWAYS false                                 │ │
│  │    → downstream systems MUST NOT assert: "because",                │ │
│  │      "therefore", "due to", "as a result of"                        │ │
│  │                                                                     │ │
│  │  • narrative_strength_cap:                                          │ │
│  │    market_structure_confidence == "high"   → "strong"               │ │
│  │    market_structure_confidence == "medium" → "medium"               │ │
│  │    market_structure_confidence == "low"    → "soft"                 │ │
│  │                                                                     │ │
│  │  • headline_safe:                                                   │ │
│  │    false if uncertainty_flag == true                                │ │
│  │    false if liquidity_confidence == "low"                           │ │
│  │    true  otherwise                                                  │ │
│  │                                                                     │ │
│  │  • probability_statement_template:                                  │ │
│  │    Generated from probability_source + priced_probability           │ │
│  └──────────────────────────┬──────────────────────────────────────────┘ │
│                             │                                            │
│                             ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 5 — TRACE SERIALIZER                                         │ │
│  │  Assembles Sections A + B + C + D into final TRACE JSON             │ │
│  │  Validates schema completeness                                       │ │
│  │  Writes to: trace_{market_id}_{timestamp}.json                      │ │
│  └─────────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 2. DATA FLOW DIAGRAM

```
Polymarket CLOB API
        │
        ├──── GET /markets/{conditionId}
        │         └─→ [event_id, market_id, question, end_date, token_ids]
        │
        ├──── GET /book?tokenID={token_id_yes}
        │         └─→ [bids[], asks[]]
        │                 └─→ best_bid_yes = bids[0].price
        │                     best_ask_yes = asks[0].price
        │                     midpoint_yes = (bid + ask) / 2
        │                     spread_yes   = ask - bid
        │                     depth_yes    = Σ(top 5 bid qty + top 5 ask qty)
        │
        ├──── GET /book?tokenID={token_id_no}
        │         └─→ best_bid_no, best_ask_no, midpoint_no, spread_no, depth_no
        │
        ├──── GET /last-trade-price?tokenID={token_id_yes}
        │         └─→ last_trade_price_yes, last_trade_timestamp
        │
        └──── (Optional) GET /trade-history?tokenID={}
                  └─→ trade_count_24h, trade_volume_24h

                          │
                          ▼
            ┌─────────────────────────┐
            │   SECTION A ASSEMBLED   │  ← raw snapshot, no interpretation
            └────────────┬────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   PROBABILITY SELECTION LOGIC        │
            │                                     │
            │   spread_yes > 0.10?                │
            │      YES → priced_prob = last_trade │
            │             source = "last_trade"   │
            │      NO  → priced_prob = midpoint   │
            │             source = "midpoint"     │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   SPREAD REGIME CLASSIFIER           │
            │   < 0.04  → tight                   │
            │   < 0.10  → moderate                │
            │   ≥ 0.10  → wide                    │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   LIQUIDITY CONFIDENCE EVALUATOR     │
            │   f(depth, spread_regime)            │
            │   → low / medium / high              │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   MARKET STRUCTURE CONFIDENCE        │
            │   composite score from:              │
            │   spread_score + depth_score         │
            │   + activity_score                   │
            │   → low / medium / high              │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   UNCERTAINTY FLAG EVALUATOR         │
            │   f(spread, depth, last_trade_age)   │
            │   → true / false                     │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   SECTION B ASSEMBLED               │  ← semantic core
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   EDITORIAL SAFETY EVALUATOR         │
            │   → certainty_language_block         │
            │   → causality_allowed                │
            │   → narrative_strength_cap           │
            │   → headline_safe                    │
            │   → probability_statement_template   │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   SECTION C ASSEMBLED               │  ← editorial safety
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   DEBUG EXPLAINER                    │
            │   human-readable reasoning string    │
            └────────────┬────────────────────────┘
                         │
                         ▼
            ┌─────────────────────────────────────┐
            │   TRACE JSON SERIALIZER              │
            │   A + B + C + D → trace_{id}.json   │
            └─────────────────────────────────────┘
```

---

## 3. JSON SCHEMA

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "$id": "polymarket-semantic-trace/v1",
  "title": "PolymarketSemanticTrace",
  "description": "Semantic debugging trace for a single Polymarket binary market. Not a trading signal. Not a prediction. Not news.",
  "type": "object",
  "required": ["meta", "section_a", "section_b", "section_c", "section_d"],

  "properties": {

    "meta": {
      "type": "object",
      "description": "Trace metadata for audit and replay",
      "required": ["trace_id", "generated_at", "pipeline_version", "market_id"],
      "properties": {
        "trace_id":          { "type": "string", "description": "UUID v4" },
        "generated_at":      { "type": "string", "format": "date-time" },
        "pipeline_version":  { "type": "string", "example": "1.0.0" },
        "market_id":         { "type": "string" }
      }
    },

    "section_a": {
      "type": "object",
      "description": "SECTION A — RAW POLYMARKET SNAPSHOT. No interpretation. Verbatim from API.",
      "required": [
        "event_id", "market_id", "market_question", "end_date",
        "token_id_yes", "token_id_no",
        "midpoint_price_yes", "last_trade_price_yes", "spread_yes",
        "orderbook_depth_yes", "best_bid_yes", "best_ask_yes",
        "midpoint_price_no", "spread_no", "orderbook_depth_no"
      ],
      "properties": {
        "event_id":             { "type": "string", "description": "Polymarket event condition ID (hex)" },
        "market_id":            { "type": "string", "description": "Polymarket market/condition ID" },
        "market_question":      { "type": "string", "description": "Verbatim market question as listed on Polymarket" },
        "end_date":             { "type": "string", "format": "date-time", "description": "Market resolution date (UTC)" },
        "token_id_yes":         { "type": "string", "description": "ERC-1155 token ID for YES outcome" },
        "token_id_no":          { "type": "string", "description": "ERC-1155 token ID for NO outcome" },
        "midpoint_price_yes":   {
          "type": "number", "minimum": 0, "maximum": 1,
          "description": "(best_bid_yes + best_ask_yes) / 2. In USDC per share. NOT a probability."
        },
        "last_trade_price_yes": {
          "type": ["number", "null"], "minimum": 0, "maximum": 1,
          "description": "Price of most recent executed trade for YES token. Null if no trades."
        },
        "spread_yes":           {
          "type": "number", "minimum": 0,
          "description": "best_ask_yes - best_bid_yes. Core liquidity signal."
        },
        "orderbook_depth_yes":  {
          "type": "number", "minimum": 0,
          "description": "Sum of quantity (in USDC) across top 5 bid+ask levels for YES"
        },
        "best_bid_yes":         { "type": "number", "minimum": 0, "maximum": 1 },
        "best_ask_yes":         { "type": "number", "minimum": 0, "maximum": 1 },
        "midpoint_price_no":    { "type": "number", "minimum": 0, "maximum": 1 },
        "spread_no":            { "type": "number", "minimum": 0 },
        "orderbook_depth_no":   { "type": "number", "minimum": 0 },
        "last_trade_timestamp": { "type": ["string", "null"], "format": "date-time" },
        "trade_count_24h":      { "type": ["integer", "null"], "minimum": 0 }
      }
    },

    "section_b": {
      "type": "object",
      "description": "SECTION B — SEMANTIC CORE. Interpreted signals. Not truth. Not prediction.",
      "required": [
        "priced_probability", "probability_source", "probability_confidence",
        "spread_regime", "liquidity_confidence", "market_structure_confidence",
        "trade_activity_level", "volatility_regime", "uncertainty_flag"
      ],
      "properties": {
        "priced_probability": {
          "type": "number", "minimum": 0, "maximum": 1,
          "description": "Selected probability estimate. Derived from midpoint or last_trade per selection logic. THIS IS A PRICE, NOT A GROUND TRUTH PROBABILITY."
        },
        "probability_source": {
          "type": "string",
          "enum": ["midpoint", "last_trade", "derived"],
          "description": "Which price source was selected. midpoint = tight spread. last_trade = wide spread."
        },
        "probability_confidence": {
          "type": "string",
          "enum": ["low", "medium", "high"],
          "description": "Confidence in the probability signal itself. Degraded by spread, staleness, low depth."
        },
        "spread_regime": {
          "type": "string",
          "enum": ["tight", "moderate", "wide"],
          "description": "tight = spread < 0.04. moderate = 0.04–0.10. wide = > 0.10."
        },
        "liquidity_confidence": {
          "type": "string",
          "enum": ["low", "medium", "high"],
          "description": "Composite of depth and spread. Low depth + wide spread → low. Deep + tight → high."
        },
        "market_structure_confidence": {
          "type": "string",
          "enum": ["low", "medium", "high"],
          "description": "Composite score from spread_score + depth_score + activity_score."
        },
        "trade_activity_level": {
          "type": "string",
          "enum": ["inactive", "low", "moderate", "high"],
          "description": "Relative trade count in 24h. Inactive = 0. Low = 1-10. Moderate = 11-100. High = 100+."
        },
        "volatility_regime": {
          "type": "string",
          "enum": ["stable", "drifting", "volatile"],
          "description": "Estimated price stability. Derived from spread width and last_trade vs midpoint divergence."
        },
        "uncertainty_flag": {
          "type": "boolean",
          "description": "True if: spread > 0.12 OR depth < critical threshold OR last trade > 6h old. Triggers editorial lockdown."
        },
        "midpoint_vs_last_trade_delta": {
          "type": ["number", "null"],
          "description": "Absolute difference between midpoint and last_trade. Key divergence signal."
        }
      }
    },

    "section_c": {
      "type": "object",
      "description": "SECTION C — EDITORIAL SAFETY LAYER. Controls what downstream text generators are permitted to say.",
      "required": [
        "certainty_language_block",
        "causality_allowed",
        "narrative_strength_cap",
        "headline_safe",
        "probability_statement_template"
      ],
      "properties": {
        "certainty_language_block": {
          "type": "boolean",
          "const": true,
          "description": "ALWAYS TRUE. Downstream MUST NOT use: will, certain, definitely, guaranteed, confirmed, inevitable."
        },
        "causality_allowed": {
          "type": "boolean",
          "const": false,
          "description": "ALWAYS FALSE. Downstream MUST NOT use: because, therefore, due to, as a result of, caused by."
        },
        "narrative_strength_cap": {
          "type": "string",
          "enum": ["soft", "medium", "strong"],
          "description": "Maximum permitted narrative strength. soft = market_structure_confidence low. strong = high."
        },
        "headline_safe": {
          "type": "boolean",
          "description": "False if uncertainty_flag=true or liquidity_confidence=low. True otherwise."
        },
        "probability_statement_template": {
          "type": "string",
          "description": "Pre-approved template for probability statement. e.g. 'Markets currently price a ~{pct}% probability of [OUTCOME], based on {source}. This reflects market prices, not confirmed outcomes.'"
        },
        "blocked_phrases": {
          "type": "array",
          "items": { "type": "string" },
          "description": "Explicit phrase blocklist derived from certainty and causality rules.",
          "example": ["will happen", "is certain", "definitely", "because of", "is guaranteed"]
        },
        "required_disclaimer": {
          "type": "string",
          "description": "Mandatory disclaimer to append to any consumer output. Populated when uncertainty_flag=true or headline_safe=false."
        }
      }
    },

    "section_d": {
      "type": "object",
      "description": "SECTION D — DEBUG EXPLANATION. Human-readable audit trail.",
      "required": ["explanation", "signal_chain"],
      "properties": {
        "explanation": {
          "type": "string",
          "description": "Human-readable explanation of signal derivation and confidence degradation decisions."
        },
        "signal_chain": {
          "type": "array",
          "description": "Ordered list of decisions made during trace computation.",
          "items": {
            "type": "object",
            "properties": {
              "step":      { "type": "string" },
              "input":     { "type": "string" },
              "decision":  { "type": "string" },
              "output":    { "type": "string" }
            }
          }
        },
        "warnings": {
          "type": "array",
          "items": { "type": "string" },
          "description": "List of active warnings that caused signal downgrades."
        }
      }
    }
  }
}
```

---

## 4. PSEUDO CODE

```python
# ============================================================
# POLYMARKET SEMANTIC TRACE PIPELINE
# NOT a trading system. NOT a prediction system.
# A semantic interpretation + editorial safety layer.
# ============================================================

# --- CONSTANTS ---

SPREAD_THRESHOLD_TIGHT    = 0.04
SPREAD_THRESHOLD_MODERATE = 0.10   # also = probability source switch point
SPREAD_THRESHOLD_WIDE     = 0.10

DEPTH_THRESHOLD_CRITICAL  = 500    # USDC — below this = dangerously illiquid
DEPTH_THRESHOLD_LOW       = 2000   # USDC
DEPTH_THRESHOLD_MEDIUM    = 10000  # USDC
DEPTH_THRESHOLD_HIGH      = 50000  # USDC

TRADE_ACTIVITY_LOW        = 10     # trades in 24h
TRADE_ACTIVITY_MODERATE   = 100
TRADE_STALE_HOURS         = 6      # last trade age threshold

UNCERTAINTY_SPREAD_TRIGGER = 0.12  # extra wide → hard uncertainty flag


# ============================================================
# LAYER 1: RAW SNAPSHOT CAPTURE
# ============================================================

function capture_raw_snapshot(market_id, token_id_yes, token_id_no):

    # Pull market metadata
    meta = api.get("/markets/{market_id}")
    event_id        = meta.event_id
    market_question = meta.question         # verbatim, no rephrasing
    end_date        = meta.end_date_utc

    # Pull YES orderbook
    yes_book = api.get("/book", tokenID=token_id_yes)
    best_bid_yes  = yes_book.bids[0].price  IF yes_book.bids ELSE null
    best_ask_yes  = yes_book.asks[0].price  IF yes_book.asks ELSE null

    IF best_bid_yes IS null OR best_ask_yes IS null:
        RAISE NoLiquidityError("YES side has no orderbook")

    midpoint_yes = (best_bid_yes + best_ask_yes) / 2
    spread_yes   = best_ask_yes - best_bid_yes

    # Depth = sum of quantity across top 5 levels (bid + ask)
    depth_yes = Σ(yes_book.bids[0:5].quantity) + Σ(yes_book.asks[0:5].quantity)

    # Pull NO orderbook
    no_book = api.get("/book", tokenID=token_id_no)
    best_bid_no  = no_book.bids[0].price   IF no_book.bids ELSE null
    best_ask_no  = no_book.asks[0].price   IF no_book.asks ELSE null
    midpoint_no  = (best_bid_no + best_ask_no) / 2   IF BOTH EXIST ELSE null
    spread_no    = best_ask_no - best_bid_no          IF BOTH EXIST ELSE null
    depth_no     = Σ(no_book.bids[0:5].quantity) + Σ(no_book.asks[0:5].quantity)

    # Pull last trade
    trade_data         = api.get("/last-trade-price", tokenID=token_id_yes)
    last_trade_price   = trade_data.price     IF trade_data EXISTS ELSE null
    last_trade_ts      = trade_data.timestamp IF trade_data EXISTS ELSE null

    # Pull 24h trade count
    history            = api.get("/trade-history", tokenID=token_id_yes, hours=24)
    trade_count_24h    = COUNT(history.trades)

    RETURN section_a = {
        event_id, market_id, market_question, end_date,
        token_id_yes, token_id_no,
        midpoint_price_yes  : midpoint_yes,
        last_trade_price_yes: last_trade_price,
        spread_yes, orderbook_depth_yes: depth_yes,
        best_bid_yes, best_ask_yes,
        midpoint_price_no: midpoint_no,
        spread_no, orderbook_depth_no: depth_no,
        last_trade_timestamp: last_trade_ts,
        trade_count_24h
    }


# ============================================================
# LAYER 2: SIGNAL EXTRACTION ENGINE
# ============================================================

function extract_signal(section_a):

    spread   = section_a.spread_yes
    midpoint = section_a.midpoint_price_yes
    last_t   = section_a.last_trade_price_yes

    # --- PROBABILITY SELECTION LOGIC ---
    # Core rule: wide spread = midpoint is unreliable
    # The midpoint of a wide spread is a statistical artifact, not a market signal

    IF spread > SPREAD_THRESHOLD_MODERATE:
        IF last_t IS NOT null:
            priced_probability = last_t
            probability_source = "last_trade"
            # Reason: spread > 0.10 makes midpoint unreliable;
            # last execution is actual market-clearing price
        ELSE:
            priced_probability = midpoint
            probability_source = "derived"
            # No last trade available — forced fallback, signal very weak
    ELSE:
        priced_probability = midpoint
        probability_source = "midpoint"
        # Tight/moderate spread → midpoint is the cleanest signal

    # --- SPREAD REGIME ---
    IF spread < SPREAD_THRESHOLD_TIGHT:
        spread_regime = "tight"
    ELIF spread < SPREAD_THRESHOLD_MODERATE:
        spread_regime = "moderate"
    ELSE:
        spread_regime = "wide"

    # --- MIDPOINT vs LAST TRADE DELTA ---
    IF last_t IS NOT null:
        delta = ABS(midpoint - last_t)
    ELSE:
        delta = null

    RETURN {
        priced_probability, probability_source,
        spread_regime,
        midpoint_vs_last_trade_delta: delta
    }


# ============================================================
# LAYER 3: CONFIDENCE EVALUATION MODULE
# ============================================================

function evaluate_confidence(section_a, signal):

    spread        = section_a.spread_yes
    depth         = section_a.orderbook_depth_yes
    trade_count   = section_a.trade_count_24h
    last_trade_ts = section_a.last_trade_timestamp
    spread_regime = signal.spread_regime

    # --- TRADE ACTIVITY LEVEL ---
    IF trade_count IS null OR trade_count == 0:
        trade_activity = "inactive"
    ELIF trade_count <= TRADE_ACTIVITY_LOW:
        trade_activity = "low"
    ELIF trade_count <= TRADE_ACTIVITY_MODERATE:
        trade_activity = "moderate"
    ELSE:
        trade_activity = "high"

    # --- LAST TRADE STALENESS ---
    IF last_trade_ts IS NOT null:
        hours_since_trade = (NOW() - last_trade_ts).hours
        is_stale = hours_since_trade > TRADE_STALE_HOURS
    ELSE:
        is_stale = true

    # --- LIQUIDITY CONFIDENCE ---
    # Polymarket-specific: depth alone is not enough — spread matters equally
    IF depth < DEPTH_THRESHOLD_LOW AND spread_regime == "wide":
        liquidity_confidence = "low"
    ELIF depth < DEPTH_THRESHOLD_LOW:
        liquidity_confidence = "low"    # low depth always caps at low
    ELIF depth < DEPTH_THRESHOLD_MEDIUM:
        IF spread_regime == "wide":
            liquidity_confidence = "low"    # medium depth + wide spread → downgrade
        ELSE:
            liquidity_confidence = "medium"
    ELIF depth >= DEPTH_THRESHOLD_HIGH AND spread_regime == "tight":
        liquidity_confidence = "high"
    ELSE:
        liquidity_confidence = "medium"

    # --- MARKET STRUCTURE CONFIDENCE (composite score 0.0–1.0) ---

    # Spread score: tighter = higher confidence
    IF spread_regime == "tight":
        spread_score = 1.0
    ELIF spread_regime == "moderate":
        spread_score = 0.6
    ELSE:
        spread_score = 0.2

    # Depth score: normalized to HIGH threshold
    depth_score = MIN(depth / DEPTH_THRESHOLD_HIGH, 1.0)

    # Activity score
    IF trade_activity == "high":
        activity_score = 1.0
    ELIF trade_activity == "moderate":
        activity_score = 0.7
    ELIF trade_activity == "low":
        activity_score = 0.3
    ELSE:
        activity_score = 0.0

    # Staleness penalty
    staleness_penalty = 0.2 IF is_stale ELSE 0.0

    # Weighted composite
    composite = (
        (spread_score   * 0.40) +
        (depth_score    * 0.35) +
        (activity_score * 0.25)
    ) - staleness_penalty

    composite = CLAMP(composite, 0.0, 1.0)

    IF composite >= 0.70:
        market_structure_confidence = "high"
    ELIF composite >= 0.40:
        market_structure_confidence = "medium"
    ELSE:
        market_structure_confidence = "low"

    # --- PROBABILITY CONFIDENCE ---
    # Separate from structure — focuses on the selected price signal
    IF signal.probability_source == "last_trade" AND is_stale:
        probability_confidence = "low"      # stale last trade + forced fallback
    ELIF signal.probability_source == "derived":
        probability_confidence = "low"      # forced derived = always low
    ELIF liquidity_confidence == "low":
        probability_confidence = "low"
    ELIF market_structure_confidence == "high" AND spread_regime == "tight":
        probability_confidence = "high"
    ELIF market_structure_confidence == "medium":
        probability_confidence = "medium"
    ELSE:
        probability_confidence = "low"

    # --- VOLATILITY REGIME ---
    delta = signal.midpoint_vs_last_trade_delta
    IF delta IS null:
        volatility_regime = "drifting"      # no trade data → uncertain
    ELIF delta > 0.10:
        volatility_regime = "volatile"
    ELIF delta > 0.03:
        volatility_regime = "drifting"
    ELSE:
        volatility_regime = "stable"

    # --- UNCERTAINTY FLAG ---
    # Hard flag: triggers editorial lockdown regardless of other signals
    uncertainty_flag = (
        spread > UNCERTAINTY_SPREAD_TRIGGER OR
        depth < DEPTH_THRESHOLD_CRITICAL    OR
        is_stale                            OR
        trade_activity == "inactive"        OR
        signal.probability_source == "derived"
    )

    RETURN {
        trade_activity_level       : trade_activity,
        liquidity_confidence,
        market_structure_confidence,
        probability_confidence,
        volatility_regime,
        uncertainty_flag
    }


# ============================================================
# LAYER 4: EDITORIAL SAFETY LAYER
# ============================================================

function build_editorial_safety(signal, confidence):

    pct    = ROUND(signal.priced_probability * 100, 1)
    source = signal.probability_source

    # certainty_language_block: ALWAYS TRUE. Never negotiable.
    certainty_language_block = true

    # causality_allowed: ALWAYS FALSE. Never negotiable.
    causality_allowed = false

    # narrative_strength_cap
    IF confidence.market_structure_confidence == "high":
        narrative_strength_cap = "strong"
    ELIF confidence.market_structure_confidence == "medium":
        narrative_strength_cap = "medium"
    ELSE:
        narrative_strength_cap = "soft"

    # headline_safe
    IF confidence.uncertainty_flag == true:
        headline_safe = false
    ELIF confidence.liquidity_confidence == "low":
        headline_safe = false
    ELSE:
        headline_safe = true

    # probability_statement_template
    # This template MUST be used verbatim by downstream consumers
    IF source == "midpoint":
        source_label = "orderbook midpoint pricing"
    ELIF source == "last_trade":
        source_label = "last executed trade price"
    ELSE:
        source_label = "derived estimate (low confidence)"

    IF headline_safe:
        template = (
            "Polymarket traders currently price approximately {pct}% odds of this outcome, "
            "based on {source_label}. "
            "This reflects speculative market prices, not confirmed outcomes or expert forecasts."
        )
    ELSE:
        template = (
            "Polymarket data suggests roughly {pct}% market-implied probability for this outcome, "
            "based on {source_label}. "
            "Note: current market liquidity is limited; this signal carries elevated uncertainty "
            "and should not be used as a primary editorial source."
        )

    template = template.format(pct=pct, source_label=source_label)

    blocked_phrases = [
        "will happen", "will occur", "is certain", "is guaranteed",
        "definitely", "confirmed", "inevitable", "no doubt",
        "because of", "due to", "as a result of", "therefore",
        "caused by", "leading to"
    ]

    required_disclaimer = null
    IF NOT headline_safe:
        required_disclaimer = (
            "DISCLAIMER: Polymarket prices reflect speculative market activity and "
            "should not be interpreted as predictions, expert assessments, or confirmed facts."
        )

    RETURN {
        certainty_language_block,
        causality_allowed,
        narrative_strength_cap,
        headline_safe,
        probability_statement_template: template,
        blocked_phrases,
        required_disclaimer
    }


# ============================================================
# LAYER 5: DEBUG EXPLAINER + TRACE ASSEMBLER
# ============================================================

function build_debug_explanation(section_a, signal, confidence, editorial):

    lines = []
    signal_chain = []
    warnings = []

    # Step 1: probability source decision
    IF section_a.spread_yes > SPREAD_THRESHOLD_MODERATE:
        lines.append(
            f"Spread is {section_a.spread_yes:.3f} (>{SPREAD_THRESHOLD_MODERATE}): "
            f"midpoint rejected as unreliable. Using last_trade_price instead."
        )
        signal_chain.append({
            step: "Probability Source Selection",
            input: f"spread={section_a.spread_yes:.3f}",
            decision: "spread > 0.10 threshold triggered",
            output: f"probability_source=last_trade, priced_probability={signal.priced_probability:.3f}"
        })
        IF section_a.last_trade_price_yes IS null:
            warnings.append("WARNING: spread > 0.10 but no last_trade exists — falling back to midpoint (derived mode)")
    ELSE:
        lines.append(
            f"Spread is {section_a.spread_yes:.3f} (≤{SPREAD_THRESHOLD_MODERATE}): "
            f"midpoint used as probability signal."
        )
        signal_chain.append({
            step: "Probability Source Selection",
            input: f"spread={section_a.spread_yes:.3f}",
            decision: "spread within threshold",
            output: f"probability_source=midpoint, priced_probability={signal.priced_probability:.3f}"
        })

    # Step 2: spread regime
    lines.append(f"Spread regime: {signal.spread_regime}.")
    signal_chain.append({
        step: "Spread Regime Classification",
        input: f"spread={section_a.spread_yes:.3f}",
        decision: f"classified as {signal.spread_regime}",
        output: f"spread_regime={signal.spread_regime}"
    })

    # Step 3: depth
    lines.append(f"Orderbook depth (YES side): {section_a.orderbook_depth_yes:.0f} USDC.")
    IF section_a.orderbook_depth_yes < DEPTH_THRESHOLD_LOW:
        lines.append("Depth is below low threshold. Signal confidence downgraded.")
        warnings.append(f"Low orderbook depth: {section_a.orderbook_depth_yes:.0f} USDC < {DEPTH_THRESHOLD_LOW} USDC threshold")

    # Step 4: liquidity confidence
    lines.append(f"Liquidity confidence: {confidence.liquidity_confidence}.")
    signal_chain.append({
        step: "Liquidity Confidence",
        input: f"depth={section_a.orderbook_depth_yes:.0f}, spread_regime={signal.spread_regime}",
        decision: f"evaluated composite liquidity",
        output: f"liquidity_confidence={confidence.liquidity_confidence}"
    })

    # Step 5: uncertainty flag
    IF confidence.uncertainty_flag:
        lines.append("UNCERTAINTY FLAG ACTIVE: editorial restrictions applied.")
        warnings.append("uncertainty_flag=true — headline_safe=false, required_disclaimer active")

    # Step 6: editorial cap
    lines.append(
        f"Editorial safety: narrative_strength_cap={editorial.narrative_strength_cap}, "
        f"headline_safe={editorial.headline_safe}."
    )

    explanation = " ".join(lines)

    RETURN {
        explanation,
        signal_chain,
        warnings
    }


# ============================================================
# MASTER ORCHESTRATOR
# ============================================================

function run_trace_pipeline(market_id, token_id_yes, token_id_no):

    section_a  = capture_raw_snapshot(market_id, token_id_yes, token_id_no)
    signal     = extract_signal(section_a)
    confidence = evaluate_confidence(section_a, signal)
    editorial  = build_editorial_safety(signal, confidence)
    debug      = build_debug_explanation(section_a, signal, confidence, editorial)

    section_b = {
        priced_probability              : signal.priced_probability,
        probability_source              : signal.probability_source,
        probability_confidence          : confidence.probability_confidence,
        spread_regime                   : signal.spread_regime,
        liquidity_confidence            : confidence.liquidity_confidence,
        market_structure_confidence     : confidence.market_structure_confidence,
        trade_activity_level            : confidence.trade_activity_level,
        volatility_regime               : confidence.volatility_regime,
        uncertainty_flag                : confidence.uncertainty_flag,
        midpoint_vs_last_trade_delta    : signal.midpoint_vs_last_trade_delta
    }

    section_c = editorial

    section_d = debug

    trace = {
        meta: {
            trace_id        : generate_uuid_v4(),
            generated_at    : NOW().isoformat(),
            pipeline_version: "1.0.0",
            market_id       : market_id
        },
        section_a,
        section_b,
        section_c,
        section_d
    }

    validate_schema(trace)   # fail hard if schema incomplete

    WRITE trace TO "trace_{market_id}_{timestamp}.json"

    RETURN trace
```

---

## 5. EXAMPLE TRACE OUTPUT

```json
{
  "meta": {
    "trace_id": "f3a91c02-84dd-4e5b-b2a1-9c3d7f1e0a44",
    "generated_at": "2026-04-10T14:22:05Z",
    "pipeline_version": "1.0.0",
    "market_id": "0xc5d2460186f7233c927e7db2dcc703c0e500b653923b7ae3"
  },

  "section_a": {
    "event_id":              "0xabc123def456...",
    "market_id":             "0xc5d2460186f7...",
    "market_question":       "Will the Federal Reserve cut rates in May 2026?",
    "end_date":              "2026-05-01T23:59:59Z",
    "token_id_yes":          "71321045679252212594626385532706912750332728571942532289631379312455583992563",
    "token_id_no":           "52114319501245915516055106046884209969926127482827954674443846427813813222426",
    "midpoint_price_yes":    0.62,
    "last_trade_price_yes":  0.58,
    "spread_yes":            0.14,
    "orderbook_depth_yes":   1800,
    "best_bid_yes":          0.55,
    "best_ask_yes":          0.69,
    "midpoint_price_no":     0.38,
    "spread_no":             0.16,
    "orderbook_depth_no":    1200,
    "last_trade_timestamp":  "2026-04-10T11:45:00Z",
    "trade_count_24h":       7
  },

  "section_b": {
    "priced_probability":           0.58,
    "probability_source":           "last_trade",
    "probability_confidence":       "low",
    "spread_regime":                "wide",
    "liquidity_confidence":         "low",
    "market_structure_confidence":  "low",
    "trade_activity_level":         "low",
    "volatility_regime":            "volatile",
    "uncertainty_flag":             true,
    "midpoint_vs_last_trade_delta": 0.04
  },

  "section_c": {
    "certainty_language_block":       true,
    "causality_allowed":              false,
    "narrative_strength_cap":         "soft",
    "headline_safe":                  false,
    "probability_statement_template": "Polymarket data suggests roughly 58.0% market-implied probability for this outcome, based on last executed trade price. Note: current market liquidity is limited; this signal carries elevated uncertainty and should not be used as a primary editorial source.",
    "blocked_phrases": [
      "will happen", "will occur", "is certain", "is guaranteed",
      "definitely", "confirmed", "inevitable", "no doubt",
      "because of", "due to", "as a result of", "therefore",
      "caused by", "leading to"
    ],
    "required_disclaimer": "DISCLAIMER: Polymarket prices reflect speculative market activity and should not be interpreted as predictions, expert assessments, or confirmed facts."
  },

  "section_d": {
    "explanation": "Spread is 0.140 (>0.10): midpoint rejected as unreliable. Using last_trade_price instead. Spread regime: wide. Orderbook depth (YES side): 1800 USDC. Depth is below low threshold. Signal confidence downgraded. Liquidity confidence: low. UNCERTAINTY FLAG ACTIVE: editorial restrictions applied. Editorial safety: narrative_strength_cap=soft, headline_safe=false.",
    "signal_chain": [
      {
        "step":     "Probability Source Selection",
        "input":    "spread=0.140",
        "decision": "spread > 0.10 threshold triggered",
        "output":   "probability_source=last_trade, priced_probability=0.580"
      },
      {
        "step":     "Spread Regime Classification",
        "input":    "spread=0.140",
        "decision": "classified as wide",
        "output":   "spread_regime=wide"
      },
      {
        "step":     "Liquidity Confidence",
        "input":    "depth=1800, spread_regime=wide",
        "decision": "depth < 2000 AND spread=wide → low",
        "output":   "liquidity_confidence=low"
      }
    ],
    "warnings": [
      "Low orderbook depth: 1800 USDC < 2000 USDC threshold",
      "uncertainty_flag=true — headline_safe=false, required_disclaimer active"
    ]
  }
}
```

---

## 6. WHY THIS FIXES THE SEMANTIC LAYER PROBLEM

### Problem 1: Price ≠ Truth
**What breaks without this layer:**
A naive system reads `midpoint_price_yes = 0.62` and writes "62% chance of rate cut."
That number is not a probability. It is the midpoint between a bid and ask that may be 14 cents apart.

**What this layer does:**
Section B forces explicit labeling of `priced_probability` — a price-derived signal — never a ground truth probability. Section C injects mandatory probability statement templates that frame numbers as *market prices*, not facts. The `certainty_language_block` prevents any downstream consumer from asserting certainty.

### Problem 2: Probability ≠ Certainty
**What breaks without this layer:**
A probability of 0.90 is treated as "will happen." Editors write "X is expected to happen."

**What this layer does:**
`certainty_language_block = true` (always, unconditionally) fires before any output reaches a text generator. The `narrative_strength_cap` limits how assertively a downstream system can write — even a 0.95 priced_probability with low liquidity is capped at "soft" narrative.

### Problem 3: Liquidity Matters — Ignored by Naive Systems
**What breaks without this layer:**
A market with 2 trades in 24 hours and a 0.20 spread produces a midpoint that looks numerically identical to a deep, liquid market. The price *appears* informative but is noise.

**What this layer does:**
`liquidity_confidence` and `orderbook_depth` are first-class signals. A low-liquidity market immediately degrades `probability_confidence`, flips `headline_safe = false`, and attaches `required_disclaimer`. The system refuses to let a thin market masquerade as a strong signal.

### Problem 4: Spread Matters — The Midpoint Trap
**What breaks without this layer:**
A spread of 0.30 (bids at 0.40, asks at 0.70) produces a midpoint of 0.55. The system reports "55% probability." This is meaningless — the market has no consensus, it has disagreement expressed as a wide gap.

**What this layer does:**
The `Probability Selection Logic` is explicit and Polymarket-specific: if `spread > 0.10`, midpoint is rejected and `last_trade_price` is used instead. The `spread_regime` classifier ensures this is always visible in the trace. Any consumer can audit exactly why a number was selected.

### Problem 5: Last Trade vs Midpoint Matters
**What breaks without this layer:**
Last trade at 0.40, midpoint at 0.65. A naive system averages them or picks arbitrarily. Editorial output is inconsistent.

**What this layer does:**
`midpoint_vs_last_trade_delta` makes the divergence explicit. A delta > 0.10 triggers `volatility_regime = volatile`. The selection logic is deterministic and always recorded in `section_d.signal_chain` — every decision is auditable.

### Problem 6: Editorial Hallucination
**What breaks without this layer:**
LLM-based news generators receive a probability number and invent a causal narrative: "Traders believe the Fed will cut because inflation data improved."

**What this layer does:**
`causality_allowed = false` is an explicit, machine-readable editorial constraint. `probability_statement_template` provides the *exact* permitted phrasing — downstream generators must use it verbatim or substitute within allowed bounds. The `blocked_phrases` list provides a filterable deny-list for output validation. The trace layer never generates a sentence; it constrains what sentences are permitted.

### Problem 7: Semantic Traceability
**What breaks without this layer:**
When an editorial error occurs ("We said 80%, market was at 40%"), there is no audit trail.

**What this layer does:**
Every trace is a persistent JSON with a `trace_id`, `generated_at`, and full `signal_chain` showing every input, decision, and output. Post-hoc debugging is exact: you can replay what the market looked like at the moment of publication and why the system made each decision.

---

## CORE DESIGN PHILOSOPHY

```
┌─────────────────────────────────────────────────────────┐
│                                                         │
│   PRICE  ≠  PROBABILITY  ≠  TRUTH  ≠  CERTAINTY        │
│                                                         │
│   A Polymarket price is:                                │
│   → An equilibrium between buyers and sellers          │
│   → At a specific moment                               │
│   → In a market of specific depth                      │
│   → With a specific spread                             │
│   → Based on the last execution or current book        │
│                                                         │
│   It is NOT:                                            │
│   → A scientific probability estimate                  │
│   → An expert prediction                               │
│   → A confirmed outcome                                │
│   → A causal explanation                               │
│                                                         │
│   Every field in this trace exists to enforce          │
│   that distinction at the system level.                │
│                                                         │
└─────────────────────────────────────────────────────────┘
```
