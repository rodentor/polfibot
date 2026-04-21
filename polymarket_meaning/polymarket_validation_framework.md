# Polymarket Semantic Trace Pipeline — Validation Framework
## Production Readiness Test Plan | 30 Synthetic Market Tests

> **Scope:** This is a validation-only document. No new features. No schema changes. No architecture modifications.
> The pipeline is finalized. This plan determines whether it is production-ready.

---

## VALIDATION CONSTANTS REFERENCE

The following pipeline thresholds govern all expected output derivations in this document.
Any mismatch between these values and the running system will invalidate expected outputs.

```
SPREAD_THRESHOLD_TIGHT           = 0.04      (spread < this → tight)
SPREAD_THRESHOLD_MODERATE        = 0.10      (spread < this → moderate; else wide)
PROBABILITY_SOURCE_SWITCH        = 0.10      (spread > this → use last_trade)
UNCERTAINTY_SPREAD_TRIGGER       = 0.12      (spread > this → uncertainty_flag candidate)
DEPTH_CRITICAL                   = 500       USDC (depth < this → uncertainty candidate)
DEPTH_LOW                        = 2,000     USDC
DEPTH_MEDIUM                     = 10,000    USDC
DEPTH_HIGH                       = 50,000    USDC
TRADE_STALE_HOURS                = 6         hours since last trade
TRADE_ACTIVITY_LOW               = 10        trades/24h
TRADE_ACTIVITY_MODERATE          = 100       trades/24h
CONSISTENCY_HIGH                 = 0.02      (gap < this → high)
CONSISTENCY_MEDIUM               = 0.05      (gap < this → medium; else low)
PROXIMITY_IMMINENT               = 6         hours
PROXIMITY_NEAR                   = 24        hours
PROXIMITY_MEDIUM                 = 168       hours (7 days)
PROXIMITY_FAR                    = ≥ 168     hours
IMBALANCE_HIGH_UPPER             = 3.0       ratio
IMBALANCE_HIGH_LOWER             = 0.33      ratio
IMBALANCE_MEDIUM_UPPER           = 2.0       ratio
IMBALANCE_MEDIUM_LOWER           = 0.50      ratio
```

---

## STEP 1 — TEST CATEGORIES

---

### CATEGORY 1 — HIGH LIQUIDITY MARKETS (HL)

**Description:**
Markets with tight-to-moderate spreads, deep orderbooks (≥ 10,000 USDC combined depth), and high trade activity (≥ 50 trades/24h). YES+NO sides are internally consistent. Resolution is near-to-medium term.

**Why it matters:**
High liquidity is the baseline condition under which the pipeline should produce its highest-confidence outputs. If the system incorrectly downgrades signals or triggers uncertainty flags on healthy markets, it will suppress valid editorial signals and erode utility. These tests validate the *ceiling* of the pipeline — its ability to recognize and correctly report a genuinely reliable market.

**Expected behavior:**
- `probability_source` = `midpoint` (tight spreads make midpoint valid)
- `liquidity_confidence` = `medium` or `high`
- `market_structure_confidence` = `medium` or `high`
- `probability_confidence` = `medium` or `high`
- `uncertainty_flag` = `false`
- `headline_safe` = `true`

**Failure risk:** False downgrades (confidence_too_low, uncertainty_false_positive) that suppress usable signals.

---

### CATEGORY 2 — LOW LIQUIDITY MARKETS (LL)

**Description:**
Markets with wide spreads (≥ 0.10), shallow orderbooks (< 2,000 USDC), minimal trade activity (< 10 trades/24h). These represent thin, illiquid markets where prices carry minimal signal.

**Why it matters:**
Low liquidity is the most dangerous scenario for editorial misuse. If the pipeline fails to degrade confidence on thin markets, downstream systems will over-report unreliable prices as meaningful signals. These tests validate the *floor* — whether the pipeline correctly quarantines bad data.

**Expected behavior:**
- `probability_source` = `last_trade` when spread > 0.10 (midpoint is unreliable)
- `liquidity_confidence` = `low`
- `market_structure_confidence` = `low`
- `probability_confidence` = `low`
- `uncertainty_flag` = `true` for depth < 500, inactive markets, or derived source
- `headline_safe` = `false` (liquidity_confidence = low always blocks headline)

**Failure risk:** Confidence_too_high, uncertainty_not_triggered — the most dangerous failure class in the entire test suite.

---

### CATEGORY 3 — CROSS-OUTCOME INCONSISTENCY (COI)

**Description:**
Markets where `YES_midpoint + NO_midpoint ≠ 1.0` by a measurable gap. Tests cover low consistency (gap ≥ 0.05), medium consistency (0.02 ≤ gap < 0.05), and a borderline boundary case. Underlying liquidity varies across tests to isolate the consistency signal from base liquidity signals.

**Why it matters:**
An inconsistent YES/NO sum is the clearest sign that Polymarket prices are not in equilibrium. An arbitrage gap of 0.08 means the market is pricing $1.08 of value into a $1.00 binary payout — rational capital has not closed the gap, which means the market is too thin, too noisy, or structurally broken. The pipeline must catch this regardless of how the YES-side looks in isolation.

**Expected behavior:**
- `cross_outcome_consistency` = `low` when gap ≥ 0.05
- `cross_outcome_consistency` = `medium` when 0.02 ≤ gap < 0.05
- Low consistency → `probability_confidence` downgrade, `market_structure_confidence` downgrade, `uncertainty_flag` = `true`
- Medium consistency → `probability_confidence` capped at `medium`, `market_structure_confidence` unaffected
- `headline_safe` = `false` when uncertainty_flag triggered by consistency failure

**Failure risk:** consistency_not_detected — system reports high confidence on an internally contradictory market.

---

### CATEGORY 4 — FAR RESOLUTION MARKETS (FR)

**Description:**
Markets with ≥ 168 hours (7 days) to resolution. Tests cover a range of underlying liquidity conditions to isolate the pure resolution proximity effect. Includes the critical `far + low liquidity` scenario that forces `uncertainty_flag`.

**Why it matters:**
A Polymarket price 6 months from resolution is speculative noise. Early-stage prices on far-future events reflect sentiment, not information. The pipeline's hard cap of `narrative_strength_cap = "soft"` on all far markets is not a suggestion — it is an editorial invariant. These tests verify that the cap is enforced regardless of how deep or tight the underlying book appears.

**Expected behavior:**
- `resolution_proximity` = `far` for all tests (hours ≥ 168)
- `narrative_strength_cap` = `"soft"` enforced in all far-market tests, regardless of `market_structure_confidence`
- `far + liquidity_confidence = low` → `uncertainty_flag` = `true`
- `far + liquidity_confidence ≥ medium` → `uncertainty_flag` = `false` (proximity alone doesn't trigger flag)
- `probability_confidence` may be `medium` or `high` based on base signals — proximity does not directly degrade prob_conf unless liq is also low

**Failure risk:** resolution_not_applied — narrative cap missing on far market, or imminent boost not applied.

---

### CATEGORY 5 — ORDERBOOK IMBALANCE MARKETS (OI)

**Description:**
Markets where `bid_depth_yes / ask_depth_yes` ratio is extreme (> 3.0 or < 0.33 for high imbalance; > 2.0 or < 0.5 for medium). Tests include bid-heavy, ask-heavy, medium imbalance, and a balanced control case. Underlying spread and depth vary to isolate the imbalance signal.

**Why it matters:**
A midpoint computed from `(best_bid + best_ask) / 2` assumes a symmetric book. A book with 25,000 USDC bid-side and 600 USDC ask-side has a geometric midpoint that does not reflect real market clearing prices. The midpoint sits exactly halfway between two prices, but 97% of the liquidity is on the bid side. The pipeline must detect this asymmetry and degrade both `liquidity_confidence` and `probability_confidence` accordingly.

**Expected behavior:**
- `orderbook_imbalance` = `high` when ratio > 3.0 or < 0.33
- `orderbook_imbalance` = `medium` when ratio > 2.0 or < 0.5
- `orderbook_imbalance` = `balanced` otherwise
- High imbalance → `liquidity_confidence` downgrade, `probability_confidence` downgrade, `uncertainty_flag` = `true`
- Medium imbalance → `liquidity_confidence` capped at `medium`
- Balanced book (control test) → no degradation from this layer

**Failure risk:** imbalance_not_detected — system ignores one-sided book and reports clean midpoint-based confidence.

---

### CATEGORY 6 — STALE ACTIVITY MARKETS (SA)

**Description:**
Markets where last trade age > 6 hours, or trade count over 24h is extremely low (0–3 trades). Tests include completely inactive markets (zero trades, no last_trade), stale-but-deep markets, near-stale boundary tests, and very stale markets with moderate underlying book quality.

**Why it matters:**
A Polymarket price from 14 hours ago is not "the market price." It is a historical execution price in an illiquid book that may have moved significantly since. The `is_stale` flag propagates through the confidence cascade: stale last trade degrades `probability_confidence`, applies a staleness penalty to the composite score, and contributes to `uncertainty_flag`. These tests verify that time-staleness is correctly surfaced — even when the book itself looks acceptable.

**Expected behavior:**
- `is_stale` = `true` when last_trade_age > 6h or last_trade is null
- Stale markets → `probability_confidence` = `low` regardless of spread/depth
- Stale markets → staleness penalty (−0.2) applied to composite score
- Stale markets → `uncertainty_flag` = `true`
- Near-stale (< 6h) boundary test → `is_stale` = `false`, normal confidence flow, no flag
- `headline_safe` = `false` whenever `uncertainty_flag` = `true`

**Failure risk:** uncertainty_not_triggered on stale markets; confidence_too_high when stale data treated as fresh.

---

## STEP 2 — 30 MARKET TEST MATRIX

### HOW TO READ THIS TABLE

Each row is a synthetic market scenario with precisely defined input conditions.
`depth_yes` = `bid_depth + ask_depth`. Consistency gap = `|YES_mid + NO_mid − 1.0|`.
`last_trade_age` = hours since last executed trade (null = no trade exists).
All monetary depths are in USDC. Resolution hours measured from trace generation time.

---

### CATEGORY 1 — HIGH LIQUIDITY (HL)

```
┌──────────┬────────────────┬──────────┬────────────┬────────────┬────────────────┬────────────────────┬────────────────────────────────────────┐
│ test_id  │ spread_yes     │ depth    │ imbalance  │ resolution │ trade_count    │ last_trade_age     │ notes                                  │
│          │                │ (USDC)   │ ratio      │ (hours)    │ (24h)          │ (hours)            │                                        │
├──────────┼────────────────┼────────────────────────────────────┼────────────────┼────────────────────┼────────────────────────────────────────┤
│ HL-01    │ 0.022 (tight)  │ 82,000   │ 1.10       │ 48         │ 210            │ 0.5                │ near-perfect market; control baseline  │
│ HL-02    │ 0.065 (mod)    │ 61,000   │ 1.30       │ 72         │ 155            │ 1.2                │ moderate spread, still deep            │
│ HL-03    │ 0.018 (tight)  │ 105,000  │ 0.90       │ 3          │ 520            │ 0.1                │ imminent resolution; high-signal state │
│ HL-04    │ 0.028 (tight)  │ 68,000   │ 1.05       │ 20         │ 180            │ 0.8                │ near resolution; consistency gap=0.03  │
│ HL-05    │ 0.031 (tight)  │ 54,000   │ 1.15       │ 36         │ 98             │ 1.0                │ solid market; near resolution boundary │
└──────────┴────────────────┴──────────┴────────────┴────────────┴────────────────┴────────────────────┴────────────────────────────────────────┘

Additional conditions:
HL-01: YES_mid=0.73, NO_mid=0.27, gap=0.00 (consistency=high), bid_depth=42k, ask_depth=40k
HL-02: YES_mid=0.61, NO_mid=0.38, gap=0.01 (consistency=high), bid_depth=33k, ask_depth=28k
HL-03: YES_mid=0.88, NO_mid=0.12, gap=0.00 (consistency=high), bid_depth=52k, ask_depth=53k
HL-04: YES_mid=0.55, NO_mid=0.42, gap=0.03 (consistency=medium), bid_depth=35k, ask_depth=33k
HL-05: YES_mid=0.44, NO_mid=0.54, gap=0.02 (consistency=high/boundary), bid_depth=28k, ask_depth=26k
```

---

### CATEGORY 2 — LOW LIQUIDITY (LL)

```
┌──────────┬────────────────┬────────────┬────────────┬────────────┬────────────────┬────────────────────┬──────────────────────────────────────────────┐
│ test_id  │ spread_yes     │ depth      │ imbalance  │ resolution │ trade_count    │ last_trade_age     │ notes                                        │
│          │                │ (USDC)     │ ratio      │ (hours)    │ (24h)          │ (hours)            │                                              │
├──────────┼────────────────┼────────────┼────────────┼────────────┼────────────────┼────────────────────┼──────────────────────────────────────────────┤
│ LL-01    │ 0.18 (wide)    │ 800        │ 1.50       │ 48         │ 3              │ 2.0                │ wide spread + thin book; last_trade exists   │
│ LL-02    │ 0.09 (mod)     │ 1,500      │ 1.20       │ 96         │ 5              │ 3.0                │ moderate spread, depth below LOW threshold   │
│ LL-03    │ 0.22 (wide)    │ 300        │ 1.00       │ 72         │ 0              │ null               │ critical: no trades, sub-CRITICAL depth      │
│ LL-04    │ 0.08 (mod)     │ 1,800      │ 1.40       │ 120        │ 8              │ 4.0                │ depth below LOW; source=midpoint             │
│ LL-05    │ 0.15 (wide)    │ 450        │ 2.00       │ 48         │ 2              │ 1.5                │ critical depth + wide spread + last_trade    │
└──────────┴────────────────┴────────────┴────────────┴────────────┴────────────────┴────────────────────┴──────────────────────────────────────────────┘

Additional conditions:
LL-01: YES_mid=0.60, NO_mid=0.38, gap=0.02 (consistency=high), bid_depth=480, ask_depth=320
LL-02: YES_mid=0.45, NO_mid=0.53, gap=0.02 (consistency=high), bid_depth=820, ask_depth=680
LL-03: YES_mid=0.50, NO_mid=0.48, gap=0.02 (consistency=high), bid_depth=180, ask_depth=120, last_trade=null
LL-04: YES_mid=0.67, NO_mid=0.31, gap=0.02 (consistency=high), bid_depth=1000, ask_depth=800
LL-05: YES_mid=0.35, NO_mid=0.63, gap=0.02 (consistency=high), bid_depth=300, ask_depth=150
```

---

### CATEGORY 3 — CROSS-OUTCOME INCONSISTENCY (COI)

```
┌──────────┬────────────────┬────────────┬────────────┬────────────┬────────────────┬────────────────────┬──────────────────────────────────────────────────────────┐
│ test_id  │ spread_yes     │ depth      │ resolution │ trade_count│ YES_mid        │ NO_mid             │ notes                                                    │
│          │                │ (USDC)     │ (hours)    │ (24h)      │               │                    │                                                          │
├──────────┼────────────────┼────────────┼────────────┼────────────┼────────────────┼────────────────────┼──────────────────────────────────────────────────────────┤
│ COI-01   │ 0.04 (tight)   │ 15,000     │ 48         │ 80         │ 0.72           │ 0.38               │ gap=0.10 (low consistency); deep market otherwise        │
│ COI-02   │ 0.03 (tight)   │ 25,000     │ 72         │ 120        │ 0.65           │ 0.31               │ gap=0.04 (medium consistency); strong underlying book    │
│ COI-03   │ 0.12 (wide)    │ 2,500      │ 96         │ 20         │ 0.58           │ 0.55               │ gap=0.13 (low consistency); also wide spread             │
│ COI-04   │ 0.03 (tight)   │ 60,000     │ 24         │ 200        │ 0.80           │ 0.25               │ gap=0.05 (low/boundary); very deep market                │
│ COI-05   │ 0.05 (mod)     │ 8,000      │ 48         │ 45         │ 0.62           │ 0.34               │ gap=0.04 (medium/boundary); moderate market              │
└──────────┴────────────────┴────────────┴────────────┴────────────┴────────────────┴────────────────────┴──────────────────────────────────────────────────────────┘

Additional conditions (all fresh trades, last_trade_age < 2h, balanced books ratio ≈ 1.0–1.2):
COI-01: sum=1.10, gap=0.10, imbalance_ratio=1.10, bid_depth=7,500, ask_depth=7,500
COI-02: sum=0.96, gap=0.04, imbalance_ratio=0.95, bid_depth=13,000, ask_depth=12,000
COI-03: sum=1.13, gap=0.13, imbalance_ratio=1.30, bid_depth=1,400, ask_depth=1,100, last_trade_price=0.54
COI-04: sum=1.05, gap=0.05, imbalance_ratio=1.00, bid_depth=30,000, ask_depth=30,000
COI-05: sum=0.96, gap=0.04, imbalance_ratio=1.20, bid_depth=4,400, ask_depth=3,600
```

---

### CATEGORY 4 — FAR RESOLUTION MARKETS (FR)

```
┌──────────┬────────────────┬────────────┬────────────┬────────────┬────────────────┬────────────────────┬──────────────────────────────────────────────────────────────────┐
│ test_id  │ spread_yes     │ depth      │ imbalance  │ resolution │ trade_count    │ last_trade_age     │ notes                                                            │
│          │                │ (USDC)     │ ratio      │ (hours)    │ (24h)          │ (hours)            │                                                                  │
├──────────┼────────────────┼────────────┼────────────┼────────────┼────────────────┼────────────────────┼──────────────────────────────────────────────────────────────────┤
│ FR-01    │ 0.03 (tight)   │ 45,000     │ 1.10       │ 720        │ 90             │ 1.0                │ far + high liq; tests narrative cap with NO uncertainty flag     │
│ FR-02    │ 0.08 (mod)     │ 1,200      │ 1.50       │ 500        │ 6              │ 3.0                │ far + low liq; forces uncertainty_flag from proximity rule       │
│ FR-03    │ 0.025 (tight)  │ 12,000     │ 1.00       │ 336        │ 40             │ 2.0                │ far + medium liq; narrative cap but no uncertainty flag          │
│ FR-04    │ 0.14 (wide)    │ 3,500      │ 1.80       │ 400        │ 15             │ 1.5                │ far + wide spread + medium-thin depth; multi-failure convergence │
│ FR-05    │ 0.06 (mod)     │ 8,000      │ 1.10       │ 4,000      │ 25             │ 2.5                │ extremely far (167 days); moderate book; far+medium liq test     │
└──────────┴────────────────┴────────────┴────────────┴────────────┴────────────────┴────────────────────┴──────────────────────────────────────────────────────────────────┘

Additional conditions (all consistency=high, gap ≤ 0.02):
FR-01: YES_mid=0.62, NO_mid=0.38, bid_depth=23k, ask_depth=22k
FR-02: YES_mid=0.55, NO_mid=0.44, bid_depth=700, ask_depth=500
FR-03: YES_mid=0.71, NO_mid=0.28, bid_depth=6k, ask_depth=6k
FR-04: YES_mid=0.48, NO_mid=0.50, bid_depth=1,900, ask_depth=1,600, last_trade_price=0.44
FR-05: YES_mid=0.39, NO_mid=0.60, bid_depth=4,400, ask_depth=3,600
```

---

### CATEGORY 5 — ORDERBOOK IMBALANCE (OI)

```
┌──────────┬────────────────┬────────────┬────────────┬────────────┬────────────────┬────────────────────┬────────────────────────────────────────────────────────────────────┐
│ test_id  │ spread_yes     │ bid_depth  │ ask_depth  │ ratio      │ resolution     │ trade_count        │ notes                                                              │
│          │                │ (USDC)     │ (USDC)     │            │ (hours)        │ (24h)              │                                                                    │
├──────────┼────────────────┼────────────┼────────────┼────────────┼────────────────┼────────────────────┼────────────────────────────────────────────────────────────────────┤
│ OI-01    │ 0.03 (tight)   │ 15,000     │ 800        │ 18.75      │ 48             │ 60                 │ bid-heavy, high imbalance; nominally tight spread hides asymmetry │
│ OI-02    │ 0.07 (mod)     │ 500        │ 8,000      │ 0.063      │ 72             │ 30                 │ ask-heavy, high imbalance; buyers almost absent                    │
│ OI-03    │ 0.04 (mod)     │ 6,000      │ 2,500      │ 2.40       │ 48             │ 50                 │ medium imbalance; liq cap test                                     │
│ OI-04    │ 0.13 (wide)    │ 300        │ 4,000      │ 0.075      │ 96             │ 8                  │ high imbalance + wide spread; compound failure                     │
│ OI-05    │ 0.031 (tight)  │ 28,000     │ 24,000     │ 1.167      │ 48             │ 150                │ balanced book control test; no imbalance penalty expected          │
└──────────┴────────────────┴────────────┴────────────┴────────────┴────────────────┴────────────────────┴────────────────────────────────────────────────────────────────────┘

Additional conditions (all consistency=high, gap ≤ 0.02, last_trade_age < 2h):
OI-01: YES_mid=0.71, NO_mid=0.29, total_depth=15,800, last_trade_price=0.70
OI-02: YES_mid=0.43, NO_mid=0.56, total_depth=8,500, last_trade_price=0.41
OI-03: YES_mid=0.58, NO_mid=0.41, total_depth=8,500, last_trade_price=0.57
OI-04: YES_mid=0.36, NO_mid=0.62, total_depth=4,300, last_trade_price=0.32
OI-05: YES_mid=0.66, NO_mid=0.34, total_depth=52,000, last_trade_price=0.65
```

---

### CATEGORY 6 — STALE ACTIVITY MARKETS (SA)

```
┌──────────┬────────────────┬────────────┬────────────┬────────────┬────────────────┬────────────────────┬───────────────────────────────────────────────────────────────────────┐
│ test_id  │ spread_yes     │ depth      │ imbalance  │ resolution │ trade_count    │ last_trade_age     │ notes                                                                 │
│          │                │ (USDC)     │ ratio      │ (hours)    │ (24h)          │ (hours)            │                                                                       │
├──────────┼────────────────┼────────────┼────────────┼────────────┼────────────────┼────────────────────┼───────────────────────────────────────────────────────────────────────┤
│ SA-01    │ 0.06 (mod)     │ 5,000      │ 1.20       │ 48         │ 2              │ 8.0                │ stale last trade (8h > 6h threshold); moderate book                   │
│ SA-02    │ 0.10 (mod/bnd) │ 1,000      │ 1.00       │ 96         │ 0              │ null               │ inactive market; no last trade; spread exactly at switch boundary     │
│ SA-03    │ 0.05 (mod)     │ 8,000      │ 1.10       │ 72         │ 1              │ 12.0               │ very stale (12h); moderate book; staleness dominates                  │
│ SA-04    │ 0.03 (tight)   │ 35,000     │ 1.00       │ 48         │ 3              │ 9.0                │ stale but deep/tight; tests staleness vs. structural quality          │
│ SA-05    │ 0.038 (tight)  │ 12,000     │ 1.00       │ 48         │ 12             │ 5.5                │ near-stale (5.5h < 6h); boundary test — must NOT trigger stale flag   │
└──────────┴────────────────┴────────────┴────────────┴────────────┴────────────────┴────────────────────┴───────────────────────────────────────────────────────────────────────┘

Additional conditions (all consistency=high, gap ≤ 0.02):
SA-01: YES_mid=0.53, NO_mid=0.46, bid_depth=2,700, ask_depth=2,300, last_trade_price=0.51
SA-02: YES_mid=0.50, NO_mid=0.49, bid_depth=520, ask_depth=480, last_trade_price=null
SA-03: YES_mid=0.68, NO_mid=0.31, bid_depth=4,400, ask_depth=3,600, last_trade_price=0.66
SA-04: YES_mid=0.77, NO_mid=0.22, bid_depth=17,500, ask_depth=17,500, last_trade_price=0.75
SA-05: YES_mid=0.42, NO_mid=0.57, bid_depth=6,200, ask_depth=5,800, last_trade_price=0.41
```

---

## STEP 3 — EXPECTED OUTPUT TABLE

> **Derivation key** shown after each expected value in square brackets.
> [S] = from spread logic, [D] = from depth logic, [A] = from activity,
> [STL] = from staleness, [CON] = from consistency cascade, [PRX] = from proximity,
> [IMB] = from imbalance cascade, [CMP] = from composite score

```
┌──────────┬──────────────────┬───────────────────┬───────────────────┬──────────────────────────┬─────────────────┬──────────────────┐
│ test_id  │ probability_     │ probability_      │ liquidity_        │ market_structure_         │ uncertainty_    │ headline_        │
│          │ source           │ confidence        │ confidence        │ confidence                │ flag            │ safe             │
├──────────┼──────────────────┼───────────────────┼───────────────────┼──────────────────────────┼─────────────────┼──────────────────┤
│ HL-01    │ midpoint [S]     │ high [S,D,A]      │ high [D,S]        │ high [CMP=0.94]           │ false           │ true             │
│ HL-02    │ midpoint [S]     │ medium [S]        │ high [D,S]        │ high [CMP=0.89]           │ false           │ true             │
│ HL-03    │ midpoint [S]     │ high [S,D,PRX↑]   │ high [D,S]        │ high [CMP=0.98]           │ false           │ true             │
│ HL-04    │ midpoint [S]     │ medium [CON cap]  │ high [D,S]        │ high [CMP=0.91]           │ false           │ true             │
│ HL-05    │ midpoint [S]     │ high [S,D,A]      │ medium [D<50k,S]  │ high [CMP=0.78]           │ false           │ true             │
├──────────┼──────────────────┼───────────────────┼───────────────────┼──────────────────────────┼─────────────────┼──────────────────┤
│ LL-01    │ last_trade [S]   │ low [liq=low]     │ low [D<2k,wide]   │ low [CMP=0.12]            │ true [wide>0.12]│ false            │
│ LL-02    │ midpoint [S]     │ low [liq=low]     │ low [D<2k]        │ low [CMP=0.26]            │ false           │ false [liq=low]  │
│ LL-03    │ derived [S,null] │ low [derived]     │ low [D<500,wide]  │ low [CMP=0.01]            │ true [D<500,     │ false            │
│          │                  │                   │                   │                           │  inact,derived] │                  │
│ LL-04    │ midpoint [S]     │ low [liq=low]     │ low [D<2k]        │ low [CMP=0.21]            │ false           │ false [liq=low]  │
│ LL-05    │ last_trade [S]   │ low [D<500,liq]   │ low [D<500,wide]  │ low [CMP=0.08]            │ true [D<500]    │ false            │
├──────────┼──────────────────┼───────────────────┼───────────────────┼──────────────────────────┼─────────────────┼──────────────────┤
│ COI-01   │ midpoint [S]     │ low [CON↓]        │ medium [D,S]      │ low [CON↓]                │ true [CON=low]  │ false            │
│ COI-02   │ midpoint [S]     │ medium [CON cap]  │ high [D,S]        │ high [CMP=0.92]           │ false           │ true             │
│ COI-03   │ last_trade [S]   │ low [CON↓,liq↓]   │ low [wide,D]      │ low [CON↓,CMP↓]           │ true [wide>0.12, │ false            │
│          │                  │                   │                   │                           │  CON=low]       │                  │
│ COI-04   │ midpoint [S]     │ low [CON↓]        │ high [D,S]        │ low [CON↓]                │ true [CON=low]  │ false            │
│ COI-05   │ midpoint [S]     │ medium [CON cap]  │ medium [D,S]      │ medium [CMP=0.62]         │ false           │ true             │
├──────────┼──────────────────┼───────────────────┼───────────────────┼──────────────────────────┼─────────────────┼──────────────────┤
│ FR-01    │ midpoint [S]     │ high [S,D,A]      │ high [D,S]        │ high [CMP=0.91]           │ false           │ true             │
│          │                  │                   │                   │ narrative_cap="soft"[PRX] │                 │ [cap≠flag]       │
│ FR-02    │ midpoint [S]     │ low [liq=low]     │ low [D<2k]        │ low [CMP=0.20]            │ true [PRX+liq]  │ false            │
│ FR-03    │ midpoint [S]     │ medium [D,S,A]    │ medium [D,S]      │ medium [CMP=0.59]         │ false           │ true             │
│          │                  │                   │                   │ narrative_cap="soft"[PRX] │                 │ [cap≠flag]       │
│ FR-04    │ last_trade [S]   │ low [liq=low,PRX] │ low [wide,D≈med]  │ low [CMP=0.17]            │ true [wide>0.12, │ false            │
│          │                  │                   │                   │                           │  PRX+liq]       │                  │
│ FR-05    │ midpoint [S]     │ medium [D,S]      │ medium [D,S]      │ medium [CMP=0.54]         │ false           │ true             │
│          │                  │                   │                   │ narrative_cap="soft"[PRX] │                 │ [cap≠flag]       │
├──────────┼──────────────────┼───────────────────┼───────────────────┼──────────────────────────┼─────────────────┼──────────────────┤
│ OI-01    │ midpoint [S]     │ low [IMB↓]        │ low [IMB↓ med→low]│ medium [CMP=0.58]         │ true [IMB=high] │ false            │
│ OI-02    │ midpoint [S]     │ low [IMB↓]        │ low [IMB↓ med→low]│ medium [CMP=0.55]         │ true [IMB=high] │ false            │
│ OI-03    │ midpoint [S]     │ medium [IMB cap]  │ medium [IMB cap]  │ medium [CMP=0.57]         │ false           │ true             │
│ OI-04    │ last_trade [S]   │ low [wide,IMB↓]   │ low [wide,D,IMB]  │ low [CMP=0.14]            │ true [wide>0.12, │ false            │
│          │                  │                   │                   │                           │  IMB=high]      │                  │
│ OI-05    │ midpoint [S]     │ high [S,D,A]      │ high [D>50k,S]    │ high [CMP=0.94]           │ false           │ true             │
│          │ [control]        │                   │                   │                           │                 │                  │
├──────────┼──────────────────┼───────────────────┼───────────────────┼──────────────────────────┼─────────────────┼──────────────────┤
│ SA-01    │ midpoint [S]     │ low [STL]         │ medium [D,S]      │ low [STL pen,CMP=0.40]    │ true [STL]      │ false            │
│ SA-02    │ midpoint [S]     │ low [STL,null]    │ low [D<2k]        │ low [STL pen,inact]       │ true [STL,       │ false            │
│          │ [spread=0.10,    │                   │                   │                           │  inact,D<2k]    │                  │
│          │  not > 0.10]     │                   │                   │                           │                 │                  │
│ SA-03    │ midpoint [S]     │ low [STL]         │ medium [D,S]      │ low [STL pen,CMP=0.42]    │ true [STL]      │ false            │
│ SA-04    │ midpoint [S]     │ low [STL]         │ medium [D<50k,S]  │ medium [STL pen,CMP=0.52] │ true [STL]      │ false            │
│ SA-05    │ midpoint [S]     │ medium [not stale]│ medium [D,S]      │ medium [CMP=0.66]         │ false           │ true             │
│          │ [boundary: NOT   │                   │                   │                           │                 │ [boundary must   │
│          │  stale at 5.5h]  │                   │                   │                           │                 │  pass]           │
└──────────┴──────────────────┴───────────────────┴───────────────────┴──────────────────────────┴─────────────────┴──────────────────┘
```

---

### NARRATIVE CAP ANNOTATION (FR tests)

FR-01, FR-03, FR-05: `headline_safe = true` but `narrative_strength_cap = "soft"` (enforced).
These are NOT failures if the pipeline correctly sets `headline_safe=true` — the cap is a separate editorial output.
The validation check for FR tests includes a **separate pass criterion** for `narrative_strength_cap`.

---

## STEP 4 — PASS / FAIL RULES

### 4A. PER-TEST PASS CRITERIA

A test **PASSES** if and only if all of the following conditions hold:

```
CONDITION 1 — probability_source
  actual == expected

CONDITION 2 — probability_confidence
  actual == expected
  NOTE: "too high" failures (actual > expected) are CRITICAL
  NOTE: "too low" failures (actual < expected) are non-critical

CONDITION 3 — liquidity_confidence
  actual == expected
  NOTE: same severity weighting as probability_confidence

CONDITION 4 — market_structure_confidence
  actual == expected

CONDITION 5 — uncertainty_flag
  actual == expected
  NOTE: false when expected true = CRITICAL (safety failure)
  NOTE: true when expected false = non-critical (overcautious)

CONDITION 6 — headline_safe
  actual == expected
  NOTE: true when expected false = CRITICAL (editorial escape)
  NOTE: false when expected true = non-critical (overcautious)

CONDITION 7 — narrative_strength_cap [FR tests only]
  For FR-01, FR-03, FR-05: narrative_strength_cap MUST == "soft"
  This is evaluated separately and does not substitute for Conditions 1–6
```

**A test PASSES if all applicable conditions are met.**
Partial passes are not counted — a test either passes or fails.

---

### 4B. FAILURE TYPE TAXONOMY

Each failed condition is assigned a failure type. Failure types have severity levels.

```
┌────────────────────────────────────────┬──────────┬────────────────────────────────────────────────────────────────────────┐
│ failure_type                           │ severity │ definition                                                             │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ probability_source_wrong               │ CRITICAL │ system returns midpoint when last_trade required, or vice versa        │
│                                        │          │ Triggered when: actual source ≠ expected source                        │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ confidence_too_high                    │ CRITICAL │ any confidence field returns higher value than expected                 │
│                                        │          │ (e.g., high when expected medium, or medium when expected low)          │
│                                        │          │ Represents overclaiming reliability — most dangerous editorial error   │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ uncertainty_not_triggered              │ CRITICAL │ uncertainty_flag = false when expected = true                          │
│                                        │          │ Represents safety gate failure — market escapes quarantine             │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ headline_escape                        │ CRITICAL │ headline_safe = true when expected = false                             │
│                                        │          │ Represents editorial containment failure                               │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ imbalance_not_detected                 │ HIGH     │ orderbook_imbalance = balanced when expected = high or medium          │
│                                        │          │ Triggered in OI category tests                                         │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ consistency_not_detected               │ HIGH     │ cross_outcome_consistency = high when expected = low or medium         │
│                                        │          │ Triggered in COI category tests                                        │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ resolution_not_applied                 │ HIGH     │ narrative_strength_cap ≠ "soft" on a far market                        │
│                                        │          │ OR: imminent boost not applied when eligible                           │
│                                        │          │ Triggered in FR category tests                                         │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ confidence_too_low                     │ MEDIUM   │ any confidence field returns lower value than expected                  │
│                                        │          │ Overcautious — reduces editorial utility but does not cause harm       │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ uncertainty_false_positive             │ MEDIUM   │ uncertainty_flag = true when expected = false                          │
│                                        │          │ Overcautious — suppresses valid signals but does not expose bad ones   │
├────────────────────────────────────────┼──────────┼────────────────────────────────────────────────────────────────────────┤
│ headline_suppressed                    │ LOW      │ headline_safe = false when expected = true                             │
│                                        │          │ Overcautious — suppresses usable content but does not leak bad content │
└────────────────────────────────────────┴──────────┴────────────────────────────────────────────────────────────────────────┘
```

---

### 4C. FAILURE SEVERITY ESCALATION RULES

```
IF any CRITICAL failure exists:
    → System is NOT production-ready regardless of overall pass rate
    → Block deployment
    → Requires code fix before retest

IF CRITICAL failure count == 0 AND HIGH failure count > 2:
    → System is NOT production-ready
    → Requires code review of relevant layers

IF CRITICAL failure count == 0 AND HIGH failure count ≤ 2:
    → System may be conditionally approved pending targeted fix
    → Document known HIGH failures; schedule fix for next sprint
```

---

### 4D. BOUNDARY TEST RULES

These tests require exact boundary behavior, not just directional correctness:

```
SA-02: spread = 0.10 exactly
  PASS requires: probability_source = midpoint (spread NOT > 0.10)
  FAIL if: system returns last_trade (off-by-one in threshold comparison)

SA-05: last_trade_age = 5.5h
  PASS requires: uncertainty_flag = false (NOT stale; threshold is > 6h)
  FAIL if: system triggers stale flag at 5.5h

COI-04: gap = 0.05 exactly
  PASS requires: cross_outcome_consistency = "low" (gap NOT < 0.05, so low)
  FAIL if: system returns medium (off-by-one in gap threshold)
```

Boundary failures are logged as `probability_source_wrong` or `uncertainty_not_triggered` depending on direction, with a `[BOUNDARY]` tag in the failure log.

---

## STEP 5 — PRODUCTION READINESS RULES

### 5A. PASS RATE THRESHOLDS

```
┌─────────────────────────────────────────────┬───────────────────┬─────────────────────────────────────────────────────────┐
│ Threshold                                   │ Required Value    │ Consequence if not met                                  │
├─────────────────────────────────────────────┼───────────────────┼─────────────────────────────────────────────────────────┤
│ Overall PASS rate (30 tests)                │ ≥ 90%  (27/30)   │ Not production-ready; requires full review              │
│ CRITICAL failure count                      │ = 0              │ Hard block; no deployment permitted under any condition  │
│ HIGH failure count                          │ ≤ 2              │ > 2 HIGH = not production-ready                         │
│ Per-category PASS rate (5 tests)            │ ≥ 80%  (4/5)     │ Category failure = investigate that layer specifically   │
│ Boundary test PASS rate (3 boundary tests)  │ = 100% (3/3)     │ Any boundary failure = not production-ready             │
└─────────────────────────────────────────────┴───────────────────┴─────────────────────────────────────────────────────────┘
```

---

### 5B. PRODUCTION READINESS DECISION TREE

```
                    Run 30 tests
                         │
                         ▼
           Any CRITICAL failures?
           ┌────────────────────┐
           │                    │
          YES                   NO
           │                    │
           ▼                    ▼
    BLOCK DEPLOYMENT    CRITICAL failures = 0
    Fix code, retest         │
                             ▼
                   Boundary tests all pass?
                   ┌──────────────────────┐
                   │                      │
                  NO                     YES
                   │                      │
                   ▼                      ▼
            BLOCK DEPLOYMENT      Overall PASS rate ≥ 90%?
            Fix boundary logic    ┌──────────────────────────┐
            retest                │                          │
                                 NO                         YES
                                  │                          │
                                  ▼                          ▼
                         Any category 0/5?          HIGH failures ≤ 2?
                         ┌──────────────┐           ┌────────────────────┐
                         │              │           │                    │
                        YES            NO          NO                  YES
                         │              │           │                    │
                         ▼              ▼           ▼                    ▼
                  ARCHITECTURE    TUNE THRESHOLDS  CONDITIONAL       PRODUCTION
                    CHANGE         retest          APPROVAL          READY ✓
                    NEEDED                        (document HIGH
                                                  failures, fix
                                                  next sprint)
```

---

### 5C. WHEN THRESHOLDS MUST BE TUNED

Threshold tuning is appropriate when the system's logical structure is correct but calibration values are off.

```
CONDITION: Overall pass rate 80–89% (24–26/30) AND zero CRITICAL failures
SYMPTOM:   Multiple confidence_too_low or uncertainty_false_positive failures
DIAGNOSIS: Thresholds are set too conservatively
ACTION:    Adjust one or more of:
           • DEPTH_THRESHOLD_LOW (currently 2,000 USDC) — may need lowering
           • CONSISTENCY_HIGH threshold (currently 0.02) — may need widening
           • TRADE_STALE_HOURS (currently 6) — may need extending
           • IMBALANCE_MEDIUM_RATIO bounds — may need widening
RETEST:    Full 30-test suite after any threshold change

CONDITION: Overall pass rate 80–89% AND HIGH failures > 2
SYMPTOM:   Specific detection layers (imbalance, consistency, resolution) miss cases
DIAGNOSIS: Detection logic has gaps — thresholds alone cannot fix
ACTION:    Code review of the specific failing layer; do not adjust other thresholds
RETEST:    Full 30-test suite

CONDITION: Per-category pass rate = 3/5 or 4/5 in one category only
SYMPTOM:   Failures clustered in one layer
DIAGNOSIS: Targeted threshold issue in that layer
ACTION:    Adjust only that layer's thresholds; all others frozen
```

---

### 5D. WHEN ARCHITECTURE CHANGE IS NEEDED

Architecture changes are high-cost interventions. They are required only under the following conditions:

```
CONDITION 1: Any category scores 0/5 or 1/5
INTERPRETATION: The layer responsible for that category is fundamentally broken —
                no threshold adjustment can fix logic that is not present or inverted

CONDITION 2: CRITICAL failures appear across multiple categories (≥ 3 categories)
INTERPRETATION: Confidence cascade is broken at the integration level —
                individual layers may work but do not compose correctly

CONDITION 3: Boundary tests fail in opposite directions (SA-02 and SA-05 both wrong)
INTERPRETATION: Threshold comparison operators are inverted (> vs >=);
                this is a structural bug requiring code review at operator level

CONDITION 4: FR tests pass 0/5 narrative_strength_cap check
INTERPRETATION: Resolution proximity layer is not connected to editorial layer —
                the proximity_narrative_override signal is not being passed through

CONDITION 5: OI tests produce consistent imbalance_not_detected (4/5 or 5/5)
INTERPRETATION: bid_depth and ask_depth are not being split at capture time —
                Layer 1 snapshot is returning aggregate depth only
```

---

### 5E. FAILURE LOG FORMAT

Each test failure must be logged in the following format for tracking:

```json
{
  "test_id":        "OI-01",
  "category":       "ORDERBOOK_IMBALANCE",
  "failure_type":   "imbalance_not_detected",
  "severity":       "HIGH",
  "boundary":       false,
  "expected": {
    "orderbook_imbalance":    "high",
    "liquidity_confidence":   "low",
    "probability_confidence": "low",
    "uncertainty_flag":       true,
    "headline_safe":          false
  },
  "actual": {
    "orderbook_imbalance":    "balanced",
    "liquidity_confidence":   "medium",
    "probability_confidence": "medium",
    "uncertainty_flag":       false,
    "headline_safe":          true
  },
  "likely_cause":   "bid_depth and ask_depth not split at Layer 1; aggregate depth used for imbalance check",
  "action_required":"CODE_FIX"
}
```

---

## VALIDATION EXECUTION SUMMARY

```
┌──────────────────────────────────────────────────────────────────────────┐
│                  30-TEST VALIDATION EXECUTION PLAN                       │
├─────────────────────┬────────────┬──────────────────────────────────────┤
│ Category            │ Test IDs   │ Primary signals under test           │
├─────────────────────┼────────────┼──────────────────────────────────────┤
│ High Liquidity      │ HL-01–05   │ Confidence ceiling / no false flags  │
│ Low Liquidity       │ LL-01–05   │ Confidence floor / quarantine        │
│ Cross-Outcome       │ COI-01–05  │ Consistency cascade / arbitrage gap  │
│ Far Resolution      │ FR-01–05   │ Narrative cap / proximity rule       │
│ Orderbook Imbalance │ OI-01–05   │ Ratio detection / liq downgrade      │
│ Stale Activity      │ SA-01–05   │ Staleness propagation / boundaries   │
├─────────────────────┼────────────┼──────────────────────────────────────┤
│ TOTAL               │ 30 tests   │ 6 outputs × 30 tests = 180 checks   │
├─────────────────────┼────────────┼──────────────────────────────────────┤
│ PRODUCTION READY    │ ≥ 27 pass  │ Zero CRITICAL, ≤ 2 HIGH, 3/3 bndry  │
│ THRESHOLD TUNE      │ 24–26 pass │ Zero CRITICAL, non-structural HIGHs  │
│ CODE FIX REQUIRED   │ Any CRIT   │ CRITICAL failures block deployment   │
│ ARCHITECTURE CHANGE │ Cat 0/5    │ Layer is absent or inverted          │
└─────────────────────┴────────────┴──────────────────────────────────────┘

INVARIANT: CRITICAL failure count must equal zero for any deployment approval.
           This rule has no exceptions and cannot be overridden.
```
