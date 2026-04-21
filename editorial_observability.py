"""
editorial_observability.py — Traceable decision records (including non-publish).
"""

from __future__ import annotations

from typing import Any

from editorial_contracts import CONTRACT_SCHEMA_VERSION, json_safe


OUTCOME_PUBLISHED = "published"
OUTCOME_HELD = "held"
OUTCOME_DOWNGRADED = "downgraded"
OUTCOME_SUPPRESSED = "suppressed"
OUTCOME_GUARD_FAILED = "guard_failed"
OUTCOME_LOW_QUALITY = "low_quality"
OUTCOME_SKIPPED = "skipped"


def build_publish_trace(
    *,
    signal_type: str,
    event_id: str,
    outcome: str,
    reason: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return json_safe(
        {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "signal": signal_type,
            "event_id": event_id,
            "outcome": outcome,
            "reason": reason or "",
            "extra": extra or {},
        }
    )


def attach_event_trace(event: dict, trace: dict[str, Any]) -> None:
    """Last trace wins; list preserves history."""
    event["last_publish_trace"] = trace
    hist = event.setdefault("_publish_trace_history", [])
    hist.append(trace)
    if len(hist) > 24:
        del hist[:-24]
