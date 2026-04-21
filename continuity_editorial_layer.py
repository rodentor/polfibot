"""
continuity_editorial_layer.py — Calm, observational continuity prose (follow-through editorial).

No predictions, confidence, psychology, or alarm. Deterministic archetype + template selection.
Does not override dominant coverage; runs only when scoring continuity already marked eligible.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from editorial_contracts import json_safe
from live_sports_continuity import (
    LIVE_SPORTS_ARCHETYPES,
    classify_live_sports_archetype,
    is_live_sports_continuity_context,
    live_sports_line_kind,
    live_sports_template_pool,
)
from outcome_emphasis_layer import apply_outcome_emphasis_continuity

# ── Archetypes (exactly one) — generic + live sports (disjoint pools) ───────
ARCHETYPE_SILENT_DRIFT = "SILENT_DRIFT"
ARCHETYPE_STRUCTURE_INTACT = "STRUCTURE_INTACT"
ARCHETYPE_PRESSURE_BUILDING = "PRESSURE_BUILDING"
ARCHETYPE_QUIET_MARKET = "QUIET_MARKET"
ARCHETYPE_LIQUIDITY_BUILDING = "LIQUIDITY_BUILDING"
ARCHETYPE_FAILED_MOVE = "FAILED_MOVE"
ARCHETYPE_RANGE_FORMING = "RANGE_FORMING"
ARCHETYPE_LEADER_SOFTENING = "LEADER_SOFTENING"
ARCHETYPE_EARLY_LISTING = "EARLY_LISTING"
ARCHETYPE_POST_MOVE_STABILIZATION = "POST_MOVE_STABILIZATION"

_GENERIC_ARCHETYPES = frozenset(
    {
        ARCHETYPE_SILENT_DRIFT,
        ARCHETYPE_STRUCTURE_INTACT,
        ARCHETYPE_PRESSURE_BUILDING,
        ARCHETYPE_QUIET_MARKET,
        ARCHETYPE_LIQUIDITY_BUILDING,
        ARCHETYPE_FAILED_MOVE,
        ARCHETYPE_RANGE_FORMING,
        ARCHETYPE_LEADER_SOFTENING,
        ARCHETYPE_EARLY_LISTING,
        ARCHETYPE_POST_MOVE_STABILIZATION,
    }
)
ALL_ARCHETYPES = _GENERIC_ARCHETYPES | LIVE_SPORTS_ARCHETYPES

# Map scoring-layer continuity_state → default editorial archetype
_STATE_TO_ARCHETYPE: dict[str, str] = {
    "state_update": ARCHETYPE_STRUCTURE_INTACT,
    "context": ARCHETYPE_QUIET_MARKET,
    "slow_developing": ARCHETYPE_SILENT_DRIFT,
    "bridge_light": ARCHETYPE_PRESSURE_BUILDING,
    "low_resolution_watch": ARCHETYPE_RANGE_FORMING,
}

_BREAKING_TYPES = frozenset(
    {
        "BREAKING",
        "WHALE_ALERT",
        "LIVE_SPORTS_SHOCK",
    }
)

# Volatility / “strong move” ceiling (editorial continuity only)
_STRONG_MOVE_ABS = 0.11
_SPIKE_MOVE_ABS = 0.18


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _is_dominant_active(ev: dict[str, Any]) -> bool:
    """Aligns with editorial_continuity_coverage dominant suppression."""
    cs = (ev.get("coverage_state") or "").strip()
    ce = ev.get("coverage_engine") or {}
    conf = _sf(ce.get("confidence"), 0.0)
    boost = _sf(ce.get("boost"), 1.0)
    ch = abs(_sf(ev.get("change"), 0.0))
    if cs in ("leader", "developing", "followup") and conf >= 0.45 and boost >= 1.02:
        return True
    if cs == "resolution_watch" and conf >= 0.5:
        poly = ev.get("_poly_native") or {}
        h = _sf(ev.get("time_to_resolution_h"), _sf(poly.get("time_to_resolution_h"), 9999.0))
        if h < 72:
            return True
    if cs == "bridge" and ch >= 0.035:
        return True
    return False


def _editorial_eligible(ev: dict[str, Any]) -> bool:
    """STEP 1 — Continuity editorial detection (must pass before prose)."""
    if _is_dominant_active(ev):
        return False
    et = (ev.get("type") or "").upper()
    if et in _BREAKING_TYPES:
        return False

    ch = abs(_sf(ev.get("change"), 0.0))
    if ch >= _SPIKE_MOVE_ABS:
        return False

    poly = ev.get("_poly_native") or {}
    mq = (poly.get("move_quality") or ev.get("move_quality") or "").lower()
    if mq in ("noise", "spike"):
        return False

    # Strong flip / major repricing (observable flags only)
    mt = (poly.get("move_type") or ev.get("move_type") or "").lower()
    if mt in ("breakout", "gap", "crash", "squeeze"):
        return False

    cs = (ev.get("coverage_state") or "").strip().lower()
    if cs == "leader" and ch >= _STRONG_MOVE_ABS:
        return False

    return True


def _classify_archetype(ev: dict[str, Any]) -> str | None:
    """
    STEP 2 — Single archetype. Deterministic precedence (first match wins).
    In-play sports uses live_sports_continuity archetypes (no generic listing pools).
    """
    if is_live_sports_continuity_context(ev):
        return classify_live_sports_archetype(ev)

    poly = ev.get("_poly_native") or {}
    ch = _sf(ev.get("change"), 0.0)
    ach = abs(ch)
    vd = abs(_sf(poly.get("volume_delta"), 0.0))
    vol24 = _sf(ev.get("volume24h"), 0.0)
    cs = (ev.get("coverage_state") or "").strip().lower()
    band = (ev.get("time_to_resolution_band") or poly.get("time_to_resolution_band") or "").lower()
    bridges = ev.get("_bridge_market_ids") or poly.get("bridge_market_ids") or []
    n_br = len(bridges) if isinstance(bridges, list) else 0
    e_type = (ev.get("type") or "").upper()

    h2r = _sf(ev.get("time_to_resolution_h"), _sf(poly.get("time_to_resolution_h"), 9999.0))

    # Early listing
    if e_type == "NEW_LISTING" or bool(ev.get("is_first_seen")):
        return ARCHETYPE_EARLY_LISTING

    # Post-move stabilization: muted move after context suggests prior activity
    last_pp = ev.get("_last_posted_prob")
    if last_pp is not None:
        try:
            lp = float(last_pp)
            cp = _sf(ev.get("curr_price") or ev.get("new_price"), lp)
            if ach < 0.045 and abs(cp - lp) < 0.08:
                return ARCHETYPE_POST_MOVE_STABILIZATION
        except (TypeError, ValueError):
            pass

    # Liquidity building without repricing
    if ach < 0.022 and vd >= 18_000 and vol24 >= 15_000:
        return ARCHETYPE_LIQUIDITY_BUILDING

    # Failed move / stall
    if mt := (poly.get("move_type") or ev.get("move_type") or "").lower():
        if mt in ("retracement", "fade", "stall"):
            return ARCHETYPE_FAILED_MOVE
    if ach >= 0.04 and ach < 0.09 and vd < 5_000:
        return ARCHETYPE_FAILED_MOVE

    # Leader softening (no flip language — structure wording only)
    if cs == "leader" and ch < -0.006:
        return ARCHETYPE_LEADER_SOFTENING

    # Pressure / bridge
    if n_br >= 1 and ach < 0.05:
        return ARCHETYPE_PRESSURE_BUILDING

    # Range / resolution window
    if band in ("near", "imminent", "medium") and h2r < 120 and ach < 0.05:
        return ARCHETYPE_RANGE_FORMING

    # Map from scoring continuity_state
    cst = (ev.get("continuity_state") or "").strip().lower()
    if cst in _STATE_TO_ARCHETYPE:
        return _STATE_TO_ARCHETYPE[cst]

    # Weak directional drift fallback
    if 0.004 <= ach < 0.06:
        return ARCHETYPE_SILENT_DRIFT

    if ach < 0.012:
        return ARCHETYPE_QUIET_MARKET

    return ARCHETYPE_STRUCTURE_INTACT


# STEP 3 + 4 — Template pools (no hard metrics; calm, wire-desk editorial)
# Large pools + multi-factor index reduce repetition across cycles for the same story.
_TEMPLATES: dict[str, list[str]] = {
    ARCHETYPE_SILENT_DRIFT: [
        "The tape has tilted slowly, without a clean break in how the board is ordered.",
        "Pricing has crept in one direction, yet the overall shape of the market looks familiar.",
        "A gradual lean is visible, but the pecking order on the outcome list has not rotated.",
        "The line has moved by inches, not yards, leaving the broader frame in place.",
        "What shows up is drift, not a reset: the hierarchy still reads the same at a glance.",
        "Order flow has nudged prices, while the structural read stays unchanged.",
        "The move is incremental enough that it reads as shading, not a handoff.",
        "Directional bias is faint on the tape, and nothing yet rewrites the headline outcome.",
        "Small steps have accumulated, but the board still tells the old story in broad strokes.",
        "The path has bent slightly, without opening a clear second act for the challengers.",
        "This is slow-motion repricing: visible, but not enough to call a reordering.",
        "The print pattern suggests a lean, not a break, in how traders are positioned.",
    ],
    ARCHETYPE_STRUCTURE_INTACT: [
        "After the last adjustment, the board still shows the same outcome on top.",
        "The pecking order is unchanged: the lead holds, even where prices have shifted.",
        "Nothing in the latest trade has scrambled the ranking of outcomes.",
        "The frame of the market is the same; only the numbers beside it have moved.",
        "What moved was price, not placement: the top line on the board is still the top line.",
        "The hierarchy reads intact, with no challenger stepping into the front seat.",
        "Structure-first—the ordering of outcomes looks as it did before the last tape.",
        "The map of the market is steady; the route between outcomes has not flipped.",
        "Leadership on the contract is unmoved, aside from the usual bid-offer noise.",
        "The story on the board is continuity, not a reshuffle of who leads.",
        "For now, the same outcome still anchors the read, despite the latest prints.",
        "The order of outcomes is unchanged; only the margins have shifted slightly.",
    ],
    ARCHETYPE_PRESSURE_BUILDING: [
        "The second line is creeping up on the leader, without a clean pass yet.",
        "The gap at the top is thinner than it was, even though the lead still holds.",
        "Pressure is mounting in the stack, but the headline outcome has not surrendered.",
        "Challengers are trading with heavier size on the tape—still behind, not ahead.",
        "The board is tightening—not a flip, but less daylight than a day ago.",
        "Bid and offer are pressing on the favorite, which has not lost the room yet.",
        "What you see is a squeeze on the margin, not a new name in first place.",
        "The underdog print is busier, yet the ordering at the top is still familiar.",
        "The race has narrowed on paper, even as the same outcome still leads the field.",
        "Liquidity is probing the lead, without handing the headline to a rival outcome.",
        "The chase pack is louder on the tape, but the front-runner has not been unseated.",
        "Compression, not coup—the top is still the top, only tighter to hold.",
    ],
    ARCHETYPE_QUIET_MARKET: [
        "The tape is thin and polite, with neither side showing much urgency.",
        "Flow is light, and the last few prints have barely shifted the picture.",
        "For now, it is a quiet session: small size, small moves, little narrative.",
        "Activity feels seasonal—enough to keep a quote, not enough to tell a new story.",
        "The order book is calm, and the market is mostly marking time.",
        "Nothing on the screen demands a rewrite; the action is subdued by design.",
        "Traders are sitting back, and volume is modest, with follow-through scarce on the tape.",
        "The tape whispers instead of shouting; the read is flat, not loud.",
        "It is a wait-and-see cadence, with price hugging a narrow band.",
        "The market is on low volume autopilot, with incremental ticks either way.",
        "No fresh catalyst on the print: the tape drifts without large size behind each tick.",
        "Quiet enough that structure, not momentum, is what still matters on the board.",
    ],
    ARCHETYPE_LIQUIDITY_BUILDING: [
        "Size is showing up without a violent repricing—participation first, drama second.",
        "The book is deeper than it was, even as price holds a steady contour.",
        "More flow is crossing, but the shape of the market has not been torn up.",
        "Liquidity is filling in around the same levels, not chasing a new extreme.",
        "Two-way business is picking up, yet the broad outline of the contract is intact.",
        "Volume is rising without a headline spike: absorption, not alarm.",
        "Traders are stepping in with size, but the tape is not running away from itself.",
        "The market is getting easier to trade without getting easier to call a break.",
        "Participation is the story on the tape—thicker prints, same general frame on outcomes.",
        "Capital is rotating through quietly, leaving the structure of the board unmoved.",
        "Interest is broadening even as price discovery stays in a familiar band.",
        "The pool is deeper; the narrative on who leads has not changed with it.",
    ],
    ARCHETYPE_FAILED_MOVE: [
        "The push higher did not stick: the tape gave it back and went flat.",
        "After the flare, the market returned to where it was trading before the try.",
        "The extension failed to hold; follow-through dried up within a short window.",
        "What looked like a step turned into a stumble, with price sliding back toward the mean.",
        "Momentum broke down faster than it built, and the range reasserted itself.",
        "The bid that lifted price could not be reinforced; sellers re-took the middle.",
        "A brief sprint ended in consolidation, not a new plateau.",
        "The move ran out of sponsorship and reverted toward prior balance.",
        "Size faded after the pop, and the tape cooled back to a quieter read.",
        "The attempt to break out stalled before it could reset the board.",
        "Price walked back the excursion, leaving the broader picture where it started.",
        "The market tried to extend, then thought better of it and marked time instead.",
    ],
    ARCHETYPE_RANGE_FORMING: [
        "Prints are bunching as time runs down, and the band between bids and offers is tight.",
        "The market is carving a corridor: less wander, more overlap between trades.",
        "Resolution is closer, and the tape is coiling instead of roaming.",
        "Volatility has come in as traders pin outcomes to a narrower strip of prices.",
        "The action looks like compression: smaller steps, more frequent touches of the same area.",
        "A pocket is forming where trades cluster, ahead of the contract’s next chapter.",
        "The range is defining itself late, with less daylight between best bid and best offer.",
        "What you see is a tightening coil, not a fresh breakout, as the window narrows.",
        "The market is trading inside a smaller box as attention focuses on the close.",
        "Most activity is near the mid-range while the outer outcomes see less interest.",
        "Price discovery is quieter but more concentrated around a few key levels.",
        "The tape is less exploratory now—more repetition, less drift, as the clock runs.",
    ],
    ARCHETYPE_LEADER_SOFTENING: [
        "The favorite still sits first, but the cushion is not what it was.",
        "The top outcome leads, yet its edge has been shaved by steady nibbling behind it.",
        "First place is still first place, only the margin reads thinner on the board.",
        "The leader has not been unseated, but the chase is no longer token.",
        "The frontrunner remains in front, with less room to absorb a bad print.",
        "The headline outcome still tops the stack, even as the gap looks fragile.",
        "Nothing has flipped, but the lead looks more negotiable than last look.",
        "The board still ranks the same at the top, with a smaller spread to second.",
        "Leadership holds, though the tape is chipping away at the advantage.",
        "The same name is out front, but the distance behind has closed a little.",
        "The top line is intact, yet the read is less one-sided than before.",
        "First is still first, but the story is less about dominance, more about margin.",
    ],
    ARCHETYPE_EARLY_LISTING: [
        "This contract is still fresh—quotes are sparse, and the shape is only half-drawn.",
        "Early days—liquidity is finding its level before a stable pattern appears.",
        "The market is in setup mode—enough price to trade, not enough history to lean on.",
        "Initial prints are sketching a range, not yet a settled narrative.",
        "New listing energy shows up as wide spreads and quick revisions, not a final read.",
        "The board is live, but the architecture of the book is still being filled in.",
        "Traders are still discovering where size lives; the outline is tentative.",
        "What you get is a first draft of price, not a finished story on outcomes.",
        "Participation is ramping while the contract learns its own rhythm.",
        "The tape is young, with more discovery ahead before the market sounds like itself.",
        "Order flow is exploratory—small trades testing where the market will sit.",
        "Liquidity is shallow enough that every print still moves the feel of the line.",
    ],
    ARCHETYPE_POST_MOVE_STABILIZATION: [
        "After the swing, the tape went flat—two-way flow without a second act.",
        "The market is digesting the move: quieter prints, tighter oscillation around a mean.",
        "Volatility has stepped down, and price is hugging a calmer orbit.",
        "What followed the push was consolidation, not a fresh leg in the same direction.",
        "The excursion is in the rearview; the tape now reads balanced, not urgent.",
        "Sellers and buyers are meeting in the middle again after the spike faded.",
        "The post-move tape is orderly: smaller candles, less drama, more chop than trend.",
        "Price is parking inside a band, as if the market is catching its breath.",
        "The market has cooled off, trading the aftermath instead of extending the headline.",
        "Stabilization shows up as repetition at similar levels, not a new breakout.",
        "The move is in the books; what remains is sideways work and smaller size.",
        "After the flare, attention shifts to how long the range can hold without breaking.",
    ],
}

# STEP 5 — Semantic + character safety (continuity_editorial_character.py)


def _deterministic_index(archetype: str, ev: dict[str, Any], n: int) -> int:
    """
    Multi-factor index: same archetype + story can rotate across cycles when
    weak_trend_score / streak / headline shift — reduces repetitive picks over time.
    """
    sid = str(ev.get("canonical_story_id") or ev.get("story_id") or ev.get("id") or "")
    cc = ev.get("continuity_coverage") or {}
    wts = str(cc.get("weak_trend_score", ""))
    streak = str(cc.get("no_publish_streak", 0))
    cst = str(ev.get("continuity_state") or "")
    title = (ev.get("market") or "")[:56]
    raw = f"{archetype}:{sid}:{wts}:{streak}:{cst}:{title}"
    h = hashlib.sha256(raw.encode()).hexdigest()
    return int(h[:8], 16) % max(n, 1)


def _semantic_safe(text: str, *, live_sports: bool = False) -> bool:
    if not text or not str(text).strip():
        return False
    from continuity_editorial_character import (
        evaluate_continuity_character,
        evaluate_live_sports_continuity,
    )

    if not evaluate_continuity_character(text).ok:
        return False
    if live_sports:
        return evaluate_live_sports_continuity(text).ok
    return True


def _one_soft_metric(ev: dict[str, Any]) -> str | None:
    """Optional single soft number, only if archetype benefits; else None."""
    # Prefer structural prose without metrics per information budget default
    return None


def build_continuity_editorial_sentence(ev: dict[str, Any]) -> str | None:
    """
    STEP 7 — One calm editorial sentence, or NONE if unsafe / ineligible.
    Requires scoring continuity (continuity_coverage.eligible) already True.
    """
    cc = ev.get("continuity_coverage") or {}
    if not cc.get("eligible") or not ev.get("continuity_eligible"):
        return None
    if not _editorial_eligible(ev):
        return None

    arch = _classify_archetype(ev)
    if arch not in ALL_ARCHETYPES:
        return None

    live_sports = arch in LIVE_SPORTS_ARCHETYPES
    if live_sports:
        pool = live_sports_template_pool(arch, live_sports_line_kind(ev))
    else:
        pool = _TEMPLATES.get(arch) or []
    if not pool:
        return None

    idx = _deterministic_index(arch, ev, len(pool))
    sid = str(ev.get("canonical_story_id") or ev.get("story_id") or ev.get("id") or "")

    from continuity_editorial_character import finalize_continuity_sentence

    sentence_out: str | None = None
    for j in range(len(pool)):
        candidate = pool[(idx + j) % len(pool)].strip()
        if not _semantic_safe(candidate, live_sports=live_sports):
            continue
        emphasized, oe_meta = apply_outcome_emphasis_continuity(candidate, ev)
        if not _semantic_safe(emphasized, live_sports=live_sports):
            emphasized = candidate
            oa: str | None = None
        else:
            oa = (
                str(oe_meta.get("anchor") or "").strip()
                if oe_meta.get("dominant")
                else None
            )
            if not oa:
                oa = None
        seed = int(
            hashlib.sha256(f"fluency:{arch}:{sid}:{j}".encode()).hexdigest()[:8],
            16,
        )
        finalized, char_log = finalize_continuity_sentence(
            emphasized,
            seed=seed,
            live_sports=live_sports,
            outcome_anchor=oa,
        )
        ev["_continuity_character_pipeline_log"] = char_log
        sm = _one_soft_metric(ev)
        if sm:
            trial = f"{finalized[:-1]} ({sm})."
            if not _semantic_safe(trial, live_sports=live_sports):
                continue
            finalized = trial
        if _semantic_safe(finalized, live_sports=live_sports):
            sentence_out = finalized
            break

    if not sentence_out:
        return None

    return sentence_out


def attach_continuity_editorial_metadata(ev: dict[str, Any]) -> None:
    """Populate continuity_editorial_* fields on event (call after scoring continuity batch)."""
    cc = ev.get("continuity_coverage") or {}
    if not cc.get("eligible") or not ev.get("continuity_eligible"):
        ev["continuity_editorial_sentence"] = None
        ev["continuity_editorial_archetype"] = None
        ev["continuity_editorial_log"] = json_safe(
            {"eligible": False, "reason": "scoring_continuity"}
        )
        return

    arch = _classify_archetype(ev)
    ev["continuity_editorial_archetype"] = arch
    step1 = _editorial_eligible(ev)
    ls_ctx = is_live_sports_continuity_context(ev)
    text = build_continuity_editorial_sentence(ev)
    ev["continuity_editorial_sentence"] = text
    _clog = ev.pop("_continuity_character_pipeline_log", None)
    _log = {
        "eligible": True,
        "archetype": arch,
        "editorial_detection_pass": step1,
        "rendered": bool(text),
        "character_lock": True,
        "live_sports_continuity": ls_ctx,
        "live_sports_line_kind": (live_sports_line_kind(ev) if ls_ctx else None),
    }
    if isinstance(_clog, dict):
        _log["character_pipeline"] = _clog
    ev["continuity_editorial_log"] = json_safe(_log)
