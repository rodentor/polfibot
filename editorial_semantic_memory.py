"""
editorial_semantic_memory.py — Semantic cluster repetition (meaning-level, not just lexical).
"""

from __future__ import annotations

import re
from typing import Any

# cluster_id -> representative phrases (any hit tags the cluster)
SEMANTIC_CLUSTERS: dict[str, tuple[str, ...]] = {
    "secondary_rising": (
        "gaining traction",
        "building momentum",
        "moving higher",
        "advancing",
        "firming",
        "strengthening",
    ),
    "leader_holding": (
        "still leads",
        "remains dominant",
        "remains in front",
        "holds the lead",
        "unchanged at the top",
    ),
    "structure_intact": (
        "structure is unchanged",
        "hierarchy remains",
        "ranking is stable",
        "remains intact",
        "top-level order intact",
        "broader structure",
    ),
    "opening_shape": (
        "taking shape",
        "early shape",
        "forming",
        "settling",
        "finding its level",
        "finding level",
        "establishing range",
        "initial shape",
        "opening activity",
        "early range",
        "settling into",
        "opening structure",
        "first-day flow",
        "early turnover",
    ),
    "range_forming": (
        "opening range",
        "working band",
        "clustering around",
        "forming a range",
    ),
    "activity_building": (
        "activity picks up",
        "turnover builds",
        "participation",
        "flow is solid",
        "heavier trading",
    ),
    "gap_pressure": (
        "narrowing the gap",
        "closes distance",
        "shrinking",
        "distance to the lead",
    ),
}


def detect_semantic_clusters(text: str) -> list[str]:
    """Return cluster ids present in text (at most once each)."""
    tl = (text or "").lower()
    found: list[str] = []
    for cid, phrases in SEMANTIC_CLUSTERS.items():
        for p in phrases:
            if p in tl:
                found.append(cid)
                break
    return found


def semantic_cluster_diversity_penalty(text: str) -> float:
    """Same text repeating multiple movement clusters."""
    found = detect_semantic_clusters(text)
    if len(found) >= 4:
        return 0.35
    return 0.0


def semantic_repetition_penalty_recent(memory_data: dict[str, Any], text: str, *, window: int = 36) -> float:
    """
    Penalize reusing the same semantic lane as recent posts (stored cluster ids).
    """
    detected = detect_semantic_clusters(text)
    recent = list(memory_data.get("semantic_clusters") or [])[-window:]
    pen = 0.0
    for c in detected:
        n = recent.count(c)
        if n >= 3:
            pen += 0.65 + 0.2 * (n - 3)
        elif n == 2:
            pen += 0.38
        elif n == 1:
            pen += 0.15
    return min(pen, 2.2)


def main_reply_semantic_overlap_penalty(main_text: str, reply_text: str) -> float:
    """Higher = more redundant meaning between main and reply."""
    cm = set(detect_semantic_clusters(main_text))
    cr = set(detect_semantic_clusters(reply_text))
    inter = cm & cr
    return min(2.0, len(inter) * 0.85)


def main_reply_semantic_hard_overlap(main_text: str, reply_text: str) -> bool:
    """True if too many shared semantic lanes (pair should not publish)."""
    cm = set(detect_semantic_clusters(main_text))
    cr = set(detect_semantic_clusters(reply_text))
    return len(cm & cr) >= 2


def record_semantic_clusters_for_text(memory_data: dict[str, Any], text: str, cap: int = 200) -> None:
    for cid in detect_semantic_clusters(text):
        memory_data.setdefault("semantic_clusters", []).append(cid)
    memory_data["semantic_clusters"] = (memory_data.get("semantic_clusters") or [])[-cap:]
    try:
        from editorial_register_guard import record_register_clusters_for_text

        record_register_clusters_for_text(memory_data, text, cap=cap)
    except Exception:
        pass


_HEADLINE_NUM = re.compile(r"\b\d{1,3}\s*%")


def headline_should_avoid_numbers(headline_line: str) -> bool:
    """Policy helper: headlines cleaner without digits when possible."""
    return bool(_HEADLINE_NUM.search(headline_line or ""))
