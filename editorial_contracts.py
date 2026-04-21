"""
editorial_contracts.py — Cross-pipeline JSON-safe contracts and schema version.

All structured logs attached to events must be serializable and versioned.
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Any

CONTRACT_SCHEMA_VERSION = 1


def json_safe(obj: Any) -> Any:
    """Recursively convert to JSON-serializable (no NaN/Inf, no callables)."""
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, (int,)):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(x) for x in obj]
    if isinstance(obj, Enum):
        return obj.value
    return str(obj)


def ensure_numeric_score(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
        if math.isnan(v) or math.isinf(v):
            return default
        return v
    except (TypeError, ValueError):
        return default
