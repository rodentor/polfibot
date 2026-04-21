"""publish_quality_audit — otomatik post/market denetimi."""
import pytest

from publish_quality_audit import compute_publish_quality_audit


def test_pass_clean_market_shock():
    ev = {
        "type": "MARKET_SHOCK",
        "market": "Will Fed cut rates in March?",
        "curr_price": 0.42,
        "volume24h": 120_000,
        "url": "https://polymarket.com/event/foo",
    }
    text = (
        "Fed cut odds sit at 42% after a sharp repricing move. "
        "$120k traded in 24h. https://polymarket.com/event/foo"
    )
    r = compute_publish_quality_audit(ev, text)
    assert r["overall"] == "pass"
    assert r["score"] >= 80
    assert r["checks"]["title_similarity"]["status"] == "ok"
    assert r["checks"]["polymarket_url"]["status"] == "ok"


def test_warn_near_title():
    title = "Will X win the primary election in 2026?"
    ev = {
        "type": "MARKET_SHOCK",
        "market": title,
        "curr_price": 0.55,
        "volume24h": 30_000,
        "url": "https://polymarket.com/x",
    }
    # Çok benzer metin (yapay örnek)
    text = title + " — now at 55%. https://polymarket.com/x"
    r = compute_publish_quality_audit(ev, text)
    assert r["checks"]["title_similarity"]["status"] in ("fail", "warn")


def test_multi_outcome_leader_uses_max_submarket_yes_not_flat_curr():
    """Düz curr_price yanlış olsa bile markets[] maks Yes ile metin hizalanır."""
    ev = {
        "type": "MARKET_SHOCK",
        "market": "2026 World Cup Winner",
        "curr_price": 0.15,
        "markets": [
            {"id": "a", "outcomePrices": "[0.5, 0.5]", "closed": False},
            {"id": "b", "outcomePrices": "[0.2, 0.8]", "closed": False},
        ],
        "volume24h": 120_000,
        "url": "https://polymarket.com/event/wc",
    }
    text = "Leader leads at 50% on $8M volume. https://polymarket.com/event/wc"
    r = compute_publish_quality_audit(ev, text)
    pc = r["checks"]["probability_in_text"]
    assert pc["status"] == "ok"
    assert pc.get("expected_source") == "multi_submarket_max_yes"
    assert pc["expected_pct"] == 50


def test_semantic_uncertainty_assertive():
    ev = {
        "type": "MARKET_SHOCK",
        "market": "Some market question about rates?",
        "curr_price": 0.33,
        "volume24h": 80_000,
        "url": "https://polymarket.com/z",
        "semantic": {"uncertainty_flag": True},
    }
    text = (
        "This definitely proves the outcome at 33%. "
        "$80k volume. https://polymarket.com/z"
    )
    r = compute_publish_quality_audit(ev, text)
    assert r["checks"]["semantic_alignment"]["status"] == "warn"
