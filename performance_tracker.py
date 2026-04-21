from __future__ import annotations
"""
performance_tracker.py — Tweet Performance Feedback Loop

Geri besleme döngüsü: yayınlanan tweet'lerin etkileşim verilerini toplar,
sinyal tipi bazında ağırlıklar hesaplar, NW scoring'e geri besler.

Akış:
  news_archive.json (tweet_id + signal_type)
      ↓
  X API v2 GET /2/tweets/:id (public_metrics)
      ↓
  tweet_performance.json (fetched metrics + signal_weights)
      ↓
  newsworthiness.py (signal_weights → score multiplier)

Gereksinim:
  X API "tweet.read" yetkisi (yazma yetkisiyle aynı credential, genellikle mevcut).
  Impression metriği Elevated/Pro API erişimi gerektirir — yoksa gracefully skip edilir.

Çalıştırma: main.py döngüsünde her PERF_COLLECT_EVERY_N döngüde bir çağrılır.
"""


import os
import time
import math
import hmac
import hashlib
import base64
import secrets
import urllib.parse

import requests
from dotenv import load_dotenv
from typing import Optional

from logger_config import bot_logger
import config as cfg

load_dotenv(dotenv_path="api_key.env")

# ── Sabitler ──────────────────────────────────────────────────────
PERF_FILE            = "tweet_performance.json"
FETCH_LOOKBACK_H     = 48     # Son 48 saatin tweet'lerini değerlendir
REFETCH_COOLDOWN_H   = 4      # Aynı tweet 4 saatte bir yeniden çekilir (metrik büyür)
MAX_TWEETS_PER_RUN   = 20     # Her çalıştırmada max kaç tweet metriği çekilir

# Etkileşim skoru ağırlıkları
W_LIKE        = 3.0
W_RETWEET     = 5.0
W_REPLY       = 4.0
W_IMPRESSION  = 0.005   # Impression erişimi varsa; yoksa 0 kalır

# Sinyal ağırlık sınırları — bir sinyal tipi çok az data ile aşırı güçlenemez
WEIGHT_MIN = 0.5    # Hiçbir sinyal %50'nin altına düşemez
WEIGHT_MAX = 2.0    # Hiçbir sinyal 2x'in üstüne çıkamaz
MIN_SAMPLES = 3     # En az 3 tweet olmadan ağırlık hesaplanmaz


# ══════════════════════════════════════════════════════════════════
# OAuth 1.0a (GET istekleri için — x_bot.py ile aynı mantık)
# ══════════════════════════════════════════════════════════════════

def _percent_encode(s: str) -> str:
    return urllib.parse.quote(str(s), safe="")


def _build_get_oauth_header(
    url: str,
    query_params: dict,
    api_key: str,
    api_secret: str,
    access_token: str,
    access_token_secret: str,
) -> str:
    """GET istekleri için OAuth 1.0a Authorization header. Query params imzaya dahil edilir."""
    oauth_params = {
        "oauth_consumer_key":     api_key,
        "oauth_nonce":            secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp":        str(int(time.time())),
        "oauth_token":            access_token,
        "oauth_version":          "1.0",
    }

    # GET: query params + oauth params birlikte imzalanır
    all_params = {**oauth_params, **query_params}
    sorted_params = sorted(
        (_percent_encode(k), _percent_encode(v))
        for k, v in all_params.items()
    )
    param_string = "&".join(f"{k}={v}" for k, v in sorted_params)

    base_string = "&".join([
        _percent_encode("GET"),
        _percent_encode(url),
        _percent_encode(param_string),
    ])

    signing_key = f"{_percent_encode(api_secret)}&{_percent_encode(access_token_secret)}"
    signature = base64.b64encode(
        hmac.new(
            signing_key.encode("utf-8"),
            base_string.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("utf-8")

    oauth_params["oauth_signature"] = signature
    header_parts = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"'
        for k, v in sorted(oauth_params.items())
    )
    return f"OAuth {header_parts}"


def _load_creds() -> dict | None:
    keys = {
        "api_key":              os.getenv("X_API_KEY"),
        "api_secret":           os.getenv("X_API_SECRET"),
        "access_token":         os.getenv("X_ACCESS_TOKEN"),
        "access_token_secret":  os.getenv("X_ACCESS_TOKEN_SECRET"),
    }
    if any(not v for v in keys.values()):
        return None
    return keys


# ══════════════════════════════════════════════════════════════════
# Metrik çekme
# ══════════════════════════════════════════════════════════════════

def fetch_tweet_metrics(tweet_id: str, creds: dict) -> dict | None:
    """
    X API v2 GET /2/tweets/:id ile public_metrics çeker.
    Bearer Token kullanır (OAuth 1.0a GET 401 döndürüyor).
    Impression_count Elevated/Pro gerektirir — yoksa 0 olarak döner.
    """
    import os as _os
    bearer = _os.getenv("X_BEARER_TOKEN")
    url = f"https://api.x.com/2/tweets/{tweet_id}"
    query_params = {"tweet.fields": "public_metrics"}

    try:
        if bearer:
            # Bearer Token ile dene (daha güvenilir)
            resp = requests.get(
                url,
                params=query_params,
                headers={"Authorization": f"Bearer {bearer}"},
                timeout=10,
            )
        else:
            # Fallback: OAuth 1.0a (eğer Bearer yoksa)
            auth_header = _build_get_oauth_header(
                url=url,
                query_params=query_params,
                api_key=creds["api_key"],
                api_secret=creds["api_secret"],
                access_token=creds["access_token"],
                access_token_secret=creds["access_token_secret"],
            )
            resp = requests.get(
                url,
                params=query_params,
                headers={"Authorization": auth_header},
                timeout=10,
            )
        if resp.status_code == 200:
            metrics = resp.json().get("data", {}).get("public_metrics", {})
            return {
                "likes":       metrics.get("like_count", 0),
                "retweets":    metrics.get("retweet_count", 0),
                "replies":     metrics.get("reply_count", 0),
                "impressions": metrics.get("impression_count", 0),  # 0 if not elevated
            }
        if resp.status_code == 404:
            bot_logger.debug(f"[Perf] Tweet {tweet_id} not found (deleted?).")
        else:
            bot_logger.debug(f"[Perf] Metrics fetch failed [{resp.status_code}] for {tweet_id}")
    except Exception as e:
        bot_logger.debug(f"[Perf] Metrics fetch exception {tweet_id}: {e}")
    return None


def _feedback_weight_multiplier(entry: Optional[dict]) -> float:
    """
    Downweight learning from degraded root or repaired-but-weak copy.
    Conservative: does not remove signal_type buckets — only scales engagement.
    """
    if not entry or not isinstance(entry, dict):
        return 1.0
    root = entry.get("editorial_root_status") or {}
    o = root.get("overall", "ok")
    if o == "degraded":
        return 0.55
    if o == "partial":
        return 0.78
    fa = entry.get("feedback_attribution") or {}
    if fa.get("root_degraded"):
        return 0.72
    ccl = entry.get("copy_contract_log") or {}
    if ccl.get("final_status") == "repaired":
        return 0.88
    return 1.0


def _engagement_score(metrics: dict) -> float:
    """
    Bileşik etkileşim skoru — retweet en değerli (içerik amplifikasyonu),
    reply ikinci (aktif ilgi), like üçüncü (pasif onay).
    Impression opsiyonel bonus (API erişimi varsa).
    """
    return (
        metrics.get("likes", 0)       * W_LIKE
        + metrics.get("retweets", 0)  * W_RETWEET
        + metrics.get("replies", 0)   * W_REPLY
        + metrics.get("impressions", 0) * W_IMPRESSION
    )


# ══════════════════════════════════════════════════════════════════
# Ana toplama fonksiyonu
# ══════════════════════════════════════════════════════════════════

def collect_performance(
    archive_file: str | None = None,
    perf_file: str = PERF_FILE,
) -> dict:
    """
    Son FETCH_LOOKBACK_H saatteki yayınlanan tweet'lerin metriklerini çeker.
    Mevcut perf_file üzerine yazar (artımlı — eski veri korunur).

    Returns: güncel signal_weights dict'i
    """
    creds = _load_creds()
    if not creds:
        bot_logger.warning("[Perf] X credentials eksik — performance tracking devre dışı.")
        return {}

    archive_file = archive_file or cfg.ARCHIVE_FILE
    archive_data = cfg.safe_json_load(archive_file, default=[])
    if not isinstance(archive_data, list):
        return {}

    # Mevcut performance verisini yükle
    perf = cfg.safe_json_load(perf_file, default={})
    if not isinstance(perf, dict):
        perf = {}
    fetched_cache = perf.get("fetched", {})

    now = time.time()
    cutoff = now - FETCH_LOOKBACK_H * 3600
    refetch_cutoff = now - REFETCH_COOLDOWN_H * 3600

    # Son 48 saatte yayınlanan, tweet_id'si olan girdileri filtrele
    candidates = []
    for entry in archive_data:
        if entry.get("status") != "published_x":
            continue
        tweet_id = entry.get("tweet_id")
        if not tweet_id:
            continue
        try:
            ts = time.mktime(time.strptime(entry["timestamp"], "%Y-%m-%d %H:%M:%S"))
        except Exception:
            continue
        if ts < cutoff:
            continue

        # Cooldown: son REFETCH_COOLDOWN_H içinde zaten çekilmişse atla
        cached = fetched_cache.get(tweet_id, {})
        last_fetch = float(cached.get("fetched_at", 0))
        if last_fetch > refetch_cutoff:
            continue

        candidates.append((ts, tweet_id, entry.get("signal_type", "UNKNOWN")))

    # En yeniden başlayarak max MAX_TWEETS_PER_RUN tweet'i çek
    candidates.sort(reverse=True)
    fetched_count = 0

    for ts, tweet_id, signal_type in candidates[:MAX_TWEETS_PER_RUN]:
        metrics = fetch_tweet_metrics(tweet_id, creds)
        if metrics is None:
            continue
        _ent = None
        for _e in archive_data:
            if str(_e.get("tweet_id")) == str(tweet_id):
                _ent = _e
                break
        _w = _feedback_weight_multiplier(_ent)
        score = _engagement_score(metrics) * _w
        fetched_cache[tweet_id] = {
            "signal_type": signal_type,
            "score":       score,
            "metrics":     metrics,
            "published_ts": ts,
            "fetched_at":  now,
            "feedback_weight": round(_w, 4),
        }
        fetched_count += 1

    if fetched_count > 0:
        bot_logger.info(f"[Perf] Fetched metrics for {fetched_count} tweets.")

    # Tweet_id → archive entry (continuity ayrımı + kategori/market ağırlıkları)
    MIN_SAMPLES_MARKET = 2
    archive_by_tid: dict[str, dict] = {}
    for entry in archive_data:
        if entry.get("status") != "published_x":
            continue
        tid = entry.get("tweet_id")
        if tid:
            archive_by_tid[str(tid)] = entry

    # Sinyal tipi bazında ortalama — continuity yayınları NW signal_weights'tan ayrılır
    # (düşük etkileşim tüm sinyal tipini bastırmasın).
    signal_scores: dict[str, list[float]] = {}
    continuity_signal_scores: dict[str, list[float]] = {}
    insertion_signal_scores: dict[str, list[float]] = {}
    for tid, item in fetched_cache.items():
        sig = item.get("signal_type", "UNKNOWN")
        sc = float(item.get("score", 0))
        ent = archive_by_tid.get(str(tid))
        fa = (ent or {}).get("feedback_attribution") or {}
        if fa.get("continuity_feedback_flag"):
            continuity_signal_scores.setdefault(sig, []).append(sc)
            continue
        if fa.get("insertion_feedback_flag"):
            insertion_signal_scores.setdefault(sig, []).append(sc)
            continue
        signal_scores.setdefault(sig, []).append(sc)

    # Global ortalama (tüm sinyaller birlikte)
    all_scores = [s for scores in signal_scores.values() for s in scores]
    global_avg = (sum(all_scores) / len(all_scores)) if all_scores else 1.0

    # Normalize: 1.0 = global ortalama, >1.0 = ortalamanın üstü
    signal_weights = {}
    for sig, scores in signal_scores.items():
        if len(scores) < MIN_SAMPLES:
            continue  # Yeterli veri yoksa ağırlık atama (1.0 default kullanılır)
        avg = sum(scores) / len(scores)
        weight = avg / max(global_avg, 0.001)
        signal_weights[sig] = round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)

    all_cont = [s for scores in continuity_signal_scores.values() for s in scores]
    global_cont_avg = (sum(all_cont) / len(all_cont)) if all_cont else 1.0
    continuity_signal_weights: dict[str, float] = {}
    for sig, scores in continuity_signal_scores.items():
        if len(scores) < MIN_SAMPLES:
            continue
        avg = sum(scores) / len(scores)
        weight = avg / max(global_cont_avg, 0.001)
        continuity_signal_weights[sig] = round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)

    all_ins = [s for scores in insertion_signal_scores.values() for s in scores]
    global_ins_avg = (sum(all_ins) / len(all_ins)) if all_ins else 1.0
    insertion_signal_weights: dict[str, float] = {}
    for sig, scores in insertion_signal_scores.items():
        if len(scores) < MIN_SAMPLES:
            continue
        avg = sum(scores) / len(scores)
        weight = avg / max(global_ins_avg, 0.001)
        insertion_signal_weights[sig] = round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)

    category_scores: dict[str, list[float]] = {}
    market_scores: dict[str, list[float]] = {}
    framing_scores: dict[str, list[float]] = {}
    for tid, item in fetched_cache.items():
        sc = float(item.get("score", 0))
        ent = archive_by_tid.get(str(tid))
        if not ent:
            continue
        cat = (ent.get("category") or "").strip().lower()
        if cat:
            category_scores.setdefault(cat, []).append(sc)
        mid = ent.get("market_id")
        if mid:
            market_scores.setdefault(str(mid), []).append(sc)
        framing = ent.get("editorial_framing")
        if framing:
            framing_scores.setdefault(framing, []).append(sc)

    all_cat = [s for scores in category_scores.values() for s in scores]
    global_cat_avg = (sum(all_cat) / len(all_cat)) if all_cat else 1.0

    category_weights: dict[str, float] = {}
    for cat, scores in category_scores.items():
        if len(scores) < MIN_SAMPLES:
            continue
        avg = sum(scores) / len(scores)
        weight = avg / max(global_cat_avg, 0.001)
        category_weights[cat] = round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)

    all_mkt = [s for scores in market_scores.values() for s in scores]
    global_mkt_avg = (sum(all_mkt) / len(all_mkt)) if all_mkt else 1.0

    market_weights: dict[str, float] = {}
    for mid, scores in market_scores.items():
        if len(scores) < MIN_SAMPLES_MARKET:
            continue
        avg = sum(scores) / len(scores)
        weight = avg / max(global_mkt_avg, 0.001)
        market_weights[mid] = round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)

    all_frame = [s for scores in framing_scores.values() for s in scores]
    global_frame_avg = (sum(all_frame) / len(all_frame)) if all_frame else 1.0

    framing_weights: dict[str, float] = {}
    for frame, scores in framing_scores.items():
        if len(scores) < MIN_SAMPLES: # We use MIN_SAMPLES=3
            continue
        avg = sum(scores) / len(scores)
        weight = avg / max(global_frame_avg, 0.001)
        framing_weights[frame] = round(max(WEIGHT_MIN, min(WEIGHT_MAX, weight)), 3)

    perf["fetched"]        = fetched_cache
    perf["signal_weights"] = signal_weights
    perf["continuity_signal_weights"] = continuity_signal_weights
    perf["global_cont_avg"] = round(global_cont_avg, 3)
    perf["insertion_signal_weights"] = insertion_signal_weights
    perf["global_ins_avg"] = round(global_ins_avg, 3)
    perf["category_weights"] = category_weights
    perf["market_weights"] = market_weights
    perf["framing_weights"] = framing_weights
    perf["global_avg"]     = round(global_avg, 3)
    perf["global_cat_avg"]   = round(global_cat_avg, 3)
    perf["global_mkt_avg"]   = round(global_mkt_avg, 3)
    perf["sample_counts"]  = {sig: len(scores) for sig, scores in signal_scores.items()}
    perf["last_updated"]   = time.strftime("%Y-%m-%d %H:%M:%S")

    cfg.atomic_json_write(perf_file, perf)
    if signal_weights:
        bot_logger.info(f"[Perf] Signal weights updated: {signal_weights}")
    if category_weights:
        bot_logger.info(f"[Perf] Category weights updated: {category_weights}")
    if market_weights:
        bot_logger.debug(f"[Perf] Market weights updated (n={len(market_weights)})")

    return signal_weights


def get_signal_weights(perf_file: str = PERF_FILE) -> dict:
    """
    Mevcut sinyal ağırlıklarını döndürür.
    Dosya yoksa veya yeterli veri yoksa boş dict (NW scoring default 1.0 kullanır).
    """
    try:
        data = cfg.safe_json_load(perf_file, default={})
        return data.get("signal_weights", {})
    except Exception:
        return {}
