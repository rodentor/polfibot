"""
Deterministic interpretation layer — additive contextual states only.

Reads validated event fields; does not affect tiering, NW, or publish decisions.
See config DETERMINISTIC_CONTEXT_* for rollout and thresholds.
"""

from __future__ import annotations

import config as cfg

# Canonical state ids (shared vocabulary)
STATE_PRESSURE_BUILDING = "pressure_building"
STATE_ABSORPTION_FORMING = "absorption_forming"
STATE_MOMENTUM_FADING = "momentum_fading"
STATE_RANGE_COMPRESSION = "range_compression"
STATE_STABILIZATION = "stabilization"

# Deterministic mapping to short editorial gloss (for summary_line only)
EDITORIAL_STATE_GLOSS: dict[str, str] = {
    STATE_PRESSURE_BUILDING: "strong participation alongside directional repricing",
    STATE_ABSORPTION_FORMING: "heavy flow with a contained price adjustment",
    STATE_MOMENTUM_FADING: "directional stretch with thinner participation",
    STATE_RANGE_COMPRESSION: "price action contained versus recent activity",
    STATE_STABILIZATION: "pricing settling after a discrete move",
}


def _states_market_shock(ev: dict) -> list[str]:
    ch = float(ev.get("change") or 0.0)
    pts = abs(ch) * 100.0
    vol = float(ev.get("volume24h") or 0.0)

    if pts >= cfg.DC_MS_FADE_PTS and vol < cfg.DC_MS_FADE_VOL_MAX:
        return [STATE_MOMENTUM_FADING]
    if pts >= cfg.DC_MS_PRESSURE_PTS and vol >= cfg.DC_MS_PRESSURE_VOL:
        return [STATE_PRESSURE_BUILDING]
    if pts < cfg.DC_MS_ABSORPTION_PTS_HI and vol >= cfg.DC_MS_ABSORPTION_VOL:
        return [STATE_ABSORPTION_FORMING]
    if pts <= cfg.DC_MS_RANGE_PTS_MAX and vol < cfg.DC_MS_RANGE_VOL_MAX:
        return [STATE_RANGE_COMPRESSION]
    if (
        pts <= cfg.DC_MS_STAB_PTS_MAX
        and cfg.DC_MS_STAB_VOL_MIN <= vol < cfg.DC_MS_STAB_VOL_MAX
    ):
        return [STATE_STABILIZATION]
    if pts >= cfg.DC_MS_FALLBACK_PRESSURE_PTS:
        return [STATE_PRESSURE_BUILDING]
    return [STATE_ABSORPTION_FORMING]


def _states_volume_surge(ev: dict) -> list[str]:
    sr = float(ev.get("surge_ratio") or 0.0)
    vol = float(ev.get("volume24h") or 0.0)

    if sr >= cfg.DC_VS_PRESSURE_SURGE and vol >= cfg.DC_VS_PRESSURE_VOL:
        return [STATE_PRESSURE_BUILDING]
    if sr < cfg.DC_VS_ABSORPTION_SURGE_HI and vol >= cfg.DC_VS_ABSORPTION_VOL:
        return [STATE_ABSORPTION_FORMING]
    if sr >= 4.0:
        return [STATE_PRESSURE_BUILDING]
    if vol >= cfg.DC_VS_ABSORPTION_VOL:
        return [STATE_ABSORPTION_FORMING]
    return [STATE_STABILIZATION]


def _states_momentum_shift(ev: dict) -> list[str]:
    cc = abs(float(ev.get("cumulative_change") or 0.0))
    n = int(ev.get("consecutive_moves") or 0)

    if n >= cfg.DC_MOM_MIN_MOVES and cc < cfg.DC_MOM_FADE_CUMUL:
        return [STATE_MOMENTUM_FADING]
    if n >= cfg.DC_MOM_MIN_MOVES and cc >= cfg.DC_MOM_PRESSURE_CUMUL:
        return [STATE_PRESSURE_BUILDING]
    if cc < cfg.DC_MOM_RANGE_CUMUL:
        return [STATE_RANGE_COMPRESSION]
    return [STATE_PRESSURE_BUILDING]


def _summary_line(e_type: str, states: list[str]) -> str:
    gloss = [EDITORIAL_STATE_GLOSS.get(s, s.replace("_", " ")) for s in states]
    g = "; ".join(gloss)
    ids = ", ".join(states)
    return (
        f"Deterministic read ({e_type}): states [{ids}] — {g}. "
        f"Framing only; all figures must match the Draft."
    )


def build_deterministic_context(event: dict) -> dict | None:
    """
    Returns deterministic_context schema or None if disabled / type not in rollout / no classification.
    Does not mutate event.
    """
    if not getattr(cfg, "DETERMINISTIC_CONTEXT_ENABLED", True):
        return None
    e_type = (event.get("type") or "").upper()
    if e_type not in getattr(cfg, "DETERMINISTIC_CONTEXT_SIGNAL_TYPES", frozenset()):
        return None

    states: list[str] = []
    if e_type == "MARKET_SHOCK":
        states = _states_market_shock(event)
    elif e_type == "VOLUME_SURGE":
        states = _states_volume_surge(event)
    elif e_type == "MOMENTUM_SHIFT":
        states = _states_momentum_shift(event)
    else:
        return None

    if not states:
        return None

    return {
        "states": states,
        "summary_line": _summary_line(e_type, states),
        "schema_version": cfg.DETERMINISTIC_CONTEXT_SCHEMA_VERSION,
    }
