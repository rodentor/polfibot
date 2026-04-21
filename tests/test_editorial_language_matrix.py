"""Sentence family matrix + fixtures: semantic boundaries, forbidden phrases."""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editorial_language_engine as ele
from editorial_language_families import (
    StoryType,
    build_family_matrix_candidates,
    derive_story_type,
    LexicalRotator,
)

_FORBIDDEN = re.compile(
    r"traders?\s+believe|market\s+expects?|investors?\s+are\s+betting|confidence\s+is\s+rising",
    re.I,
)


@pytest.fixture
def story_fixtures():
    p = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "fixtures",
        "editorial_story_fixtures.json",
    )
    with open(p) as f:
        return json.load(f)


def test_challenger_fixture_story_and_no_forbidden(story_fixtures):
    ev = story_fixtures["challenger_rising_leader_unchanged"]
    st = ele.normalize_event_to_semantic(ev)
    assert st is not None
    assert derive_story_type(st) == StoryType.CHALLENGER_RISING
    rot = LexicalRotator({}, st.market_id)
    cands = build_family_matrix_candidates(
        st, StoryType.CHALLENGER_RISING, ele.FramingMode.MOMENTUM, ele.OutputMode.COMPACT_SOCIAL, rot
    )
    assert cands
    text = cands[0][1]
    assert not _FORBIDDEN.search(text)
    joined = " ".join(t for _, t in cands)
    assert "28" in joined or "toward" in joined.lower()


def test_leader_flip_fixture(story_fixtures):
    ev = story_fixtures["leader_flip_threshold"]
    st = ele.normalize_event_to_semantic(ev)
    assert derive_story_type(st) == StoryType.LEADER_FLIP
    rot = LexicalRotator({}, "x")
    cands = build_family_matrix_candidates(
        st, StoryType.LEADER_FLIP, ele.FramingMode.HIERARCHY, ele.OutputMode.SINGLE_SENTENCE_NATURAL, rot
    )
    assert any("52" in t for _, t in cands)


def test_volume_spike_fixture(story_fixtures):
    ev = story_fixtures["volume_spike_no_reorder"]
    st = ele.normalize_event_to_semantic(ev)
    assert derive_story_type(st) == StoryType.VOLUME_SPIKE_WITHOUT_REORDERING


def test_compact_social_no_truncation():
    long_text = "Sentence one. " + "word " * 80 + "End."
    out = ele._compact_social(long_text)
    assert len(out) == len(long_text.strip())
    assert "…" not in out


def test_editorial_registry_info():
    from editorial_engine import editorial_language_registry_info

    info = editorial_language_registry_info()
    assert "story_types" in info
    assert "challenger_rising" in info["story_types"]
