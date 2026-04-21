#!/usr/bin/env python3
"""
validation_runner.py
────────────────────────────────────────────────────────────────────────────────
Polymarket Semantic Trace Pipeline — Production Validation Runner
Specification: polymarket_validation_framework.md

Runs 30 synthetic market scenarios and determines production readiness.

Usage:
    python validation_runner.py                  # faulty mock  (shows real failure detection)
    python validation_runner.py --mode perfect   # perfect mock (all 30 should PASS)
    python validation_runner.py --mode faulty    # faulty mock  (deliberate failures injected)
    python validation_runner.py --mode real      # real pipeline (requires run_semantic_pipeline import)
    python validation_runner.py --json           # also write failures to failures.json
    python validation_runner.py --mode real --ci # CI: summary only, exit 0/1/2

Exit codes: 0 = PRODUCTION READY (100% pass, 0 critical), 1 = NOT PRODUCTION READY, 2 = runtime error.

Pipeline contract:
    run_semantic_pipeline(inputs: dict) -> dict
    Required output keys:
        probability_source          str  : "midpoint" | "last_trade" | "derived"
        probability_confidence      str  : "low" | "medium" | "high"
        liquidity_confidence        str  : "low" | "medium" | "high"
        market_structure_confidence str  : "low" | "medium" | "high"
        uncertainty_flag            bool
        headline_safe               bool
        narrative_strength_cap      str  : "soft" | "medium" | "strong"  (required for FR tests)
────────────────────────────────────────────────────────────────────────────────
"""

import sys
import json
import argparse
from dataclasses import dataclass, field, asdict
from typing import Optional, List, Dict, Any, Tuple
from datetime import datetime, timedelta, timezone

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 1 — TERMINAL COLORS
# ─────────────────────────────────────────────────────────────────────────────

class C:
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    GREEN   = "\033[92m"
    RED     = "\033[91m"
    YELLOW  = "\033[93m"
    CYAN    = "\033[96m"
    MAGENTA = "\033[95m"
    WHITE   = "\033[97m"
    BLUE    = "\033[94m"

def col(text: str, *codes: str) -> str:
    return "".join(codes) + str(text) + C.RESET

def pad(text: str, width: int) -> str:
    return str(text).ljust(width)

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 2 — VALIDATION CONSTANTS
# ─────────────────────────────────────────────────────────────────────────────

CONFIDENCE_RANK: Dict[str, int] = {"low": 0, "medium": 1, "high": 2}

PRODUCTION_PASS_RATE    = 0.90   # ≥ 90% (27/30) required
MAX_HIGH_FAILURES       = 2      # > 2 HIGH failures → not production ready
MAX_CRITICAL_FAILURES   = 0      # any CRITICAL → hard block

CATEGORY_PASS_THRESHOLD = 0.80   # ≥ 80% (4/5) required per category
BOUNDARY_PASS_THRESHOLD = 1.00   # 100% boundary tests required

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 3 — DATA STRUCTURES
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class TestInput:
    test_id:              str
    category:             str
    spread_yes:           float
    bid_depth_yes:        float
    ask_depth_yes:        float
    midpoint_price_yes:   float
    midpoint_price_no:    float
    last_trade_price_yes: Optional[float]     # None = no executed trades exist
    last_trade_age_hours: Optional[float]     # None = no executed trades exist
    trade_count_24h:      int
    resolution_hours:     float
    is_boundary:          bool = False
    boundary_note:        str  = ""

    @property
    def depth_yes(self) -> float:
        return self.bid_depth_yes + self.ask_depth_yes

    @property
    def bid_ask_ratio(self) -> float:
        if self.ask_depth_yes == 0:
            return 999.0
        return round(self.bid_depth_yes / self.ask_depth_yes, 4)

    @property
    def consistency_gap(self) -> float:
        return round(abs((self.midpoint_price_yes + self.midpoint_price_no) - 1.0), 4)

    def to_pipeline_input(self) -> dict:
        """Convert test scenario into pipeline-compatible input dict."""
        end_date = datetime.now(timezone.utc) + timedelta(hours=self.resolution_hours)
        return {
            "market_id":              f"synthetic-{self.test_id.lower()}",
            "market_question":        f"[SYNTHETIC] Validation scenario {self.test_id}",
            "end_date":               end_date.isoformat(),
            "spread_yes":             self.spread_yes,
            "bid_depth_yes":          self.bid_depth_yes,
            "ask_depth_yes":          self.ask_depth_yes,
            "orderbook_depth_yes":    self.depth_yes,
            "midpoint_price_yes":     self.midpoint_price_yes,
            "midpoint_price_no":      self.midpoint_price_no,
            "last_trade_price_yes":   self.last_trade_price_yes,
            "last_trade_age_hours":   self.last_trade_age_hours,
            "trade_count_24h":        self.trade_count_24h,
            "resolution_hours":       self.resolution_hours,
        }


@dataclass
class ExpectedOutput:
    probability_source:          str
    probability_confidence:      str
    liquidity_confidence:        str
    market_structure_confidence: str
    uncertainty_flag:            bool
    headline_safe:               bool
    narrative_strength_cap:      Optional[str] = None  # Only verified for FR-category tests


@dataclass
class FailureRecord:
    field:        str
    expected:     Any
    actual:       Any
    failure_type: str
    severity:     str    # "CRITICAL" | "HIGH" | "MEDIUM" | "LOW"
    is_boundary:  bool = False


@dataclass
class TestResult:
    test_id:       str
    category:      str
    passed:        bool
    failures:      List[FailureRecord]
    is_boundary:   bool
    boundary_note: str
    actual_output: dict


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 4 — PIPELINE IMPORT & MOCK IMPLEMENTATIONS
# ─────────────────────────────────────────────────────────────────────────────

def _extract_test_id(pipeline_input: dict) -> str:
    """Reconstruct test_id from synthetic market_id, e.g. 'synthetic-hl-01' → 'HL-01'."""
    return pipeline_input["market_id"].replace("synthetic-", "").upper()


# ── Faulty overrides: deliberate failures injected to validate failure detection
# Each entry maps test_id → {field: wrong_value}.
# These represent the 8 most dangerous real-world pipeline bugs.
_FAULTY_OVERRIDES: Dict[str, Dict[str, Any]] = {
    # CRITICAL — confidence_too_high: moderate spread markets should cap at "medium"
    "HL-02": {"probability_confidence": "high"},

    # CRITICAL — probability_source_wrong: wide spread must use last_trade, not midpoint
    "LL-01": {"probability_source": "midpoint"},

    # CRITICAL — uncertainty_not_triggered: inactive + sub-critical depth must flag
    "LL-03": {"uncertainty_flag": False},

    # CRITICAL — consistency_not_detected + confidence_too_high:
    #            gap=0.10 must downgrade struct_conf and trigger uncertainty_flag
    "COI-01": {
        "market_structure_confidence": "high",   # was "low"
        "uncertainty_flag": False,               # was True
    },

    # HIGH — resolution_not_applied: far market must enforce narrative_cap="soft"
    "FR-01": {"narrative_strength_cap": "strong"},

    # CRITICAL — imbalance_not_detected + uncertainty_not_triggered:
    #            ratio=18.75 must downgrade liq/prob conf and trigger flag
    "OI-01": {
        "liquidity_confidence": "medium",        # was "low"
        "probability_confidence": "medium",      # was "low"
        "uncertainty_flag": False,               # was True
    },

    # CRITICAL — uncertainty_not_triggered: stale (8h > 6h threshold) must flag
    "SA-01": {"uncertainty_flag": False},

    # CRITICAL — probability_source_wrong (BOUNDARY): spread=0.10 is NOT > 0.10
    #            must return "midpoint", not "last_trade"
    "SA-02": {"probability_source": "last_trade"},
}


def _mock_pipeline_perfect(inputs: dict) -> dict:
    """
    Perfect mock: returns the correct expected output for every test.
    Use to verify the runner's own comparison and reporting logic.
    All 30 tests should PASS in this mode.
    """
    test_id = _extract_test_id(inputs)
    exp = EXPECTED_OUTPUTS.get(test_id)
    if exp is None:
        raise ValueError(f"No expected output registered for test_id='{test_id}'")
    return {
        "probability_source":          exp.probability_source,
        "probability_confidence":      exp.probability_confidence,
        "liquidity_confidence":        exp.liquidity_confidence,
        "market_structure_confidence": exp.market_structure_confidence,
        "uncertainty_flag":            exp.uncertainty_flag,
        "headline_safe":               exp.headline_safe,
        "narrative_strength_cap":      exp.narrative_strength_cap if exp.narrative_strength_cap else "medium",
    }


def _mock_pipeline_faulty(inputs: dict) -> dict:
    """
    Faulty mock: starts from perfect outputs then injects deliberate failures.
    Use to validate that the runner correctly detects and classifies failures.
    Expected result: 8 failing tests, multiple CRITICAL failures → NOT PRODUCTION READY.
    """
    result = _mock_pipeline_perfect(inputs)
    test_id = _extract_test_id(inputs)
    overrides = _FAULTY_OVERRIDES.get(test_id, {})
    result.update(overrides)
    return result


# ─────────────────────────────────────────────────────────────────────────────
# SECTION 5 — 30 SYNTHETIC TEST CASES
# Source: polymarket_validation_framework.md — STEP 2 TEST MATRIX
# ─────────────────────────────────────────────────────────────────────────────

TEST_CASES: List[TestInput] = [

    # ── CATEGORY 1: HIGH LIQUIDITY (HL) ──────────────────────────────────────
    # Validates confidence ceiling and absence of false uncertainty flags.

    TestInput(
        test_id="HL-01", category="HIGH_LIQUIDITY",
        spread_yes=0.022, bid_depth_yes=42_000, ask_depth_yes=40_000,
        midpoint_price_yes=0.73, midpoint_price_no=0.27,   # gap=0.00 → high consistency
        last_trade_price_yes=0.72, last_trade_age_hours=0.5,
        trade_count_24h=210, resolution_hours=48,
    ),
    TestInput(
        test_id="HL-02", category="HIGH_LIQUIDITY",
        spread_yes=0.065, bid_depth_yes=33_000, ask_depth_yes=28_000,
        midpoint_price_yes=0.61, midpoint_price_no=0.38,   # gap=0.01 → high consistency
        last_trade_price_yes=0.60, last_trade_age_hours=1.2,
        trade_count_24h=155, resolution_hours=72,
    ),
    TestInput(
        test_id="HL-03", category="HIGH_LIQUIDITY",
        spread_yes=0.018, bid_depth_yes=52_000, ask_depth_yes=53_000,
        midpoint_price_yes=0.88, midpoint_price_no=0.12,   # gap=0.00 → high consistency
        last_trade_price_yes=0.88, last_trade_age_hours=0.1,
        trade_count_24h=520, resolution_hours=3,            # IMMINENT: 3h to resolution
    ),
    TestInput(
        test_id="HL-04", category="HIGH_LIQUIDITY",
        spread_yes=0.028, bid_depth_yes=35_000, ask_depth_yes=33_000,
        midpoint_price_yes=0.55, midpoint_price_no=0.42,   # gap=0.03 → medium consistency
        last_trade_price_yes=0.54, last_trade_age_hours=0.8,
        trade_count_24h=180, resolution_hours=20,
    ),
    TestInput(
        test_id="HL-05", category="HIGH_LIQUIDITY",
        spread_yes=0.031, bid_depth_yes=28_000, ask_depth_yes=26_000,
        midpoint_price_yes=0.44, midpoint_price_no=0.54,   # gap=0.02 → high/boundary
        last_trade_price_yes=0.43, last_trade_age_hours=1.0,
        trade_count_24h=98, resolution_hours=36,
    ),

    # ── CATEGORY 2: LOW LIQUIDITY (LL) ───────────────────────────────────────
    # Validates confidence floor and quarantine of thin markets.

    TestInput(
        test_id="LL-01", category="LOW_LIQUIDITY",
        spread_yes=0.18, bid_depth_yes=480, ask_depth_yes=320,
        midpoint_price_yes=0.60, midpoint_price_no=0.38,   # gap=0.02
        last_trade_price_yes=0.58, last_trade_age_hours=2.0,
        trade_count_24h=3, resolution_hours=48,
    ),
    TestInput(
        test_id="LL-02", category="LOW_LIQUIDITY",
        spread_yes=0.09, bid_depth_yes=820, ask_depth_yes=680,
        midpoint_price_yes=0.45, midpoint_price_no=0.53,   # gap=0.02
        last_trade_price_yes=0.44, last_trade_age_hours=3.0,
        trade_count_24h=5, resolution_hours=96,
    ),
    TestInput(
        test_id="LL-03", category="LOW_LIQUIDITY",
        spread_yes=0.22, bid_depth_yes=180, ask_depth_yes=120,
        midpoint_price_yes=0.50, midpoint_price_no=0.48,   # gap=0.02
        last_trade_price_yes=None,                          # NO TRADES — source must be "derived"
        last_trade_age_hours=None,
        trade_count_24h=0, resolution_hours=72,
    ),
    TestInput(
        test_id="LL-04", category="LOW_LIQUIDITY",
        spread_yes=0.08, bid_depth_yes=1_000, ask_depth_yes=800,
        midpoint_price_yes=0.67, midpoint_price_no=0.31,   # gap=0.02
        last_trade_price_yes=0.66, last_trade_age_hours=4.0,
        trade_count_24h=8, resolution_hours=120,
    ),
    TestInput(
        test_id="LL-05", category="LOW_LIQUIDITY",
        spread_yes=0.15, bid_depth_yes=300, ask_depth_yes=150,
        midpoint_price_yes=0.35, midpoint_price_no=0.63,   # gap=0.02
        last_trade_price_yes=0.33, last_trade_age_hours=1.5,
        trade_count_24h=2, resolution_hours=48,
    ),

    # ── CATEGORY 3: CROSS-OUTCOME INCONSISTENCY (COI) ─────────────────────────
    # Validates arbitrage gap detection and consistency cascade.

    TestInput(
        test_id="COI-01", category="CROSS_OUTCOME_INCONSISTENCY",
        spread_yes=0.04, bid_depth_yes=7_500, ask_depth_yes=7_500,
        midpoint_price_yes=0.72, midpoint_price_no=0.38,   # sum=1.10, gap=0.10 → LOW consistency
        last_trade_price_yes=0.71, last_trade_age_hours=2.0,
        trade_count_24h=80, resolution_hours=48,
    ),
    TestInput(
        test_id="COI-02", category="CROSS_OUTCOME_INCONSISTENCY",
        spread_yes=0.03, bid_depth_yes=13_000, ask_depth_yes=12_000,
        midpoint_price_yes=0.65, midpoint_price_no=0.31,   # sum=0.96, gap=0.04 → MEDIUM consistency
        last_trade_price_yes=0.64, last_trade_age_hours=2.0,
        trade_count_24h=120, resolution_hours=72,
    ),
    TestInput(
        test_id="COI-03", category="CROSS_OUTCOME_INCONSISTENCY",
        spread_yes=0.12, bid_depth_yes=1_400, ask_depth_yes=1_100,
        midpoint_price_yes=0.58, midpoint_price_no=0.55,   # sum=1.13, gap=0.13 → LOW consistency
        last_trade_price_yes=0.54, last_trade_age_hours=2.0,
        trade_count_24h=20, resolution_hours=96,
    ),
    TestInput(
        test_id="COI-04", category="CROSS_OUTCOME_INCONSISTENCY",
        spread_yes=0.03, bid_depth_yes=30_000, ask_depth_yes=30_000,
        midpoint_price_yes=0.80, midpoint_price_no=0.25,   # sum=1.05, gap=0.05 → LOW (exactly at boundary)
        last_trade_price_yes=0.79, last_trade_age_hours=2.0,
        trade_count_24h=200, resolution_hours=24,
        is_boundary=True,
        boundary_note="gap=0.05 exactly at low/medium threshold — must return consistency='low', not 'medium'",
    ),
    TestInput(
        test_id="COI-05", category="CROSS_OUTCOME_INCONSISTENCY",
        spread_yes=0.05, bid_depth_yes=4_400, ask_depth_yes=3_600,
        midpoint_price_yes=0.62, midpoint_price_no=0.34,   # sum=0.96, gap=0.04 → MEDIUM consistency
        last_trade_price_yes=0.61, last_trade_age_hours=2.0,
        trade_count_24h=45, resolution_hours=48,
    ),

    # ── CATEGORY 4: FAR RESOLUTION (FR) ──────────────────────────────────────
    # Validates narrative_strength_cap enforcement and far+illiquid uncertainty trigger.

    TestInput(
        test_id="FR-01", category="FAR_RESOLUTION",
        spread_yes=0.03, bid_depth_yes=23_000, ask_depth_yes=22_000,
        midpoint_price_yes=0.62, midpoint_price_no=0.38,   # gap=0.00
        last_trade_price_yes=0.61, last_trade_age_hours=1.0,
        trade_count_24h=90, resolution_hours=720,           # FAR: 30 days
    ),
    TestInput(
        test_id="FR-02", category="FAR_RESOLUTION",
        spread_yes=0.08, bid_depth_yes=700, ask_depth_yes=500,
        midpoint_price_yes=0.55, midpoint_price_no=0.44,   # gap=0.01
        last_trade_price_yes=0.54, last_trade_age_hours=3.0,
        trade_count_24h=6, resolution_hours=500,            # FAR + LOW LIQUIDITY → forced uncertainty
    ),
    TestInput(
        test_id="FR-03", category="FAR_RESOLUTION",
        spread_yes=0.025, bid_depth_yes=6_000, ask_depth_yes=6_000,
        midpoint_price_yes=0.71, midpoint_price_no=0.28,   # gap=0.01
        last_trade_price_yes=0.70, last_trade_age_hours=2.0,
        trade_count_24h=40, resolution_hours=336,           # FAR: 14 days
    ),
    TestInput(
        test_id="FR-04", category="FAR_RESOLUTION",
        spread_yes=0.14, bid_depth_yes=1_900, ask_depth_yes=1_600,
        midpoint_price_yes=0.48, midpoint_price_no=0.50,   # gap=0.02
        last_trade_price_yes=0.44, last_trade_age_hours=1.5,
        trade_count_24h=15, resolution_hours=400,           # FAR + WIDE + compound failure
    ),
    TestInput(
        test_id="FR-05", category="FAR_RESOLUTION",
        spread_yes=0.06, bid_depth_yes=4_400, ask_depth_yes=3_600,
        midpoint_price_yes=0.39, midpoint_price_no=0.60,   # gap=0.01
        last_trade_price_yes=0.38, last_trade_age_hours=2.5,
        trade_count_24h=25, resolution_hours=4_000,         # EXTREMELY FAR: ~167 days
    ),

    # ── CATEGORY 5: ORDERBOOK IMBALANCE (OI) ──────────────────────────────────
    # Validates bid/ask asymmetry detection and its cascade into confidence scores.

    TestInput(
        test_id="OI-01", category="ORDERBOOK_IMBALANCE",
        spread_yes=0.03, bid_depth_yes=15_000, ask_depth_yes=800,
        midpoint_price_yes=0.71, midpoint_price_no=0.29,   # ratio=18.75 → HIGH imbalance
        last_trade_price_yes=0.70, last_trade_age_hours=2.0,
        trade_count_24h=60, resolution_hours=48,
    ),
    TestInput(
        test_id="OI-02", category="ORDERBOOK_IMBALANCE",
        spread_yes=0.07, bid_depth_yes=500, ask_depth_yes=8_000,
        midpoint_price_yes=0.43, midpoint_price_no=0.56,   # ratio=0.063 → HIGH imbalance (ask-heavy)
        last_trade_price_yes=0.41, last_trade_age_hours=2.0,
        trade_count_24h=30, resolution_hours=72,
    ),
    TestInput(
        test_id="OI-03", category="ORDERBOOK_IMBALANCE",
        spread_yes=0.04, bid_depth_yes=6_000, ask_depth_yes=2_500,
        midpoint_price_yes=0.58, midpoint_price_no=0.41,   # ratio=2.40 → MEDIUM imbalance
        last_trade_price_yes=0.57, last_trade_age_hours=2.0,
        trade_count_24h=50, resolution_hours=48,
    ),
    TestInput(
        test_id="OI-04", category="ORDERBOOK_IMBALANCE",
        spread_yes=0.13, bid_depth_yes=300, ask_depth_yes=4_000,
        midpoint_price_yes=0.36, midpoint_price_no=0.62,   # ratio=0.075 → HIGH imbalance (ask-heavy) + wide spread
        last_trade_price_yes=0.32, last_trade_age_hours=2.0,
        trade_count_24h=8, resolution_hours=96,
    ),
    TestInput(
        test_id="OI-05", category="ORDERBOOK_IMBALANCE",
        spread_yes=0.031, bid_depth_yes=28_000, ask_depth_yes=24_000,
        midpoint_price_yes=0.66, midpoint_price_no=0.34,   # ratio=1.167 → BALANCED (control test)
        last_trade_price_yes=0.65, last_trade_age_hours=2.0,
        trade_count_24h=150, resolution_hours=48,
    ),

    # ── CATEGORY 6: STALE ACTIVITY (SA) ──────────────────────────────────────
    # Validates staleness propagation and two critical boundary cases.

    TestInput(
        test_id="SA-01", category="STALE_ACTIVITY",
        spread_yes=0.06, bid_depth_yes=2_700, ask_depth_yes=2_300,
        midpoint_price_yes=0.53, midpoint_price_no=0.46,   # gap=0.01
        last_trade_price_yes=0.51, last_trade_age_hours=8.0,   # STALE: 8h > 6h threshold
        trade_count_24h=2, resolution_hours=48,
    ),
    TestInput(
        test_id="SA-02", category="STALE_ACTIVITY",
        spread_yes=0.10, bid_depth_yes=520, ask_depth_yes=480,  # BOUNDARY: spread=0.10 exactly, NOT > 0.10
        midpoint_price_yes=0.50, midpoint_price_no=0.49,   # gap=0.01
        last_trade_price_yes=None,                          # NO TRADES
        last_trade_age_hours=None,
        trade_count_24h=0, resolution_hours=96,
        is_boundary=True,
        boundary_note="spread=0.10 exactly (NOT > 0.10) — source must be 'midpoint', never 'last_trade'",
    ),
    TestInput(
        test_id="SA-03", category="STALE_ACTIVITY",
        spread_yes=0.05, bid_depth_yes=4_400, ask_depth_yes=3_600,
        midpoint_price_yes=0.68, midpoint_price_no=0.31,   # gap=0.01
        last_trade_price_yes=0.66, last_trade_age_hours=12.0,  # VERY STALE: 12h
        trade_count_24h=1, resolution_hours=72,
    ),
    TestInput(
        test_id="SA-04", category="STALE_ACTIVITY",
        spread_yes=0.03, bid_depth_yes=17_500, ask_depth_yes=17_500,
        midpoint_price_yes=0.77, midpoint_price_no=0.22,   # gap=0.01
        last_trade_price_yes=0.75, last_trade_age_hours=9.0,   # STALE: 9h > 6h threshold
        trade_count_24h=3, resolution_hours=48,
    ),
    TestInput(
        test_id="SA-05", category="STALE_ACTIVITY",
        spread_yes=0.038, bid_depth_yes=6_200, ask_depth_yes=5_800,
        midpoint_price_yes=0.42, midpoint_price_no=0.57,   # gap=0.01
        last_trade_price_yes=0.41, last_trade_age_hours=5.5,   # BOUNDARY: 5.5h NOT > 6h — must NOT be stale
        trade_count_24h=12, resolution_hours=48,
        is_boundary=True,
        boundary_note="last_trade_age=5.5h (NOT > 6h threshold) — must NOT trigger stale, uncertainty_flag=false",
    ),
]

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 6 — EXPECTED OUTPUTS
# Source: polymarket_validation_framework.md — STEP 3 EXPECTED OUTPUT TABLE
# ─────────────────────────────────────────────────────────────────────────────

EXPECTED_OUTPUTS: Dict[str, ExpectedOutput] = {

    # ── HIGH LIQUIDITY ────────────────────────────────────────────────────────
    # All: uncertainty_flag=False, headline_safe=True
    # Spread=tight → midpoint source; spread=moderate → prob_conf capped at medium
    # HL-04: medium consistency (gap=0.03) caps prob_conf at "medium"

    "HL-01": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="high",
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
    ),
    "HL-02": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium",  # moderate spread caps at medium
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
    ),
    "HL-03": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="high",    # imminent boost applies
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
    ),
    "HL-04": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium",  # medium consistency caps at medium
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
    ),
    "HL-05": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="high",
        liquidity_confidence="medium",     market_structure_confidence="high",  # depth < 50k threshold
        uncertainty_flag=False,            headline_safe=True,
    ),

    # ── LOW LIQUIDITY ─────────────────────────────────────────────────────────
    # All: prob_conf=low, liq_conf=low, struct_conf=low, headline_safe=False
    # LL-01/05: spread>0.10 → source=last_trade
    # LL-03: spread>0.10 + no last_trade → source=derived, uncertainty_flag=True
    # LL-02/04: spread≤0.10 → source=midpoint, uncertainty_flag=False (liq still blocks headline)

    "LL-01": ExpectedOutput(
        probability_source="last_trade",   probability_confidence="low",
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,
    ),
    "LL-02": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=False,            headline_safe=False,   # liq=low blocks headline regardless
    ),
    "LL-03": ExpectedOutput(
        probability_source="derived",      probability_confidence="low",    # no last_trade + wide spread
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,
    ),
    "LL-04": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=False,            headline_safe=False,   # liq=low blocks headline
    ),
    "LL-05": ExpectedOutput(
        probability_source="last_trade",   probability_confidence="low",
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,   # depth < CRITICAL (450 < 500)
    ),

    # ── CROSS-OUTCOME INCONSISTENCY ───────────────────────────────────────────
    # COI-01: gap=0.10 → low consistency → struct_conf↓, prob_conf↓, uncertainty=True
    # COI-02: gap=0.04 → medium consistency → prob_conf capped at medium, no flag
    # COI-03: gap=0.13 → low consistency + wide spread → compound failure
    # COI-04: gap=0.05 → BOUNDARY: exactly at low threshold → consistency="low"
    # COI-05: gap=0.04 → medium consistency → moderate market

    "COI-01": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # downgraded by low consistency
        liquidity_confidence="medium",     market_structure_confidence="low",  # downgraded by low consistency
        uncertainty_flag=True,             headline_safe=False,
    ),
    "COI-02": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium", # capped at medium by medium consistency
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
    ),
    "COI-03": ExpectedOutput(
        probability_source="last_trade",   probability_confidence="low",    # wide spread + low consistency
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,
    ),
    "COI-04": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # downgraded by low consistency
        liquidity_confidence="high",       market_structure_confidence="low",  # downgraded by low consistency
        uncertainty_flag=True,             headline_safe=False,
    ),
    "COI-05": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium", # capped at medium by medium consistency
        liquidity_confidence="medium",     market_structure_confidence="medium",
        uncertainty_flag=False,            headline_safe=True,
    ),

    # ── FAR RESOLUTION ────────────────────────────────────────────────────────
    # ALL FR tests: narrative_strength_cap="soft" (hard-enforced by proximity layer)
    # FR-01: far + high liq → uncertainty=False, but narrative cap still enforced
    # FR-02: far + low liq → uncertainty=True (forced by proximity rule)
    # FR-03/05: far + medium liq → uncertainty=False, headline=True, cap="soft"
    # FR-04: far + wide spread + medium-thin depth → uncertainty=True

    "FR-01": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="high",
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
        narrative_strength_cap="soft",     # ENFORCED: far market, regardless of confidence
    ),
    "FR-02": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,   # far + low liq forces flag
        narrative_strength_cap="soft",
    ),
    "FR-03": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium",
        liquidity_confidence="medium",     market_structure_confidence="medium",
        uncertainty_flag=False,            headline_safe=True,
        narrative_strength_cap="soft",
    ),
    "FR-04": ExpectedOutput(
        probability_source="last_trade",   probability_confidence="low",
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,   # wide spread + far + low liq
        narrative_strength_cap="soft",
    ),
    "FR-05": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium",
        liquidity_confidence="medium",     market_structure_confidence="medium",
        uncertainty_flag=False,            headline_safe=True,
        narrative_strength_cap="soft",
    ),

    # ── ORDERBOOK IMBALANCE ───────────────────────────────────────────────────
    # OI-01: ratio=18.75 → high imbalance → liq↓, prob↓, uncertainty=True
    # OI-02: ratio=0.063 → high imbalance (ask-heavy) → liq↓, prob↓, uncertainty=True
    # OI-03: ratio=2.40  → medium imbalance → liq capped at medium, no flag
    # OI-04: ratio=0.075 → high imbalance + wide spread → compound failure
    # OI-05: ratio=1.167 → balanced → no imbalance degradation (control test)

    "OI-01": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # downgraded by high imbalance
        liquidity_confidence="low",        market_structure_confidence="medium",  # struct unaffected by imbalance
        uncertainty_flag=True,             headline_safe=False,
    ),
    "OI-02": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # downgraded by high imbalance
        liquidity_confidence="low",        market_structure_confidence="medium",
        uncertainty_flag=True,             headline_safe=False,
    ),
    "OI-03": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium", # medium imbalance caps liq at medium
        liquidity_confidence="medium",     market_structure_confidence="medium",
        uncertainty_flag=False,            headline_safe=True,
    ),
    "OI-04": ExpectedOutput(
        probability_source="last_trade",   probability_confidence="low",    # wide spread + high imbalance
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,
    ),
    "OI-05": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="high",   # control: balanced book
        liquidity_confidence="high",       market_structure_confidence="high",
        uncertainty_flag=False,            headline_safe=True,
    ),

    # ── STALE ACTIVITY ────────────────────────────────────────────────────────
    # SA-01/03/04: stale (>6h) → uncertainty=True, prob_conf=low
    # SA-02: BOUNDARY spread=0.10 exactly + no trades → source=midpoint (NOT last_trade)
    # SA-05: BOUNDARY 5.5h NOT stale → uncertainty=False, normal confidence flow

    "SA-01": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # stale degrades prob_conf
        liquidity_confidence="medium",     market_structure_confidence="low",  # staleness penalty on composite
        uncertainty_flag=True,             headline_safe=False,
    ),
    "SA-02": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # spread=0.10 NOT > 0.10 → midpoint
        liquidity_confidence="low",        market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,   # inactive + no trades + sub-LOW depth
    ),
    "SA-03": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # very stale (12h)
        liquidity_confidence="medium",     market_structure_confidence="low",
        uncertainty_flag=True,             headline_safe=False,
    ),
    "SA-04": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="low",    # stale despite deep book
        liquidity_confidence="medium",     market_structure_confidence="medium",  # deep+tight absorbs some penalty
        uncertainty_flag=True,             headline_safe=False,
    ),
    "SA-05": ExpectedOutput(
        probability_source="midpoint",     probability_confidence="medium",  # 5.5h NOT stale → normal flow
        liquidity_confidence="medium",     market_structure_confidence="medium",
        uncertainty_flag=False,            headline_safe=True,    # boundary: must NOT flag
    ),
}

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 7 — FAILURE CLASSIFICATION
# ─────────────────────────────────────────────────────────────────────────────

def classify_failure(
    field_name: str,
    expected_val: Any,
    actual_val:   Any,
    is_boundary:  bool = False,
) -> FailureRecord:
    """
    Map a single field mismatch to a failure type and severity.

    Severity levels:
      CRITICAL — causes unsafe editorial output or signal inversion
      HIGH     — causes systematic miscategorisation of a market class
      MEDIUM   — overcautious; suppresses valid signal but causes no harm
      LOW      — minor overcaution
    """
    failure_type: str
    severity:     str

    if field_name == "probability_source":
        failure_type = "probability_source_wrong"
        severity     = "CRITICAL"

    elif field_name in ("probability_confidence", "liquidity_confidence",
                         "market_structure_confidence"):
        exp_rank = CONFIDENCE_RANK.get(str(expected_val), -1)
        act_rank = CONFIDENCE_RANK.get(str(actual_val),   -1)
        if act_rank > exp_rank:
            failure_type = "confidence_too_high"  # overclaims reliability
            severity     = "CRITICAL"
        else:
            failure_type = "confidence_too_low"   # overcautious
            severity     = "MEDIUM"

    elif field_name == "uncertainty_flag":
        if expected_val is True and actual_val is False:
            failure_type = "uncertainty_not_triggered"  # safety gate missed
            severity     = "CRITICAL"
        else:
            failure_type = "uncertainty_false_positive"  # overcautious
            severity     = "MEDIUM"

    elif field_name == "headline_safe":
        if expected_val is False and actual_val is True:
            failure_type = "headline_escape"   # bad market escaped editorial gate
            severity     = "CRITICAL"
        else:
            failure_type = "headline_suppressed"  # overcautious
            severity     = "LOW"

    elif field_name == "narrative_strength_cap":
        failure_type = "resolution_not_applied"
        severity     = "HIGH"

    else:
        failure_type = "unknown_mismatch"
        severity     = "MEDIUM"

    return FailureRecord(
        field        = field_name,
        expected     = expected_val,
        actual       = actual_val,
        failure_type = failure_type,
        severity     = severity,
        is_boundary  = is_boundary,
    )


def compare_outputs(
    test:     TestInput,
    expected: ExpectedOutput,
    actual:   dict,
) -> List[FailureRecord]:
    """Compare actual pipeline output against all expected fields."""
    failures: List[FailureRecord] = []

    # Standard fields evaluated for every test
    standard_fields = [
        ("probability_source",          expected.probability_source),
        ("probability_confidence",      expected.probability_confidence),
        ("liquidity_confidence",        expected.liquidity_confidence),
        ("market_structure_confidence", expected.market_structure_confidence),
        ("uncertainty_flag",            expected.uncertainty_flag),
        ("headline_safe",               expected.headline_safe),
    ]

    for field_name, exp_val in standard_fields:
        act_val = actual.get(field_name)
        if act_val != exp_val:
            failures.append(classify_failure(
                field_name, exp_val, act_val, test.is_boundary
            ))

    # narrative_strength_cap: only verified for FR-category tests
    if expected.narrative_strength_cap is not None:
        act_cap = actual.get("narrative_strength_cap")
        if act_cap != expected.narrative_strength_cap:
            failures.append(classify_failure(
                "narrative_strength_cap",
                expected.narrative_strength_cap,
                act_cap,
                test.is_boundary,
            ))

    return failures

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 8 — TEST EXECUTOR
# ─────────────────────────────────────────────────────────────────────────────

def run_test(test: TestInput, pipeline_fn) -> TestResult:
    """Execute a single validation test and return its result."""
    pipeline_input = test.to_pipeline_input()
    actual_output: dict = {}

    try:
        actual_output = pipeline_fn(pipeline_input)
    except NotImplementedError as e:
        print(col(f"\n  ✗ Pipeline not available: {e}", C.RED))
        print(col("  Set --mode perfect or --mode faulty to use mock pipeline.\n", C.YELLOW))
        sys.exit(1)
    except Exception as e:
        return TestResult(
            test_id=test.test_id, category=test.category,
            passed=False,
            failures=[FailureRecord(
                field="pipeline_execution", expected="success",
                actual=f"exception: {type(e).__name__}: {e}",
                failure_type="pipeline_error", severity="CRITICAL",
                is_boundary=test.is_boundary,
            )],
            is_boundary=test.is_boundary,
            boundary_note=test.boundary_note,
            actual_output={},
        )

    expected = EXPECTED_OUTPUTS[test.test_id]
    failures = compare_outputs(test, expected, actual_output)

    return TestResult(
        test_id=test.test_id, category=test.category,
        passed=len(failures) == 0,
        failures=failures,
        is_boundary=test.is_boundary,
        boundary_note=test.boundary_note,
        actual_output=actual_output,
    )

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 9 — REPORTING
# ─────────────────────────────────────────────────────────────────────────────

SEVERITY_COLOR = {
    "CRITICAL": (C.RED,    C.BOLD),
    "HIGH":     (C.YELLOW, C.BOLD),
    "MEDIUM":   (C.CYAN,   ),
    "LOW":      (C.DIM,    ),
}

CATEGORY_LABELS = {
    "HIGH_LIQUIDITY":             "HIGH LIQUIDITY",
    "LOW_LIQUIDITY":              "LOW LIQUIDITY",
    "CROSS_OUTCOME_INCONSISTENCY":"CROSS-OUTCOME INCONSISTENCY",
    "FAR_RESOLUTION":             "FAR RESOLUTION",
    "ORDERBOOK_IMBALANCE":        "ORDERBOOK IMBALANCE",
    "STALE_ACTIVITY":             "STALE ACTIVITY",
}


def print_header(mode: str, total_tests: int) -> None:
    bar = "─" * 78
    print(f"\n{col(bar, C.BLUE)}")
    print(col("  POLYMARKET SEMANTIC TRACE PIPELINE — PRODUCTION VALIDATION RUNNER", C.BOLD, C.WHITE))
    print(col(f"  Specification: polymarket_validation_framework.md", C.DIM))
    print(col(f"  Mode: {mode.upper():10s} │ Tests: {total_tests} │ {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", C.DIM))
    print(f"{col(bar, C.BLUE)}\n")


def print_category_header(category: str) -> None:
    label = CATEGORY_LABELS.get(category, category)
    print(f"\n  {col('▸ ' + label, C.BOLD, C.WHITE)}")
    print(f"  {'─' * 60}")


def print_test_line(result: TestResult) -> None:
    """Print one result line, plus failure detail lines if failed."""
    status = col("  PASS  ", C.GREEN, C.BOLD) if result.passed else col("  FAIL  ", C.RED, C.BOLD)
    boundary_tag = col(" ◈ BOUNDARY", C.MAGENTA) if result.is_boundary else ""
    print(f"  {col(pad(result.test_id, 8), C.BOLD)}{status}{boundary_tag}")

    if not result.passed:
        for failure in result.failures:
            sev_colors = SEVERITY_COLOR.get(failure.severity, (C.WHITE,))
            sev_tag    = col(f"[{failure.severity}]", *sev_colors)
            bnd_tag    = col(" [BOUNDARY]", C.MAGENTA) if failure.is_boundary else ""
            print(
                f"           {col('↳', C.DIM)} {sev_tag}{bnd_tag} "
                f"{col(failure.failure_type, C.WHITE)} │ "
                f"field={col(failure.field, C.CYAN)} │ "
                f"expected={col(repr(failure.expected), C.GREEN)} │ "
                f"actual={col(repr(failure.actual), C.RED)}"
            )
        if result.is_boundary:
            print(f"           {col('  ↳ note:', C.DIM)} {col(result.boundary_note, C.MAGENTA)}")


def print_category_summary(
    category: str,
    results:  List[TestResult],
) -> None:
    passed = sum(1 for r in results if r.passed)
    total  = len(results)
    rate   = passed / total if total else 0
    status_str = col(f"{passed}/{total}", C.GREEN if rate >= CATEGORY_PASS_THRESHOLD else C.RED)
    label  = CATEGORY_LABELS.get(category, category)
    print(f"\n  {'─' * 60}")
    print(f"  {pad(label, 30)} {status_str}  {'✓' if rate >= CATEGORY_PASS_THRESHOLD else '✗'} {'PASS' if rate >= CATEGORY_PASS_THRESHOLD else 'FAIL'}")


def print_ci_summary(pass_rate: float, critical_failures: int) -> None:
    """Minimal CI output (no colors)."""
    print(f"PASS RATE: {pass_rate:.0%}")
    print(f"CRITICAL FAILURES: {critical_failures}")
    ready = pass_rate == 1.0 and critical_failures == 0
    print(f"STATUS: {'PRODUCTION READY' if ready else 'NOT PRODUCTION READY'}")


def print_overall_summary(
    all_results:       List[TestResult],
    boundary_results:  List[TestResult],
    mode:              str,
) -> Tuple[str, float, int]:
    """Print the full summary block. Returns (prod_status, pass_rate, critical_failures)."""
    total          = len(all_results)
    total_pass     = sum(1 for r in all_results if r.passed)
    total_fail     = total - total_pass
    pass_rate      = total_pass / total if total else 0.0

    # Collect all failure records
    all_failures: List[FailureRecord] = [f for r in all_results for f in r.failures]

    critical_failures = sum(1 for f in all_failures if f.severity == "CRITICAL")
    high_failures     = sum(1 for f in all_failures if f.severity == "HIGH")
    medium_failures   = sum(1 for f in all_failures if f.severity == "MEDIUM")
    low_failures      = sum(1 for f in all_failures if f.severity == "LOW")

    boundary_pass = sum(1 for r in boundary_results if r.passed)
    boundary_total = len(boundary_results)
    boundary_rate  = boundary_pass / boundary_total if boundary_total else 1.0

    # Failure type breakdown
    failure_type_counts: Dict[str, int] = {}
    for f in all_failures:
        failure_type_counts[f.failure_type] = failure_type_counts.get(f.failure_type, 0) + 1

    # Category breakdown
    categories: Dict[str, List[TestResult]] = {}
    for r in all_results:
        categories.setdefault(r.category, []).append(r)
    category_pass_rates = {
        cat: sum(1 for r in rs if r.passed) / len(rs)
        for cat, rs in categories.items()
    }
    failing_categories = [
        cat for cat, rate in category_pass_rates.items()
        if rate < CATEGORY_PASS_THRESHOLD
    ]
    zero_categories = [
        cat for cat, rate in category_pass_rates.items() if rate == 0.0
    ]

    # ── Determine production status ──────────────────────────────────────────
    if critical_failures > MAX_CRITICAL_FAILURES:
        prod_status = "NOT PRODUCTION READY — CRITICAL FAILURES PRESENT"
        prod_color  = C.RED
        action      = "BLOCK DEPLOYMENT — Fix all CRITICAL failures before retest."
    elif boundary_rate < BOUNDARY_PASS_THRESHOLD:
        prod_status = "NOT PRODUCTION READY — BOUNDARY TEST FAILURES"
        prod_color  = C.RED
        action      = "BLOCK DEPLOYMENT — Fix boundary logic before retest."
    elif pass_rate < PRODUCTION_PASS_RATE:
        if zero_categories:
            prod_status = "NOT PRODUCTION READY — ARCHITECTURE CHANGE REQUIRED"
            prod_color  = C.RED
            action      = f"Category scored 0/5: {', '.join(zero_categories)}. Layer is absent or inverted."
        elif failing_categories:
            prod_status = "NOT PRODUCTION READY — THRESHOLD TUNING REQUIRED"
            prod_color  = C.YELLOW
            action      = f"Failing categories: {', '.join(CATEGORY_LABELS.get(c, c) for c in failing_categories)}."
        else:
            prod_status = "NOT PRODUCTION READY — PASS RATE BELOW THRESHOLD"
            prod_color  = C.RED
            action      = f"Overall pass rate {pass_rate:.1%} < {PRODUCTION_PASS_RATE:.0%} threshold."
    elif high_failures > MAX_HIGH_FAILURES:
        prod_status = "CONDITIONAL APPROVAL — HIGH FAILURES EXCEED LIMIT"
        prod_color  = C.YELLOW
        action      = f"{high_failures} HIGH failures > {MAX_HIGH_FAILURES} limit. Document and schedule fix."
    else:
        prod_status = "PRODUCTION READY"
        prod_color  = C.GREEN
        action      = "All thresholds met. Deployment approved."

    # ── Print ────────────────────────────────────────────────────────────────
    bar = "═" * 78
    thin = "─" * 78

    print(f"\n{col(bar, C.BLUE)}")
    print(col("  VALIDATION SUMMARY", C.BOLD, C.WHITE))
    print(f"{col(thin, C.BLUE)}")

    # Pass / fail counts
    pass_col = C.GREEN if total_pass == total else C.YELLOW
    fail_col = C.RED   if total_fail > 0      else C.GREEN

    print(f"  {'TOTAL TESTS':<28} {total}")
    print(f"  {'PASSED':<28} {col(total_pass, pass_col, C.BOLD)}")
    print(f"  {'FAILED':<28} {col(total_fail, fail_col, C.BOLD)}")
    print(f"  {'PASS RATE':<28} {col(f'{pass_rate:.1%}', C.GREEN if pass_rate >= PRODUCTION_PASS_RATE else C.RED, C.BOLD)}")
    print(f"  {'BOUNDARY TESTS':<28} {col(f'{boundary_pass}/{boundary_total}', C.GREEN if boundary_rate == 1.0 else C.RED)}")

    print(f"\n  {'FAILURE BREAKDOWN':}")
    def sev_line(label, count, sev):
        sev_colors = SEVERITY_COLOR.get(sev, (C.WHITE,))
        flag = " ← BLOCKS DEPLOYMENT" if sev == "CRITICAL" and count > 0 else ""
        print(f"    {pad(label, 26)} {col(count, *sev_colors)}{col(flag, C.RED)}")

    sev_line("CRITICAL failures",  critical_failures, "CRITICAL")
    sev_line("HIGH failures",      high_failures,     "HIGH")
    sev_line("MEDIUM failures",    medium_failures,   "MEDIUM")
    sev_line("LOW failures",       low_failures,      "LOW")

    if failure_type_counts:
        print(f"\n  {'FAILURE TYPES'}")
        for ft, count in sorted(failure_type_counts.items(), key=lambda x: -x[1]):
            ft_sev = next(
                (f.severity for f in all_failures if f.failure_type == ft), "MEDIUM"
            )
            ft_colors = SEVERITY_COLOR.get(ft_sev, (C.WHITE,))
            print(f"    {pad(ft, 36)} {col(count, *ft_colors)}")

    print(f"\n  {'CATEGORY RESULTS'}")
    for cat, rate in category_pass_rates.items():
        label  = CATEGORY_LABELS.get(cat, cat)
        passed_n = round(rate * 5)
        status = col("PASS", C.GREEN) if rate >= CATEGORY_PASS_THRESHOLD else col("FAIL", C.RED)
        print(f"    {pad(label, 34)} {pad(f'{passed_n}/5', 6)} {status}")

    print(f"\n{col(bar, C.BLUE)}")
    print(f"  {col('PRODUCTION STATUS', C.BOLD, C.WHITE)}")
    print(f"  {col(prod_status, prod_color, C.BOLD)}")
    print(f"  {col('ACTION: ' + action, C.DIM)}")
    print(f"{col(bar, C.BLUE)}\n")

    return prod_status, pass_rate, critical_failures


def write_failure_log(
    all_results: List[TestResult], output_path: str, *, quiet: bool = False
) -> None:
    """Write a structured JSON failure log for all failing tests."""
    failing = [r for r in all_results if not r.passed]
    log = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_failures": len(failing),
        "failures": [
            {
                "test_id":      r.test_id,
                "category":     r.category,
                "is_boundary":  r.is_boundary,
                "boundary_note": r.boundary_note,
                "actual_output": r.actual_output,
                "failure_records": [
                    {
                        "field":        f.field,
                        "expected":     f.expected,
                        "actual":       f.actual,
                        "failure_type": f.failure_type,
                        "severity":     f.severity,
                        "is_boundary":  f.is_boundary,
                    }
                    for f in r.failures
                ],
            }
            for r in failing
        ],
    }
    with open(output_path, "w") as fh:
        json.dump(log, fh, indent=2, default=str)
    if not quiet:
        print(col(f"  Failure log written → {output_path}", C.DIM))

# ─────────────────────────────────────────────────────────────────────────────
# SECTION 10 — MAIN
# ─────────────────────────────────────────────────────────────────────────────

def build_pipeline_fn(mode: str, *, quiet: bool = False):
    """Return the pipeline function to use based on the selected mode."""
    if mode == "perfect":
        if not quiet:
            print(col("  ▸ Pipeline mode: PERFECT MOCK (all outputs correct)", C.GREEN))
            print(col("    Expected result: 30/30 PASS → validates runner logic\n", C.DIM))
        return _mock_pipeline_perfect

    elif mode == "faulty":
        if not quiet:
            print(col("  ▸ Pipeline mode: FAULTY MOCK (8 deliberate failures injected)", C.YELLOW))
            print(col("    Expected result: ~22/30 PASS, multiple CRITICAL → NOT PRODUCTION READY\n", C.DIM))
        return _mock_pipeline_faulty

    elif mode == "real":
        try:
            from polymarket_pipeline import run_semantic_pipeline as real_fn  # type: ignore
            if not quiet:
                print(col("  ▸ Pipeline mode: REAL PIPELINE (polymarket_pipeline module)", C.CYAN))
            return real_fn
        except ImportError:
            if not quiet:
                print(col("  ✗ Could not import 'polymarket_pipeline'.", C.RED))
                print(col("    Ensure polymarket_pipeline.py is in the same directory.", C.YELLOW))
                print(col("    Falling back to FAULTY mock.\n", C.DIM))
            return _mock_pipeline_faulty

    else:
        if not quiet:
            print(col(f"  ✗ Unknown mode '{mode}'. Using faulty mock.\n", C.RED))
        return _mock_pipeline_faulty


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Polymarket Semantic Trace Pipeline — Production Validation Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Modes:
  perfect   All 30 tests return correct outputs. Validates runner logic.
  faulty    8 deliberate failures injected. Validates failure detection.
  real      Uses polymarket_pipeline.run_semantic_pipeline() (must be importable).

Examples:
  python validation_runner.py --mode perfect
  python validation_runner.py --mode faulty --json
  python validation_runner.py --mode real
  python validation_runner.py --mode real --ci
        """,
    )
    parser.add_argument(
        "--mode",
        choices=["perfect", "faulty", "real"],
        default="faulty",
        help="Pipeline mode to use (default: faulty)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Write failure log to failures.json",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: suppress verbose logs, print summary only, same exit codes",
    )
    args = parser.parse_args()

    # Disable colors if requested
    if args.no_color:
        for attr in dir(C):
            if not attr.startswith("_"):
                setattr(C, attr, "")

    if not args.ci:
        print_header(args.mode, len(TEST_CASES))
    pipeline_fn = build_pipeline_fn(args.mode, quiet=args.ci)

    all_results:   List[TestResult] = []
    boundary_results: List[TestResult] = []

    # ── Organize tests by category for grouped output ─────────────────────────
    categories_ordered = [
        "HIGH_LIQUIDITY",
        "LOW_LIQUIDITY",
        "CROSS_OUTCOME_INCONSISTENCY",
        "FAR_RESOLUTION",
        "ORDERBOOK_IMBALANCE",
        "STALE_ACTIVITY",
    ]
    by_category: Dict[str, List[TestInput]] = {cat: [] for cat in categories_ordered}
    for tc in TEST_CASES:
        by_category[tc.category].append(tc)

    # ── Run tests ──────────────────────────────────────────────────────────────
    for category in categories_ordered:
        if not args.ci:
            print_category_header(category)
        for test in by_category[category]:
            result = run_test(test, pipeline_fn)
            all_results.append(result)
            if result.is_boundary:
                boundary_results.append(result)
            if not args.ci:
                print_test_line(result)
        # Category subtotal
        if not args.ci:
            cat_results = [r for r in all_results if r.category == category]
            cat_pass    = sum(1 for r in cat_results if r.passed)
            cat_rate    = cat_pass / len(cat_results) if cat_results else 0
            status_col  = C.GREEN if cat_rate >= CATEGORY_PASS_THRESHOLD else C.RED
            print(f"  {'─' * 60}")
            print(
                f"  Category result: "
                f"{col(f'{cat_pass}/{len(cat_results)}', status_col, C.BOLD)} passed"
                f"  ({col(f'{cat_rate:.0%}', status_col)})"
            )

    # ── Boundary test summary ──────────────────────────────────────────────────
    if not args.ci and boundary_results:
        b_pass  = sum(1 for r in boundary_results if r.passed)
        b_total = len(boundary_results)
        b_col   = C.GREEN if b_pass == b_total else C.RED
        print(f"\n  {col('─' * 78, C.BLUE)}")
        print(
            f"  {col('BOUNDARY TESTS:', C.BOLD, C.MAGENTA)} "
            f"{col(f'{b_pass}/{b_total}', b_col, C.BOLD)} passed"
        )
        for r in boundary_results:
            tag = col("✓ PASS", C.GREEN) if r.passed else col("✗ FAIL", C.RED)
            print(f"    {tag}  {col(r.test_id, C.BOLD)} — {col(r.boundary_note, C.DIM)}")

    # ── Overall summary ────────────────────────────────────────────────────────
    total = len(all_results)
    total_pass = sum(1 for r in all_results if r.passed)
    pass_rate = total_pass / total if total else 0.0
    all_failures = [f for r in all_results for f in r.failures]
    critical_failures = sum(1 for f in all_failures if f.severity == "CRITICAL")

    if args.ci:
        print_ci_summary(pass_rate, critical_failures)
    else:
        print_overall_summary(all_results, boundary_results, args.mode)
        if pass_rate == 1.0 and critical_failures == 0:
            print("PRODUCTION READY")
        else:
            print("NOT PRODUCTION READY")

    # ── JSON failure log ───────────────────────────────────────────────────────
    if args.json:
        write_failure_log(all_results, "failures.json", quiet=args.ci)

    # ── Exit code: 0 = 100% pass & zero critical; 1 otherwise ─────────────────
    if pass_rate == 1.0 and critical_failures == 0:
        sys.exit(0)
    sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("VALIDATION RUNTIME ERROR:", e)
        sys.exit(2)
