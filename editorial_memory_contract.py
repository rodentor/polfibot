"""
editorial_memory_contract.py — JSON state validation and archive completeness.
"""

from __future__ import annotations

import json
from typing import Any

MEMORY_SCHEMA_VERSION = 1


def validate_json_state(data: Any, *, kind: str) -> tuple[bool, str]:
    """Return (ok, error_message)."""
    try:
        json.dumps(data, default=str)
    except (TypeError, ValueError) as e:
        return False, f"{kind}_not_json_serializable:{e}"
    return True, ""


def normalize_fragmented_story_key(story_id: str | None) -> str:
    return (story_id or "").strip().lower()


def archive_entry_completeness(entry: dict[str, Any]) -> dict[str, Any]:
    """Report which pipeline fields are present (for health logs)."""
    required_optional = [
        "story_id",
        "market_family_id",
        "routed_tier",
        "tier_routing_log",
        "pipeline_record",
        "decision_log",
        "editorial_root_status",
        "strategy_alignment_warning",
        "copy_contract_log",
        "feedback_attribution",
        "continuity_snapshot",
        "insertion_snapshot",
    ]
    present = {k: k in entry and entry.get(k) is not None for k in required_optional}
    return {
        "schema_version": MEMORY_SCHEMA_VERSION,
        "fields_present": present,
        "completeness_ratio": sum(1 for v in present.values() if v) / max(len(present), 1),
    }
