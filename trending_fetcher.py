from __future__ import annotations
"""
trending_fetcher.py — Google Trends SEO Integration
────────────────────────────────────────────────────
Google Trends RSS feed'inden gerçek zamanlı trend arama terimleri çeker
ve Polymarket event verileriyle çapraz eşleştirir.

Üretilen tweet'lerin X algoritmasıyla uyumlu olması ve görünürlük kazanması
için AI prompt'larına ilgili trend kelimeler enjekte edilir.

Sürekliliik Mimarisi (SWOT T6 tehdidine karşı):
  1. Çoklu RSS endpoint zinciri: US → GB → Global
     İlki başarısız olursa bir sonraki denenir.
  2. Genişletilmiş stale cache: Normal 30dk, hata durumunda 6 saate uzar.
     Google feed'i geçici olarak değişse bile SEO verisi tamamen kaybolmaz.
  3. HTTP hata ayrımı: 404/410 (endpoint öldü) ile 429/503 (geçici) farklı loglanır.
     Kalıcı hata durumunda gereksiz yeniden denemelerden kaçınılır.

Cache süresi: config.TRENDING_CACHE_SECONDS (varsayılan 1800s = 30dk)
Stale fallback: en fazla 6 saat
"""

import time
import re
import requests
import xml.etree.ElementTree as ET
from logger_config import bot_logger
import config as cfg


# ── RSS endpoint zinciri ──────────────────────────────────────────
# Sırayla denenir; başarılı olan kullanılır.
_TRENDS_ENDPOINTS = [
    ("US",     "https://trends.google.com/trending/rss?geo=US"),
    ("GB",     "https://trends.google.com/trending/rss?geo=GB"),
    ("Global", "https://trends.google.com/trending/rss"),
]

CACHE_TTL_SECONDS   = cfg.TRENDING_CACHE_SECONDS   # 1800s = 30dk
STALE_MAX_SECONDS   = 6 * 3600                      # 6 saat — hata durumunda kabul edilen stale eşiği

# Kalıcı hata sayacı: belirli bir endpoint için tekrar denemeyi geciktirir
_DEAD_ENDPOINTS: dict[str, float] = {}
_DEAD_ENDPOINT_COOLDOWN = 3600  # 1 saat boyunca 404/410 alan endpoint'i atla

# Modül düzeyinde önbellek
_cache: dict = {
    "keywords":   [],
    "fetched_at": 0.0,
    "geo":        "",   # hangi endpoint başarılı oldu
}


# ── Stopwords ────────────────────────────────────────────────────
_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "will", "be", "been",
    "to", "of", "in", "for", "on", "at", "by", "with", "from", "and",
    "or", "not", "it", "its", "this", "that", "as", "but", "if", "so",
    "do", "does", "did", "has", "have", "had", "can", "may", "new",
    "how", "what", "when", "where", "who", "why", "vs", "about",
}


def _tokenize(text: str) -> set[str]:
    """Metni küçük harf kelime tokenlarına böler; stopword ve kısa kelimeleri filtreler."""
    words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) >= 3}


def _fetch_from_endpoint(geo: str, url: str) -> list[str] | None:
    """
    Tek bir RSS endpoint'inden trend kelimelerini çeker.

    Returns:
        list[str] — başarılı ise benzersiz trend listesi
        None      — herhangi bir hata durumunda
    """
    now = time.time()

    # Kalıcı hata nedeniyle karantinaya alınmış endpoint'i atla
    dead_until = _DEAD_ENDPOINTS.get(url, 0)
    if now < dead_until:
        bot_logger.debug(
            f"[Trends] {geo} endpoint karantinada, "
            f"{int((dead_until - now) / 60)}dk daha atlanacak."
        )
        return None

    try:
        resp = requests.get(url, timeout=10, headers={
            "User-Agent": "Mozilla/5.0 (compatible; PolymarketBot/2.0)"
        })

        # ── HTTP hata ayrımı ──────────────────────────────────────
        if resp.status_code in (404, 410):
            # Endpoint kalıcı olarak kaybolmuş — 1 saat karantina
            _DEAD_ENDPOINTS[url] = now + _DEAD_ENDPOINT_COOLDOWN
            bot_logger.warning(
                f"[Trends] {geo} endpoint kalıcı hata ({resp.status_code}). "
                f"1 saat karantinaya alındı."
            )
            return None

        if resp.status_code == 429:
            bot_logger.warning(f"[Trends] {geo} rate limited (429). Geçici hata.")
            return None

        if resp.status_code >= 500:
            bot_logger.warning(f"[Trends] {geo} sunucu hatası ({resp.status_code}). Geçici.")
            return None

        resp.raise_for_status()

        # ── RSS ayrıştırma ────────────────────────────────────────
        root = ET.fromstring(resp.content)
        keywords = []
        for item in root.findall(".//item"):
            title_el = item.find("title")
            if title_el is not None and title_el.text:
                keywords.append(title_el.text.strip())

        # Küçük harfe normalize ederek tekrarları kaldır, sırayı koru
        seen: set[str] = set()
        unique: list[str] = []
        for kw in keywords:
            kw_lower = kw.lower()
            if kw_lower not in seen:
                seen.add(kw_lower)
                unique.append(kw)

        return unique

    except ET.ParseError as e:
        bot_logger.warning(f"[Trends] {geo} XML ayrıştırma hatası: {e}")
        return None
    except requests.exceptions.Timeout:
        bot_logger.warning(f"[Trends] {geo} timeout (10s).")
        return None
    except Exception as e:
        bot_logger.warning(f"[Trends] {geo} bilinmeyen hata: {e}")
        return None


def get_trending_keywords() -> list[str]:
    """
    Google Trends RSS'ten trend arama terimlerini çeker.
    Çoklu endpoint zinciri (US → GB → Global) kullanır.
    Sonuçlar CACHE_TTL_SECONDS (30dk) süre önbelleğe alınır.

    Hata durumunda davranış:
      - Önce stale cache döndürülür (son 6 saate kadar kabul edilir).
      - Stale cache yoksa boş liste döner — bot bu veri olmadan çalışmaya devam eder.
    """
    now = time.time()

    # ── Taze cache varsa kullan ───────────────────────────────────
    if _cache["keywords"] and (now - _cache["fetched_at"]) < CACHE_TTL_SECONDS:
        age_min = int((now - _cache["fetched_at"]) / 60)
        bot_logger.debug(
            f"[Trends] Cache hit: {len(_cache['keywords'])} terim "
            f"({age_min}dk önce, geo={_cache['geo']})"
        )
        return _cache["keywords"]

    # ── Endpoint zincirini dene ───────────────────────────────────
    for geo, url in _TRENDS_ENDPOINTS:
        keywords = _fetch_from_endpoint(geo, url)
        if keywords is not None:
            _cache["keywords"]   = keywords
            _cache["fetched_at"] = now
            _cache["geo"]        = geo
            bot_logger.info(
                f"[Trends] {len(keywords)} trend kelime çekildi (geo={geo})."
            )
            return keywords

    # ── Tüm endpoint'ler başarısız — stale cache kontrolü ────────
    cache_age = now - _cache["fetched_at"]
    if _cache["keywords"] and cache_age < STALE_MAX_SECONDS:
        age_min = int(cache_age / 60)
        bot_logger.warning(
            f"[Trends] Tüm endpoint'ler başarısız. "
            f"Stale cache kullanılıyor ({age_min}dk önce, geo={_cache['geo']})."
        )
        return _cache["keywords"]

    # ── Cache de yok — sessizce boş döndür ───────────────────────
    if _cache["keywords"]:
        bot_logger.error(
            "[Trends] Tüm endpoint'ler başarısız ve cache 6 saatten eski. "
            "SEO devre dışı bu döngüde."
        )
    else:
        bot_logger.warning("[Trends] Trend verisi yok. Bot çalışmaya devam ediyor.")

    return []


def match_trending_to_event(event: dict, trending_keywords: list[str]) -> list[str]:
    """
    Polymarket event ile trend kelimelerini çapraz eşleştirir.

    Strateji:
      - Event'in market adı ve kategorisi tokenize edilir.
      - Her trend kelime öbeğinin tokenları event tokenlarıyla karşılaştırılır.
      - Örtüşen kelime sayısına göre sıralanır; en alakalı 5 tanesi döner.

    Args:
        event:             market ve category alanlarını içeren Polymarket event dict'i
        trending_keywords: get_trending_keywords() çıktısı

    Returns:
        Eşleşen trend kelime öbekleri listesi (max 5, azalan alaka puanıyla)
    """
    if not trending_keywords:
        return []

    market_name   = event.get("market", "")
    category      = event.get("category", "")
    # Polymarket tag etiketleri tokenization'a dahil edilir.
    # Örn: CS2 maçında "Counter-Strike", "Esports" tag'leri trending eşleştirmesine girer.
    raw_ev   = event.get("raw_data", {})
    raw_tags = raw_ev.get("tags", []) if isinstance(raw_ev, dict) else []
    tag_text = " ".join(
        t.get("label", "") for t in raw_tags
        if isinstance(t, dict) and t.get("label", "")
    )
    event_tokens  = _tokenize(f"{market_name} {category} {tag_text}")

    if not event_tokens:
        return []

    scored: list[tuple[int, str]] = []
    for kw in trending_keywords:
        kw_tokens = _tokenize(kw)
        if not kw_tokens:
            continue
        overlap = event_tokens & kw_tokens
        if overlap:
            scored.append((len(overlap), kw))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [kw for _, kw in scored[:5]]


# ── Standalone test ───────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("  Google Trends — Çoklu Endpoint Testi")
    print("=" * 60)

    keywords = get_trending_keywords()
    geo_info = _cache.get("geo", "?")
    print(f"\n{len(keywords)} trend kelime çekildi (geo={geo_info}):\n")
    for i, kw in enumerate(keywords[:20], 1):
        print(f"  {i:2d}. {kw}")

    print(f"\n{'=' * 60}")
    print("  Çapraz Eşleştirme Testi")
    print("=" * 60)
    sample_events = [
        {"market": "Will Trump impose new tariffs on China by June 2026?", "category": "Politics"},
        {"market": "Bitcoin to reach $100k by end of 2026?",              "category": "Crypto"},
        {"market": "Will the Fed cut interest rates in March?",            "category": "Finance"},
        {"market": "Next FIFA World Cup host country?",                    "category": "Sports"},
    ]
    for ev in sample_events:
        matches = match_trending_to_event(ev, keywords)
        print(f"\n  Market: {ev['market']}")
        if matches:
            print(f"  Eşleşen: {', '.join(matches)}")
        else:
            print("  Eşleşme yok.")

    print(f"\n{'=' * 60}")
    print("  Stale Cache Testi (endpoint'leri kapat)")
    print("=" * 60)
    import copy
    _cache["fetched_at"] = time.time() - 3700   # 1 saat + eskilt
    result = get_trending_keywords()
    print(f"  3700s eskitilmiş cache → {len(result)} terim döndü (stale kabul)")

    _cache["fetched_at"] = time.time() - (7 * 3600)  # 7 saat → stale sınırı dışı
    result2 = get_trending_keywords()
    print(f"  7 saatlik eskitilmiş cache → {len(result2)} terim döndü")
