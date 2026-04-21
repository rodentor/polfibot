"""
editorial_extended_families.py — Additional story-type sentence families (mode-tagged labels).

Labels use suffixes: _ss (single_sentence_natural), _ts (two_sentence), _cs (compact_social), _mb (mini_brief).
"""

from __future__ import annotations

from typing import Any

from editorial_language_families import LexicalRotator, StoryType, _fmt_money, _high_20s_phrase


def _vol_note(state: Any) -> str:
    from editorial_language_engine import _vol_activity_phrase

    surge = getattr(state, "volume_vs_rolling_avg", None)
    vol = float(getattr(state, "volume_24h_usd", 0) or 0)
    return _vol_activity_phrase(surge, vol)


def _order_by_output_mode(pairs: list[tuple[str, str]], om: Any) -> list[tuple[str, str]]:
    omv = om.value if hasattr(om, "value") else str(om)

    def prio(lab: str) -> int:
        if omv == "two_sentence_editorial" and "_ts" in lab:
            return 0
        if omv == "single_sentence_natural" and "_ss" in lab:
            return 0
        if omv == "compact_social" and "_cs" in lab:
            return 0
        if omv == "mini_brief" and "_mb" in lab:
            return 0
        return 1

    return sorted(pairs, key=lambda x: (prio(x[0]), x[0]))


def families_slow_muted_flat(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "Outcome")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    band = _high_20s_phrase(getattr(state, "subject_prob", 50))
    vn = _vol_note(state)
    pairs = [
        ("SMF_ss1", f"Pricing on {sub} edges toward {val}% in small steps, {vn}."),
        ("SMF_ss2", f"The line moves in {band} territory, with no dramatic reset on {sub}."),
        ("SMF_ts1", f"The tape is quiet. {sub.capitalize()} drifts toward {val}%, and the broader board barely budges."),
        ("SMF_ts2", f"Moves are incremental: {sub} sits near {val}%, with order at the top still looking familiar."),
        ("SMF_cs1", f"{sub} near {val}%, small drift, {vn}."),
        ("SMF_mb1", f"A muted session: {sub} firms slightly toward {val}%, without a headline reorder."),
    ]
    return _order_by_output_mode(pairs, om)


def families_binary_balance(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    q = (getattr(state, "market_question", "") or "")[:100]
    pairs = [
        ("BN_ss1", f"The market sits near a split on '{sub}' — about {val}% — in: {q}"),
        ("BN_ss2", f"Pricing is effectively balanced around {val}% on {sub}, with neither side running away."),
        ("BN_ts1", f"The top is still open. '{sub}' trades near {val}%, and the board reads like a tight contest."),
        ("BN_ts2", f"No clear front-runner yet: {sub} is priced near {val}%, and the next prints could still swing it."),
        ("BN_cs1", f"Near-even tape: {sub} ~{val}%, contest still live."),
        ("BN_mb1", f"A balanced book: {sub} near {val}%, structure unresolved at the top."),
    ]
    return _order_by_output_mode(pairs, om)


def families_dominant_hold(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    lead = (getattr(state, "leader_outcome", "") or "Leader")[:90]
    lp = int(round(getattr(state, "leader_prob", 0)))
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    pairs = [
        ("DH_ss1", f"{lead} remains the controlling price at about {lp}%, with the rest of the board trailing."),
        ("DH_ss2", f"The top outcome is firmly in front: {lead} near {lp}%, leaving limited air for challengers."),
        ("DH_ts1", f"{lead.capitalize()} still runs the board at about {lp}%. {sub.capitalize()} is priced, but the hierarchy is clear."),
        ("DH_ts2", f"Control sits with {lead} near {lp}% — a wide lead by prediction-market standards."),
        ("DH_cs1", f"{lead} ~{lp}%, firm control at the top."),
        ("DH_mb1", f"A dominant top: {lead} near {lp}%, structure stable until proven otherwise."),
    ]
    return _order_by_output_mode(pairs, om)


def families_crowded_top(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    pairs = [
        ("CT_ss1", f"Several outcomes cluster near the top; {sub} trades around {val}% in a tight lead pack."),
        ("CT_ss2", f"The front is crowded — {sub} sits near {val}% without a clean breakaway."),
        ("CT_ts1", f"Leadership is messy: {sub} is near {val}%, and the next few outcomes are still in play."),
        ("CT_ts2", f"No single path owns the tape yet. {sub.capitalize()} is near {val}%, inside a compressed top."),
        ("CT_cs1", f"Crowded top: {sub} ~{val}%, pack still tight."),
        ("CT_mb1", f"A compressed leaderboard: {sub} near {val}%, with multiple paths still plausible."),
    ]
    return _order_by_output_mode(pairs, om)


def families_thin_liquidity(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    pairs = [
        ("TL_ss1", f"Thin tape: {sub} prints near {val}%, but flow is light, so reads can shift quickly."),
        ("TL_ss2", f"With limited turnover, {sub} near {val}% is a fragile snapshot, not a settled consensus."),
        ("TL_ts1", f"Liquidity is modest. {sub.capitalize()} sits near {val}%, and the next trades could move the line."),
        ("TL_ts2", f"Light participation means small prints matter — {sub} near {val}% for now."),
        ("TL_cs1", f"Thin market: {sub} ~{val}%, flow light."),
        ("TL_mb1", f"A cautious read: {sub} near {val}%, with turnover still building."),
    ]
    return _order_by_output_mode(pairs, om)


def families_weak_challenger(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    gap = getattr(state, "gap_to_leader_pp", None)
    gs = f"{int(round(gap))} points back" if gap is not None else "still behind"
    pairs = [
        ("WC_ss1", f"{sub} firms toward {val}%, but remains {gs} of {lead} without threatening a flip."),
        ("WC_ss2", f"A distant challenger: {sub} near {val}%, with the lead still comfortably ahead."),
        ("WC_ts1", f"{sub.capitalize()} moves, yet the gap is wide — still {gs} of {lead} at the top."),
        ("WC_ts2", f"Pressure is mild: {sub} near {val}%, not enough yet to reorder the headline outcome."),
        ("WC_cs1", f"{sub} ~{val}%, challenger still far from the lead."),
        ("WC_mb1", f"Weak challenger pressure: {sub} near {val}%, hierarchy unchanged."),
    ]
    return _order_by_output_mode(pairs, om)


def families_low_info_listing(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    q = (getattr(state, "market_question", "") or "")[:100]
    val = int(round(getattr(state, "subject_prob", 0)))
    pairs = [
        ("LI_ss1", f"This listing is still early — pricing near {val}% on: {q}"),
        ("LI_ss2", f"First prints are thin; the line near {val}% is a starting point, not a settled view."),
        ("LI_ts1", f"The book is sparse. {q[:80]} — implied odds near {val}%, still waiting for depth."),
        ("LI_ts2", f"Early days: turnover is light, with {val}% implied on the lead path so far."),
        ("LI_cs1", f"New listing, ~{val}%, tape still thin."),
        ("LI_mb1", f"A thin opening book: pricing near {val}%, with participation still ramping."),
    ]
    return _order_by_output_mode(pairs, om)


def families_sparse_signal(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "Outcome")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    pairs = [
        ("SP_ss1", f"Limited data, simple read: {sub} near {val}%, with the tape still forming."),
        ("SP_ss2", f"Sparse prints mean {sub} near {val}% is a provisional marker."),
        ("SP_ts1", f"Signals are thin. {sub.capitalize()} sits near {val}%, and finer structure can wait."),
        ("SP_ts2", f"A minimal snapshot: {sub} near {val}%, no over-interpretation yet."),
        ("SP_cs1", f"Sparse tape: {sub} ~{val}%."),
        ("SP_mb1", f"Thin evidence, sturdy framing: {sub} near {val}%, still early."),
    ]
    return _order_by_output_mode(pairs, om)


def families_broad_compression(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    ch = int(round(getattr(state, "subject_change_pp", 0) or 0))
    pairs = [
        ("BC_ss1", f"A broad repricing lands {sub} near {val}% after about {ch}pp of movement."),
        ("BC_ss2", f"Prices compress across outcomes; {sub} is now near {val}%."),
        ("BC_ts1", f"The whole board moved. {sub.capitalize()} settles near {val}% after roughly {ch}pp."),
        ("BC_ts2", f"Wide repricing: {sub} near {val}%, with several paths repriced together."),
        ("BC_cs1", f"Broad move: {sub} ~{val}%, ~{ch}pp."),
        ("BC_mb1", f"Compression session: {sub} near {val}%, multi-path adjustment."),
    ]
    return _order_by_output_mode(pairs, om)


def families_spread_tightening(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    sub = (getattr(state, "subject_outcome", "") or "")[:90]
    val = int(round(getattr(state, "subject_prob", 0)))
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    pairs = [
        ("ST_ss1", f"The spread tightens without a reorder: {sub} near {val}%, {lead} still atop the board."),
        ("ST_ss2", f"Prices converge, but leadership holds — {lead} in front, {sub} near {val}%."),
        ("ST_ts1", f"Margins shrink between outcomes. {sub.capitalize()} is near {val}%, yet the top slot is unchanged."),
        ("ST_ts2", f"A tighter market: {sub} near {val}%, no flip at the headline outcome."),
        ("ST_cs1", f"Tighter spread, {sub} ~{val}%, top unchanged."),
        ("ST_mb1", f"Convergence without rotation: {sub} near {val}%, structure intact."),
    ]
    return _order_by_output_mode(pairs, om)


def families_leader_softening(state: Any, rot: LexicalRotator, om: Any) -> list[tuple[str, str]]:
    lead = (getattr(state, "leader_outcome", "") or "")[:90]
    lp = int(round(getattr(state, "leader_prob", 0)))
    ch = int(round(getattr(state, "subject_change_pp", 0) or 0))
    pairs = [
        ("LS_ss1", f"{lead} still leads at about {lp}%, but the edge softens after a {ch}pp adjustment."),
        ("LS_ss2", f"The front-runner weakens slightly — {lead} near {lp}% — without losing the top slot."),
        ("LS_ts1", f"{lead.capitalize()} defends first place at about {lp}%, absorbing pressure without a flip."),
        ("LS_ts2", f"Softening at the top: {lead} near {lp}%, still ahead after the latest move."),
        ("LS_cs1", f"{lead} ~{lp}%, lead softens, no flip."),
        ("LS_mb1", f"Leader erosion, not rotation: {lead} near {lp}%, order unchanged."),
    ]
    return _order_by_output_mode(pairs, om)


EXTENDED_HANDLERS: dict[StoryType, Any] = {}


def _register():
    global EXTENDED_HANDLERS
    EXTENDED_HANDLERS = {
        StoryType.SLOW_DRIFT: families_slow_muted_flat,
        StoryType.MUTED_REPRICING: families_slow_muted_flat,
        StoryType.FLAT_STABILIZATION: families_slow_muted_flat,
        StoryType.BINARY_NEAR_EVEN: families_binary_balance,
        StoryType.DOMINANT_OUTCOME_HOLD: families_dominant_hold,
        StoryType.CROWDED_TOP: families_crowded_top,
        StoryType.LOW_LIQUIDITY_DISTORTION: families_thin_liquidity,
        StoryType.WEAK_CHALLENGER_PRESSURE: families_weak_challenger,
        StoryType.LOW_INFORMATION_LISTING: families_low_info_listing,
        StoryType.SPARSE_SIGNAL_MARKET: families_sparse_signal,
        StoryType.BROAD_COMPRESSION: families_broad_compression,
        StoryType.SPREAD_TIGHTENING_NO_REORDER: families_spread_tightening,
        StoryType.LEADER_SOFTENING_NO_FLIP: families_leader_softening,
    }


_register()
