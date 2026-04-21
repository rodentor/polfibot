"""x_engagement — URL eşleşmesi ve tweet köprüsü."""
import pytest

import x_engagement as xe


def test_find_market_by_polymarket_url():
    markets = [
        {
            "market": "Will X win?",
            "slug": "election-x",
            "curr_price": 0.4,
            "volume24h": 5000,
            "outcomes": ["Yes", "No"],
        }
    ]
    tw = "New market https://polymarket.com/event/election-x check it"
    m = xe.find_market_by_polymarket_url(tw, markets)
    assert m is not None
    assert m["slug"] == "election-x"


def test_find_matching_prefers_url_over_keyword():
    markets = [
        {
            "market": "Fed cuts in 2026",
            "slug": "fed-2026",
            "curr_price": 0.5,
            "volume24h": 10000,
            "outcomes": ["Yes", "No"],
        },
        {
            "market": "Random politics topic fed",
            "slug": "other",
            "curr_price": 0.2,
            "volume24h": 10000,
            "outcomes": ["Yes", "No"],
        },
    ]
    tw = "https://polymarket.com/event/fed-2026"
    m = xe.find_matching_market(tw, markets)
    assert m["slug"] == "fed-2026"


def test_tweet_anchor_snippet_strips_urls():
    s = xe._tweet_anchor_snippet(
        "Breaking https://x.com/foo new market https://polymarket.com/event/abc hello world"
    )
    assert s
    assert "http" not in s.lower()
    assert "hello" in s.lower() or "world" in s.lower()


def test_build_engagement_reply_no_re_prefix():
    """Yeni motor 'Re:' kullanmıyor — kalite kapısında banned."""
    tweet = {"text": "This is a test tweet about markets and more words here"}
    market = {
        "market": "Will it rain?",
        "curr_price": 0.55,
        "volume24h": 12_000,
        "outcomes": ["Yes", "No"],
    }
    out = xe.build_engagement_reply(tweet, market, username="some_trader")
    assert out
    assert not out.startswith("Re:")
    # İlk satır tam cümle
    first_line = out.split("\n")[0].strip()
    assert first_line[-1] in (".", "!", "?")


def test_polymarket_official_uses_additive_not_leader_percent():
    tweet = {"text": "JUST IN: Iran talks update."}
    market = {
        "market": "US x Iran permanent peace deal by...?",
        "curr_price": 0.29,
        "volume24h": 500_000,
        "total_volume": 1_080_000,
        "hours_left": 48 * 24,
        "raw_change": 0.021,
        "outcomes": ["A", "B", "C"],
        "slug": "us-x-iran-permanent-peace-deal-by",
        "url": "https://polymarket.com/event/us-x-iran-permanent-peace-deal-by",
        "news_context": (
            "US-Iran peace talks opened under a ceasefire framework; traders weigh whether "
            "a lasting deal is reachable before key deadlines."
        ),
    }
    out = xe.build_engagement_reply(tweet, market, username="Polymarket")
    assert out
    assert "leader at" not in out.lower()
    assert "prediction markets price" not in out.lower()
    assert "US-Iran peace talks" in out or "tape" in out.lower() or "vols" in out.lower() or "$500" in out or "500k" in out.replace(",", "").lower()


def test_dry_run_engagement_no_post(monkeypatch):
    """dry_run: state yazılmaz; mock tweet + URL eşleşmesi ile would_reply dolar."""
    monkeypatch.setattr(
        xe,
        "_load_creds",
        lambda: {
            "api_key": "k",
            "api_secret": "s",
            "access_token": "t",
            "access_token_secret": "ts",
        },
    )
    monkeypatch.setattr(
        xe.cfg,
        "ENGAGEMENT_ACCOUNTS",
        [{"id": "999001", "username": "probe_user"}],
    )
    monkeypatch.setattr(
        xe,
        "get_recent_tweets",
        lambda uid, since_id, creds: [
            {"id": "777", "text": "See https://polymarket.com/event/dry-run-slug today"},
        ],
    )
    markets = [
        {
            "market": "Dry run market question?",
            "slug": "dry-run-slug",
            "curr_price": 0.42,
            "volume24h": 50_000,
            "outcomes": ["Yes", "No"],
        }
    ]
    r = xe.dry_run_engagement_cycle(markets, max_accounts=1, ignore_since_id=True)
    assert r.get("creds_ok") is True
    assert r.get("ok") is True
    assert len(r.get("would_reply") or []) == 1
    assert r["would_reply"][0]["username"] == "probe_user"
    assert r["would_reply"][0]["tweet_id"] == "777"
    rp = r["would_reply"][0].get("reply_preview") or ""
    assert len(rp) > 20
    assert "dry" in rp.lower() or "50k" in rp.lower() or "polymarket" in rp.lower()
