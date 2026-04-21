"""
x_engagement.py — Takip edilen hesapların tweetlerini izle, Polymarket bağlamı ekle.

Akış:
  1. config.ENGAGEMENT_ACCOUNTS (JSON veya yedek liste)
  2. Her ENGAGEMENT_EVERY_N_CYCLES döngüde bir, rotasyonla batch hesapların
     son tweet'lerini çek (GET users/:id/tweets)
  3. Eşleşme sırası: (a) tweet'teki polymarket.com/event/{slug} → market
     (b) yoksa tweet ↔ market başlığı kelime örtüşmesi ≥ min overlap
  4. Reply: referans onların metni (kısa Re: köprüsü) + veri satırı (fiyat/hacim/link);
     ana haber editöryal dili burada kullanılmaz.
  5. Günlük kota + OAuth POST reply

GET /users/:id/tweets: önce X_BEARER_TOKEN; 401/403 veya ağ hatasında OAuth 1.0a ile
yeniden dener (Pay-Per-Use / beta ortamlarında Bearer bu endpoint için reddedilebiliyor).
POST /2/tweets (reply) her zaman OAuth 1.0a.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse
from datetime import date, datetime, timezone
from typing import Any

import requests

import config as cfg
from logger_config import bot_logger
from publish_text_contract import normalize_unicode_dashes

# ─────────────────────────────────────────────────────────────────────────────
# State file
# ─────────────────────────────────────────────────────────────────────────────

ENGAGEMENT_STATE_FILE = "engagement_state.json"

# X API base
_X_BASE = "https://api.x.com/2"

# Stopwords: match sırasında görmezden gel
_STOPWORDS = frozenset(
    "a an the is are was were be been being have has had do does did "
    "will would could should may might shall can for of to in on at by "
    "from with about into through during and or but nor so yet both "
    "either neither not this that these those it its he she we they "
    "his her our their there here when where what who which how if then "
    "than while as such just also only more most some any all no up out "
    "said says per vs the s t".split()
)

# ─────────────────────────────────────────────────────────────────────────────
# OAuth 1.0a — GET request signing
# ─────────────────────────────────────────────────────────────────────────────


def _percent_encode(s: str) -> str:
    return urllib.parse.quote(str(s), safe="")


def _oauth_get_header(url: str, query_params: dict, creds: dict) -> str:
    """OAuth 1.0a Authorization header for GET requests."""
    oauth_params = {
        "oauth_consumer_key":     creds["api_key"],
        "oauth_nonce":            secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp":        str(int(time.time())),
        "oauth_token":            creds["access_token"],
        "oauth_version":          "1.0",
    }
    # Signature base string includes BOTH oauth params AND query params
    all_params = {**oauth_params, **query_params}
    sorted_params = sorted(
        (_percent_encode(k), _percent_encode(str(v)))
        for k, v in all_params.items()
    )
    param_string = "&".join(f"{k}={v}" for k, v in sorted_params)
    base_string = "&".join([
        _percent_encode("GET"),
        _percent_encode(url),
        _percent_encode(param_string),
    ])
    signing_key = f"{_percent_encode(creds['api_secret'])}&{_percent_encode(creds['access_token_secret'])}"
    signature = base64.b64encode(
        hmac.new(
            signing_key.encode(),
            base_string.encode(),
            hashlib.sha1,
        ).digest()
    ).decode()
    oauth_params["oauth_signature"] = signature
    header_parts = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"'
        for k, v in sorted(oauth_params.items())
    )
    return f"OAuth {header_parts}"


def _x_get(endpoint: str, params: dict, creds: dict) -> dict | None:
    """Authenticated GET request to X API v2 — OAuth 1.0a (Bearer Token 401 fallback)."""
    url = f"{_X_BASE}/{endpoint.lstrip('/')}"
    auth = _oauth_get_header(url, params, creds)
    try:
        resp = requests.get(
            url,
            params=params,
            headers={"Authorization": auth},
            timeout=15,
        )
        if resp.status_code == 200:
            return resp.json()
        bot_logger.warning(
            "[Engagement] GET %s → HTTP %d: %s",
            endpoint, resp.status_code, resp.text[:200],
        )
        return None
    except Exception as e:
        bot_logger.warning("[Engagement] GET %s hata: %s", endpoint, e)
        return None


def _bearer_get(endpoint: str, params: dict) -> dict | None:
    """Bearer ile GET; 401/403 veya istisnada OAuth 1.0a ile tekrar dener."""
    bearer = os.getenv("X_BEARER_TOKEN")
    url = f"{_X_BASE}/{endpoint.lstrip('/')}"

    # 1. Önce Bearer Token ile dene
    if bearer:
        try:
            resp = requests.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {bearer}"},
                timeout=15,
            )
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code not in (401, 403):
                bot_logger.warning(
                    "[Engagement] Bearer GET %s → HTTP %d: %s",
                    endpoint, resp.status_code, resp.text[:200],
                )
                return None
            bot_logger.debug(
                "[Engagement] Bearer %d → OAuth 1.0a fallback: %s",
                resp.status_code,
                endpoint,
            )
        except Exception as e:
            bot_logger.warning(
                "[Engagement] Bearer GET %s hata (OAuth denenecek): %s", endpoint, e
            )

    # 2. OAuth 1.0a (Bearer yok / 401 / 403 / ağ hatası)
    creds = _load_creds()
    if not creds:
        bot_logger.warning("[Engagement] Credentials eksik — GET atlandı: %s", endpoint)
        return None
    return _x_get(endpoint, params, creds)


# ─────────────────────────────────────────────────────────────────────────────
# State helpers
# ─────────────────────────────────────────────────────────────────────────────


def _load_state() -> dict:
    try:
        with open(ENGAGEMENT_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    import tempfile
    tmp = ENGAGEMENT_STATE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ENGAGEMENT_STATE_FILE)
    except Exception as e:
        bot_logger.warning("[Engagement] State kayıt hatası: %s", e)


# ─────────────────────────────────────────────────────────────────────────────
# Credentials
# ─────────────────────────────────────────────────────────────────────────────


def _load_creds() -> dict | None:
    keys = {
        "api_key":              os.getenv("X_API_KEY"),
        "api_secret":           os.getenv("X_API_SECRET"),
        "access_token":         os.getenv("X_ACCESS_TOKEN"),
        "access_token_secret":  os.getenv("X_ACCESS_TOKEN_SECRET"),
    }
    if any(not v for v in keys.values()):
        bot_logger.warning("[Engagement] X credentials eksik — devre dışı.")
        return None
    return keys


# ─────────────────────────────────────────────────────────────────────────────
# X API calls
# ─────────────────────────────────────────────────────────────────────────────


def get_bot_user_id(creds: dict, state: dict) -> str | None:
    """GET /2/users/me — bot hesabının user ID'sini döndürür (günlük cache)."""
    cached = state.get("bot_user_id")
    cached_at = state.get("bot_user_id_fetched_at", 0)
    if cached and (time.time() - cached_at) < 86400:
        return cached

    data = _x_get("users/me", {"user.fields": "id,name,username"}, creds)
    if data and "data" in data:
        uid = data["data"]["id"]
        state["bot_user_id"] = uid
        state["bot_user_id_fetched_at"] = time.time()
        bot_logger.info("[Engagement] Bot user ID: %s (@%s)", uid, data["data"].get("username"))
        return uid
    return None


def get_following_list(user_id: str, creds: dict, state: dict) -> list[dict]:
    """
    GET /2/users/:id/following — 24h cache.
    Eğer API erişimi yoksa (Free tier) config.ENGAGEMENT_ACCOUNTS listesine düşer.
    """
    cached_at = state.get("following_fetched_at", 0)
    cached_list = state.get("following_list", [])

    # 24h cache
    if cached_list and (time.time() - cached_at) < 86400:
        return cached_list

    params = {
        "max_results": 1000,
        "user.fields": "id,name,username",
    }
    data = _x_get(f"users/{user_id}/following", params, creds)
    if data and "data" in data:
        following = [
            {"id": u["id"], "username": u["username"], "name": u["name"]}
            for u in data["data"]
        ]
        state["following_list"] = following
        state["following_fetched_at"] = time.time()
        _save_state(state)
        bot_logger.info("[Engagement] Following listesi çekildi: %d hesap", len(following))
        return following

    # Fallback: config'den manuel liste
    fallback = getattr(cfg, "ENGAGEMENT_ACCOUNTS", [])
    if fallback:
        bot_logger.info(
            "[Engagement] /following API erişimi yok → config.ENGAGEMENT_ACCOUNTS (%d hesap)",
            len(fallback),
        )
    return fallback


def get_recent_tweets(user_id: str, since_id: str | None, creds: dict) -> list[dict]:
    """
    GET /2/users/:id/tweets (_bearer_get: Bearer sonra OAuth).
    since_id ile zaten görülenler atlanır. creds şu an kullanılmıyor; imza uyumu için bırakıldı.
    """
    _mr = int(getattr(cfg, "ENGAGEMENT_FETCH_MAX_TWEETS", 12))
    _mr = max(5, min(_mr, 100))
    params: dict[str, Any] = {
        "max_results": _mr,
        "tweet.fields": "id,text,created_at,author_id",
        "exclude": "retweets,replies",  # sadece orijinal tweetler
    }
    if since_id:
        params["since_id"] = since_id

    data = _bearer_get(f"users/{user_id}/tweets", params)
    if data and "data" in data:
        return data["data"]
    return []


# ─────────────────────────────────────────────────────────────────────────────
# URL + keyword matching (referans: onların tweet'i)
# ─────────────────────────────────────────────────────────────────────────────


def _slug_from_polymarket_event_url(url: str) -> str | None:
    m = re.search(r"polymarket\.com/event/([^/?\s#]+)", url, re.I)
    return m.group(1).strip().lower() if m else None


def _event_slugs_for_market(m: dict) -> set[str]:
    out: set[str] = set()
    rd = m.get("raw_data") if isinstance(m.get("raw_data"), dict) else {}
    for key in ("slug",):
        v = str(m.get(key) or rd.get(key) or "").strip().lower()
        if v:
            out.add(v)
    for ukey in ("url", "market_url"):
        raw = str(m.get(ukey) or "").strip()
        if raw:
            sl = _slug_from_polymarket_event_url(raw)
            if sl:
                out.add(sl)
    return out


def _slugs_in_tweet_text(tweet_text: str) -> list[str]:
    return re.findall(r"polymarket\.com/event/([^/?\s#]+)", tweet_text or "", re.I)


def find_market_by_polymarket_url(tweet_text: str, markets: list[dict]) -> dict | None:
    """Tweet'teki polymarket.com/event/{slug} ile doğrudan market eşlemesi."""
    want = [s.strip().lower() for s in _slugs_in_tweet_text(tweet_text)]
    if not want:
        return None
    want_set = set(want)
    for m in markets:
        ms = _event_slugs_for_market(m)
        if ms & want_set:
            return m
    return None


def _tweet_anchor_snippet(tweet_text: str) -> str | None:
    """
    Onların tweet'inden tek satır köprü (ana haber metni değil).
    URL'ler atılır; kısaltılır.
    """
    if not getattr(cfg, "ENGAGEMENT_TWEET_ANCHOR_ENABLED", True):
        return None
    max_c = int(getattr(cfg, "ENGAGEMENT_TWEET_ANCHOR_MAX_CHARS", 90))
    max_c = max(40, min(max_c, 200))
    t = tweet_text or ""
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) < 12:
        return None
    if len(t) > max_c:
        t = t[: max_c - 1].rsplit(" ", 1)[0] + "…"
    return t if len(t) >= 12 else None


def _extract_keywords(text: str) -> set[str]:
    """Metinden anlamlı anahtar kelimeler çıkar."""
    words = re.findall(r"[a-zA-Z]{3,}", text.lower())
    return {w for w in words if w not in _STOPWORDS}


def find_matching_market(tweet_text: str, markets: list[dict]) -> dict | None:
    """
    Önce tweet içi Polymarket event URL'si; yoksa kelime örtüşmesi.
    En yüksek overlap skoruna sahip marketi döndürür.
    """
    url_hit = find_market_by_polymarket_url(tweet_text, markets)
    if url_hit:
        return url_hit

    min_overlap = getattr(cfg, "ENGAGEMENT_MIN_KEYWORD_OVERLAP", 2)
    tweet_kw = _extract_keywords(tweet_text)
    if not tweet_kw:
        return None

    best_market = None
    best_score = 0

    for m in markets:
        title = str(m.get("market") or m.get("title") or "")
        if not title:
            continue
        market_kw = _extract_keywords(title)
        overlap = len(tweet_kw & market_kw)
        if overlap > best_score and overlap >= min_overlap:
            best_score = overlap
            best_market = m

    return best_market


# ─────────────────────────────────────────────────────────────────────────────
# Reply text builder — Groq önce, template fallback
# ─────────────────────────────────────────────────────────────────────────────

# Groq reply için system prompt — katı kural seti
_REPLY_SYSTEM_PROMPT = """You write short replies on X (Twitter) for a Polymarket data feed account.

═══ FEED IDENTITY & AUDIENCE ═══
This account publishes real-time prediction market intelligence. Audience: traders, political analysts,
finance/crypto followers, sports bettors. Voice: sharp, data-first, no fluff. Same account that tweets
breaking market signals — reply must feel like the same voice, not a different product.

RULES (non-negotiable):
- Exactly 1-2 sentences. No more.
- Max 220 characters total (excluding the link appended separately).
- Use ONLY the numbers provided in the prompt. Never invent percentages, volumes, or facts.
- Natural English — casual, intelligent, no corporate/bot voice.
- No hashtags. No emojis. No "prediction markets" phrase (say "markets" instead).
- No "Still live." / "Line's not dead." / "Re:" prefixes. No filler openers ("Interesting", "Great point").
- Must end with a period, exclamation mark, or question mark.
- Never start with "I" or "The prediction market".
- Never mention "Polymarket" by name in the reply text.
- Do not repeat what the original tweet already said.
- Add something: a number, a contrast, a timing note, or a brief market observation.
"""

# Hallucination tespit kalıpları
_HALLUCINATION_PATTERNS = re.compile(
    r"\b(analysts?\s+(say|predict|expect|note)|experts?\s+(say|predict|warn)|"
    r"according\s+to\s+(reports?|sources?|analysts?)|"
    r"sources?\s+(say|claim|report|indicate)|"
    r"reportedly|unconfirmed|it\s+is\s+believed|"
    r"many\s+(believe|think|expect)|widely\s+expected)\b",
    re.I,
)

# Template fallback havuzu — Groq başarısız olursa
_REPLY_TEMPLATES = [
    # change + volume
    lambda pct, chpp, vol, title: (
        f"Markets moved {chpp:+.0f}pp here — now at {pct}%. {vol} in 24h."
        if chpp and abs(chpp) >= 2 and vol else None
    ),
    # sadece volume büyükse
    lambda pct, chpp, vol, title: (
        f"{pct}% and {vol} in 24h — not a quiet market."
        if vol and pct not in (0, 50, 100) else None
    ),
    # eşik yakını
    lambda pct, chpp, vol, title: (
        f"Right at the line — {pct}% here. Could go either way."
        if 45 <= pct <= 55 else None
    ),
    # yüksek olasılık
    lambda pct, chpp, vol, title: (
        f"Markets pricing this at {pct}%{(f', {vol} in 24h') if vol else ''}."
        if pct >= 65 or pct <= 35 else None
    ),
    # universal fallback
    lambda pct, chpp, vol, title: f"Markets at {pct}%{(f', {vol} in 24h') if vol else ''}.",
]


def _vol_short(v: float) -> str:
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"${int(round(v / 1000))}k"
    if v > 0:
        return f"${int(round(v))}"
    return ""


def _change_pp(market: dict) -> float | None:
    ch = market.get("change")
    if ch is None:
        ch = market.get("raw_change")
    if ch is None:
        return None
    try:
        c = float(ch)
    except (TypeError, ValueError):
        return None
    if abs(c) <= 1.0:
        return c * 100.0
    return c


def _reply_quality_ok(text: str, pct: int, vol_str: str, chpp: float | None) -> bool:
    """
    Reply kalite kapısı:
    1. Uzunluk: 10-220 karakter
    2. Tam cümle: noktalama ile bitiyor
    3. Hallucination: yasak kalıp yok
    4. Sayı tutarlılığı: % varsa prompt'taki değerle eşleşmeli
    5. Tekrar: "Re:" ile başlamıyor
    """
    t = (text or "").strip()
    if not t or len(t) < 10 or len(t) > 220:
        return False
    if t[-1] not in (".", "!", "?"):
        return False
    if _HALLUCINATION_PATTERNS.search(t):
        bot_logger.debug("[EngReply] Hallucination pattern: %s", t[:80])
        return False
    if t.lower().startswith("re:"):
        return False
    # % içeriyorsa yanlış sayı var mı?
    pct_mentions = re.findall(r"(\d+)%", t)
    if pct_mentions:
        found_pcts = {int(p) for p in pct_mentions}
        # ±1pp tolerans (yuvarlama)
        if not any(abs(p - pct) <= 1 for p in found_pcts):
            bot_logger.debug(
                "[EngReply] Pct mismatch: found=%s expected=%d in '%s'",
                found_pcts, pct, t[:80],
            )
            return False
    return True


def _build_reply_template(pct: int, chpp: float | None, vol_str: str, title: str) -> str:
    """Groq başarısız/kalite kapısını geçemezse deterministik fallback."""
    for fn in _REPLY_TEMPLATES:
        try:
            result = fn(pct, chpp, vol_str, title)
            if result:
                return result.strip()
        except Exception:
            continue
    return f"Markets at {pct}%."


def _generate_reply_with_groq(
    tweet_text: str,
    market: dict,
    pct: int,
    chpp: float | None,
    vol_str: str,
    *,
    signal_type: str = "",
    market_title: str = "",
    news_context: str = "",
) -> str | None:
    """
    Groq ile doğal dil reply üret.
    Başarısız veya kalite kapısını geçemezse None döner (caller template'e düşer).

    Args:
        signal_type: Market sinyal tipi (WHALE_ALERT, MARKET_SHOCK vb.) — tone direktifi için.
        market_title: Opsiyonel override başlık (quote cycle'dan geçebilir).
        news_context: Opsiyonel haber bağlamı (quote cycle enrichment).
    """
    groq_key = os.getenv("GROQ_API_KEY")
    if not groq_key:
        return None

    title = market_title or str(market.get("market") or "").strip()
    # Kısa market ismi — soru kalıbını temizle
    short_title = re.sub(r"^(Will|Does|Is|Can|Did|Has)\s+", "", title, flags=re.I)
    short_title = short_title.rstrip("?").strip()[:80]

    # Prompt'a sadece doğrulanmış veriler
    data_block = f"Market: {short_title}\nCurrent probability: {pct}%"
    if vol_str:
        data_block += f"\n24h volume: {vol_str}"
    if chpp and abs(chpp) >= 1:
        direction = "up" if chpp > 0 else "down"
        data_block += f"\nRecent move: {direction} {abs(chpp):.0f}pp"
    if news_context:
        data_block += f"\nContext: {news_context[:120]}"

    # F3 — Sinyal tipi tone direktifi
    _SIGNAL_TONE_MAP = {
        "WHALE_ALERT":    "This is a major money movement. Emphasize the significance and urgency.",
        "MARKET_SHOCK":   "This is a sharp market move. Emphasize the speed and magnitude.",
        "THRESHOLD_CROSS": "Price just crossed a key threshold. Note the significance of the level.",
        "VOLUME_SURGE":   "Unusual volume spike. Emphasize heightened interest.",
        "MOMENTUM_SHIFT": "Sustained directional move. Emphasize the trend.",
    }
    tone_directive = _SIGNAL_TONE_MAP.get(signal_type.upper(), "")

    # Tweet metnini kısalt — sadece anlamlı kısmı ver
    tweet_clean = re.sub(r"https?://\S+", "", tweet_text).strip()[:200]

    tone_line = f"\nTONE: {tone_directive}" if tone_directive else ""
    user_prompt = (
        f"Original tweet: \"{tweet_clean}\"\n\n"
        f"DATA (use only these numbers):\n{data_block}\n\n"
        f"Write a 1-2 sentence reply that adds value with this data. "
        f"Do not repeat what the tweet already said.{tone_line}"
    )

    if groq_key.startswith("xai-"):
        url = "https://api.x.ai/v1/chat/completions"
        model = "grok-4-fast-non-reasoning"
    else:
        url = "https://api.groq.com/openai/v1/chat/completions"
        model = "llama-3.3-70b-versatile"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _REPLY_SYSTEM_PROMPT},
            {"role": "user",   "content": user_prompt},
        ],
        "temperature": 0.5,
        "max_tokens": 80,
    }
    headers = {
        "Authorization": f"Bearer {groq_key}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=20)
        if resp.status_code == 429:
            bot_logger.debug("[EngReply] Groq 429 — template'e düşülüyor.")
            return None
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"].strip()
        # Tırnak içinde gelirse temizle
        text = text.strip('"').strip("'").strip()
        if _reply_quality_ok(text, pct, vol_str, chpp):
            return text
        bot_logger.debug("[EngReply] Groq kalite kapısını geçemedi: %s", text[:100])
        return None
    except Exception as e:
        bot_logger.debug("[EngReply] Groq hatası: %s", e)
        return None


def build_engagement_reply(
    tweet: dict,
    market: dict,
    username: str = "",
    signal_type: str = "",
) -> str | None:
    """
    Reply üretim zinciri: Groq → template fallback → Polymarket linki ekle.

    Groq: doğal dil, tweet bağlamına özgü, anti-hallucination kaplı.
    Template: Groq başarısız/kalite kapısını geçemezse deterministik fallback.
    Her iki yol da _reply_quality_ok()'dan geçer.

    F3: signal_type geçilirse Groq prompt'una tone direktifi eklenir.
    """
    raw_text = str(tweet.get("text") or "")

    from x_bot import resolve_market_source_url
    _, mkt_url = resolve_market_source_url(market, None)

    title  = str(market.get("market") or "this").strip()
    curr_p = float(market.get("curr_price") or 0.5)
    pct    = int(round(curr_p * 100))
    vol    = float(market.get("volume24h") or 0)
    vol_str = _vol_short(vol)
    chpp   = _change_pp(market)
    # F3: sinyal tipi market dict'ten veya dışarıdan gelir
    sig = signal_type or str(market.get("type") or market.get("signal_type") or "")

    # ── 1. Groq ─────────────────────────────────────────────────────
    body = _generate_reply_with_groq(
        raw_text, market, pct, chpp, vol_str, signal_type=sig
    )

    # ── 2. Template fallback ────────────────────────────────────────
    if not body:
        body = _build_reply_template(pct, chpp, vol_str, title)

    if not body:
        return None

    body = normalize_unicode_dashes(body)

    # ── 3. Link ekle ────────────────────────────────────────────────
    if mkt_url:
        return f"{body}\n\n{mkt_url}"
    return body


# ─────────────────────────────────────────────────────────────────────────────
# Daily quota & dedup
# ─────────────────────────────────────────────────────────────────────────────


def _can_reply_today(state: dict) -> bool:
    max_daily = getattr(cfg, "ENGAGEMENT_MAX_DAILY_REPLIES", 15)
    today = str(date.today())
    count = state.get(f"daily_replies:{today}", 0)
    return count < max_daily


def _record_reply(
    state: dict,
    tweet_id: str,
    reply_id: str | None = None,
    market_title: str = "",
    username: str = "",
) -> None:
    """F1 — reply kaydı + performans log (reply_performance_log)."""
    today = str(date.today())
    key = f"daily_replies:{today}"
    state[key] = state.get(key, 0) + 1
    replied = state.get("replied_tweet_ids", [])
    replied.append(tweet_id)
    state["replied_tweet_ids"] = replied[-500:]  # son 500 ID koru

    # F1 — performans izleme için zaman damgalı log
    perf_log = state.get("reply_performance_log", [])
    perf_log.append({
        "ts":           time.time(),
        "tweet_id":    str(tweet_id),
        "reply_id":    str(reply_id) if reply_id else None,
        "market":      market_title[:80] if market_title else "",
        "username":    username[:40] if username else "",
        "likes":       None,   # performance_tracker güncelleyebilir
        "retweets":    None,
    })
    state["reply_performance_log"] = perf_log[-200:]  # son 200 reply


def _already_replied(state: dict, tweet_id: str) -> bool:
    if tweet_id in state.get("replied_tweet_ids", []):
        return True
    try:
        from x_publish_risk import is_parent_tweet_pending_reply

        if is_parent_tweet_pending_reply(tweet_id):
            return True
    except Exception:
        pass
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Post reply via X API
# ─────────────────────────────────────────────────────────────────────────────


def _post_reply_to_tweet_meta(
    tweet_id: str, reply_text: str, creds: dict
) -> tuple[str | None, int | None]:
    """Same as _post_reply_to_tweet but returns (reply_id, http_status_on_failure)."""
    import base64 as _b64
    import hashlib as _hl
    import hmac as _hmac

    reply_text = normalize_unicode_dashes(reply_text)
    url = f"{_X_BASE}/tweets"
    body = {
        "text": reply_text[:4000],
        "reply": {"in_reply_to_tweet_id": str(tweet_id)},
    }
    oauth_params = {
        "oauth_consumer_key":     creds["api_key"],
        "oauth_nonce":            secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp":        str(int(time.time())),
        "oauth_token":            creds["access_token"],
        "oauth_version":          "1.0",
    }
    sorted_params = sorted(
        (_percent_encode(k), _percent_encode(str(v)))
        for k, v in oauth_params.items()
    )
    param_string = "&".join(f"{k}={v}" for k, v in sorted_params)
    base_string = "&".join([
        _percent_encode("POST"),
        _percent_encode(url),
        _percent_encode(param_string),
    ])
    signing_key = f"{_percent_encode(creds['api_secret'])}&{_percent_encode(creds['access_token_secret'])}"
    signature = _b64.b64encode(
        _hmac.new(signing_key.encode(), base_string.encode(), _hl.sha1).digest()
    ).decode()
    oauth_params["oauth_signature"] = signature
    header_parts = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"'
        for k, v in sorted(oauth_params.items())
    )
    auth_header = f"OAuth {header_parts}"
    try:
        resp = requests.post(
            url,
            json=body,
            headers={
                "Authorization": auth_header,
                "Content-Type": "application/json",
            },
            timeout=15,
        )
        if resp.status_code in (200, 201):
            reply_id = resp.json().get("data", {}).get("id")
            bot_logger.info(
                "[Engagement] Reply yayınlandı → tweet:%s reply:%s", tweet_id, reply_id
            )
            return (str(reply_id) if reply_id else None, resp.status_code)
        bot_logger.warning(
            "[Engagement] Reply HTTP %d: %s", resp.status_code, resp.text[:200]
        )
        return (None, resp.status_code)
    except Exception as e:
        bot_logger.warning("[Engagement] Reply hata: %s", e)
        return (None, None)


def _post_reply_to_tweet(tweet_id: str, reply_text: str, creds: dict) -> str | None:
    """POST /2/tweets — in_reply_to_tweet_id ile reply atar."""
    rid, _ = _post_reply_to_tweet_meta(tweet_id, reply_text, creds)
    return rid


# ─────────────────────────────────────────────────────────────────────────────
# Dry-run (test — reply yok, state yazılmaz)
# ─────────────────────────────────────────────────────────────────────────────


def dry_run_engagement_cycle(
    active_markets: list[dict],
    *,
    max_accounts: int | None = None,
    ignore_since_id: bool = True,
) -> dict[str, Any]:
    """
    Reply GÖNDERMEZ; engagement_state.json güncellenmez; günlük kota okunmaz.

    X API ile hesapların son tweetlerini çeker, market eşleşmesi ve üretilecek
    reply metnini raporlar. Üretimdeki `build_engagement_reply` ile aynı mantık.

    Args:
        active_markets: Ana döngüdeki gibi event listesi (fetch_polymarket_intelligence çıktısı).
        max_accounts: Kaç hesap taransın (varsayılan: ENGAGEMENT_BATCH_SIZE).
        ignore_since_id: True ise son N tweet (since_id yok); False ise state'teki since_id ile
            (üretimle aynı pencere — state dosyası sadece okunur).
    """
    out: dict[str, Any] = {
        "ok": False,
        "creds_ok": False,
        "accounts_configured": 0,
        "accounts_scanned": 0,
        "markets_supplied": len(active_markets or []),
        "tweets_fetched": 0,
        "would_reply": [],
        "no_match_samples": [],
        "errors": [],
    }

    creds = _load_creds()
    if not creds:
        out["errors"].append("X OAuth eksik: api_key.env içinde X_API_KEY/SECRET/ACCESS_*")
        return out
    out["creds_ok"] = True

    following = getattr(cfg, "ENGAGEMENT_ACCOUNTS", [])
    out["accounts_configured"] = len(following)
    if not following:
        out["errors"].append("ENGAGEMENT_ACCOUNTS boş (JSON veya config yedek liste)")
        return out

    lim = max_accounts if max_accounts is not None else int(
        getattr(cfg, "ENGAGEMENT_BATCH_SIZE", 8)
    )
    lim = max(1, min(lim, len(following)))
    batch = following[:lim]
    out["accounts_scanned"] = len(batch)

    state = _load_state()

    for account in batch:
        uid = account.get("id") or account.get("user_id")
        username = str(account.get("username") or "?")
        if not uid:
            out["errors"].append(f"Hesapta user id yok: {account!r}")
            continue

        since_id: str | None = None
        if not ignore_since_id:
            sid = state.get(f"since_id:{uid}")
            since_id = str(sid) if sid else None

        try:
            tweets = get_recent_tweets(str(uid), since_id, creds)
        except Exception as e:
            out["errors"].append(f"@{username} GET tweets: {e}")
            continue

        out["tweets_fetched"] += len(tweets)

        for tweet in tweets:
            tweet["_username"] = username
            tid = str(tweet.get("id") or "")
            text = str(tweet.get("text") or "")
            match = find_matching_market(text, active_markets)
            if not match:
                if len(out["no_match_samples"]) < 15:
                    out["no_match_samples"].append(
                        {
                            "username": username,
                            "tweet_id": tid,
                            "text_preview": text[:140],
                        }
                    )
                continue

            reply_text = build_engagement_reply(tweet, match, username=username)
            if reply_text:
                reply_text = normalize_unicode_dashes(reply_text)
            out["would_reply"].append(
                {
                    "username": username,
                    "tweet_id": tid,
                    "tweet_preview": text[:240],
                    "market": (match.get("market") or "")[:120],
                    "reply_preview": (reply_text or "")[:800],
                    "additive": "polymarket.com" in (text or "").lower(),
                }
            )

    out["ok"] = True
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Main engagement cycle
# ─────────────────────────────────────────────────────────────────────────────


def _reply_data_gate(market: dict) -> bool:
    """
    K1 — Reply data gate: Reply atmak için market'in anlamlı veri taşıması şart.
    Koşullardan biri yeterlir:
      a) vol24h >= ENGAGEMENT_REPLY_MIN_VOL ($50k)
      b) abs(change) >= ENGAGEMENT_REPLY_MIN_CHANGE_PP (3pp)
      c) Fiyat eşik yakını: 45–55% aralığında (belirsizlik + ilgi)
    Hiçbiri sağlanmazsa like at, reply atma.
    """
    vol   = float(market.get("volume24h") or 0)
    chpp  = _change_pp(market)
    curr  = float(market.get("curr_price") or 0.5)
    pct   = int(round(curr * 100))

    min_vol    = float(getattr(cfg, "ENGAGEMENT_REPLY_MIN_VOL", 50_000))
    min_change = float(getattr(cfg, "ENGAGEMENT_REPLY_MIN_CHANGE_PP", 3.0))

    if vol >= min_vol:
        return True
    if chpp is not None and abs(chpp) >= min_change:
        return True
    if 45 <= pct <= 55:
        return True
    return False


def _count_engagement_actions_last_hour(state: dict) -> int:
    """
    K4 — Saatlik kombine aksiyon sayısı (reply + like + follow).
    engagement_state.json'daki zaman damgalı loglardan hesaplanır.
    """
    cutoff = time.time() - 3600
    count = 0
    for log_key in ("action_log",):
        for entry in state.get(log_key, []):
            if float(entry.get("ts", 0)) >= cutoff:
                count += 1
    return count


def _record_action(state: dict, action_type: str, detail: str = "") -> None:
    """K4 — Aksiyon loguna yaz (reply/like/follow için ortak)."""
    log = state.get("action_log", [])
    log.append({"ts": time.time(), "type": action_type, "detail": detail[:60]})
    state["action_log"] = log[-500:]  # son 500 aksiyon


def _market_published_recently(market: dict, lookback_hours: float = 2.0) -> bool:
    """
    Conflict 2 — Aynı market ana tweet olarak son X saatte yayınlandıysa
    engagement reply'ı atla (çift kapsama önlemi).
    news_archive.json'dan market_id veya başlık eşleşmesi ile kontrol eder.
    """
    mid = str(market.get("id") or market.get("market_id") or "")
    title_kw = _extract_keywords(str(market.get("market") or ""))
    if not mid and not title_kw:
        return False

    archive_path = getattr(cfg, "ARCHIVE_FILE", "news_archive.json")
    try:
        data = cfg.safe_json_load(archive_path, default=[])
    except Exception:
        return False
    if not isinstance(data, list):
        return False

    cutoff = time.time() - lookback_hours * 3600
    for entry in reversed(data[-50:]):  # son 50 entry yeterli
        if "published" not in (entry.get("status") or ""):
            continue
        try:
            ts = time.mktime(time.strptime(entry["timestamp"], "%Y-%m-%d %H:%M:%S"))
        except Exception:
            continue
        if ts < cutoff:
            break  # arşiv yeniden eskiye gidiyor, daha eski entries
        # market_id eşleşmesi
        if mid and str(entry.get("market_id") or "") == mid:
            return True
        # başlık kelime örtüşmesi (≥3 ortak kelime)
        entry_kw = _extract_keywords(entry.get("text") or "")
        if len(title_kw & entry_kw) >= 3:
            return True
    return False


def run_engagement_cycle(active_markets: list[dict]) -> dict:
    """
    Reply engagement döngüsü — K1/K2/K3/K4 + Conflict 2 fixleriyle.

    K1: Data gate — vol/$50k veya 3pp+ hareket veya eşik yakını olmadan reply yok.
    K2: Çift aksiyon — like_since_id ile örtüşen tweetlere reply atılmadan önce
        like_already kontrolü yapılır; zaten like'lanmışsa reply öncelik kazanır
        ama ek like atılmaz.
    K3: Hesap başı reply cap — bir döngüde aynı hesaba max 1 reply.
    K4: Saatlik kombine limit — reply+like+follow toplamı MAX_ACTIONS_PER_HOUR'u geçemez.
    Conflict 2: Aynı market son 2 saatte ana tweet olarak yayınlandıysa reply atılmaz.
    """
    result = {"checked": 0, "replied": 0, "skipped": 0, "queued": 0}

    if not getattr(cfg, "ENGAGEMENT_ENABLED", False):
        return result

    creds = _load_creds()
    if not creds:
        return result

    state = _load_state()

    following = getattr(cfg, "ENGAGEMENT_ACCOUNTS", [])
    if not following:
        return result

    # K4: Saatlik kombine limit kontrolü
    max_hourly = int(getattr(cfg, "ENGAGEMENT_MAX_ACTIONS_PER_HOUR", 20))
    if _count_engagement_actions_last_hour(state) >= max_hourly:
        bot_logger.info("[Engagement] Saatlik kombine limit (%d). Reply döngüsü atlandı.", max_hourly)
        _save_state(state)
        return result

    batch_size = getattr(cfg, "ENGAGEMENT_BATCH_SIZE", 8)
    ptr = state.get("following_ptr", 0) % len(following)
    batch = following[ptr : ptr + batch_size]
    if len(batch) < batch_size:
        batch += following[: batch_size - len(batch)]
    state["following_ptr"] = (ptr + batch_size) % len(following)

    if not _can_reply_today(state):
        bot_logger.info("[Engagement] Günlük reply kotası doldu.")
        _save_state(state)
        return result

    for account in batch:
        uid = account.get("id") or account.get("user_id")
        username = account.get("username", "?")
        if not uid:
            continue

        # K3: Hesap başı cycle içi reply sayacı
        account_replies_this_cycle = 0
        max_per_account = int(getattr(cfg, "ENGAGEMENT_MAX_REPLIES_PER_ACCOUNT_PER_CYCLE", 1))

        since_id = state.get(f"since_id:{uid}")
        tweets = get_recent_tweets(str(uid), since_id, creds)
        result["checked"] += len(tweets)

        if tweets:
            newest_id = max(tweets, key=lambda t: t["id"])["id"]
            state[f"since_id:{uid}"] = newest_id

        for tweet in tweets:
            tid = str(tweet.get("id", ""))
            text = tweet.get("text", "")

            # K3: Bu hesap için döngü içi limit
            if account_replies_this_cycle >= max_per_account:
                result["skipped"] += 1
                continue

            if _already_replied(state, tid):
                result["skipped"] += 1
                continue

            match = find_matching_market(text, active_markets)
            if not match:
                result["skipped"] += 1
                continue

            # K1: Data gate — anlamlı veri yoksa like'a bırak, reply atma
            if not _reply_data_gate(match):
                bot_logger.debug(
                    "[Engagement] K1 DataGate red: @%s '%s' (vol=%.0f)",
                    username, (match.get("market") or "")[:40],
                    float(match.get("volume24h") or 0),
                )
                result["skipped"] += 1
                continue

            # Conflict 2: Aynı market son 2 saatte ana tweet yayınlandıysa atla
            if _market_published_recently(match, lookback_hours=2.0):
                bot_logger.debug(
                    "[Engagement] C2 DoublePost red: @%s market='%s'",
                    username, (match.get("market") or "")[:40],
                )
                result["skipped"] += 1
                continue

            # K4: Saatlik limit tekrar kontrol (loop içinde de tükeniyor)
            if _count_engagement_actions_last_hour(state) >= max_hourly:
                _save_state(state)
                return result

            if not _can_reply_today(state):
                _save_state(state)
                return result

            reply_text = build_engagement_reply(tweet, match, username=username)
            if not reply_text:
                continue

            if getattr(cfg, "X_PUBLISH_RISK_ENABLED", True):
                try:
                    from x_publish_risk import enqueue_reply, derive_cluster_id

                    cid = derive_cluster_id(match)
                    aur = str(tweet.get("author_id") or uid)
                    qid = enqueue_reply(
                        reply_text=reply_text,
                        parent_tweet_id=tid,
                        target_author_id=aur,
                        topic_cluster_id=cid,
                        source="engagement",
                    )
                    if qid:
                        account_replies_this_cycle += 1
                        result["queued"] = result.get("queued", 0) + 1
                        bot_logger.info(
                            "[Engagement] Reply queued queue_id=%s @%s: '%s…' (market: %s)",
                            qid,
                            username,
                            reply_text[:60],
                            (match.get("market") or "")[:40],
                        )
                        time.sleep(1)
                        continue
                except Exception as _enq_e:
                    bot_logger.warning("[Engagement] enqueue_reply failed: %s", _enq_e)
                    result["skipped"] += 1
                    continue

            rid = _post_reply_to_tweet(tid, reply_text, creds)
            if rid:
                _record_reply(
                    state, tid,
                    reply_id=rid,
                    market_title=str(match.get("market") or ""),
                    username=username,
                )
                _record_action(state, "reply", f"@{username}")
                account_replies_this_cycle += 1
                result["replied"] += 1
                bot_logger.info(
                    "[Engagement] Reply → @%s: '%s…' (market: %s)",
                    username, reply_text[:60], (match.get("market") or "")[:40],
                )
            else:
                result["skipped"] += 1

            time.sleep(3)

    _save_state(state)

    if result["replied"] > 0 or result.get("queued", 0) > 0 or result["checked"] > 0:
        bot_logger.info(
            "[Engagement] Reply döngüsü: checked=%d replied=%d queued=%d skipped=%d",
            result["checked"],
            result["replied"],
            result.get("queued", 0),
            result["skipped"],
        )

    # F4 — Telegram'a engagement raporu gönder (reply veya kuyruğa alınan varsa)
    if result["replied"] > 0 or result.get("queued", 0) > 0:
        try:
            from telegram_bot import post_engagement_report
            post_engagement_report(cycle_result=result)
        except Exception as _tg_exc:
            bot_logger.debug("[Engagement] Telegram rapor hatası: %s", _tg_exc)

    return result


# ─────────────────────────────────────────────────────────────────────────────
# Shared OAuth POST helper (like + follow için ortak imzalama)
# ─────────────────────────────────────────────────────────────────────────────


def _oauth_post_json(url: str, body: dict, creds: dict) -> requests.Response | None:
    """OAuth 1.0a ile JSON POST. JSON body OAuth imzasına dahil edilmez (RFC uyumu)."""
    oauth_params = {
        "oauth_consumer_key":     creds["api_key"],
        "oauth_nonce":            secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp":        str(int(time.time())),
        "oauth_token":            creds["access_token"],
        "oauth_version":          "1.0",
    }
    sorted_params = sorted(
        (_percent_encode(k), _percent_encode(str(v)))
        for k, v in oauth_params.items()
    )
    param_string = "&".join(f"{k}={v}" for k, v in sorted_params)
    base_string = "&".join([
        _percent_encode("POST"),
        _percent_encode(url),
        _percent_encode(param_string),
    ])
    signing_key = (
        f"{_percent_encode(creds['api_secret'])}"
        f"&{_percent_encode(creds['access_token_secret'])}"
    )
    signature = base64.b64encode(
        hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1).digest()
    ).decode()
    oauth_params["oauth_signature"] = signature
    header_parts = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"'
        for k, v in sorted(oauth_params.items())
    )
    auth_header = f"OAuth {header_parts}"
    try:
        return requests.post(
            url,
            json=body,
            headers={"Authorization": auth_header, "Content-Type": "application/json"},
            timeout=15,
        )
    except Exception as e:
        bot_logger.warning("[Engagement] POST hata (%s): %s", url, e)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# LIKE engine
# ─────────────────────────────────────────────────────────────────────────────

# Tweet beğenmek için aranacak prediction market anahtar kelimeleri
_LIKE_KEYWORDS: frozenset[str] = frozenset(
    "polymarket prediction market odds chance probability "
    "bet betting trader traders alpha signal pnl "
    "election trump bitcoin crypto ceasefire fed powell "
    "ukraine russia geopolitics nuclear sanctions "
    "soccer football tennis nba nfl fight ufc".split()
)


# F2 — Negatif sentiment: bu kelimeleri içeren tweetlere like atılmaz
# Dikkat: yalnızca kontekste bağımsız negatif sinyaller — geniş kelimeler dahil edilmez
_LIKE_NEGATIVE_PATTERNS = re.compile(
    r"\b(hate|hates|hated|rigged|scam|scammer|scammed|fake|fraud|corrupt|manipulation|"
    r"sucks|pathetic|garbage|trash|worthless|disgusting|unfair|"
    r"lying|lied|liar|cheating|cheater|manipulated|manipulating)\b",
    re.I,
)


def _tweet_is_likeable(text: str, active_markets: list[dict]) -> bool:
    """
    Like için uygunluk: Polymarket URL, market eşleşmesi veya genel PM anahtar kelimeleri.
    Reply'dan daha geniş eşik (1 kelime overlap yeterli).

    F2: Negatif sentiment içeren tweetlere like atılmaz.
    Like = onay sinyali — negatif içeriği onaylamak hesap imajına zarar verir.
    """
    t = (text or "")
    tl = t.lower()

    # F2: Negatif sentiment gate — önce kontrol et, erken çık
    if _LIKE_NEGATIVE_PATTERNS.search(t):
        return False

    # 1. Doğrudan Polymarket URL → her zaman (negatif değilse)
    if "polymarket.com" in tl:
        return True
    # 2. Aktif market eşleşmesi (1 kelime)
    kw_tweet = _extract_keywords(text)
    for m in active_markets:
        title = str(m.get("market") or m.get("title") or "")
        if not title:
            continue
        kw_market = _extract_keywords(title)
        if len(kw_tweet & kw_market) >= 1:
            return True
    # 3. PM anahtar kelimeleri (en az 2 eşleşme)
    if len(kw_tweet & _LIKE_KEYWORDS) >= 2:
        return True
    return False


def _can_like_today(state: dict) -> bool:
    max_daily = int(getattr(cfg, "ENGAGEMENT_MAX_DAILY_LIKES", 50))
    return state.get(f"daily_likes:{date.today()}", 0) < max_daily


def _record_like(state: dict, tweet_id: str) -> None:
    key = f"daily_likes:{date.today()}"
    state[key] = state.get(key, 0) + 1
    liked = state.get("liked_tweet_ids", [])
    liked.append(str(tweet_id))
    state["liked_tweet_ids"] = liked[-2000:]  # son 2000


def _already_liked(state: dict, tweet_id: str) -> bool:
    return str(tweet_id) in state.get("liked_tweet_ids", [])


def _post_like(tweet_id: str, bot_user_id: str, creds: dict) -> bool:
    """POST /2/users/:bot_id/likes"""
    url = f"{_X_BASE}/users/{bot_user_id}/likes"
    resp = _oauth_post_json(url, {"tweet_id": str(tweet_id)}, creds)
    if resp is None:
        return False
    if resp.status_code in (200, 201):
        return True
    # 403 = zaten beğenilmiş veya uygun değil — state'e kaydet, tekrar deneme
    if resp.status_code == 403:
        bot_logger.debug("[Engagement] Like 403 (already liked?): %s", tweet_id)
        return True
    bot_logger.warning("[Engagement] Like HTTP %d: %s", resp.status_code, resp.text[:120])
    return False


def run_like_cycle(active_markets: list[dict]) -> dict:
    """
    Takip edilen hesapların son tweetlerini tarar, uygun olanları beğenir.

    - Reply'dan daha sık çalışır (ENGAGEMENT_LIKE_EVERY_N_CYCLES).
    - Daha geniş eşik: Polymarket URL / 1 kelime overlap / 2 PM keyword.
    - Günlük kota: ENGAGEMENT_MAX_DAILY_LIKES (varsayılan 50).
    """
    result = {"checked": 0, "liked": 0, "skipped": 0}

    if not getattr(cfg, "ENGAGEMENT_ENABLED", False):
        return result

    creds = _load_creds()
    if not creds:
        return result

    state = _load_state()

    # Bot user ID (like endpoint için gerekli)
    bot_uid = get_bot_user_id(creds, state)
    if not bot_uid:
        bot_logger.warning("[Engagement] Bot user ID alınamadı — like döngüsü atlandı.")
        _save_state(state)
        return result

    following = getattr(cfg, "ENGAGEMENT_ACCOUNTS", [])
    if not following:
        return result

    if not _can_like_today(state):
        bot_logger.info(
            "[Engagement] Like günlük kota doldu (%d). Atlıyor.",
            getattr(cfg, "ENGAGEMENT_MAX_DAILY_LIKES", 50),
        )
        _save_state(state)
        return result

    # K4: Saatlik kombine limit
    max_hourly = int(getattr(cfg, "ENGAGEMENT_MAX_ACTIONS_PER_HOUR", 20))
    if _count_engagement_actions_last_hour(state) >= max_hourly:
        bot_logger.info("[Engagement] Saatlik kombine limit (%d). Like döngüsü atlandı.", max_hourly)
        _save_state(state)
        return result

    # Reply'dan daha büyük batch (like daha az maliyetli)
    batch_size = int(getattr(cfg, "ENGAGEMENT_LIKE_BATCH_SIZE", 12))
    ptr = state.get("like_ptr", 0) % len(following)
    batch = following[ptr : ptr + batch_size]
    if len(batch) < batch_size:
        batch += following[: batch_size - len(batch)]
    state["like_ptr"] = (ptr + batch_size) % len(following)

    for account in batch:
        uid = account.get("id") or account.get("user_id")
        username = account.get("username", "?")
        if not uid:
            continue

        # K2: Like döngüsü reply since_id ile aynı cursor kullanır (çift aksiyon önlemi)
        # Aynı tweet hem like hem reply almaz — reply cycle'ında önce like kontrolü yapılır.
        since_id = state.get(f"like_since_id:{uid}") or state.get(f"since_id:{uid}")
        tweets = get_recent_tweets(str(uid), since_id, creds)
        result["checked"] += len(tweets)

        if tweets:
            newest_id = max(tweets, key=lambda t: t["id"])["id"]
            state[f"like_since_id:{uid}"] = newest_id

        for tweet in tweets:
            if not _can_like_today(state):
                _save_state(state)
                return result

            # K4: Loop içinde de saatlik kontrol
            if _count_engagement_actions_last_hour(state) >= max_hourly:
                _save_state(state)
                return result

            tid = str(tweet.get("id", ""))
            text = str(tweet.get("text", ""))

            if _already_liked(state, tid):
                result["skipped"] += 1
                continue

            # K2: Bu tweet reply cycle'ında zaten reply aldıysa like atma
            if _already_replied(state, tid):
                result["skipped"] += 1
                continue

            if not _tweet_is_likeable(text, active_markets):
                result["skipped"] += 1
                continue

            ok = _post_like(tid, bot_uid, creds)
            if ok:
                _record_like(state, tid)
                _record_action(state, "like", f"@{username}")
                result["liked"] += 1
                bot_logger.info(
                    "[Engagement] Like: @%s → '%s…'",
                    username, text[:60],
                )
            else:
                result["skipped"] += 1

            time.sleep(1)  # Like rate: 1s

    _save_state(state)

    if result["liked"] > 0:
        bot_logger.info(
            "[Engagement] Like döngüsü: checked=%d liked=%d skipped=%d",
            result["checked"], result["liked"], result["skipped"],
        )
    return result


# ─────────────────────────────────────────────────────────────────────────────
# FOLLOW engine
# ─────────────────────────────────────────────────────────────────────────────

def _can_follow_today(state: dict) -> bool:
    max_daily = int(getattr(cfg, "ENGAGEMENT_MAX_DAILY_FOLLOWS", 20))
    return state.get(f"daily_follows:{date.today()}", 0) < max_daily


def _record_follow(state: dict, user_id: str, username: str) -> None:
    key = f"daily_follows:{date.today()}"
    state[key] = state.get(key, 0) + 1
    followed = state.get("followed_user_ids", [])
    followed.append(str(user_id))
    state["followed_user_ids"] = followed[-5000:]
    # İzlenebilirlik için username log
    flog = state.get("followed_log", [])
    flog.append({"id": str(user_id), "username": username, "at": str(datetime.now(timezone.utc))[:19]})
    state["followed_log"] = flog[-500:]


def _already_followed(state: dict, user_id: str) -> bool:
    return str(user_id) in state.get("followed_user_ids", [])


def _post_follow(target_user_id: str, bot_user_id: str, creds: dict) -> bool:
    """POST /2/users/:bot_id/following"""
    url = f"{_X_BASE}/users/{bot_user_id}/following"
    resp = _oauth_post_json(url, {"target_user_id": str(target_user_id)}, creds)
    if resp is None:
        return False
    if resp.status_code in (200, 201):
        data = resp.json().get("data", {})
        # already_following=True → zaten takip ediyoruz; state'e kaydet
        if data.get("following") or data.get("already_following"):
            return True
        return True
    # 403 = zaten takip ediliyor veya karşılıklı blok
    if resp.status_code == 403:
        bot_logger.debug("[Engagement] Follow 403 (already following?): %s", target_user_id)
        return True
    bot_logger.warning("[Engagement] Follow HTTP %d: %s", resp.status_code, resp.text[:120])
    return False


def run_follow_cycle() -> dict:
    """
    Curated hesap listesinden henüz takip edilmemiş olanları takip eder.

    Kaynak: config.ENGAGEMENT_ACCOUNTS (engagement_from_following_verified.json —
    PolymarketTrade'in takip ettikleri + 7 yedek resmi hesap).

    - Günlük kota: ENGAGEMENT_MAX_DAILY_FOLLOWS (varsayılan 20).
    - Her çalışmada ENGAGEMENT_FOLLOW_BATCH_SIZE kadar hesap.
    - Spam koruması: hesap başına takip sonrası 5s bekleme.
    """
    result = {"checked": 0, "followed": 0, "already_followed": 0, "skipped": 0}

    if not getattr(cfg, "ENGAGEMENT_ENABLED", False):
        return result

    creds = _load_creds()
    if not creds:
        return result

    state = _load_state()

    bot_uid = get_bot_user_id(creds, state)
    if not bot_uid:
        bot_logger.warning("[Engagement] Bot user ID alınamadı — follow döngüsü atlandı.")
        _save_state(state)
        return result

    following = getattr(cfg, "ENGAGEMENT_ACCOUNTS", [])
    if not following:
        return result

    if not _can_follow_today(state):
        bot_logger.info(
            "[Engagement] Follow günlük kota doldu (%d). Atlıyor.",
            getattr(cfg, "ENGAGEMENT_MAX_DAILY_FOLLOWS", 20),
        )
        _save_state(state)
        return result

    # K4: Saatlik kombine limit
    max_hourly = int(getattr(cfg, "ENGAGEMENT_MAX_ACTIONS_PER_HOUR", 20))
    if _count_engagement_actions_last_hour(state) >= max_hourly:
        bot_logger.info("[Engagement] Saatlik kombine limit (%d). Follow döngüsü atlandı.", max_hourly)
        _save_state(state)
        return result

    batch_size = int(getattr(cfg, "ENGAGEMENT_FOLLOW_BATCH_SIZE", 5))

    # Henüz takip edilmemeyen hesapları bul
    candidates = [
        acc for acc in following
        if acc.get("id") and not _already_followed(state, str(acc["id"]))
    ]
    result["already_followed"] = len(following) - len(candidates)

    # Pointer ile rotasyon (aynı hesapları defalarca denemesin)
    ptr = state.get("follow_ptr", 0) % max(len(candidates), 1)
    batch = candidates[ptr : ptr + batch_size]
    state["follow_ptr"] = (ptr + batch_size) % max(len(candidates), 1)

    for account in batch:
        if not _can_follow_today(state):
            break

        uid = str(account.get("id") or "")
        username = account.get("username", "?")
        result["checked"] += 1

        ok = _post_follow(uid, bot_uid, creds)
        if ok:
            _record_follow(state, uid, username)
            _record_action(state, "follow", f"@{username}")
            result["followed"] += 1
            bot_logger.info("[Engagement] Follow: @%s (%s)", username, uid)
        else:
            result["skipped"] += 1

        time.sleep(5)  # Follow rate: 5s — agresif takip görünmemek için

    _save_state(state)

    if result["followed"] > 0 or result["checked"] > 0:
        bot_logger.info(
            "[Engagement] Follow döngüsü: checked=%d followed=%d kota_kalan=%d",
            result["checked"],
            result["followed"],
            max(0, int(getattr(cfg, "ENGAGEMENT_MAX_DAILY_FOLLOWS", 20))
                - state.get(f"daily_follows:{date.today()}", 0)),
        )
    return result


# ---------------------------------------------------------------------------
# Grp-B: Mention, Quote, Followback, Time-of-Day helpers
# ---------------------------------------------------------------------------

def _engagement_is_active_period() -> bool:
    """Returns False during global_night (02-06 UTC) — ağır aksiyonlar uyku saatinde çalışmaz."""
    try:
        from editorial_engine import get_time_bracket
        return get_time_bracket() != "global_night"
    except Exception:
        return True


def _engagement_allows_heavy_actions() -> bool:
    """Reply + quote tweet sadece aktif periyotta (non global_night) çalışır."""
    return _engagement_is_active_period()


# ---------------------------------------------------------------------------
# Mention Cycle (Ö1)
# ---------------------------------------------------------------------------

def _get_bot_user_id(creds: dict) -> str | None:
    """
    GET /2/users/me — bot'un kendi user_id'sini döndürür.
    OAuth 1.0a ile dener; Bearer token yoksa da çalışır.
    BUG FIX: önceki versiyon yalnızca Bearer'a bağımlıydı (OAuth fallback yoktu).
    """
    # Önce OAuth 1.0a — daha güvenilir (Free tier'da Bearer /me için reddedebilir)
    data = _x_get("users/me", {"user.fields": "id,username"}, creds)
    if data and "data" in data:
        uid = str(data["data"].get("id", ""))
        if uid:
            return uid
    # Fallback: Bearer token
    bearer = os.getenv("X_BEARER_TOKEN")
    if bearer:
        try:
            r = requests.get(
                f"{_X_BASE}/users/me",
                params={"user.fields": "id,username"},
                headers={"Authorization": f"Bearer {bearer}"},
                timeout=10,
            )
            if r.status_code == 200:
                return str(r.json().get("data", {}).get("id", ""))
        except Exception:
            pass
    return None


# BUG-2 FIX: quote ve followback cycle'ları _get_my_user_id adını arıyor
_get_my_user_id = _get_bot_user_id


def _post_reply(reply_text: str, tweet_id: str, creds: dict) -> bool:
    """
    BUG-1 FIX: mention cycle _post_reply(text, id, creds) imzasıyla çağırıyor.
    _post_reply_to_tweet'i doğru sırayla yönlendirir.
    """
    rid = _post_reply_to_tweet(str(tweet_id), reply_text, creds)
    return bool(rid)


def _fetch_mentions(bot_uid: str, since_id: str | None, creds: dict) -> list[dict]:
    """
    GET /2/users/:id/mentions — bot'a yönelen son mention'ları çeker.
    BUG-3 FIX: önceki sürümde duplicate headers= kwarg vardı → TypeError.
    """
    params: dict = {
        "max_results": int(getattr(cfg, "ENGAGEMENT_MENTION_MAX_RESULTS", 20)),
        "tweet.fields": "author_id,text,created_at",
    }
    if since_id:
        params["since_id"] = since_id
    data = _bearer_get(f"users/{bot_uid}/mentions", params)
    if data and "data" in data:
        return data["data"] or []
    return []


def run_mention_cycle(active_markets: list | None = None) -> dict:
    """
    Ö1 — Mention monitoring feedback loop.
    Bot'a gelen mention'ları like'lar, followback kuyruğuna ekler.
    Market eşleşmesi varsa engagement reply de gönderir.
    """
    result: dict = {
        "checked": 0, "liked": 0, "queued_followback": 0,
        "replied": 0, "skipped": 0,
    }

    try:
        creds = _load_creds()
    except Exception as exc:
        bot_logger.warning("[MentionCycle] Creds yüklenemedi: %s", exc)
        return result

    if not _engagement_allows_heavy_actions():
        bot_logger.debug("[MentionCycle] global_night — skip")
        return result

    state = _load_state()
    bot_uid = _get_bot_user_id(creds)
    if not bot_uid:
        bot_logger.warning("[MentionCycle] bot_uid alınamadı — skip")
        return result

    since_id = state.get("mention_since_id")
    mentions = _fetch_mentions(bot_uid, since_id, creds)
    if not mentions:
        return result

    markets = active_markets or []
    newest_id: str | None = None

    for tw in mentions:
        result["checked"] += 1
        tw_id  = str(tw.get("id") or "")
        author = str(tw.get("author_id") or "")
        text   = tw.get("text", "")

        if not tw_id:
            continue

        # Track newest id for pagination
        if newest_id is None or int(tw_id) > int(newest_id):
            newest_id = tw_id

        # Like the mention
        liked = _post_like(tw_id, bot_uid, creds)
        if liked:
            result["liked"] += 1

        # Queue for followback
        if author and author not in state.get("followback_queue", []):
            state.setdefault("followback_queue", []).append(author)
            result["queued_followback"] += 1

        # Optional reply if market match
        if not _engagement_allows_heavy_actions():
            continue
        matched = find_matching_market(text, markets)
        if not matched:
            continue
        if not _reply_data_gate(matched):
            continue
        if _market_published_recently(matched):
            continue

        reply_text = build_engagement_reply(tw, matched, username="mention")
        if not reply_text:
            continue

        # K4 hourly quota check
        if _count_engagement_actions_last_hour(state) >= int(
            getattr(cfg, "ENGAGEMENT_MAX_ACTIONS_PER_HOUR", 20)
        ):
            result["skipped"] += 1
            continue

        ok = _post_reply(reply_text, tw_id, creds)
        if ok:
            _record_action(state, "reply", f"mention:{tw_id}")
            result["replied"] += 1
            bot_logger.info("[MentionCycle] Reply → mention %s", tw_id)

        time.sleep(3)

    if newest_id:
        state["mention_since_id"] = newest_id

    _save_state(state)
    bot_logger.info(
        "[MentionCycle] checked=%d liked=%d followback_q=%d replied=%d",
        result["checked"], result["liked"],
        result["queued_followback"], result["replied"],
    )
    return result


# ---------------------------------------------------------------------------
# Quote Cycle (Ö2)
# ---------------------------------------------------------------------------

def _quote_is_worthwhile(market: dict) -> bool:
    """
    Quote tweet eşiği — sadece yüksek değerli sinyaller quote edilir.
    vol >= $200k VEYA abs(change) >= 7pp.
    """
    vol    = float(market.get("volume24h") or market.get("volume") or 0)
    change = abs(float(market.get("raw_change") or market.get("change") or 0))
    return vol >= 200_000 or change >= 0.07


def _post_quote_tweet(quote_tweet_id: str, text: str, creds: dict) -> bool:
    """POST /2/tweets with quote_tweet_id field."""
    try:
        return bool(_oauth_post_json(
            "https://api.x.com/2/tweets",
            {"text": text, "quote_tweet_id": quote_tweet_id},
            creds,
        ))
    except Exception as exc:
        bot_logger.warning("[QuoteTweet] Post hatası: %s", exc)
        return False


def _build_quote_text(tweet: dict, market: dict) -> str:
    """Groq → template fallback ile quote tweet metni üretir."""
    pct_raw = float(market.get("curr_price") or 0.5)
    pct     = int(round(pct_raw * 100))
    vol_raw = float(market.get("volume24h") or market.get("volume") or 0)
    change  = float(market.get("raw_change") or market.get("change") or 0)

    vol_str  = f"${vol_raw/1_000:.0f}k" if vol_raw >= 1000 else f"${vol_raw:.0f}"
    chpp     = round(change * 100, 1)
    pct_disp = round(pct_raw * 100, 1)

    # Try Groq — BUG-4 fix: doğru signature ile çağır
    anchor = _tweet_anchor_snippet(tweet.get("text", "")) or tweet.get("text", "")
    # Geçici market dict'i (Groq wrapper bu formatta bekliyor)
    _mkt_proxy = dict(market)
    groq_text = _generate_reply_with_groq(
        anchor, _mkt_proxy, int(round(pct * 100)), chpp, vol_str,
        signal_type="",
        market_title=market.get("market", ""),
        news_context=market.get("news_context", ""),
    )
    if groq_text and _reply_quality_ok(groq_text, int(round(pct * 100)), vol_str, chpp):
        return groq_text

    # Template fallback
    direction = "up" if change > 0 else "down"
    return (
        f"Market is at {pct_disp}% ({direction} {abs(chpp):.1f}pp) "
        f"with {vol_str} 24h volume."
    )



def run_quote_cycle(active_markets: list | None = None) -> dict:
    """
    Ö2 — Quote tweet cycle.
    Yüksek değerli tweet'leri (vol≥200k veya 7pp+) quote eder.
    Günlük kota: ENGAGEMENT_MAX_DAILY_QUOTES (default 3).
    """
    result: dict = {"checked": 0, "quoted": 0, "skipped": 0}

    try:
        creds = _load_creds()
    except Exception as exc:
        bot_logger.warning("[QuoteCycle] Creds yüklenemedi: %s", exc)
        return result

    if not _engagement_allows_heavy_actions():
        bot_logger.debug("[QuoteCycle] global_night — skip")
        return result

    state  = _load_state()
    markets = active_markets or []
    batch_size = int(getattr(cfg, "ENGAGEMENT_QUOTE_BATCH_SIZE", 6))
    max_daily  = int(getattr(cfg, "ENGAGEMENT_MAX_DAILY_QUOTES", 3))
    today_key  = f"daily_quotes:{date.today()}"

    if state.get(today_key, 0) >= max_daily:
        bot_logger.debug("[QuoteCycle] Günlük kota doldu (%d)", max_daily)
        return result

    accounts = getattr(cfg, "ENGAGEMENT_ACCOUNTS", [])
    if not accounts:
        return result

    # Pick a rotating subset to check
    ptr   = state.get("quote_ptr", 0) % max(len(accounts), 1)
    batch = accounts[ptr : ptr + batch_size]
    state["quote_ptr"] = (ptr + batch_size) % max(len(accounts), 1)

    bot_uid = _get_my_user_id(creds)

    for account in batch:
        uid      = str(account.get("id") or "")
        username = account.get("username", "?")
        if not uid:
            continue

        since_id_key = f"quote_since:{uid}"
        since_id     = state.get(since_id_key)
        tweets = get_recent_tweets(uid, since_id, creds)
        if not tweets:
            continue

        if tweets:
            state[since_id_key] = str(tweets[0]["id"])

        for tw in tweets:
            result["checked"] += 1
            tw_id = str(tw.get("id") or "")
            text  = tw.get("text", "")

            matched = find_matching_market(text, markets)
            if not matched:
                result["skipped"] += 1
                continue
            if not _quote_is_worthwhile(matched):
                result["skipped"] += 1
                continue
            if _market_published_recently(matched):
                result["skipped"] += 1
                continue

            # K4 hourly check
            if _count_engagement_actions_last_hour(state) >= int(
                getattr(cfg, "ENGAGEMENT_MAX_ACTIONS_PER_HOUR", 20)
            ):
                result["skipped"] += 1
                break

            if state.get(today_key, 0) >= max_daily:
                break

            quote_text = _build_quote_text(tw, matched)
            if not quote_text:
                continue

            ok = _post_quote_tweet(tw_id, quote_text, creds)
            if ok:
                state[today_key] = state.get(today_key, 0) + 1
                _record_action(state, "quote", f"@{username}:{tw_id}")
                result["quoted"] += 1
                bot_logger.info(
                    "[QuoteCycle] Quote @%s tweet=%s market=%s",
                    username, tw_id, matched.get("market", "")[:50],
                )
            else:
                result["skipped"] += 1

            time.sleep(5)

    _save_state(state)
    bot_logger.info(
        "[QuoteCycle] checked=%d quoted=%d skipped=%d",
        result["checked"], result["quoted"], result["skipped"],
    )
    return result


# ---------------------------------------------------------------------------
# Followback Cycle (Ö3)
# ---------------------------------------------------------------------------

def _post_follow(user_id: str, bot_uid: str, creds: dict) -> bool:
    """POST /2/users/:id/following — follows user_id from bot account."""
    try:
        return bool(_oauth_post_json(
            f"https://api.x.com/2/users/{bot_uid}/following",
            {"target_user_id": user_id},
            creds,
        ))
    except Exception as exc:
        bot_logger.warning("[Follow] POST hatası uid=%s: %s", user_id, exc)
        return False


def run_followback_cycle() -> dict:
    """
    Ö3 — Followback queue işlemcisi.
    mention_cycle'ın doldurduğu followback_queue'yu tüketir.
    Günlük follow kotası ENGAGEMENT_MAX_DAILY_FOLLOWS'u aşmaz.
    """
    result: dict = {"processed": 0, "followed": 0, "skipped": 0}

    try:
        creds = _load_creds()
    except Exception as exc:
        bot_logger.warning("[FollowbackCycle] Creds yüklenemedi: %s", exc)
        return result

    state   = _load_state()
    queue   = state.get("followback_queue", [])
    if not queue:
        return result

    bot_uid = _get_my_user_id(creds)
    if not bot_uid:
        bot_logger.warning("[FollowbackCycle] bot_uid alınamadı — skip")
        return result

    max_batch = 5  # Sabit küçük batch — followback döngüsü agresif olmamalı

    for user_id in queue[:max_batch]:
        result["processed"] += 1
        uid = str(user_id)

        if _already_followed(state, uid):
            result["skipped"] += 1
            continue

        if not _can_follow_today(state):
            bot_logger.debug("[FollowbackCycle] Günlük follow kotası doldu")
            break

        ok = _post_follow(uid, bot_uid, creds)
        if ok:
            _record_follow(state, uid, uid)  # username bilinmiyor, uid kullanılır
            _record_action(state, "follow", f"followback:{uid}")
            result["followed"] += 1
            bot_logger.info("[FollowbackCycle] Followback: uid=%s", uid)
        else:
            result["skipped"] += 1

        time.sleep(5)

    # Processed entries'i kuyruktan çıkar
    state["followback_queue"] = queue[result["processed"]:]
    _save_state(state)

    bot_logger.info(
        "[FollowbackCycle] processed=%d followed=%d skipped=%d queue_remaining=%d",
        result["processed"], result["followed"],
        result["skipped"], len(state["followback_queue"]),
    )
    return result
