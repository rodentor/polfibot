from __future__ import annotations
"""
newsworthiness.py — Haber Değeri Skoru (Başlık 3)

Her Polymarket eventi için bileşik bir "newsworthiness" skoru hesaplar.
Bu skor, botun hangi haberi yayınlayacağına karar vermesinde kullanılır.
Kısıtlama değil, rekabet: en yüksek skor yayınlanır.

Bileşenler:
  velocity       (0-1): fiyat hareketi büyüklüğü
  volume_anomaly (0-1): 24h hacim — log ölçeği
  freshness      (0-1): market ne kadar yeni listelenmiş?
  trend_match    (0-1): Google Trends ile başlık eşleşmesi
  coverage_decay (0-1): yakın zamanda yayınlandıysa negatif etki
"""

import math
import re
import time
import datetime
from zoneinfo import ZoneInfo

# ── Ağırlıklar ────────────────────────────────────────────────
# FIX-4: trend_match 0.10 → 0.15 (viral discourse uyumu güçlendi)
#         freshness  0.25 → 0.20 (bant genişliği trend'e aktarıldı)
W_VELOCITY     = 0.30   # fiyat hareketi
W_VOLUME_ANOM  = 0.25   # hacim büyüklüğü (log)
W_FRESHNESS    = 0.20   # tazelik  (↓ 0.25 → 0.20)
W_TREND        = 0.15   # trend uyumu  (↑ 0.10 → 0.15)
W_COVERAGE_PEN = 0.10   # kapsama azalması (negatif)

# ── Sabitler ──────────────────────────────────────────────────
FRESHNESS_MAX_H   = 72   # 72 saatten eski → tazelik bonusu biter
COVERAGE_DECAY_H  = 6    # son 6 saatte yayınlandıysa decay
# FIX-6: COVERAGE_DECAY_MAX 0.3 → 0.5 (aynı market tekrar baskılaması güçlendi)
COVERAGE_DECAY_MAX = 0.5  # max %50 ceza (↑ 0.3 → 0.5)


def _velocity(event: dict) -> float:
    """Fiyat hareketi büyüklüğü — 15pp = tam puan."""
    change = abs(float(event.get("change") or event.get("price_change") or 0))
    return min(change / 0.15, 1.0)


def _volume_anomaly(event: dict) -> float:
    """Log ölçeğinde 24h hacim: $10k=0.36, $100k=0.57, $1M=0.71, $10M=0.86."""
    vol24 = float(event.get("volume24h") or event.get("total_volume") or 0)
    if vol24 <= 0:
        return 0.05
    return min(math.log10(vol24 + 1) / 7.0, 1.0)  # log10(10M)≈7


def _freshness(event: dict) -> float:
    """
    Sinyal tazeliği — iki katman:
    1. Fiyat hareketi içeren sinyaller (MARKET_SHOCK, THRESHOLD_CROSS vb.): her zaman taze (1.0).
       Çünkü hareketin kendisi şu an oldu — market ne kadar eski olursa olsun sinyal yeni.
    2. Diğer sinyaller (MARKET_PULSE, NEW_LISTING vb.): market listeleме tarihine göre decay.
    """
    # Taze sinyal: anlamlı fiyat hareketi varsa → market yaşına bakma
    change = abs(float(event.get("change") or event.get("price_change") or 0))
    if change >= 0.03:  # 3pp+ hareket = sinyal taze
        return 1.0

    raw = event.get("raw_data") or {}
    date_str = raw.get("startDate") or raw.get("createdAt") or ""
    if not date_str:
        return 0.3  # bilinmiyorsa nötr
    try:
        date_str = date_str.replace("Z", "+00:00")
        start_dt = datetime.datetime.fromisoformat(date_str)
        now_dt   = datetime.datetime.now(ZoneInfo("UTC"))
        hours_old = (now_dt - start_dt).total_seconds() / 3600
        if hours_old <= 0:
            return 1.0
        if hours_old >= FRESHNESS_MAX_H:
            return 0.1
        return max(1.0 - (hours_old / FRESHNESS_MAX_H) * 0.9, 0.1)
    except Exception:
        return 0.3


def _intraday_date_penalty(event: dict) -> float:
    """
    EF-4: Intraday date-specific market penalty.
    "Bitcoin price on April 7?" gibi bugünün tarihini içeren price-target marketler
    için freshness cezası uygular.

    Gerekçe: Haftalık versiyon ("April 6-12") varken günlük versiyon ("April 7")
    sistematik olarak BTC/ETH ikili yayınına yol açtı (run log: 13:55 + 14:42).
    Bugünün tarihini içeren ve "price" / "hit" / "reach" gibi kelimeler içeren
    marketler için cfg.INTRADAY_DATE_FRESHNESS_PENALTY kadar freshness düşürülür.

    Returns: 0.0 – 0.30 (ceza değeri; nw_calculate_score'da fresh'ten çıkarılır)
    """
    try:
        import config as cfg
        penalty_val = getattr(cfg, "INTRADAY_DATE_FRESHNESS_PENALTY", 0.30)
    except ImportError:
        penalty_val = 0.30

    title = (event.get("market") or event.get("title") or "").lower()
    # Fiyat hedefi sinyali mi?
    price_target_keywords = ("price", "hit", "reach", "above", "below", "worth", "trade at")
    if not any(kw in title for kw in price_target_keywords):
        return 0.0

    now_utc = datetime.datetime.now(ZoneInfo("UTC"))
    # Bugünün tarihini çeşitli formatlarda oluştur
    today_patterns = [
        now_utc.strftime("%-d").lstrip("0"),      # "7"
        now_utc.strftime("%B %-d").lower(),        # "april 7"
        now_utc.strftime("%b %-d").lower(),        # "apr 7"
        now_utc.strftime("%B %d").lower(),         # "april 07"
        now_utc.strftime("%b %d").lower(),         # "apr 07"
    ]
    for pat in today_patterns:
        # "April 7" veya "April 7?" gibi eşleşme — ay adı + boşluk + gün
        if re.search(r'\b' + re.escape(pat) + r'\b', title):
            return penalty_val
    return 0.0


def _trend_match(event: dict, trending_keywords: list) -> float:
    """Başlık ile Google Trends eşleşmesi."""
    if not trending_keywords:
        return 0.3  # trend verisi yoksa nötr
    title = (event.get("market") or event.get("title") or "").lower()
    for kw in trending_keywords:
        if kw.lower() in title:
            return 1.0
    return 0.2


def _coverage_penalty(event: dict, market_states: dict) -> float:
    """Son 6 saatte yayınlandıysa ceza uygular (bloke etmez, hafifçe düşürür)."""
    if not market_states:
        return 0.0
    raw = event.get("raw_data") or {}
    eid = str(event.get("id") or raw.get("id") or "")
    if not eid:
        return 0.0
    prev = market_states.get(eid, {})
    last_ts = float(prev.get("last_posted_ts", 0))
    if last_ts <= 0:
        return 0.0
    hours_since = (time.time() - last_ts) / 3600
    if hours_since >= COVERAGE_DECAY_H:
        return 0.0
    # Linear: 0h → max ceza, 6h → 0 ceza
    return COVERAGE_DECAY_MAX * (1.0 - hours_since / COVERAGE_DECAY_H)


def calculate_score(
    event: dict,
    market_states: dict | None = None,
    trending_keywords: list | None = None,
    signal_weights: dict | None = None,
) -> float:
    """
    Bileşik haber değeri skoru.

    signal_weights: performance_tracker'dan gelen sinyal tipi ağırlıkları.
    Geçmişte yüksek etkileşim alan sinyal tipleri daha yüksek skor alır.
    Veri yoksa veya MIN_SAMPLES altındaysa 1.0 (nötr) kullanılır.

    Returns: 0.0 – 100.0 (yüksek = daha değerli haber)
    """
    vel   = _velocity(event)
    vanom = _volume_anomaly(event)
    fresh = _freshness(event)
    trend = _trend_match(event, trending_keywords or [])
    cpen  = _coverage_penalty(event, market_states or {})

    # EF-4: Intraday date-specific market penalty (bugünün tarihini içeren price markets)
    intraday_pen = _intraday_date_penalty(event)
    fresh = max(fresh - intraday_pen, 0.0)

    raw = (
          W_VELOCITY    * vel
        + W_VOLUME_ANOM * vanom
        + W_FRESHNESS   * fresh
        + W_TREND       * trend
        - W_COVERAGE_PEN * cpen
    )
    score = max(raw, 0.0) * 100

    # Feedback loop multiplier: sinyal tipi geçmiş etkileşim ağırlığı
    if signal_weights:
        e_type = event.get("type", "")
        weight = signal_weights.get(e_type, 1.0)
        score = score * weight

    return round(score, 3)
