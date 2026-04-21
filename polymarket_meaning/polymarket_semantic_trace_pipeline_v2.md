# Polymarket Semantic Trace Pipeline — v2.0
## Production-Grade Upgrade: Cross-Outcome Consistency + Resolution Proximity + Orderbook Imbalance

> **This is a semantic interpretation and editorial safety layer.**
> It is NOT a trading system. It is NOT a prediction system.
> It does not generate news, headlines, or causal narratives.
> It produces one machine-readable, human-auditable TRACE JSON per market.

---

## WHAT CHANGED IN v2.0

v1.0 evaluated a market from the perspective of a single token (YES side) in isolation.
v2.0 adds three layers that catch failure modes v1.0 was blind to:

| New Layer | Failure Mode Caught |
|---|---|
| Cross-Outcome Consistency | YES + NO prices don't sum to 1.0 — arbitrage gap signals broken market |
| Resolution Proximity | Far-future markets signal more noise than near-resolution markets |
| Orderbook Imbalance | Book is one-sided — midpoint is not where real prices are |

All three layers feed into the **confidence recalculation cascade** that upgrades or downgrades `probability_confidence`, `market_structure_confidence`, `liquidity_confidence`, `uncertainty_flag`, and `narrative_strength_cap`.

---

## 1. UPDATED ARCHITECTURE

```
┌────────────────────────────────────────────────────────────────────────────┐
│              POLYMARKET SEMANTIC TRACE PIPELINE  v2.0                      │
│                                                                            │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 0 — SOURCE (unchanged)                                         │ │
│  │  Polymarket CLOB REST API (api.polymarket.com)                        │ │
│  │  • /markets/{conditionId}         → market metadata + end_date        │ │
│  │  • /book?tokenID={tokenId}        → live orderbook (YES + NO)         │ │
│  │  • /last-trade-price?tokenID={}   → last execution price              │ │
│  │  • /midpoint?tokenID={}           → midpoint snapshot                 │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 1 — RAW SNAPSHOT CAPTURE (unchanged)                           │ │
│  │  → best_bid_yes/no, best_ask_yes/no                                   │ │
│  │  → midpoint_yes/no, spread_yes/no, depth_yes/no                       │ │
│  │  → bid_depth_yes, ask_depth_yes  [NEW: split depth for imbalance]     │ │
│  │  → last_trade_price_yes, last_trade_timestamp, trade_count_24h        │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 2 — SIGNAL EXTRACTION ENGINE (unchanged)                       │ │
│  │  → priced_probability, probability_source (midpoint | last_trade)     │ │
│  │  → spread_regime (tight / moderate / wide)                            │ │
│  │  → midpoint_vs_last_trade_delta                                       │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 2A — CROSS-OUTCOME CONSISTENCY LAYER  [NEW]                    │ │
│  │  Inputs: midpoint_price_yes, midpoint_price_no                        │ │
│  │                                                                       │ │
│  │  yes_no_midpoint_sum = midpoint_yes + midpoint_no                     │ │
│  │  arbitrage_gap       = |sum - 1.0|                                    │ │
│  │                                                                       │ │
│  │  gap < 0.02  → consistency = "high"                                   │ │
│  │  gap < 0.05  → consistency = "medium"                                 │ │
│  │  gap ≥ 0.05  → consistency = "low"                                    │ │
│  │                                                                       │ │
│  │  Downstream effects if consistency = "low":                           │ │
│  │    • probability_confidence → downgrade                               │ │
│  │    • market_structure_confidence → downgrade                          │ │
│  │    • uncertainty_flag = true (forced)                                 │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 2B — RESOLUTION PROXIMITY LAYER  [NEW]                         │ │
│  │  Inputs: end_date, now()                                              │ │
│  │                                                                       │ │
│  │  time_to_resolution_hours = (end_date - now()) / 3600                 │ │
│  │                                                                       │ │
│  │  hours < 6    → "imminent"                                            │ │
│  │  hours < 24   → "near"                                                │ │
│  │  hours < 168  → "medium"                                              │ │
│  │  hours ≥ 168  → "far"                                                 │ │
│  │                                                                       │ │
│  │  Semantic effects:                                                    │ │
│  │    imminent → probability_confidence eligible for boost               │ │
│  │    far      → narrative_strength_cap capped at "soft"                 │ │
│  │    far + low liquidity → uncertainty_flag = true (forced)             │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 2C — ORDERBOOK IMBALANCE DETECTOR  [NEW]                       │ │
│  │  Inputs: bid_depth_yes, ask_depth_yes                                 │ │
│  │                                                                       │ │
│  │  bid_ask_depth_ratio = bid_depth_yes / ask_depth_yes                  │ │
│  │                                                                       │ │
│  │  ratio > 3 or < 0.33  → imbalance = "high"                           │ │
│  │  ratio > 2 or < 0.50  → imbalance = "medium"                         │ │
│  │  else                 → imbalance = "balanced"                        │ │
│  │                                                                       │ │
│  │  Downstream effects if imbalance = "high":                            │ │
│  │    • liquidity_confidence → downgrade                                 │ │
│  │    • probability_confidence → downgrade                               │ │
│  │    • uncertainty_flag = true (forced)                                 │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 3 — CONFIDENCE EVALUATION MODULE  [UPDATED]                    │ │
│  │  Now receives signals from ALL three new layers                       │ │
│  │  Runs full confidence recalculation cascade:                          │ │
│  │                                                                       │ │
│  │  1. Base confidence (v1.0): spread, depth, activity, staleness        │ │
│  │  2. Apply cross-outcome penalty    (if consistency = low/medium)      │ │
│  │  3. Apply resolution proximity     (boost if imminent / cap if far)   │ │
│  │  4. Apply imbalance penalty        (if imbalance = high/medium)       │ │
│  │  5. Resolve final uncertainty_flag (OR of all flag-triggering events) │ │
│  │                                                                       │ │
│  │  Outputs: liquidity_confidence, market_structure_confidence,          │ │
│  │           probability_confidence, uncertainty_flag,                   │ │
│  │           trade_activity_level, volatility_regime                     │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 4 — EDITORIAL SAFETY LAYER  [UPDATED]                          │ │
│  │  Now receives resolution_proximity as additional input                │ │
│  │  far markets → narrative_strength_cap hard-capped at "soft"           │ │
│  │  → certainty_language_block (always true)                             │ │
│  │  → causality_allowed (always false)                                   │ │
│  │  → narrative_strength_cap (now also gated by resolution_proximity)    │ │
│  │  → headline_safe                                                      │ │
│  │  → probability_statement_template                                     │ │
│  └───────────────────────────────────┬───────────────────────────────────┘ │
│                                      │                                     │
│                                      ▼                                     │
│  ┌───────────────────────────────────────────────────────────────────────┐ │
│  │  LAYER 5 — TRACE SERIALIZER (updated schema)                          │ │
│  │  Assembles: Section A + B + C + D → trace_{market_id}_{ts}.json      │ │
│  └───────────────────────────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. UPDATED DATA FLOW DIAGRAM

```
Polymarket CLOB API
        │
        ├── GET /markets/{conditionId}
        │       └─→ event_id, question, end_date, token_ids
        │
        ├── GET /book?tokenID={yes}
        │       └─→ bids[], asks[]
        │               ├─→ best_bid_yes, best_ask_yes
        │               ├─→ midpoint_yes = (bid + ask) / 2
        │               ├─→ spread_yes   = ask - bid
        │               ├─→ bid_depth_yes  = Σ(top5 bid qty)   [NEW split]
        │               └─→ ask_depth_yes  = Σ(top5 ask qty)   [NEW split]
        │                       └─→ orderbook_depth_yes = bid_depth + ask_depth
        │
        ├── GET /book?tokenID={no}
        │       └─→ best_bid_no, best_ask_no, midpoint_no,
        │           spread_no, orderbook_depth_no
        │
        ├── GET /last-trade-price?tokenID={yes}
        │       └─→ last_trade_price_yes, last_trade_timestamp
        │
        └── GET /trade-history?tokenID={yes}&hours=24
                └─→ trade_count_24h

                        │
                        ▼
           ┌────────────────────────┐
           │   SECTION A ASSEMBLED  │  ← raw, verbatim, no interpretation
           └───────────┬────────────┘
                       │
                       ├──────────────────────────────────────────────────────┐
                       │                                                      │
                       ▼                                                      │
           ┌────────────────────────────────────┐                            │
           │   PROBABILITY SELECTION LOGIC       │                            │
           │   spread > 0.10?                   │                            │
           │     YES → source = last_trade       │                            │
           │     NO  → source = midpoint         │                            │
           └───────────┬────────────────────────┘                            │
                       │                                                      │
                       ▼                                                      ▼
           ┌───────────────────────┐    ┌────────────────────────────────────┐
           │  SPREAD REGIME        │    │  LAYER 2A: CROSS-OUTCOME CHECK  [NEW]│
           │  tight/moderate/wide  │    │                                    │
           └───────────┬───────────┘    │  sum = midpoint_yes + midpoint_no  │
                       │               │  gap = |sum - 1.0|                  │
                       │               │  gap < 0.02 → "high"               │
                       │               │  gap < 0.05 → "medium"             │
                       │               │  gap ≥ 0.05 → "low"                │
                       │               │                                    │
                       │               │  IF low:                           │
                       │               │    prob_conf↓  struct_conf↓         │
                       │               │    uncertainty_flag = true          │
                       │               └───────────────────┬────────────────┘
                       │                                   │
                       │               ┌───────────────────┘
                       │               │
                       │               ▼
                       │    ┌────────────────────────────────────────────────┐
                       │    │  LAYER 2B: RESOLUTION PROXIMITY  [NEW]         │
                       │    │                                                │
                       │    │  hours = end_date - now()                      │
                       │    │  hours < 6   → "imminent"                     │
                       │    │  hours < 24  → "near"                         │
                       │    │  hours < 168 → "medium"                       │
                       │    │  hours ≥ 168 → "far"                          │
                       │    │                                                │
                       │    │  imminent → prob_conf eligible for boost      │
                       │    │  far      → narrative_cap capped "soft"        │
                       │    │  far+low liq → uncertainty_flag = true        │
                       │    └───────────────────┬────────────────────────────┘
                       │                        │
                       │               ┌────────┘
                       │               │
                       │               ▼
                       │    ┌────────────────────────────────────────────────┐
                       │    │  LAYER 2C: ORDERBOOK IMBALANCE  [NEW]          │
                       │    │                                                │
                       │    │  ratio = bid_depth_yes / ask_depth_yes         │
                       │    │  ratio > 3 or < 0.33  → "high"                │
                       │    │  ratio > 2 or < 0.50  → "medium"              │
                       │    │  else                 → "balanced"             │
                       │    │                                                │
                       │    │  IF high:                                      │
                       │    │    liq_conf↓  prob_conf↓                       │
                       │    │    uncertainty_flag = true                     │
                       │    └───────────────────┬────────────────────────────┘
                       │                        │
                       └────────────┬───────────┘
                                    │
                                    ▼
                       ┌────────────────────────────────────┐
                       │  CONFIDENCE RECALCULATION CASCADE  │
                       │  (Layer 3 — updated)               │
                       │                                    │
                       │  1. base_score(spread,depth,activ) │
                       │  2. cross_outcome_penalty()        │
                       │  3. resolution_proximity_effect()  │
                       │  4. imbalance_penalty()            │
                       │  5. final uncertainty_flag = OR(   │
                       │       stale, low_depth, wide_spread│
                       │       low_consistency, far+illiq,  │
                       │       high_imbalance)              │
                       └───────────────┬────────────────────┘
                                       │
                                       ▼
                       ┌────────────────────────────────────┐
                       │   SECTION B ASSEMBLED  [UPDATED]   │
                       │   + yes_no_midpoint_sum            │
                       │   + arbitrage_gap                  │
                       │   + cross_outcome_consistency      │
                       │   + time_to_resolution_hours       │
                       │   + resolution_proximity           │
                       │   + bid_depth_yes / ask_depth_yes  │
                       │   + bid_ask_depth_ratio            │
                       │   + orderbook_imbalance            │
                       └───────────────┬────────────────────┘
                                       │
                                       ▼
                       ┌────────────────────────────────────┐
                       │  EDITORIAL SAFETY LAYER  [UPDATED] │
                       │  resolution_proximity → cap check  │
                       └───────────────┬────────────────────┘
                                       │
                                       ▼
                       ┌────────────────────────────────────┐
                       │   SECTION C + D ASSEMBLED          │
                       └───────────────┬────────────────────┘
                                       │
                                       ▼
                           TRACE JSON  v2.0  SERIALIZED
```

---

## 3. UPDATED JSON SCHEMA

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "$id": "polymarket-semantic-trace/v2",
  "title": "PolymarketSemanticTrace_v2",
  "description": "v2.0: adds cross-outcome consistency, resolution proximity, orderbook imbalance. Semantic interpretation layer only — not a trading or prediction system.",
  "type": "object",
  "required": ["meta", "section_a", "section_b", "section_c", "section_d"],

  "properties": {

    "meta": {
      "type": "object",
      "required": ["trace_id", "generated_at", "pipeline_version", "market_id"],
      "properties": {
        "trace_id":          { "type": "string", "description": "UUID v4" },
        "generated_at":      { "type": "string", "format": "date-time" },
        "pipeline_version":  { "type": "string", "const": "2.0.0" },
        "market_id":         { "type": "string" }
      }
    },

    "section_a": {
      "type": "object",
      "description": "SECTION A — RAW POLYMARKET SNAPSHOT. Verbatim from API. No interpretation.",
      "required": [
        "event_id", "market_id", "market_question", "end_date",
        "token_id_yes", "token_id_no",
        "midpoint_price_yes", "last_trade_price_yes",
        "spread_yes", "orderbook_depth_yes",
        "bid_depth_yes", "ask_depth_yes",
        "best_bid_yes", "best_ask_yes",
        "midpoint_price_no", "spread_no", "orderbook_depth_no"
      ],
      "properties": {
        "event_id":              { "type": "string" },
        "market_id":             { "type": "string" },
        "market_question":       { "type": "string", "description": "Verbatim from Polymarket. Never rephrase." },
        "end_date":              { "type": "string", "format": "date-time" },
        "token_id_yes":          { "type": "string" },
        "token_id_no":           { "type": "string" },
        "midpoint_price_yes":    { "type": "number", "minimum": 0, "maximum": 1 },
        "last_trade_price_yes":  { "type": ["number", "null"], "minimum": 0, "maximum": 1 },
        "spread_yes":            { "type": "number", "minimum": 0 },
        "orderbook_depth_yes":   { "type": "number", "minimum": 0, "description": "bid_depth_yes + ask_depth_yes" },
        "bid_depth_yes": {
          "type": "number", "minimum": 0,
          "description": "[NEW] Sum of quantity (USDC) across top 5 bid levels for YES. Required for imbalance detection."
        },
        "ask_depth_yes": {
          "type": "number", "minimum": 0,
          "description": "[NEW] Sum of quantity (USDC) across top 5 ask levels for YES. Required for imbalance detection."
        },
        "best_bid_yes":          { "type": "number", "minimum": 0, "maximum": 1 },
        "best_ask_yes":          { "type": "number", "minimum": 0, "maximum": 1 },
        "midpoint_price_no":     { "type": "number", "minimum": 0, "maximum": 1 },
        "spread_no":             { "type": "number", "minimum": 0 },
        "orderbook_depth_no":    { "type": "number", "minimum": 0 },
        "last_trade_timestamp":  { "type": ["string", "null"], "format": "date-time" },
        "trade_count_24h":       { "type": ["integer", "null"], "minimum": 0 }
      }
    },

    "section_b": {
      "type": "object",
      "description": "SECTION B — SEMANTIC CORE. v2.0 adds 8 new fields from the three new layers.",
      "required": [
        "priced_probability", "probability_source", "probability_confidence",
        "spread_regime", "liquidity_confidence", "market_structure_confidence",
        "trade_activity_level", "volatility_regime", "uncertainty_flag",
        "yes_no_midpoint_sum", "arbitrage_gap", "cross_outcome_consistency",
        "time_to_resolution_hours", "resolution_proximity",
        "bid_depth_yes", "ask_depth_yes", "bid_ask_depth_ratio", "orderbook_imbalance"
      ],
      "properties": {

        "priced_probability": {
          "type": "number", "minimum": 0, "maximum": 1,
          "description": "Selected price-derived probability. NOT ground truth. NOT a forecast."
        },
        "probability_source": {
          "type": "string",
          "enum": ["midpoint", "last_trade", "derived"]
        },
        "probability_confidence": {
          "type": "string",
          "enum": ["low", "medium", "high"],
          "description": "Confidence in selected probability signal. Now affected by consistency, proximity, and imbalance layers."
        },
        "spread_regime": {
          "type": "string",
          "enum": ["tight", "moderate", "wide"]
        },
        "liquidity_confidence": {
          "type": "string",
          "enum": ["low", "medium", "high"],
          "description": "Now additionally degraded by orderbook imbalance."
        },
        "market_structure_confidence": {
          "type": "string",
          "enum": ["low", "medium", "high"],
          "description": "Now additionally degraded by cross-outcome consistency failures."
        },
        "trade_activity_level": {
          "type": "string",
          "enum": ["inactive", "low", "moderate", "high"]
        },
        "volatility_regime": {
          "type": "string",
          "enum": ["stable", "drifting", "volatile"]
        },
        "uncertainty_flag": {
          "type": "boolean",
          "description": "True if ANY of: wide spread, low depth, stale trade, low consistency, far+illiquid, high imbalance."
        },
        "midpoint_vs_last_trade_delta": {
          "type": ["number", "null"]
        },

        "yes_no_midpoint_sum": {
          "type": "number",
          "description": "[NEW] midpoint_yes + midpoint_no. In a frictionless binary market this should equal 1.0."
        },
        "arbitrage_gap": {
          "type": "number", "minimum": 0,
          "description": "[NEW] |yes_no_midpoint_sum - 1.0|. Deviation from theoretical parity. Gap signals market friction or manipulation."
        },
        "cross_outcome_consistency": {
          "type": "string",
          "enum": ["high", "medium", "low"],
          "description": "[NEW] high = gap < 0.02. medium = gap < 0.05. low = gap ≥ 0.05. Low consistency forces uncertainty_flag and confidence downgrades."
        },

        "time_to_resolution_hours": {
          "type": "number",
          "description": "[NEW] Hours remaining until end_date. Computed at trace generation time."
        },
        "resolution_proximity": {
          "type": "string",
          "enum": ["imminent", "near", "medium", "far"],
          "description": "[NEW] imminent = <6h. near = <24h. medium = <168h (7d). far = ≥168h. Affects confidence and narrative cap."
        },

        "bid_depth_yes": {
          "type": "number", "minimum": 0,
          "description": "[NEW] Bid-side depth for YES token (top 5 levels, USDC)."
        },
        "ask_depth_yes": {
          "type": "number", "minimum": 0,
          "description": "[NEW] Ask-side depth for YES token (top 5 levels, USDC)."
        },
        "bid_ask_depth_ratio": {
          "type": "number",
          "description": "[NEW] bid_depth_yes / ask_depth_yes. Ratio near 1.0 = balanced book. Extreme values signal one-sided pressure."
        },
        "orderbook_imbalance": {
          "type": "string",
          "enum": ["balanced", "medium", "high"],
          "description": "[NEW] high = ratio > 3 or < 0.33. medium = ratio > 2 or < 0.5. balanced = else. High imbalance makes midpoint unreliable even within tight spread."
        }
      }
    },

    "section_c": {
      "type": "object",
      "description": "SECTION C — EDITORIAL SAFETY LAYER. Resolution proximity now gates narrative_strength_cap.",
      "required": [
        "certainty_language_block", "causality_allowed",
        "narrative_strength_cap", "headline_safe",
        "probability_statement_template"
      ],
      "properties": {
        "certainty_language_block": {
          "type": "boolean", "const": true
        },
        "causality_allowed": {
          "type": "boolean", "const": false
        },
        "narrative_strength_cap": {
          "type": "string",
          "enum": ["soft", "medium", "strong"],
          "description": "Updated logic: far resolution → hard cap at soft regardless of confidence. Imminent may permit medium or strong."
        },
        "headline_safe": {
          "type": "boolean",
          "description": "False if uncertainty_flag=true OR liquidity_confidence=low OR cross_outcome_consistency=low."
        },
        "probability_statement_template": {
          "type": "string"
        },
        "blocked_phrases": {
          "type": "array",
          "items": { "type": "string" }
        },
        "required_disclaimer": {
          "type": ["string", "null"]
        },
        "proximity_note": {
          "type": ["string", "null"],
          "description": "[NEW] If resolution_proximity=far, appended note that market is early-stage and prices may be highly speculative."
        }
      }
    },

    "section_d": {
      "type": "object",
      "description": "SECTION D — DEBUG EXPLANATION. Now includes reasoning for all three new layers.",
      "required": ["explanation", "signal_chain"],
      "properties": {
        "explanation": { "type": "string" },
        "signal_chain": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": {
              "step":     { "type": "string" },
              "input":    { "type": "string" },
              "decision": { "type": "string" },
              "output":   { "type": "string" }
            }
          }
        },
        "warnings": {
          "type": "array",
          "items": { "type": "string" }
        }
      }
    }
  }
}
```

---

## 4. UPDATED PSEUDO CODE

```python
# ============================================================
# POLYMARKET SEMANTIC TRACE PIPELINE  v2.0
# NOT a trading system. NOT a prediction system.
# Semantic interpretation + editorial safety layer only.
# ============================================================

# --- CONSTANTS (v1.0 unchanged) ---
SPREAD_THRESHOLD_TIGHT     = 0.04
SPREAD_THRESHOLD_MODERATE  = 0.10
UNCERTAINTY_SPREAD_TRIGGER = 0.12
DEPTH_THRESHOLD_CRITICAL   = 500
DEPTH_THRESHOLD_LOW        = 2000
DEPTH_THRESHOLD_MEDIUM     = 10000
DEPTH_THRESHOLD_HIGH       = 50000
TRADE_ACTIVITY_LOW         = 10
TRADE_ACTIVITY_MODERATE    = 100
TRADE_STALE_HOURS          = 6

# --- NEW CONSTANTS (v2.0) ---
CONSISTENCY_HIGH_THRESHOLD  = 0.02  # arbitrage_gap < this → high
CONSISTENCY_MED_THRESHOLD   = 0.05  # arbitrage_gap < this → medium
PROXIMITY_IMMINENT_HOURS    = 6
PROXIMITY_NEAR_HOURS        = 24
PROXIMITY_MEDIUM_HOURS      = 168   # 7 days
IMBALANCE_HIGH_RATIO_UPPER  = 3.0
IMBALANCE_HIGH_RATIO_LOWER  = 0.33
IMBALANCE_MED_RATIO_UPPER   = 2.0
IMBALANCE_MED_RATIO_LOWER   = 0.50


# ============================================================
# LAYER 1: RAW SNAPSHOT CAPTURE  [UPDATED]
# ============================================================

function capture_raw_snapshot(market_id, token_id_yes, token_id_no):

    meta = api.get("/markets/{market_id}")
    event_id        = meta.event_id
    market_question = meta.question
    end_date        = meta.end_date_utc

    # YES orderbook — now split bid/ask depth separately [NEW]
    yes_book     = api.get("/book", tokenID=token_id_yes)
    best_bid_yes = yes_book.bids[0].price IF yes_book.bids ELSE RAISE NoLiquidityError
    best_ask_yes = yes_book.asks[0].price IF yes_book.asks ELSE RAISE NoLiquidityError

    midpoint_yes  = (best_bid_yes + best_ask_yes) / 2
    spread_yes    = best_ask_yes - best_bid_yes

    bid_depth_yes = Σ(yes_book.bids[0:5].quantity)   # [NEW: separate bid depth]
    ask_depth_yes = Σ(yes_book.asks[0:5].quantity)   # [NEW: separate ask depth]
    depth_yes     = bid_depth_yes + ask_depth_yes

    # NO orderbook (for cross-outcome consistency) [partially new use]
    no_book      = api.get("/book", tokenID=token_id_no)
    best_bid_no  = no_book.bids[0].price IF no_book.bids ELSE null
    best_ask_no  = no_book.asks[0].price IF no_book.asks ELSE null
    midpoint_no  = (best_bid_no + best_ask_no) / 2 IF BOTH EXIST ELSE null
    spread_no    = best_ask_no - best_bid_no        IF BOTH EXIST ELSE null
    depth_no     = Σ(no_book.bids[0:5].qty) + Σ(no_book.asks[0:5].qty)

    trade_data        = api.get("/last-trade-price", tokenID=token_id_yes)
    last_trade_price  = trade_data.price     IF EXISTS ELSE null
    last_trade_ts     = trade_data.timestamp IF EXISTS ELSE null

    history        = api.get("/trade-history", tokenID=token_id_yes, hours=24)
    trade_count    = COUNT(history.trades)

    RETURN section_a = {
        event_id, market_id, market_question, end_date,
        token_id_yes, token_id_no,
        midpoint_price_yes : midpoint_yes,
        last_trade_price_yes: last_trade_price,
        spread_yes, orderbook_depth_yes: depth_yes,
        bid_depth_yes,     # [NEW]
        ask_depth_yes,     # [NEW]
        best_bid_yes, best_ask_yes,
        midpoint_price_no: midpoint_no,
        spread_no, orderbook_depth_no: depth_no,
        last_trade_timestamp: last_trade_ts,
        trade_count_24h: trade_count
    }


# ============================================================
# LAYER 2A: CROSS-OUTCOME CONSISTENCY  [NEW]
# ============================================================
#
# WHY THIS EXISTS:
# In a frictionless binary market: P(YES) + P(NO) = 1.0 exactly.
# When yes_midpoint + no_midpoint ≠ 1.0, the deviation (arbitrage_gap)
# reveals market friction, illiquidity, or potential manipulation.
# A gap of 0.08 means a rational arbitrageur could buy both sides
# for 1.08 and collect $0.08 at resolution — the fact that they haven't
# signals the market is too thin or too expensive to arbitrage,
# which means the prices are NOT reliable probability signals.
# ============================================================

function evaluate_cross_outcome_consistency(section_a):

    IF section_a.midpoint_price_yes IS null OR section_a.midpoint_price_no IS null:
        RETURN {
            yes_no_midpoint_sum     : null,
            arbitrage_gap           : null,
            cross_outcome_consistency: "low",
            consistency_reason      : "NO side midpoint unavailable"
        }

    sum = section_a.midpoint_price_yes + section_a.midpoint_price_no
    gap = ABS(sum - 1.0)

    IF gap < CONSISTENCY_HIGH_THRESHOLD:
        consistency = "high"
    ELIF gap < CONSISTENCY_MED_THRESHOLD:
        consistency = "medium"
    ELSE:
        consistency = "low"

    RETURN {
        yes_no_midpoint_sum      : ROUND(sum, 4),
        arbitrage_gap            : ROUND(gap, 4),
        cross_outcome_consistency: consistency
    }


# ============================================================
# LAYER 2B: RESOLUTION PROXIMITY  [NEW]
# ============================================================
#
# WHY THIS EXISTS:
# A market 6 hours from resolution is behaving very differently
# from one 6 months out. Near-resolution markets have:
#   - More informed participants
#   - More recent information baked in
#   - Higher trade velocity
# Far-future markets have speculative, thin pricing.
# A 55% price on a market resolving in 3 years is noise.
# A 55% price on a market resolving in 4 hours is information.
# Resolution proximity is the missing time dimension in v1.0.
# ============================================================

function evaluate_resolution_proximity(section_a):

    now_utc = NOW()
    delta   = section_a.end_date - now_utc

    IF delta <= 0:
        hours = 0
        proximity = "imminent"   # already at resolution window
    ELSE:
        hours = delta.total_seconds() / 3600

    IF hours < PROXIMITY_IMMINENT_HOURS:
        proximity = "imminent"
    ELIF hours < PROXIMITY_NEAR_HOURS:
        proximity = "near"
    ELIF hours < PROXIMITY_MEDIUM_HOURS:
        proximity = "medium"
    ELSE:
        proximity = "far"

    RETURN {
        time_to_resolution_hours : ROUND(hours, 2),
        resolution_proximity     : proximity
    }


# ============================================================
# LAYER 2C: ORDERBOOK IMBALANCE DETECTOR  [NEW]
# ============================================================
#
# WHY THIS EXISTS:
# Midpoint = (best_bid + best_ask) / 2.
# But if 95% of the book is on the bid side and 5% on the ask,
# the midpoint is geometrically centered but informationally wrong.
# The true market pressure is to the bid.
# A bid-heavy book means buyers dominate but sellers are absent —
# which can mean: low liquidity, sentiment extreme, or imminent move.
# Any of these makes the midpoint unreliable as a probability estimate.
# bid_ask_depth_ratio surfaces this asymmetry explicitly.
# ============================================================

function evaluate_orderbook_imbalance(section_a):

    bid = section_a.bid_depth_yes
    ask = section_a.ask_depth_yes

    IF ask == 0 OR ask IS null:
        # Fully one-sided — extreme case
        ratio     = 999.0   # sentinel for infinite imbalance
        imbalance = "high"
        RETURN { bid_depth_yes: bid, ask_depth_yes: ask,
                 bid_ask_depth_ratio: ratio,
                 orderbook_imbalance: imbalance,
                 imbalance_reason: "ask side empty" }

    IF bid == 0 OR bid IS null:
        ratio     = 0.001   # sentinel
        imbalance = "high"
        RETURN { bid_depth_yes: bid, ask_depth_yes: ask,
                 bid_ask_depth_ratio: ratio,
                 orderbook_imbalance: imbalance,
                 imbalance_reason: "bid side empty" }

    ratio = ROUND(bid / ask, 4)

    IF ratio > IMBALANCE_HIGH_RATIO_UPPER OR ratio < IMBALANCE_HIGH_RATIO_LOWER:
        imbalance = "high"
    ELIF ratio > IMBALANCE_MED_RATIO_UPPER OR ratio < IMBALANCE_MED_RATIO_LOWER:
        imbalance = "medium"
    ELSE:
        imbalance = "balanced"

    RETURN {
        bid_depth_yes         : bid,
        ask_depth_yes         : ask,
        bid_ask_depth_ratio   : ratio,
        orderbook_imbalance   : imbalance
    }


# ============================================================
# LAYER 3: CONFIDENCE RECALCULATION CASCADE  [UPDATED]
# ============================================================
#
# v2.0 change: confidence scores are no longer computed from
# a single pass. They flow through a 4-stage cascade where each
# new layer can only degrade (or in the proximity case: boost)
# the scores set by the previous stage.
#
# Cascade order matters:
#   1. Base confidence (v1.0 logic)
#   2. Cross-outcome penalty
#   3. Resolution proximity effect
#   4. Imbalance penalty
#   5. Final uncertainty_flag = OR of all triggers
# ============================================================

function evaluate_confidence_v2(section_a, signal, consistency, proximity, imbalance):

    # ---- STAGE 1: BASE CONFIDENCE (v1.0 logic) ----

    trade_count   = section_a.trade_count_24h
    depth         = section_a.orderbook_depth_yes
    spread        = section_a.spread_yes
    last_trade_ts = section_a.last_trade_timestamp
    spread_regime = signal.spread_regime

    IF trade_count IS null OR trade_count == 0: trade_activity = "inactive"
    ELIF trade_count <= TRADE_ACTIVITY_LOW:     trade_activity = "low"
    ELIF trade_count <= TRADE_ACTIVITY_MODERATE:trade_activity = "moderate"
    ELSE:                                       trade_activity = "high"

    IF last_trade_ts IS NOT null:
        hours_stale = (NOW() - last_trade_ts).hours
        is_stale    = hours_stale > TRADE_STALE_HOURS
    ELSE:
        is_stale = true

    # Base liquidity
    IF depth < DEPTH_THRESHOLD_LOW AND spread_regime == "wide":
        base_liq = "low"
    ELIF depth < DEPTH_THRESHOLD_LOW:
        base_liq = "low"
    ELIF depth < DEPTH_THRESHOLD_MEDIUM:
        base_liq = "low" IF spread_regime == "wide" ELSE "medium"
    ELIF depth >= DEPTH_THRESHOLD_HIGH AND spread_regime == "tight":
        base_liq = "high"
    ELSE:
        base_liq = "medium"

    # Base market structure (composite score)
    spread_score   = 1.0 IF spread_regime == "tight" ELSE 0.6 IF "moderate" ELSE 0.2
    depth_score    = MIN(depth / DEPTH_THRESHOLD_HIGH, 1.0)
    IF trade_activity == "high":     activity_score = 1.0
    ELIF trade_activity == "moderate": activity_score = 0.7
    ELIF trade_activity == "low":    activity_score = 0.3
    ELSE:                            activity_score = 0.0

    staleness_penalty = 0.2 IF is_stale ELSE 0.0
    base_composite = CLAMP(
        (spread_score * 0.40) + (depth_score * 0.35) + (activity_score * 0.25) - staleness_penalty,
        0.0, 1.0
    )

    IF base_composite >= 0.70:   base_struct = "high"
    ELIF base_composite >= 0.40: base_struct = "medium"
    ELSE:                        base_struct = "low"

    # Base probability confidence
    IF signal.probability_source == "derived" OR is_stale:
        base_prob_conf = "low"
    ELIF base_liq == "low":
        base_prob_conf = "low"
    ELIF base_struct == "high" AND spread_regime == "tight":
        base_prob_conf = "high"
    ELIF base_struct == "medium":
        base_prob_conf = "medium"
    ELSE:
        base_prob_conf = "low"

    # volatility regime
    delta = signal.midpoint_vs_last_trade_delta
    IF delta IS null:          volatility_regime = "drifting"
    ELIF delta > 0.10:         volatility_regime = "volatile"
    ELIF delta > 0.03:         volatility_regime = "drifting"
    ELSE:                      volatility_regime = "stable"

    # uncertainty triggers (base)
    base_uncertainty = (
        spread > UNCERTAINTY_SPREAD_TRIGGER OR
        depth < DEPTH_THRESHOLD_CRITICAL    OR
        is_stale                            OR
        trade_activity == "inactive"        OR
        signal.probability_source == "derived"
    )

    # ---- STAGE 2: CROSS-OUTCOME CONSISTENCY PENALTY ----
    DOWNGRADE_ORDER = {"high": "medium", "medium": "low", "low": "low"}

    consistency_uncertainty = false

    IF consistency.cross_outcome_consistency == "low":
        base_prob_conf = DOWNGRADE_ORDER[base_prob_conf]
        base_struct    = DOWNGRADE_ORDER[base_struct]
        consistency_uncertainty = true
    ELIF consistency.cross_outcome_consistency == "medium":
        IF base_prob_conf == "high":
            base_prob_conf = "medium"   # medium consistency caps prob_conf at medium

    # ---- STAGE 3: RESOLUTION PROXIMITY EFFECT ----
    prox = proximity.resolution_proximity
    proximity_uncertainty = false

    IF prox == "imminent":
        # Boost: imminent markets carry information — allow one step upgrade
        # BUT only if other signals are not already degraded
        IF base_prob_conf == "medium" AND base_liq != "low":
            base_prob_conf = "high"
        # Structure confidence: no change — structure doesn't improve just because time is short
        # Narrative cap: imminent markets can use strong if structure is high
        proximity_narrative_override = null  # no forced cap for imminent
    ELIF prox == "near":
        proximity_narrative_override = null  # no cap
    ELIF prox == "medium":
        proximity_narrative_override = null  # no cap
    ELIF prox == "far":
        # Far markets: hard cap narrative at "soft"
        proximity_narrative_override = "soft"
        # Far + low liquidity: force uncertainty
        IF base_liq == "low":
            proximity_uncertainty = true

    # ---- STAGE 4: IMBALANCE PENALTY ----
    imbalance_uncertainty = false

    IF imbalance.orderbook_imbalance == "high":
        base_liq      = DOWNGRADE_ORDER[base_liq]
        base_prob_conf = DOWNGRADE_ORDER[base_prob_conf]
        imbalance_uncertainty = true
    ELIF imbalance.orderbook_imbalance == "medium":
        IF base_liq == "high":
            base_liq = "medium"     # medium imbalance caps liq at medium

    # ---- STAGE 5: FINAL UNCERTAINTY FLAG ----
    final_uncertainty_flag = (
        base_uncertainty        OR
        consistency_uncertainty OR
        proximity_uncertainty   OR
        imbalance_uncertainty
    )

    RETURN {
        trade_activity_level            : trade_activity,
        liquidity_confidence            : base_liq,
        market_structure_confidence     : base_struct,
        probability_confidence          : base_prob_conf,
        volatility_regime,
        uncertainty_flag                : final_uncertainty_flag,
        _proximity_narrative_override   : proximity_narrative_override  # internal signal for Layer 4
    }


# ============================================================
# LAYER 4: EDITORIAL SAFETY LAYER  [UPDATED]
# ============================================================

function build_editorial_safety_v2(signal, confidence, proximity):

    pct          = ROUND(signal.priced_probability * 100, 1)
    source       = signal.probability_source
    prox         = proximity.resolution_proximity
    prox_override = confidence._proximity_narrative_override

    # ALWAYS TRUE — never negotiable
    certainty_language_block = true

    # ALWAYS FALSE — never negotiable
    causality_allowed = false

    # --- NARRATIVE STRENGTH CAP ---
    # v2.0: resolution proximity can hard-cap regardless of structure confidence
    IF prox_override IS NOT null:
        # Proximity forces a cap (currently only "far" does this)
        narrative_strength_cap = prox_override   # = "soft" for far markets
    ELSE:
        # Standard logic from structure confidence
        IF confidence.market_structure_confidence == "high":
            narrative_strength_cap = "strong"
        ELIF confidence.market_structure_confidence == "medium":
            narrative_strength_cap = "medium"
        ELSE:
            narrative_strength_cap = "soft"

    # --- HEADLINE SAFE ---
    # v2.0: also fails on low cross-outcome consistency
    headline_safe = NOT (
        confidence.uncertainty_flag == true OR
        confidence.liquidity_confidence == "low"
    )
    # (uncertainty_flag already includes consistency and imbalance triggers)

    # --- PROBABILITY STATEMENT TEMPLATE ---
    IF source == "midpoint":
        source_label = "orderbook midpoint pricing"
    ELIF source == "last_trade":
        source_label = "last executed trade price"
    ELSE:
        source_label = "derived estimate (low confidence)"

    # Resolution context phrase
    IF prox == "imminent":
        prox_phrase = "with the market resolving imminently"
    ELIF prox == "near":
        prox_phrase = "with the market resolving within 24 hours"
    ELIF prox == "medium":
        prox_phrase = "with approximately {hours:.0f} hours remaining".format(
            hours=proximity.time_to_resolution_hours)
    ELSE:
        prox_phrase = "on a market still far from resolution"

    IF headline_safe:
        template = (
            "Polymarket traders currently price approximately {pct}% odds of this outcome, "
            "based on {source_label}, {prox_phrase}. "
            "This reflects speculative market prices, not confirmed outcomes or expert forecasts."
        )
    ELSE:
        template = (
            "Polymarket data suggests roughly {pct}% market-implied probability for this outcome, "
            "based on {source_label}, {prox_phrase}. "
            "Note: current market conditions carry elevated uncertainty — "
            "liquidity is limited and/or prices show internal inconsistency. "
            "This signal should not be used as a primary editorial source."
        )

    template = template.format(pct=pct, source_label=source_label, prox_phrase=prox_phrase)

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

    # Proximity note [NEW]
    proximity_note = null
    IF prox == "far":
        proximity_note = (
            "This market is far from resolution. "
            "Early-stage Polymarket prices often reflect speculative sentiment "
            "rather than informed probability estimates. "
            "Treat with heightened caution."
        )

    RETURN {
        certainty_language_block,
        causality_allowed,
        narrative_strength_cap,
        headline_safe,
        probability_statement_template: template,
        blocked_phrases,
        required_disclaimer,
        proximity_note
    }


# ============================================================
# LAYER 5: DEBUG EXPLAINER  [UPDATED]
# ============================================================

function build_debug_explanation_v2(section_a, signal, consistency, proximity, imbalance, confidence, editorial):

    lines        = []
    signal_chain = []
    warnings     = []

    # --- v1.0 steps (abbreviated — same logic) ---
    lines.append(
        f"Probability source: {signal.probability_source} "
        f"(spread={section_a.spread_yes:.3f}, "
        f"threshold={SPREAD_THRESHOLD_MODERATE})."
    )
    signal_chain.append({
        step:"Probability Source", input:f"spread={section_a.spread_yes:.3f}",
        decision:"spread > 0.10?" if section_a.spread_yes > SPREAD_THRESHOLD_MODERATE else "spread ≤ 0.10",
        output:f"source={signal.probability_source}, p={signal.priced_probability:.3f}"
    })

    # --- NEW: Cross-Outcome Consistency ---
    lines.append(
        f"Cross-outcome consistency: sum={consistency.yes_no_midpoint_sum:.4f}, "
        f"gap={consistency.arbitrage_gap:.4f} → {consistency.cross_outcome_consistency}."
    )
    IF consistency.cross_outcome_consistency == "low":
        lines.append("Low consistency: probability_confidence and market_structure_confidence downgraded.")
        warnings.append(
            f"CROSS-OUTCOME GAP: {consistency.arbitrage_gap:.4f} ≥ {CONSISTENCY_MED_THRESHOLD}. "
            f"YES+NO midpoints sum to {consistency.yes_no_midpoint_sum:.4f}, not 1.0. "
            "Market pricing is internally inconsistent."
        )
    ELIF consistency.cross_outcome_consistency == "medium":
        warnings.append(
            f"Moderate cross-outcome gap: {consistency.arbitrage_gap:.4f}. "
            "probability_confidence capped at medium."
        )
    signal_chain.append({
        step:"Cross-Outcome Consistency",
        input:f"yes_mid={section_a.midpoint_price_yes}, no_mid={section_a.midpoint_price_no}",
        decision:f"gap={consistency.arbitrage_gap:.4f}",
        output:f"consistency={consistency.cross_outcome_consistency}"
    })

    # --- NEW: Resolution Proximity ---
    lines.append(
        f"Resolution proximity: {proximity.time_to_resolution_hours:.1f}h remaining → "
        f"{proximity.resolution_proximity}."
    )
    IF proximity.resolution_proximity == "far":
        lines.append("Far market: narrative_strength_cap hard-capped at 'soft'.")
        warnings.append(
            f"FAR RESOLUTION: {proximity.time_to_resolution_hours:.0f}h remaining. "
            "Prices on far-future markets are speculative. Narrative cap = soft."
        )
    ELIF proximity.resolution_proximity == "imminent":
        lines.append("Imminent resolution: probability_confidence eligible for upgrade.")
    signal_chain.append({
        step:"Resolution Proximity",
        input:f"hours={proximity.time_to_resolution_hours:.1f}",
        decision:f"classified as {proximity.resolution_proximity}",
        output:f"proximity={proximity.resolution_proximity}, narrative_override={editorial.narrative_strength_cap}"
    })

    # --- NEW: Orderbook Imbalance ---
    lines.append(
        f"Orderbook imbalance: bid_depth={section_a.bid_depth_yes:.0f}, "
        f"ask_depth={section_a.ask_depth_yes:.0f}, "
        f"ratio={imbalance.bid_ask_depth_ratio:.3f} → {imbalance.orderbook_imbalance}."
    )
    IF imbalance.orderbook_imbalance == "high":
        lines.append("High imbalance: liquidity_confidence and probability_confidence downgraded.")
        warnings.append(
            f"ORDERBOOK IMBALANCE: ratio={imbalance.bid_ask_depth_ratio:.3f}. "
            "Book is heavily one-sided. Midpoint may not reflect real market clearing price."
        )
    ELIF imbalance.orderbook_imbalance == "medium":
        warnings.append(
            f"Moderate orderbook imbalance: ratio={imbalance.bid_ask_depth_ratio:.3f}. "
            "Liquidity confidence capped at medium."
        )
    signal_chain.append({
        step:"Orderbook Imbalance",
        input:f"bid_depth={section_a.bid_depth_yes:.0f}, ask_depth={section_a.ask_depth_yes:.0f}",
        decision:f"ratio={imbalance.bid_ask_depth_ratio:.3f}",
        output:f"imbalance={imbalance.orderbook_imbalance}"
    })

    # --- Final confidence summary ---
    lines.append(
        f"Final confidence: liquidity={confidence.liquidity_confidence}, "
        f"structure={confidence.market_structure_confidence}, "
        f"probability={confidence.probability_confidence}. "
        f"uncertainty_flag={confidence.uncertainty_flag}. "
        f"headline_safe={editorial.headline_safe}."
    )

    RETURN {
        explanation  : " ".join(lines),
        signal_chain,
        warnings
    }


# ============================================================
# MASTER ORCHESTRATOR  v2.0
# ============================================================

function run_trace_pipeline_v2(market_id, token_id_yes, token_id_no):

    section_a   = capture_raw_snapshot(market_id, token_id_yes, token_id_no)
    signal      = extract_signal(section_a)                      # Layer 2 (v1.0)
    consistency = evaluate_cross_outcome_consistency(section_a)  # Layer 2A [NEW]
    proximity   = evaluate_resolution_proximity(section_a)       # Layer 2B [NEW]
    imbalance   = evaluate_orderbook_imbalance(section_a)        # Layer 2C [NEW]
    confidence  = evaluate_confidence_v2(                        # Layer 3 [UPDATED]
                    section_a, signal, consistency, proximity, imbalance)
    editorial   = build_editorial_safety_v2(                     # Layer 4 [UPDATED]
                    signal, confidence, proximity)
    debug       = build_debug_explanation_v2(                    # Layer 5 [UPDATED]
                    section_a, signal, consistency, proximity,
                    imbalance, confidence, editorial)

    section_b = {
        # v1.0 fields
        priced_probability           : signal.priced_probability,
        probability_source           : signal.probability_source,
        probability_confidence       : confidence.probability_confidence,
        spread_regime                : signal.spread_regime,
        liquidity_confidence         : confidence.liquidity_confidence,
        market_structure_confidence  : confidence.market_structure_confidence,
        trade_activity_level         : confidence.trade_activity_level,
        volatility_regime            : confidence.volatility_regime,
        uncertainty_flag             : confidence.uncertainty_flag,
        midpoint_vs_last_trade_delta : signal.midpoint_vs_last_trade_delta,
        # NEW fields: Cross-Outcome Consistency
        yes_no_midpoint_sum          : consistency.yes_no_midpoint_sum,
        arbitrage_gap                : consistency.arbitrage_gap,
        cross_outcome_consistency    : consistency.cross_outcome_consistency,
        # NEW fields: Resolution Proximity
        time_to_resolution_hours     : proximity.time_to_resolution_hours,
        resolution_proximity         : proximity.resolution_proximity,
        # NEW fields: Orderbook Imbalance
        bid_depth_yes                : imbalance.bid_depth_yes,
        ask_depth_yes                : imbalance.ask_depth_yes,
        bid_ask_depth_ratio          : imbalance.bid_ask_depth_ratio,
        orderbook_imbalance          : imbalance.orderbook_imbalance
    }

    section_c = editorial
    section_d = debug

    trace = {
        meta: {
            trace_id       : generate_uuid_v4(),
            generated_at   : NOW().isoformat(),
            pipeline_version: "2.0.0",
            market_id
        },
        section_a,
        section_b,
        section_c,
        section_d
    }

    validate_schema(trace, schema_version="v2")
    WRITE trace TO "trace_{market_id}_{timestamp}.json"
    RETURN trace
```

---

## 5. CONFIDENCE RECALCULATION SUMMARY TABLE

```
╔════════════════════════════════════════════════════════════════════════════╗
║           CONFIDENCE RECALCULATION CASCADE  —  v2.0                       ║
╠═══════════════════╦════════════════╦═══════════════════╦════════════════════╣
║  Trigger          ║ prob_conf      ║ liq_conf          ║ struct_conf        ║
╠═══════════════════╬════════════════╬═══════════════════╬════════════════════╣
║ Base (v1.0)       ║ set by spread  ║ set by depth+spr  ║ set by composite   ║
║                   ║ + depth        ║                   ║ score              ║
╠═══════════════════╬════════════════╬═══════════════════╬════════════════════╣
║ consistency=low   ║ DOWNGRADE(-1)  ║ no change         ║ DOWNGRADE(-1)      ║
║ consistency=med   ║ CAP at medium  ║ no change         ║ no change          ║
╠═══════════════════╬════════════════╬═══════════════════╬════════════════════╣
║ proximity=imminent║ UPGRADE(+1)    ║ no change         ║ no change          ║
║                   ║ IF liq != low  ║                   ║                    ║
║ proximity=far     ║ no change      ║ no change         ║ no change          ║
║                   ║ (narrative cap ║                   ║                    ║
║                   ║  handled in L4)║                   ║                    ║
╠═══════════════════╬════════════════╬═══════════════════╬════════════════════╣
║ imbalance=high    ║ DOWNGRADE(-1)  ║ DOWNGRADE(-1)     ║ no change          ║
║ imbalance=medium  ║ no change      ║ CAP at medium     ║ no change          ║
╠═══════════════════╬════════════════╬═══════════════════╬════════════════════╣
║ uncertainty_flag  ║ [OR of all triggers above + v1.0 triggers]             ║
╚═══════════════════╩════════════════╩═══════════════════╩════════════════════╝

narrative_strength_cap resolution gate (Layer 4):
  proximity=far     → HARD CAP at "soft"   (overrides structure confidence)
  proximity=other   → standard logic (structure_confidence → soft/medium/strong)
```

---

## 6. EXAMPLE TRACE OUTPUT — v2.0

*Scenario: A US election sub-market, 72 hours to resolution.
Book is slightly bid-heavy. YES+NO midpoints don't sum to 1.0 cleanly.*

```json
{
  "meta": {
    "trace_id": "a7f3c019-22bd-4e7f-9c11-5e8d03b1f244",
    "generated_at": "2026-04-10T09:00:00Z",
    "pipeline_version": "2.0.0",
    "market_id": "0xd8f1c5a2b9e34710f6c88d7a2b3e01f5a9c42618"
  },

  "section_a": {
    "event_id":              "0xabc999def111...",
    "market_id":             "0xd8f1c5a2b9e3...",
    "market_question":       "Will the Supreme Court rule on case X before May 1, 2026?",
    "end_date":              "2026-04-13T23:59:59Z",
    "token_id_yes":          "71321045679252212594626385532706912750332728571942532289631379312455583992563",
    "token_id_no":           "52114319501245915516055106046884209969926127482827954674443846427813813222426",
    "midpoint_price_yes":    0.67,
    "last_trade_price_yes":  0.65,
    "spread_yes":            0.08,
    "orderbook_depth_yes":   12400,
    "bid_depth_yes":         9100,
    "ask_depth_yes":         3300,
    "best_bid_yes":          0.63,
    "best_ask_yes":          0.71,
    "midpoint_price_no":     0.29,
    "spread_no":             0.10,
    "orderbook_depth_no":    4800,
    "last_trade_timestamp":  "2026-04-10T07:30:00Z",
    "trade_count_24h":       34
  },

  "section_b": {
    "priced_probability":           0.67,
    "probability_source":           "midpoint",
    "probability_confidence":       "medium",
    "spread_regime":                "moderate",
    "liquidity_confidence":         "medium",
    "market_structure_confidence":  "medium",
    "trade_activity_level":         "moderate",
    "volatility_regime":            "drifting",
    "uncertainty_flag":             true,
    "midpoint_vs_last_trade_delta": 0.02,

    "yes_no_midpoint_sum":          0.96,
    "arbitrage_gap":                0.04,
    "cross_outcome_consistency":    "medium",

    "time_to_resolution_hours":     86.99,
    "resolution_proximity":         "medium",

    "bid_depth_yes":                9100,
    "ask_depth_yes":                3300,
    "bid_ask_depth_ratio":          2.757,
    "orderbook_imbalance":          "high"
  },

  "section_c": {
    "certainty_language_block":       true,
    "causality_allowed":              false,
    "narrative_strength_cap":         "soft",
    "headline_safe":                  false,
    "probability_statement_template": "Polymarket data suggests roughly 67.0% market-implied probability for this outcome, based on orderbook midpoint pricing, with approximately 87 hours remaining. Note: current market conditions carry elevated uncertainty — liquidity is limited and/or prices show internal inconsistency. This signal should not be used as a primary editorial source.",
    "blocked_phrases": [
      "will happen", "will occur", "is certain", "is guaranteed",
      "definitely", "confirmed", "inevitable", "no doubt",
      "because of", "due to", "as a result of", "therefore",
      "caused by", "leading to"
    ],
    "required_disclaimer": "DISCLAIMER: Polymarket prices reflect speculative market activity and should not be interpreted as predictions, expert assessments, or confirmed facts.",
    "proximity_note": null
  },

  "section_d": {
    "explanation": "Probability source: midpoint (spread=0.080, ≤0.10 threshold). Cross-outcome consistency: sum=0.9600, gap=0.0400 → medium. probability_confidence capped at medium due to moderate consistency gap. Resolution proximity: 86.99h remaining → medium. No narrative cap from proximity. Orderbook imbalance: bid_depth=9100, ask_depth=3300, ratio=2.757 → high. High imbalance: liquidity_confidence and probability_confidence downgraded. Downgrade cascade applied: prob_conf medium→low, liq_conf medium→low. uncertainty_flag triggered by imbalance. Final confidence: liquidity=low, structure=medium, probability=low. uncertainty_flag=true. headline_safe=false.",
    "signal_chain": [
      {
        "step":     "Probability Source",
        "input":    "spread=0.080",
        "decision": "spread ≤ 0.10",
        "output":   "source=midpoint, p=0.670"
      },
      {
        "step":     "Spread Regime",
        "input":    "spread=0.080",
        "decision": "0.04 ≤ 0.08 < 0.10",
        "output":   "spread_regime=moderate"
      },
      {
        "step":     "Cross-Outcome Consistency",
        "input":    "yes_mid=0.67, no_mid=0.29",
        "decision": "gap=0.04, 0.02 ≤ 0.04 < 0.05",
        "output":   "consistency=medium → prob_conf capped at medium"
      },
      {
        "step":     "Resolution Proximity",
        "input":    "hours=86.99",
        "decision": "24h ≤ 86.99h < 168h",
        "output":   "proximity=medium, no narrative override"
      },
      {
        "step":     "Orderbook Imbalance",
        "input":    "bid_depth=9100, ask_depth=3300",
        "decision": "ratio=2.757 > 2.0 → high",
        "output":   "imbalance=high → liq_conf↓ prob_conf↓ uncertainty=true"
      }
    ],
    "warnings": [
      "Moderate cross-outcome gap: 0.0400. probability_confidence capped at medium.",
      "ORDERBOOK IMBALANCE: ratio=2.757. Book is heavily bid-sided. Midpoint may not reflect real market clearing price.",
      "uncertainty_flag=true — headline_safe=false, required_disclaimer active"
    ]
  }
}
```

---

## 7. WHY v2.0 FIXES THREE NEW SEMANTIC FAILURE MODES

### New Failure Mode 1: The Internal Consistency Blind Spot

**What v1.0 missed:**
v1.0 evaluated YES side signals in isolation. It never compared YES prices against NO prices. But Polymarket is binary — the two sides of any market are mathematically coupled. If YES trades at 0.67 and NO trades at 0.38, the market is pricing 105 cents of value into outcomes that can only pay out 100 cents. A rational arbitrageur buying both sides for $1.05 and collecting $1.00 at resolution is leaving $0.05 on the table — and the fact that they're not doing this tells you the market is either too thin, too expensive, or too noisy to rely on.

**What v2.0 adds:**
`arbitrage_gap = |YES_midpoint + NO_midpoint - 1.0|` makes this invisible structural failure visible. A gap ≥ 0.05 immediately downgrades `probability_confidence` and `market_structure_confidence` and forces `uncertainty_flag = true`. The signal is: *this market is not internally self-consistent — treat its price as noise.*

### New Failure Mode 2: The Time Horizon Illusion

**What v1.0 missed:**
v1.0 treated a market resolving in 6 hours identically to one resolving in 6 months. But the information content of a Polymarket price is deeply time-dependent. A price of 0.70 on a market resolving in 4 hours means: informed participants have priced in everything knowable. The same price on a market resolving in 180 days means: speculators are making early guesses with almost no hard information. Using the same editorial framing for both is a semantic error.

**What v2.0 adds:**
`resolution_proximity` creates a four-tier time classification (`imminent / near / medium / far`) that interacts with editorial outputs in two ways. First, `imminent` markets receive a `probability_confidence` boost — time-compression means the price has genuine signal strength. Second, `far` markets receive a hard `narrative_strength_cap = "soft"` override that cannot be unlocked by any other confidence metric — even a deep, tight, perfectly consistent `far` market is capped, because the uncertainty horizon dominates.

### New Failure Mode 3: The One-Sided Book Illusion

**What v1.0 missed:**
v1.0 used `orderbook_depth_yes = bid_depth + ask_depth` as a single aggregate. This hides a critical structure: a book with 10,000 USDC on the bid side and 200 USDC on the ask side has `depth = 10,200 USDC` — which looks healthy — but the midpoint is almost meaningless because there are virtually no sellers willing to take the opposite side. The "midpoint" is a geometric average between a price where buyers are clustered and a price where almost nobody is willing to sell. That is not a market consensus price.

**What v2.0 adds:**
`bid_depth_yes` and `ask_depth_yes` are now captured separately. `bid_ask_depth_ratio = bid / ask` surfaces the asymmetry directly. A ratio of 2.757 (bid 2.75x ask) triggers `imbalance = "high"`, which immediately downgrades both `liquidity_confidence` and `probability_confidence` and forces `uncertainty_flag = true`. The system now correctly identifies that a nominally deep book can still produce an unreliable midpoint.

---

## FULL FAILURE MODE MATRIX — v1.0 vs v2.0

```
╔══════════════════════════════════╦══════════════╦══════════════════════════════╗
║ Semantic Failure Mode            ║ v1.0         ║ v2.0                         ║
╠══════════════════════════════════╬══════════════╬══════════════════════════════╣
║ Wide spread → midpoint unreliable║ ✓ handled    ║ ✓ preserved                  ║
║ Low depth → thin market          ║ ✓ handled    ║ ✓ preserved                  ║
║ Stale last trade                 ║ ✓ handled    ║ ✓ preserved                  ║
║ Source selection (mid/last_trade)║ ✓ handled    ║ ✓ preserved                  ║
║ Editorial certainty block        ║ ✓ handled    ║ ✓ preserved + extended       ║
║ Causality block                  ║ ✓ handled    ║ ✓ preserved                  ║
╠══════════════════════════════════╬══════════════╬══════════════════════════════╣
║ YES+NO prices don't sum to 1.0   ║ ✗ BLIND SPOT ║ ✓ cross_outcome_consistency  ║
║ Far-future market = speculative   ║ ✗ BLIND SPOT ║ ✓ resolution_proximity       ║
║ One-sided book = unreliable mid  ║ ✗ BLIND SPOT ║ ✓ orderbook_imbalance        ║
║ Confidence cascade (multi-signal)║ ✗ single-pass║ ✓ 4-stage cascade            ║
║ Proximity-gated narrative cap    ║ ✗ missing    ║ ✓ editorial layer updated     ║
╚══════════════════════════════════╩══════════════╩══════════════════════════════╝
```

---

## CORE INVARIANTS — UNCHANGED IN v2.0

```
┌─────────────────────────────────────────────────────────────────┐
│                                                                 │
│   PRICE  ≠  PROBABILITY  ≠  TRUTH  ≠  CERTAINTY                │
│                                                                 │
│   certainty_language_block  = true    (hardcoded, immutable)   │
│   causality_allowed         = false   (hardcoded, immutable)   │
│                                                                 │
│   v2.0 adds:                                                    │
│   INTERNAL_CONSISTENCY  ≠  RELIABILITY                         │
│   TIME_HORIZON          ≠  SIGNAL_STRENGTH                     │
│   BOOK_DEPTH            ≠  BOOK_BALANCE                        │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```
