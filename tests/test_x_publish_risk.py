"""x_publish_risk — normalize, overlap, preflight (no live X API)."""

from __future__ import annotations

import time

import x_publish_risk as xpr


def test_normalize_strips_url_and_punctuation():
    t = "Hello https://x.com/foo — test!!!"
    n = xpr.normalize_text_for_risk(t)
    assert "http" not in n
    assert "hello" in n
    assert "test" in n


def test_normalized_hash_stable():
    a = xpr.normalized_text_hash("Foo Bar")
    b = xpr.normalized_text_hash("foo  bar")
    assert a == b


def test_max_overlap_exact_hash():
    body = "Unique market headline here"
    hist = [
        {
            "normalized_text_hash": xpr.normalized_text_hash(body),
            "normalized_text": xpr.normalize_text_for_risk(body)[:280],
        }
    ]
    score, exact = xpr.max_overlap_vs_history(body, hist)
    assert exact is True
    assert score == 1.0


def test_preflight_skips_min_post_interval():
    state = {
        "last_action_at": None,
        "last_post_at": time.time() - 5.0,
        "last_reply_at": None,
        "recent_successful_publishes": [],
        "reply_queue": [],
        "recent_403_events": [],
    }
    pr = xpr.run_preflight(
        action_type="post",
        body_text="hello world",
        cluster_id="market:1",
        target_author_id=None,
        target_tweet_id=None,
        state=state,
    )
    assert pr.decision == "skip"
    assert "min_seconds_between_posts" in pr.skip_reason


def test_derive_cluster_id_fallback():
    assert xpr.derive_cluster_id({}) == "unknown_cluster"
    assert xpr.derive_cluster_id({"market_id": "abc"}).startswith("market:")
