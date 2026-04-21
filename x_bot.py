from __future__ import annotations
"""
x_bot.py — X (Twitter) Direct API v2 Integration
──────────────────────────────────────────────────
OAuth 1.0a User Context ile POST /2/tweets endpoint'ini kullanır.

Link→Reply stratejisi:
  Ana tweet: sadece haber metni (URL yok — algoritma cezasından kaçınmak için)
  Reply tweet: Polymarket kaynak URL'si (ana tweet'e yanıt olarak)

Gerekli env değişkenleri (api_key.env):
  X_API_KEY            — Consumer Key (API Key)
  X_API_SECRET         — Consumer Secret (API Secret)
  X_ACCESS_TOKEN       — Access Token
  X_ACCESS_TOKEN_SECRET — Access Token Secret

Dış bağımlılık: Yalnızca `requests` (mevcut requirements.txt'te).
OAuth 1.0a imzalaması Python stdlib (hmac, hashlib, base64) ile yapılır.
"""

import os
import re
import time
import hmac
import hashlib
import base64
import secrets
import urllib.parse
import requests
from dotenv import load_dotenv
from logger_config import bot_logger
import config as cfg
from publish_debug_visibility import log_publish_debug
from publish_text_contract import normalize_unicode_dashes

load_dotenv(dotenv_path="api_key.env")

# ── X API v2 endpoint ──────────────────────────────────────────────
_X_API_URL = "https://api.x.com/2/tweets"
_X_MAX_CHARS = cfg.TWEET_MAX_CHARS


# ══════════════════════════════════════════════════════════════════
# OAuth 1.0a — stdlib implementasyonu (tweepy/requests-oauthlib yok)
# ══════════════════════════════════════════════════════════════════

def _percent_encode(s: str) -> str:
    """RFC 3986 uyumlu percent encoding."""
    return urllib.parse.quote(str(s), safe="")


def _build_oauth_header(
    method: str,
    url: str,
    body_params: dict,
    api_key: str,
    api_secret: str,
    access_token: str,
    access_token_secret: str,
) -> str:
    """
    OAuth 1.0a Authorization header üretir.

    Adımlar:
      1. OAuth parametrelerini oluştur (nonce, timestamp, vs.)
      2. Tüm parametreleri sırala ve birleştir → base string
      3. HMAC-SHA1 ile imzala
      4. Authorization header'ı formatla
    """
    # 1. OAuth temel parametreleri
    oauth_params = {
        "oauth_consumer_key":     api_key,
        "oauth_nonce":            secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp":        str(int(time.time())),
        "oauth_token":            access_token,
        "oauth_version":          "1.0",
    }

    # 2. İmza base string: yöntem + URL + tüm parametreler (sıralı)
    all_params = {**oauth_params, **body_params}
    sorted_params = sorted(
        (_percent_encode(k), _percent_encode(v))
        for k, v in all_params.items()
    )
    param_string = "&".join(f"{k}={v}" for k, v in sorted_params)

    base_string = "&".join([
        _percent_encode(method.upper()),
        _percent_encode(url),
        _percent_encode(param_string),
    ])

    # 3. İmzalama anahtarı = consumer_secret & access_token_secret
    signing_key = f"{_percent_encode(api_secret)}&{_percent_encode(access_token_secret)}"
    signature = base64.b64encode(
        hmac.new(
            signing_key.encode("utf-8"),
            base_string.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("utf-8")

    oauth_params["oauth_signature"] = signature

    # 4. Authorization header
    header_parts = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"'
        for k, v in sorted(oauth_params.items())
    )
    return f"OAuth {header_parts}"


# ══════════════════════════════════════════════════════════════════
# URL & metin yardımcıları
# ══════════════════════════════════════════════════════════════════

def _strip_url(text: str) -> tuple[str, str]:
    """ai_rewriter'ın eklediği trailing URL'yi ayırır."""
    match = re.search(r"\n\n(https?://\S+)\s*$", text)
    if match:
        return text[:match.start()].strip(), match.group(1).strip()
    return text.strip(), ""


def _build_tweet(text: str) -> str:
    """
    Gövde + Polymarket URL'sini X karakter limitine sığdırır.
    URL t.co üzerinden ~23 karakter sayılır; 25 karakter payı bırakılır.
    """
    body, url = _strip_url(text)
    if url:
        max_body = _X_MAX_CHARS - 25   # URL overhead
        if len(body) > max_body:
            body = body[:max_body - 3] + "..."
        return f"{body}\n\n{url}"
    if len(body) > _X_MAX_CHARS:
        body = body[:_X_MAX_CHARS - 3] + "..."
    return body


def _build_body_only(text: str) -> str:
    """
    Sadece haber metnini döndürür, URL olmadan.
    Link→Reply stratejisi için ana tweet body'si.
    """
    body, _ = _strip_url(text)
    if len(body) > _X_MAX_CHARS:
        body = body[:_X_MAX_CHARS - 3] + "..."
    return body


def extract_url(text: str) -> str:
    """
    Haber metnindeki Polymarket URL'sini döndürür.
    Bulunamazsa boş string döner.
    Public wrapper — main.py tarafından kullanılır.
    """
    _, url = _strip_url(text)
    return url


def resolve_market_source_url(event: dict | None, news_cast: str | None) -> tuple[str, str]:
    """
    Thread contract: resolve Polymarket market URL for reply assembly.
    Returns (url, source_tag). Empty url if nothing resolvable.
    Order: news_cast extract → event.url → event.market_url → slug/id reconstruction.
    """
    ev = event or {}
    nc = news_cast or ""
    u, _ = _strip_url(nc)
    if u and u.startswith("http"):
        return u, "news_cast_extract"
    for key in ("url", "market_url"):
        raw = (ev.get(key) or "").strip()
        if raw.startswith("http"):
            return raw, f"event_{key}"
    rd = ev.get("raw_data") if isinstance(ev.get("raw_data"), dict) else {}
    slug = (ev.get("slug") or rd.get("slug") or "").strip()
    if slug and re.match(r"^[\w\-]+$", slug, re.I):
        return f"https://polymarket.com/event/{slug}", "polymarket_event_slug"
    eid = str(ev.get("id") or rd.get("id") or "").strip()
    if eid and re.match(r"^[\w\-]+$", eid):
        return f"https://polymarket.com/event/{eid}", "polymarket_event_id"
    return "", "unresolved"


# ══════════════════════════════════════════════════════════════════
# Kimlik bilgisi yükleyici
# ══════════════════════════════════════════════════════════════════

def _load_credentials() -> dict | None:
    """
    api_key.env'den X API kimlik bilgilerini yükler.
    Eksik alan varsa None döner ve uyarı loglar.
    """
    keys = {
        "api_key":              os.getenv("X_API_KEY"),
        "api_secret":           os.getenv("X_API_SECRET"),
        "access_token":         os.getenv("X_ACCESS_TOKEN"),
        "access_token_secret":  os.getenv("X_ACCESS_TOKEN_SECRET"),
    }
    missing = [k for k, v in keys.items() if not v]
    if missing:
        bot_logger.warning(f"[X] Eksik credential: {missing}. Direkt API devre dışı.")
        return None
    return keys


# ══════════════════════════════════════════════════════════════════
# Ana yayın fonksiyonu
# ══════════════════════════════════════════════════════════════════

def post_x_with_status(text: str, context: dict = None) -> tuple["str | bool", int | None]:
    """
    post_x ile aynı; ek olarak (sonuç, http_status_code) döner.
    Başarıda (tweet_id, 200 veya 201); hatada (False, kod veya None).
    """
    if not text:
        return False, None

    body_text = normalize_unicode_dashes(_build_body_only(text))  # URL'siz ana tweet; — yok
    creds = _load_credentials()
    _ctx = context or {}
    _eid = str(
        _ctx.get("event_id")
        or _ctx.get("id")
        or (_ctx.get("raw_data") or {}).get("id")
        or ""
    )

    # ── Direkt X API v2 ──────────────────────────────────────────
    if creds:
        try:
            auth_header = _build_oauth_header(
                method="POST",
                url=_X_API_URL,
                body_params={},           # JSON body OAuth imzasına dahil edilmez
                api_key=creds["api_key"],
                api_secret=creds["api_secret"],
                access_token=creds["access_token"],
                access_token_secret=creds["access_token_secret"],
            )

            resp = requests.post(
                _X_API_URL,
                json={"text": body_text},
                headers={
                    "Authorization": auth_header,
                    "Content-Type":  "application/json",
                },
                timeout=20,
            )

            _rl_rem = resp.headers.get("x-rate-limit-remaining")
            _rl_reset = resp.headers.get("x-rate-limit-reset")
            _body_l = (resp.text or "")[:500]
            _dup_hint = False
            if resp.status_code == 403 and "duplicate" in _body_l.lower():
                _dup_hint = True

            if resp.status_code in (200, 201):
                tweet_id = resp.json().get("data", {}).get("id", "")
                e_type   = (context or {}).get("type", "?")
                market   = (context or {}).get("market", "")[:50]
                bot_logger.info(
                    f"[X] Tweet yayınlandı. ID: {tweet_id} | [{e_type}] {market}"
                )
                log_publish_debug(
                    {
                        "stage": "publish_api_result",
                        "event_id": _eid or None,
                        "success": True,
                        "status_code": resp.status_code,
                        "error_message": None,
                        "rate_limit_remaining": _rl_rem,
                        "rate_limit_reset": _rl_reset,
                        "duplicate_detection": _dup_hint,
                        "tweet_id": str(tweet_id) if tweet_id else None,
                    }
                )
                return (tweet_id or True, resp.status_code)   # tweet_id varsa döndür, yoksa True

            # Bilinen hata kodları
            _err_msg = _body_l[:300] if _body_l else None
            if resp.status_code == 401:
                bot_logger.error("[X] 401 Unauthorized — OAuth kimlik bilgileri geçersiz.")
            elif resp.status_code == 403:
                bot_logger.error(
                    f"[X] 403 Forbidden — Hesap izni yok veya duplicate tweet. "
                    f"Yanıt: {resp.text[:300]}"
                )
            elif resp.status_code == 429:
                bot_logger.warning("[X] 429 Rate limit — X API post limiti aşıldı.")
            else:
                bot_logger.warning(
                    f"[X] Beklenmeyen HTTP {resp.status_code}: {resp.text[:300]}"
                )
            log_publish_debug(
                {
                    "stage": "publish_api_result",
                    "event_id": _eid or None,
                    "success": False,
                    "status_code": resp.status_code,
                    "error_message": _err_msg,
                    "rate_limit_remaining": _rl_rem,
                    "rate_limit_reset": _rl_reset,
                    "duplicate_detection": _dup_hint,
                    "tweet_id": None,
                }
            )
            return False, resp.status_code

        except requests.exceptions.Timeout:
            bot_logger.warning("[X] Direkt API timeout (20s).")
            log_publish_debug(
                {
                    "stage": "publish_api_result",
                    "event_id": _eid or None,
                    "success": False,
                    "status_code": None,
                    "error_message": "timeout_20s",
                    "rate_limit_remaining": None,
                    "rate_limit_reset": None,
                    "duplicate_detection": False,
                    "tweet_id": None,
                }
            )
            return False, None
        except Exception as e:
            bot_logger.error(f"[X] Direkt API exception: {e}")
            log_publish_debug(
                {
                    "stage": "publish_api_result",
                    "event_id": _eid or None,
                    "success": False,
                    "status_code": None,
                    "error_message": str(e)[:500],
                    "rate_limit_remaining": None,
                    "rate_limit_reset": None,
                    "duplicate_detection": False,
                    "tweet_id": None,
                }
            )
            return False, None
    else:
        log_publish_debug(
            {
                "stage": "publish_api_result",
                "event_id": _eid or None,
                "success": False,
                "status_code": None,
                "error_message": "missing_x_credentials",
                "rate_limit_remaining": None,
                "rate_limit_reset": None,
                "duplicate_detection": False,
                "tweet_id": None,
            }
        )

    return False, None


def post_x(text: str, context: dict = None) -> "str | bool":
    """
    X API v2 POST /2/tweets ile tweet atar (OAuth 1.0a).

    Link→Reply stratejisi:
      Ana tweet sadece haber metni içerir (URL yok).
      Kaynak URL ayrı bir reply tweet olarak gönderilir (post_reply ile).

    Args:
        text:    ai_rewriter çıktısı (gövde + trailing Polymarket URL)
        context: event dict (market, type, score — loglama için)

    Returns:
        str   — tweet_id (başarılı — reply için kullanılır)
        False — API başarısız
    """
    r, _ = post_x_with_status(text, context=context)
    return r


# ══════════════════════════════════════════════════════════════════
# Reply tweet — kaynak URL'yi ana tweet'e yanıt olarak gönderir
# ══════════════════════════════════════════════════════════════════

def post_reply_with_status(tweet_id: str, url: str) -> tuple["str | bool", int | None]:
    """
    post_reply ile aynı; (sonuç, http_status) döner (403 denetimi / risk katmanı için).
    """
    if not tweet_id or not url:
        return False, None

    creds = _load_credentials()
    if not creds:
        bot_logger.warning("[X] Reply gönderilemedi — credential eksik.")
        return False, None

    reply_text = normalize_unicode_dashes(url.strip())

    try:
        auth_header = _build_oauth_header(
            method="POST",
            url=_X_API_URL,
            body_params={},
            api_key=creds["api_key"],
            api_secret=creds["api_secret"],
            access_token=creds["access_token"],
            access_token_secret=creds["access_token_secret"],
        )

        payload = {
            "text": reply_text,
            "reply": {"in_reply_to_tweet_id": str(tweet_id)},
        }

        resp = requests.post(
            _X_API_URL,
            json=payload,
            headers={
                "Authorization": auth_header,
                "Content-Type":  "application/json",
            },
            timeout=20,
        )

        if resp.status_code in (200, 201):
            reply_id = resp.json().get("data", {}).get("id", "?")
            bot_logger.info(f"[X] Reply yayınlandı. ID: {reply_id} → parent: {tweet_id}")
            return (reply_id or True, resp.status_code)

        bot_logger.warning(
            f"[X] Reply hata [{resp.status_code}]: {resp.text[:200]}"
        )
        return False, resp.status_code

    except requests.exceptions.Timeout:
        bot_logger.warning("[X] Reply timeout (20s).")
    except Exception as e:
        bot_logger.error(f"[X] Reply exception: {e}")

    return False, None


def post_reply(tweet_id: str, url: str) -> "str | bool":
    """
    Ana tweet'e kaynak URL'yi reply olarak gönderir (Link→Reply stratejisi).

    X algoritması external link içeren tweet'leri bastırır.
    URL'yi reply'a taşıyarak ana tweet reach'ini koruruz;
    ilgilenenler reply'dan kaynağa ulaşabilir.

    Args:
        tweet_id: post_x() tarafından döndürülen tweet ID string'i
        url:      Polymarket kaynak URL'si

    Returns:
        str   — reply tweet_id (başarılı)
        False — hata (ana tweet etkilenmez)
    """
    r, _ = post_reply_with_status(tweet_id, url)
    return r
