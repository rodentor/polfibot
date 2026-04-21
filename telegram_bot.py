from __future__ import annotations
import os
import re
import time
import json
import requests
from datetime import date
from dotenv import load_dotenv
from logger_config import bot_logger

load_dotenv(dotenv_path="api_key.env")

TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/sendMessage"


def _strip_url(text: str) -> tuple[str, str]:
    """Splits body and URL appended by ai_rewriter."""
    match = re.search(r"\n\n(https?://\S+)$", text)
    if match:
        url = match.group(1).strip()
        body = text[:match.start()].strip()
        return body, url
    return text.strip(), ""


def _format_telegram(body: str, url: str) -> str:
    """Clean message: news text + Polymarket link. No headers, no scores."""
    parts = [body]
    if url:
        parts.append(f"\n<a href=\"{url}\">Polymarket</a>")
    return "\n".join(parts)


def _send_to_chat(token: str, chat_id: str, message: str, body: str, msg_id_for_audit: int | None = None, context: dict = None) -> bool:
    """Internal helper — sends one message to one chat_id. Returns True on success."""
    try:
        response = requests.post(
            TELEGRAM_API_URL.format(token=token),
            data={
                "chat_id":                  chat_id,
                "text":                     message,
                "parse_mode":               "HTML",
                "disable_web_page_preview": "false",
            },
            timeout=10,
        )
        data = response.json()
        if data.get("ok"):
            msg_id = data["result"]["message_id"]
            bot_logger.info(f"Telegram [{chat_id}]: Message published. ID: {msg_id}")

            # Editorial audit only on monitoring chat (first call)
            if msg_id_for_audit is None and context:
                _raw_price = context.get("curr_price") or context.get("new_price") or 0
                polymarket_data = {
                    "category": context.get("category"),
                    "title":    context.get("market"),
                    "probability": f"{round(float(_raw_price) * 100)}%",
                    "volume":   context.get("volume24h"),
                    "url":      context.get("url"),
                    "signal":   context.get("type"),
                }
                bot_logger.info(f"[EDITORIAL_REVIEW_NEEDED] MSG_ID={msg_id} | DATA={polymarket_data}")

            return True
        else:
            bot_logger.warning(f"Telegram [{chat_id}] API error: {data.get('description', 'Unknown error')}")
            return False
    except Exception as e:
        bot_logger.warning(f"Telegram [{chat_id}] post failed: {e}")
        return False


def post_telegram(text: str, context: dict = None) -> bool | None:
    """
    Posts a message to Telegram monitoring chat AND optionally to a public channel.

    Destinations:
      TELEGRAM_CHAT_ID    — admin/monitoring group (required)
      TELEGRAM_CHANNEL_ID — public channel (optional; set in api_key.env)

    Returns:
        True  — published successfully to at least one destination
        False — API/network error on all destinations
        None  — no credentials configured
    """
    token   = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        bot_logger.warning("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set. Skipping.")
        return False

    if not text:
        return False

    body, url = _strip_url(text)
    message   = _format_telegram(body, url)

    # ── Primary: monitoring/admin chat ────────────────────────────
    result = _send_to_chat(token, chat_id, message, body, context=context)

    # ── Optional: public channel ───────────────────────────────────
    channel_id = os.getenv("TELEGRAM_CHANNEL_ID", "").strip()
    if channel_id and channel_id != chat_id:
        _send_to_chat(token, channel_id, message, body, msg_id_for_audit=0)

    return result


def post_engagement_report(
    cycle_result: dict | None = None,
    *,
    state_path: str = "engagement_state.json",
) -> bool:
    """
    F4 — Engagement özet raporu: monitoring kanalına gönderilir.

    cycle_result: run_engagement_cycle() dönüş değeri (replied/liked/skipped).
    state_path:   engagement_state.json yolu.

    Rapor içeriği:
      - Bugünkü reply/like/follow sayıları + kalan kota
      - Son döngü aksiyonları (cycle_result)
      - En son reply atılan hesaplar (son 5)
    """
    token   = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return False

    # engagement_state.json oku
    today = str(date.today())
    state: dict = {}
    try:
        if os.path.exists(state_path):
            with open(state_path, encoding="utf-8") as f:
                state = json.load(f)
    except Exception:
        pass

    import config as _cfg
    replies_today   = state.get(f"daily_replies:{today}", 0)
    likes_today     = state.get(f"daily_likes:{today}", 0)
    follows_today   = state.get(f"daily_follows:{today}", 0)
    max_replies     = int(getattr(_cfg, "ENGAGEMENT_MAX_DAILY_REPLIES", 15))
    max_likes       = int(getattr(_cfg, "ENGAGEMENT_MAX_DAILY_LIKES", 50))
    max_follows     = int(getattr(_cfg, "ENGAGEMENT_MAX_DAILY_FOLLOWS", 20))

    # Son 5 reply log
    perf_log = state.get("reply_performance_log", [])
    recent_replies = perf_log[-5:] if perf_log else []

    # Satır oluştur
    lines = ["<b>📊 Engagement Raporu</b>"]
    lines.append(f"<b>Tarih:</b> {today}")
    lines.append("")

    # Döngü özeti
    if cycle_result:
        checked = cycle_result.get("checked", 0)
        replied = cycle_result.get("replied", 0)
        skipped = cycle_result.get("skipped", 0)
        liked   = cycle_result.get("liked", 0)
        lines.append(
            f"<b>Son döngü:</b> {checked} tweet kontrol "
            f"→ {replied} reply, {liked} like, {skipped} atlandı"
        )
        lines.append("")

    # Günlük kotalar
    lines.append("<b>Günlük kotalar:</b>")
    lines.append(
        f"  Reply: {replies_today}/{max_replies} "
        f"(kalan: {max(0, max_replies - replies_today)})"
    )
    lines.append(
        f"  Like:  {likes_today}/{max_likes} "
        f"(kalan: {max(0, max_likes - likes_today)})"
    )
    lines.append(
        f"  Follow: {follows_today}/{max_follows} "
        f"(kalan: {max(0, max_follows - follows_today)})"
    )

    # Son reply'lar
    if recent_replies:
        lines.append("")
        lines.append("<b>Son reply'lar:</b>")
        for entry in reversed(recent_replies):
            ts_str = time.strftime("%H:%M", time.localtime(entry.get("ts", 0)))
            user   = entry.get("username") or "?"
            mkt    = (entry.get("market") or "?")[:50]
            lines.append(f"  {ts_str} @{user} — {mkt}")

    message = "\n".join(lines)

    try:
        resp = requests.post(
            TELEGRAM_API_URL.format(token=token),
            data={
                "chat_id":                  chat_id,
                "text":                     message,
                "parse_mode":               "HTML",
                "disable_web_page_preview": "true",
            },
            timeout=10,
        )
        ok = resp.json().get("ok", False)
        if ok:
            bot_logger.info("[TelegramEngagement] Rapor gönderildi.")
        else:
            bot_logger.warning("[TelegramEngagement] Rapor gönderilemedi: %s", resp.text[:200])
        return ok
    except Exception as exc:
        bot_logger.warning("[TelegramEngagement] Rapor hatası: %s", exc)
        return False
