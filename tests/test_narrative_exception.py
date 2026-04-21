"""Narrative volume exception scoring (main.narrative_exception_score)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from main import narrative_exception_score


def test_narrative_score_counts_actors_and_keywords():
    ev = {
        "market": "Will Trump announce new sanctions on Iran before June?",
        "description": "Military escalation and ceasefire talks.",
    }
    score, detail = narrative_exception_score(ev)
    assert score >= 2
    assert detail["actor_hits"] >= 1
    assert detail["keyword_hits"] >= 1


def test_narrative_score_low_for_generic_market():
    ev = {
        "market": "Will it rain tomorrow in Springfield?",
        "description": "",
    }
    score, _ = narrative_exception_score(ev)
    assert score == 0
