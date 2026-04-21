"""
intelligence_fetcher.py — Ücretsiz, key gerektirmeyen dış haber/veri kaynakları.

Sağlanan veriler:
  1. GDELT     — market başlığına ilgili haber başlıkları (news_context zenginleştirme)
  2. Fear&Greed — Kripto piyasa sentimenti (alternative.me)
  3. CoinGecko  — BTC/ETH/SOL anlık fiyat ve 24h değişim

Tüm sorgular in-memory cache ile korunur — GDELT rate limit güvenliği.
Cache TTL'leri:
  GDELT       : 10 dakika (aynı market için tekrar sorgu yok)
  Fear&Greed  : 60 dakika
  CoinGecko   : 15 dakika
"""

from __future__ import annotations

import re
import time
from typing import Any

import requests

from logger_config import bot_logger

# ─────────────────────────────────────────────────────────────────────────────
# Sabitler
# ─────────────────────────────────────────────────────────────────────────────

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

_GDELT_URL   = "https://api.gdeltproject.org/api/v2/doc/doc"
_FNG_URL     = "https://api.alternative.me/fng/?limit=1"
_GECKO_URL   = "https://api.coingecko.com/api/v3/simple/price"

_GDELT_TTL   = 600   # 10 dakika
_FNG_TTL     = 3600  # 60 dakika
_GECKO_TTL   = 900   # 15 dakika

_STOPWORDS: frozenset[str] = frozenset(
    "a an the is are was were be will by in on at to for of with "
    "that this it its he she we they have has had do does did "
    "and or but not from there here when where what who which how "
    "year end april may june july 2024 2025 2026 winner".split()
)

# ─────────────────────────────────────────────────────────────────────────────
# In-memory cache
# ─────────────────────────────────────────────────────────────────────────────

_cache: dict[str, tuple[Any, float]] = {}   # key → (value, expires_at)


def _get(key: str) -> Any | None:
    entry = _cache.get(key)
    if entry and time.time() < entry[1]:
        return entry[0]
    return None


def _set(key: str, value: Any, ttl: int) -> None:
    _cache[key] = (value, time.time() + ttl)


# ─────────────────────────────────────────────────────────────────────────────
# Keyword extraction for GDELT queries
# ─────────────────────────────────────────────────────────────────────────────


def _extract_query_keywords(market_title: str, max_words: int = 4) -> str:
    """
    Market başlığından GDELT sorgu stringi üretir.
    'Will the US-Iran nuclear deal be signed?' → 'US Iran nuclear deal'
    """
    raw = re.sub(r"[^\w\s]", " ", market_title)
    words = raw.split()
    keywords = [
        w for w in words
        if len(w) >= 3
        and w.lower() not in _STOPWORDS
        and not w.isdigit()
        and not re.match(r"^\d", w)
    ]
    selected = keywords[:max_words]
    return " ".join(selected)


# ─────────────────────────────────────────────────────────────────────────────
# 1. GDELT — haber başlıkları
# ─────────────────────────────────────────────────────────────────────────────


def fetch_gdelt_context(market_title: str, timeout: int = 10) -> str:
    """
    Market başlığına ilgili son haber başlıklarını GDELT'ten çeker.

    Returns:
        str: Noktalı virgülle ayrılmış max 2 başlık, yoksa ""
    """
    query_kw = _extract_query_keywords(market_title)
    if not query_kw or len(query_kw) < 5:
        return ""

    cache_key = f"gdelt:{query_kw.lower()}"
    cached = _get(cache_key)
    if cached is not None:
        return cached

    # İngilizce kaynak domainleri — GDELT'in sourcelang filtresi güvenilmez
    _ENGLISH_DOMAINS = (
        "domain:reuters.com OR domain:apnews.com OR domain:bbc.com OR "
        "domain:theguardian.com OR domain:bloomberg.com OR domain:ft.com OR "
        "domain:wsj.com OR domain:nytimes.com OR domain:politico.com"
    )
    params = {
        "query":      f"{query_kw} ({_ENGLISH_DOMAINS})",
        "mode":       "artlist",
        "maxrecords": "6",
        "format":     "json",
        "sort":       "DateDesc",
    }

    try:
        r = requests.get(_GDELT_URL, params=params, headers=_HEADERS, timeout=timeout)

        if r.status_code == 429:
            bot_logger.debug("[GDELT] Rate limited — skipping, will retry next cycle")
            _set(cache_key, "", 120)   # 2 dakika bekle, tekrar deneme
            return ""

        if r.status_code != 200:
            bot_logger.debug("[GDELT] HTTP %d for query '%s'", r.status_code, query_kw)
            _set(cache_key, "", _GDELT_TTL)
            return ""

        articles = r.json().get("articles", [])
        headlines = []
        seen: set[str] = set()
        for a in articles:
            title = (a.get("title") or "").strip()
            if not title or len(title) < 15:
                continue
            # Sadece İngilizce başlıklar — ASCII oranı %80+ olmalı
            ascii_ratio = sum(1 for c in title if ord(c) < 128) / max(len(title), 1)
            if ascii_ratio < 0.80:
                continue
            # Deduplicate benzer başlıklar
            key = re.sub(r"\s+", " ", title.lower())[:40]
            if key in seen:
                continue
            seen.add(key)
            headlines.append(title)
            if len(headlines) >= 2:
                break

        result = "; ".join(headlines)
        _set(cache_key, result, _GDELT_TTL)

        if result:
            bot_logger.debug("[GDELT] '%s' → %d başlık bulundu", query_kw, len(headlines))

        return result

    except requests.exceptions.Timeout:
        bot_logger.debug("[GDELT] Timeout for query '%s'", query_kw)
        _set(cache_key, "", 120)
        return ""
    except Exception as e:
        bot_logger.debug("[GDELT] Hata: %s", e)
        return ""


# ─────────────────────────────────────────────────────────────────────────────
# 2. Fear & Greed Index
# ─────────────────────────────────────────────────────────────────────────────


def fetch_fear_greed() -> dict[str, str]:
    """
    Kripto Fear & Greed Index değerini döndürür.

    Returns:
        {"value": "15", "classification": "Extreme Fear"} veya {}
    """
    cached = _get("fear_greed")
    if cached is not None:
        return cached

    try:
        r = requests.get(_FNG_URL, headers=_HEADERS, timeout=8)
        if r.status_code == 200:
            data = r.json().get("data", [{}])[0]
            result = {
                "value":          str(data.get("value", "")),
                "classification": str(data.get("value_classification", "")),
            }
            _set("fear_greed", result, _FNG_TTL)
            bot_logger.debug(
                "[FearGreed] %s/100 (%s)", result["value"], result["classification"]
            )
            return result
    except Exception as e:
        bot_logger.debug("[FearGreed] Hata: %s", e)

    _set("fear_greed", {}, _FNG_TTL)
    return {}


# ─────────────────────────────────────────────────────────────────────────────
# 3. CoinGecko — anlık kripto fiyatları
# ─────────────────────────────────────────────────────────────────────────────

_GECKO_IDS = "bitcoin,ethereum,solana"
_CRYPTO_KEYWORDS: dict[str, str] = {
    "bitcoin": "bitcoin", "btc": "bitcoin",
    "ethereum": "ethereum", "eth": "ethereum",
    "solana": "solana", "sol": "solana",
}


def fetch_crypto_prices() -> dict[str, dict]:
    """
    BTC/ETH/SOL anlık fiyat ve 24h değişimini döndürür.

    Returns:
        {"bitcoin": {"usd": 72963, "usd_24h_change": 1.1}, ...} veya {}
    """
    cached = _get("crypto_prices")
    if cached is not None:
        return cached

    try:
        r = requests.get(
            _GECKO_URL,
            params={
                "ids":              _GECKO_IDS,
                "vs_currencies":    "usd",
                "include_24hr_change": "true",
            },
            headers=_HEADERS,
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json()
            _set("crypto_prices", data, _GECKO_TTL)
            bot_logger.debug("[CoinGecko] BTC=$%s", data.get("bitcoin", {}).get("usd", "?"))
            return data
        elif r.status_code == 429:
            bot_logger.debug("[CoinGecko] Rate limited")
    except Exception as e:
        bot_logger.debug("[CoinGecko] Hata: %s", e)

    _set("crypto_prices", {}, _GECKO_TTL)
    return {}


# ─────────────────────────────────────────────────────────────────────────────
# Kripto market tespiti
# ─────────────────────────────────────────────────────────────────────────────


def detect_crypto_coin(market_title: str) -> str | None:
    """
    Market başlığında BTC/ETH/SOL geçiyorsa CoinGecko ID döndürür.
    'Will Bitcoin reach $100k?' → 'bitcoin'
    """
    lower = market_title.lower()
    for keyword, coin_id in _CRYPTO_KEYWORDS.items():
        if keyword in lower:
            return coin_id
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Ana entegrasyon: event dict'ini zenginleştir
# ─────────────────────────────────────────────────────────────────────────────


def enrich_event_context(event: dict) -> dict:
    """
    Tek bir event'in news_context ve crypto bağlamını dış kaynaklarla zenginleştirir.
    event dict'i in-place güncellenir ve döndürülür.

    Yapılan işlemler:
      1. news_context boşsa → GDELT'ten haber başlıkları çek
      2. Kripto market ise → Fear&Greed + CoinGecko bağlamı ekle
    """
    title = str(event.get("market") or event.get("title") or "")
    category = str(event.get("category") or "").lower()

    is_crypto = (category == "crypto") or any(
        kw in title.lower() for kw in ("bitcoin", "btc", "ethereum", "eth", "solana", "sol", "crypto")
    )

    # ── 1. GDELT — sadece kripto dışı marketler için ──────────────────────
    # Kripto marketlerde GDELT ilgisiz haberler döndürür (exchange skandalları,
    # casino haberleri vb.) — bunun yerine Fear&Greed + CoinGecko kullanılır.
    if not is_crypto and title:
        existing_ctx = str(event.get("news_context") or "").strip()
        if not existing_ctx:
            gdelt_ctx = fetch_gdelt_context(title)
            if gdelt_ctx:
                event["news_context"] = gdelt_ctx
                bot_logger.info(
                    "[Intelligence] GDELT bağlam eklendi: '%s...'", gdelt_ctx[:60]
                )

    # ── 2. Kripto bağlamı (Fear&Greed + CoinGecko) ───────────────────────
    if is_crypto:
        coin_id = detect_crypto_coin(title)
        prices = fetch_crypto_prices()
        fng = fetch_fear_greed()

        # Fear & Greed bağlamını event'e ekle
        if fng.get("value"):
            event["_fear_greed"] = fng

        # Spesifik coin fiyatını event'e ekle
        if coin_id and coin_id in prices:
            coin_data = prices[coin_id]
            price_usd = coin_data.get("usd", 0)
            change_24h = coin_data.get("usd_24h_change", 0)
            event["_coin_price"] = {
                "id":       coin_id,
                "usd":      price_usd,
                "change_24h": change_24h,
            }
            bot_logger.debug(
                "[Intelligence] %s=$%s (%+.1f%% 24h)", coin_id, price_usd, change_24h
            )

    return event


# ─────────────────────────────────────────────────────────────────────────────
# Reply bağlamı üretici (editorial_decision_engine tarafından çağrılır)
# ─────────────────────────────────────────────────────────────────────────────


def _fmt_price(usd: float) -> str:
    """$73k / $2.2k / $0.85 formatı."""
    if usd >= 10_000:
        return f"${usd / 1000:.0f}k"
    if usd >= 1_000:
        return f"${usd / 1000:.1f}k"
    if usd >= 1:
        return f"${usd:.2f}"
    return f"${usd:.4f}"


def _sentiment_phrase(classification: str, value_int: int) -> str:
    """Fear & Greed sınıfını doğal dile çevirir."""
    cl = classification.lower()
    if "extreme fear" in cl:
        return "deep in fear territory" if value_int <= 20 else "in extreme fear"
    if "fear" in cl:
        return "fearful"
    if "extreme greed" in cl:
        return "in extreme greed"
    if "greed" in cl:
        return "leaning greedy"
    return "neutral"


def build_crypto_reply_context(event: dict) -> str:
    """
    Kripto marketleri için doğal dilde bağlam cümlesi üretir.
    Veri yoksa "" döner.
    """
    fng  = event.get("_fear_greed") or {}
    coin = event.get("_coin_price") or {}

    has_fng  = bool(fng.get("value") and fng.get("classification"))
    has_coin = bool(coin.get("usd"))

    if not has_fng and not has_coin:
        return ""

    name   = (coin.get("id") or "").capitalize()  # "Bitcoin"
    price  = coin.get("usd", 0)
    chg    = coin.get("change_24h", 0)
    p_str  = _fmt_price(price) if has_coin else ""
    chg_str = f"{'+' if chg >= 0 else ''}{chg:.1f}%"

    val_int = int(fng.get("value", 50)) if has_fng else 50
    sentiment = _sentiment_phrase(fng.get("classification", ""), val_int) if has_fng else ""

    # ── Hem fiyat hem sentiment var → birleştir ─────────────────────────
    if has_coin and has_fng:
        direction = "climbs" if chg >= 1.5 else "slides" if chg <= -1.5 else "trades"
        if chg >= 1.5 and val_int <= 30:
            # Yükseliyor ama korku var → tezat vurgula
            return f"{name} {direction} to {p_str} ({chg_str}) even as crypto sentiment sits {sentiment}."
        if chg <= -1.5 and val_int <= 40:
            # Düşüyor ve korku var → destekleyen framing
            return f"{name} {direction} to {p_str} ({chg_str}) as crypto sentiment turns {sentiment}."
        # Nötr / tutarlı
        return f"{name} at {p_str} ({chg_str}), crypto sentiment {sentiment}."

    # ── Sadece fiyat ────────────────────────────────────────────────────
    if has_coin:
        direction = "up" if chg >= 0 else "down"
        return f"{name} at {p_str}, {direction} {abs(chg):.1f}% on the day."

    # ── Sadece sentiment ────────────────────────────────────────────────
    return f"Crypto market sentiment is currently {sentiment}."
