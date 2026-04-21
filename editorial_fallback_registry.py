"""
editorial_fallback_registry.py — Story keys used by fallback rotation (observability + docs).

Concrete fallback prose lives in editorial_language_families._safe_narrative_fallback.
"""

from __future__ import annotations

FALLBACK_STORY_KEYS: frozenset[str] = frozenset(
    {
        "new_listing",
        "structure_intact_after_move",
        "generic_multi_outcome",
        "generic_single_outcome",
    }
)
