"""
config.py — Central configuration for all bot parameters.
All thresholds, file paths, API URLs, and tunable constants live here.
Modules import from this file instead of defining their own hardcoded values.
"""
import os
import json
import tempfile
import datetime
from zoneinfo import ZoneInfo

# ═══════════════════════════════════════════════════════════════
# API Endpoints
# ═══════════════════════════════════════════════════════════════
GAMMA_API_URL = "https://gamma-api.polymarket.com"
DATA_API_URL  = "https://data-api.polymarket.com"

# Falcon API (polymarketanalytics.com) — 3rd-party analytics layer
ANALYTICS_API_URL              = "https://api.polymarketanalytics.com"
ANALYTICS_API_KEY_ENV          = "POLYMARKET_ANALYTICS_API_KEY"
ANALYTICS_WHALE_TIMEFRAME      = "90d"    # trader stats lookback window
ANALYTICS_SMART_MONEY_MIN_ROI  = 0.20    # 20% ROI threshold for "smart money" flag
ANALYTICS_SMART_MONEY_MIN_WINRATE = 0.55 # 55% win rate threshold

# ═══════════════════════════════════════════════════════════════
# Timezone
# ═══════════════════════════════════════════════════════════════
TIMEZONE = "UTC"
TZ = ZoneInfo(TIMEZONE)

# Publish debug visibility (structured JSON logs via publish_debug_visibility; off by default)
DEBUG_PUBLISH_FLOW = False
FORCE_DEBUG_PUBLISH = False
DEBUG_PUBLISH_EVENT_SAMPLE_MAX = 25
DRY_RUN = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")

# Otomatik yayın kalitesi denetimi → news_archive.json içinde `quality_audit` alanı
PUBLISH_QUALITY_AUDIT_ENABLED = os.environ.get(
    "PUBLISH_QUALITY_AUDIT", "1"
).lower() in ("1", "true", "yes")
# Em dash / pp / Nx kısaltmalarını okuyucu dostu düz metne çevir (ana tweet + reply)
READER_COMFORT_ENABLED = os.environ.get("READER_COMFORT", "1").lower() in (
    "1",
    "true",
    "yes",
)
# Tüm yayın gövdeleri (ana + reply) için market-bağımsız metin sözleşmesi (publish_text_contract)
PUBLISH_TEXT_CONTRACT_ENABLED = os.environ.get(
    "PUBLISH_TEXT_CONTRACT", "1"
).lower() in ("1", "true", "yes")
LOG_PUBLISH_CONTRACT_WARNINGS = True
PUBLISH_DEBUG_TARGET_TZ = os.environ.get("PUBLISH_DEBUG_TARGET_TZ", "America/Halifax")


def now() -> datetime.datetime:
    """Returns timezone-aware datetime for the configured timezone."""
    return datetime.datetime.now(TZ)


# ═══════════════════════════════════════════════════════════════
# Safe I/O — Atomic JSON write & capped list read
# ═══════════════════════════════════════════════════════════════
STATE_MAX_ENTRIES = 5_000      # hard cap for list-type state files
STATE_MAX_BYTES = 10_000_000   # 10 MB hard cap


def atomic_json_write(path: str, data, indent: int = 2) -> None:
    """
    Writes JSON data to *path* atomically:
      1. Serialises into a temp file in the same directory
      2. Calls fsync
      3. os.replace (atomic on POSIX + NTFS)
    If the process crashes mid-write, the original file remains intact.
    """
    dir_name = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def safe_json_load(path: str, default=None):
    """Loads JSON from *path*; returns *default* on any failure.

    W3/T-STATE-CORRUPT fix: bozuk dosyalar artık sessizce geçilmiyor.
    - JSONDecodeError → .bak yedeği oluşturulur + WARNING logu
    - Boyut aşımı → WARNING logu (dosya okunmaz, fallback döner)
    """
    import logging as _logging
    _sj_log = _logging.getLogger("polfiBOT")
    _fallback = default() if callable(default) else (default if default is not None else {})

    if not os.path.exists(path):
        return _fallback
    try:
        size = os.path.getsize(path)
        if size > STATE_MAX_BYTES:
            _sj_log.warning(
                "[SafeLoad] %s exceeds STATE_MAX_BYTES (%d > %d) — skipped, returning default",
                path, size, STATE_MAX_BYTES,
            )
            return _fallback
        with open(path, "r") as f:
            return json.load(f)
    except json.JSONDecodeError as _jde:
        # Bozuk dosyayı .bak olarak koru; üzerine yazma (repair sonrası diff için)
        _bak = path + ".bak"
        try:
            import shutil as _shutil
            _shutil.copy2(path, _bak)
        except Exception:
            pass
        _sj_log.warning(
            "[SafeLoad] Corrupt JSON in %s (offset %d) — backed up to %s, returning default",
            path, _jde.pos, _bak,
        )
        return _fallback
    except Exception as _e:
        _sj_log.warning("[SafeLoad] Failed to load %s: %s — returning default", path, _e)
        return _fallback

# ═══════════════════════════════════════════════════════════════
# State / Persistence Files
# ═══════════════════════════════════════════════════════════════
STATE_FILE = "market_states.json"
ROUNDUP_FILE = "roundup_state.json"
EDITORIAL_STATE_FILE = "editorial_state.json"
POSTED_EVENTS_FILE = "posted_events.json"
ARCHIVE_FILE = "news_archive.json"
JOURNALISM_STATE_FILE = "journalism_last_posted.json"
# X publish pacing / 403 risk reduction (behavioral — not editorial)
X_PUBLISH_STATE_FILE = os.environ.get("X_PUBLISH_STATE_FILE", "x_publish_state.json")
X_PUBLISH_RISK_ENABLED = os.environ.get("X_PUBLISH_RISK_ENABLED", "1").lower() in (
    "1", "true", "yes", "on",
)
X_PUBLISH_REPLY_DELAY_MIN_SECONDS = float(os.environ.get("X_PUBLISH_REPLY_DELAY_MIN_SECONDS", "25"))
X_PUBLISH_REPLY_DELAY_MAX_SECONDS = float(os.environ.get("X_PUBLISH_REPLY_DELAY_MAX_SECONDS", "70"))
X_PUBLISH_REPLY_QUEUE_TTL_SECONDS = float(os.environ.get("X_PUBLISH_REPLY_QUEUE_TTL_SECONDS", "86400"))
X_PUBLISH_RECENT_HISTORY_MAX_RECORDS = int(os.environ.get("X_PUBLISH_RECENT_HISTORY_MAX_RECORDS", "200"))
X_PUBLISH_NORMALIZED_TEXT_MAX_LEN = int(os.environ.get("X_PUBLISH_NORMALIZED_TEXT_MAX_LEN", "280"))
X_PUBLISH_RECENT_403_MAX_RECORDS = int(os.environ.get("X_PUBLISH_RECENT_403_MAX_RECORDS", "100"))
X_PUBLISH_RECENT_403_SAME_PARENT_COOLDOWN_SECONDS = float(
    os.environ.get("X_PUBLISH_RECENT_403_SAME_PARENT_COOLDOWN_SECONDS", "3600")
)
X_PUBLISH_MIN_SECONDS_BETWEEN_POSTS = float(os.environ.get("X_PUBLISH_MIN_SECONDS_BETWEEN_POSTS", "30"))
X_PUBLISH_MIN_SECONDS_BETWEEN_REPLIES = float(os.environ.get("X_PUBLISH_MIN_SECONDS_BETWEEN_REPLIES", "45"))
X_PUBLISH_MAX_SAME_AUTHOR_REPLIES_24H = int(os.environ.get("X_PUBLISH_MAX_SAME_AUTHOR_REPLIES_24H", "2"))
X_PUBLISH_MAX_SAME_THREAD_REPLIES_24H = int(os.environ.get("X_PUBLISH_MAX_SAME_THREAD_REPLIES_24H", "1"))
X_PUBLISH_MAX_CLUSTER_POSTS_10M = int(os.environ.get("X_PUBLISH_MAX_CLUSTER_POSTS_10M", "3"))
X_PUBLISH_MAX_TEXT_OVERLAP_SCORE = float(os.environ.get("X_PUBLISH_MAX_TEXT_OVERLAP_SCORE", "0.82"))
X_PUBLISH_UNKNOWN_CLUSTER_MAX_POSTS_10M = int(
    os.environ.get("X_PUBLISH_UNKNOWN_CLUSTER_MAX_POSTS_10M", "5")
)

# ═══════════════════════════════════════════════════════════════
# Editorial regeneration (strong output — no weak publish by policy)
# ═══════════════════════════════════════════════════════════════
EDITORIAL_MAX_REGEN_ATTEMPTS = int(os.environ.get("EDITORIAL_MAX_REGEN_ATTEMPTS", "3"))
REPLY_MAX_REGEN_ATTEMPTS = int(os.environ.get("REPLY_MAX_REGEN_ATTEMPTS", "3"))
# Ana tweet altındaki thread yanıtı: yalnızca Polymarket market URL’si (ek metin yok)
REPLY_THREAD_URL_ONLY = os.environ.get("REPLY_THREAD_URL_ONLY", "true").lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Narrative-driven candidate prioritization (talked-about / policy / conflict > raw volume alone)
NARRATIVE_PRIORITY_ENABLED = os.environ.get(
    "NARRATIVE_PRIORITY_ENABLED", "true"
).lower() in ("1", "true", "yes", "on")
NARRATIVE_PRIORITY_SCORE_BOOST = float(os.environ.get("NARRATIVE_PRIORITY_SCORE_BOOST", "14"))
# Headline / policy / geopolitical — complements ALWAYS_RELEVANT_TOPICS (additive when enabled)
NARRATIVE_PRIORITY_KEYWORDS = frozenset(
    {
        "trump", "biden", "harris", "election", "electoral", "primary", "debate",
        "fed", "federal reserve", "rate cut", "rate hike", "fomc", "powell",
        "iran", "israel", "gaza", "ukraine", "russia", "china", "taiwan",
        "north korea", "nato", "sanction", "sanctions", "ceasefire", "military",
        "invasion", "troops", "strike", "missile", "war", "conflict",
        "breaking", "announcement", "white house", "congress", "senate",
        "supreme court", "policy", "executive order", "tariff", "immigration",
        "impeach", "ballot", "referendum", "summit", "treaty", "diplomat",
    }
)

# Low volume + high narrative: optional pass only after strong editorial + reply + URL (see main.py)
ENABLE_NARRATIVE_EXCEPTION = os.environ.get(
    "ENABLE_NARRATIVE_EXCEPTION", "true"
).lower() in ("1", "true", "yes", "on")
NARRATIVE_EXCEPTION_MIN_SCORE = int(os.environ.get("NARRATIVE_EXCEPTION_MIN_SCORE", "2"))
NARRATIVE_EXCEPTION_ALLOWED_DOMAINS = frozenset(
    {"politics", "geopolitics", "finance"}
)

# ═══════════════════════════════════════════════════════════════
# Editorial Language Engine — deterministic semantic → prose layer
# ═══════════════════════════════════════════════════════════════
USE_EDITORIAL_LANGUAGE_ENGINE = os.environ.get(
    "USE_EDITORIAL_LANGUAGE_ENGINE", "true"
).lower() in ("1", "true", "yes")
USE_CONTINUITY_EDITORIAL_LAYER = os.environ.get(
    "USE_CONTINUITY_EDITORIAL_LAYER", "true"
).lower() in ("1", "true", "yes")
EDITORIAL_LANGUAGE_OUTPUT_MODE = os.environ.get(
    "EDITORIAL_LANGUAGE_OUTPUT_MODE", "compact_social"
)
# "plain" = veri-odaklı, jargonsuz çıktı (distribution/ladder/level-centered yasak)
# "legacy" = eski soyut yapı dili (override için)
EDITORIAL_JARGON_MODE = os.environ.get("EDITORIAL_JARGON_MODE", "plain")
EDITORIAL_LANGUAGE_SKIP_SIGNALS = frozenset({"CATEGORY_ROUNDUP", "MULTI_MARKET_CORRELATION"})

# AI polish — zengin bağlam, template-only istisna, yakın-başlık eşiği
EDITORIAL_RICH_POLISH = os.environ.get("EDITORIAL_RICH_POLISH", "true").lower() in (
    "1", "true", "yes", "on"
)
STRICT_POLISH_MODE = os.environ.get("STRICT_POLISH_MODE", "false").lower() in (
    "1", "true", "yes", "on"
)
TEMPLATE_ONLY_AI_POLISH_EXCEPTION = os.environ.get(
    "TEMPLATE_ONLY_AI_POLISH_EXCEPTION", "true"
).lower() in ("1", "true", "yes", "on")
TEMPLATE_ONLY_AI_POLISH_MIN_NW_SCORE = float(
    os.environ.get("TEMPLATE_ONLY_AI_POLISH_MIN_NW_SCORE", "55")
)
# Bu tiplerde yüksek NW veya Tier A iken AI polish açılır (RESOLUTION / CATEGORY_ROUNDUP yok)
TEMPLATE_ONLY_AI_POLISH_EXCEPTION_TYPES = frozenset(
    {
        "VOLUME_SURGE",
        "MOMENTUM_SHIFT",
        "MARKET_PULSE",
        "MULTI_MARKET_CORRELATION",
    }
)
NEAR_TITLE_COPY_RATIO = float(os.environ.get("NEAR_TITLE_COPY_RATIO", "0.90"))
NEAR_TITLE_COPY_RATIO_RELAXED = float(os.environ.get("NEAR_TITLE_COPY_RATIO_RELAXED", "0.93"))
NEAR_TITLE_RELAX_MIN_TITLE_QUALITY = float(
    os.environ.get("NEAR_TITLE_RELAX_MIN_TITLE_QUALITY", "0.45")
)
POLISH_429_MAX_RETRIES = int(os.environ.get("POLISH_429_MAX_RETRIES", "2"))
POLISH_429_BASE_SLEEP_S = float(os.environ.get("POLISH_429_BASE_SLEEP_S", "1.0"))
LOG_POLISH_BACKEND_HEALTH = os.environ.get("LOG_POLISH_BACKEND_HEALTH", "true").lower() in (
    "1", "true", "yes", "on"
)
# Boş bırakılırsa yazılmaz; JSON satırları polish sonucu (path, backend)
POLISH_STATS_FILE = os.environ.get("POLISH_STATS_FILE", "").strip()

# ═══════════════════════════════════════════════════════════════
# Editorial insertion layer (macro fallback — selector only, no new signals)
# ═══════════════════════════════════════════════════════════════
EDITORIAL_INSERTION_MIN_GAP_S = 45 * 60          # min time between insertions
EDITORIAL_INSERTION_MAX_PER_HOUR = 1             # hard hourly cap (guardrail)
EDITORIAL_INSERTION_WINDOW_HOURS = 6             # rolling window for insertion count
EDITORIAL_INSERTION_MAX_PER_WINDOW = 3           # max insertions in rolling window
EDITORIAL_INSERTION_SHARE_WINDOW = 10            # last N publishes for feed share
EDITORIAL_INSERTION_SHARE_MAX = 0.20             # max share (e.g. 2 insertions in last 10)
EDITORIAL_INSERTION_CATEGORY_COOLDOWN_S = 2 * 3600  # same category spacing
EDITORIAL_INSERTION_AUTHORITY_MIN = 0.35         # stricter quality floor
EDITORIAL_INSERTION_TITLE_QUALITY_MIN = 0.38
EDITORIAL_INSERTION_MIN_VOLUME = 25_000          # align with publish volume gate

# Outcome emphasis (leading outcome anchors the sentence when dominant)
USE_OUTCOME_EMPHASIS_LAYER = True
OUTCOME_DOMINANCE_MIN_PCT = 55.0                   # leader prob (0–100 ladder)
OUTCOME_DOMINANCE_GAP_PP = 6.0                     # pp between #1 and #2
OUTCOME_EMPHASIS_EXCLUDE_PUBLISH_TYPES = frozenset(
    {
        "WHALE_ALERT",
        "MARKET_SHOCK",
        "THRESHOLD_CROSS",
        "VOLUME_SURGE",
        "EXPIRING_SOON",
        "NEW_LISTING",
        "LIVE_SPORTS_SHOCK",
        "BREAKING",
        "MULTI_MARKET_CORRELATION",
        "CATEGORY_ROUNDUP",
    }
)

# ═══════════════════════════════════════════════════════════════
# Polymarket Fetcher — Signal Detection Thresholds
# ═══════════════════════════════════════════════════════════════
EVENTS_PER_CATEGORY = 20
SHOCK_THRESHOLD = 0.05         # 5%+ price change → MARKET_SHOCK
THRESHOLD_CROSS_P = 0.50       # 50% threshold crossing
LIVE_SPORTS_SHOCK_THRESHOLD = 0.15  # 15%+ change in a live sports market → LIVE_SPORTS_SHOCK
LIVE_SPORTS_WINDOW_H = 3       # Market endDate within 3 hours → considered "live"

PROB_GATE_LO = 0.15            # Below 15%: near-certain, skip
PROB_GATE_HI = 0.85            # Above 85%: near-certain, skip

MIN_VOLUME_24H = 50_000        # legacy fallback
MIN_VOLUME_TIER_1 = 20_000     # Politics, Finance, Geopolitics, World
MIN_VOLUME_TIER_2 = 50_000     # Crypto, Sports, Business
MIN_VOLUME_TIER_3 = 50_000     # Science, Entertainment, Pop-culture (W4 fix: 100k → 50k, kör nokta azaltıldı)
MIN_VOLUME_NEW_LISTING = 5_000
MIN_VOLUME_HOT_NEW_LISTING = 500
MIN_VOLUME_PULSE = 1_000

# Scoring Boosts/Penalties
FINANCE_SCORE_BOOST = 20.0
# FIX-9: ESPORTS_SCORE_PENALTY sadece düşük hacimli esports'a uygulanır (vol_24h < 50k).
# Büyük turnuva finalleri ($50k+) penaltısız rekabet eder.
ESPORTS_SCORE_PENALTY = -30.0
ESPORTS_HIGH_VOL_THRESHOLD = 50_000   # Bu eşiğin üzerinde esports penaltısı uygulanmaz
ESPORTS_KEYWORDS = ["cs2", "counter-strike", "dota", "valorant", "league of legends", "starcraft"]

# FIX-3: Kripto rate-limit muafiyeti yalnızca bu sinyal tiplerine uygulanır.
# MARKET_PULSE, MOMENTUM_SHIFT, VOLUME_SURGE kripto için de rate limitle çalışır.
HIGH_SIGNAL_TYPES = {
    "LIVE_SPORTS_SHOCK", "BREAKING", "WHALE_ALERT",
    "MARKET_SHOCK", "THRESHOLD_CROSS", "MULTI_MARKET_CORRELATION",
    "NEW_LISTING", "EXPIRING_SOON",
}

# High-priority categories (Tier 1) — $20k min — aligned with DOMAIN_NARROWING
TIER_1_CATEGORIES = {
    "politics", "finance", "geopolitics", "sports",
}
# Secondary categories (Tier 2) — $50k min
TIER_2_CATEGORIES = {
    "business",
}
# Tertiary categories (Tier 3) — $100k min (narrowed fetch pool may empty this)
TIER_3_CATEGORIES = set()

# High-priority categories for NEW listings (Hot Topics)
HOT_TOPIC_CATEGORIES = {
    "politics", "finance", "geopolitics", "sports",
}

# ═══════════════════════════════════════════════════════════════
# Topic Relevance — Genel kitle için her zaman önemli konular
# Bu konulardaki marketler daha düşük hacim eşiğiyle yayına girer
# ve scoring'de doğal avantaj alır.
# ═══════════════════════════════════════════════════════════════
ALWAYS_RELEVANT_TOPICS = {
    # ABD siyaseti
    "trump", "harris", "biden", "election", "congress", "senate",
    "supreme court", "white house", "federal reserve", "fed rate",
    "tariff", "immigration", "nato",
    # Jeopolitik / çatışmalar
    "iran", "israel", "ukraine", "russia", "gaza", "taiwan",
    "china", "north korea", "war", "ceasefire", "sanctions",
    # Makroekonomi
    "recession", "inflation", "interest rate", "rate cut", "rate hike",
    "gdp", "unemployment", "cpi", "fed funds",
    # Büyük kripto
    "bitcoin", "ethereum", "btc", "halving", "etf approval",
    # Büyük finans
    "s&p 500", "nasdaq", "gold", "oil", "dow jones",
    # Büyük olaylar
    "world cup", "super bowl", "olympics", "championship",
    # Sağlık / kriz
    "pandemic", "who", "outbreak", "measles", "mpox",
    # Yapay Zeka / Teknoloji (W5 fix: büyük AI gelişmeleri kapsama girdi)
    "openai", "anthropic", "deepseek", "gemini", "claude", "gpt", "llm",
    "artificial intelligence", "ai model", "agi", "chatgpt",
    "nvidia", "semiconductor", "chip ban",
}

# Konusu ALWAYS_RELEVANT_TOPICS ile eşleşen marketler için
# volume eşiği bu oran kadar indirilir (örn. 0.5 = %50 indirim)
TOPIC_VOLUME_DISCOUNT = 0.5

# FIX-12: ALWAYS_RELEVANT boost kademelendirmesi — vol_24h'a göre
# Küçük ilgili marketlerin büyük alakasız marketleri sistematik bastırması engellenir.
# main.py boost hesaplamasında bu dict kullanılır.
TOPIC_RELEVANCE_SCORE_TIERS = {
    100_000: 20.0,   # $100k+  → full +20 boost
    20_000:  12.0,   # $20k–$100k → +12 boost
    0:        5.0,   # < $20k  → +5 boost
}
# Geriye dönük uyumluluk için legacy sabit (bazı eski kod yolları hâlâ kullanıyor olabilir)
TOPIC_RELEVANCE_SCORE_BOOST = 20.0

# ═══════════════════════════════════════════════════════════════
# Hedef Kitle Odaklı Konu Ağırlıklandırması
# US/EU peak saatlerinde ilgili kategorileri öne çıkarır.
# ═══════════════════════════════════════════════════════════════

# US odaklı konular — ABD gündemini takip eden Twitter kitlesi
# Aktif pencere: 12–02 UTC (ET sabah + akşam peak'i)
US_PEAK_TOPICS = {
    "trump", "harris", "biden", "republican", "democrat",
    "congress", "senate", "white house", "supreme court",
    "federal reserve", "fed rate", "tariff", "wall street",
    "nfl", "nba", "mlb", "nhl", "super bowl",
    "bitcoin", "ethereum", "crypto", "sec", "etf",
    "nasdaq", "s&p 500", "dow jones",
    "immigration", "border",
}

# EU odaklı konular — Avrupa sabahını kapsayan FT/Reuters kitlesi
# Aktif pencere: 05–17 UTC (CET sabah-öğleden sonra)
EU_PEAK_TOPICS = {
    "european", "europe", "ecb", "euro", "eurozone",
    "uk", "britain", "germany", "france", "italy", "spain",
    "nato", "ukraine", "russia", "putin", "macron", "scholz",
    "brexit", "boe", "bank of england",
    "eu election", "eu parliament", "von der leyen",
}

# Peak saat tanımları (UTC)
US_PEAK_START_UTC  = 12   # ET 08:00 = UTC 12:00
US_PEAK_END_UTC    = 2    # ET 22:00 = UTC 02:00 (gece yarısı geçer)
EU_PEAK_START_UTC  = 5    # CET 07:00 = UTC 05:00
EU_PEAK_END_UTC    = 17   # CET 19:00 = UTC 17:00

# Peak saatte konu eşleşmesine eklenen ekstra skor (ALWAYS_RELEVANT boost'un üstüne)
US_PEAK_SCORE_BOOST = 12.0
EU_PEAK_SCORE_BOOST = 8.0

# ═══════════════════════════════════════════════════════════════
# Signal Quality Gate — düşük değerli sinyal tipleri
# ═══════════════════════════════════════════════════════════════
# Bu tipler hiçbir zaman yayına girmez
SUPPRESS_SIGNAL_TYPES = {"CATEGORY_ROUNDUP"}

# MARKET_PULSE yalnızca bu hacmin üzerinde yayına girer
# PF-1: $150k → $60k — US-Iran ($79k), Russia-Ukraine ($70k), Nobel ($107k), military action ($91k) artık geçer
MARKET_PULSE_MIN_VOLUME_PUBLISH = 60_000    # $60k+ — run log analizi: $150k kritik haberleri sistematik olarak blokluyor

# PF-2: MARKET_PULSE sinyal-özel quality_gate eşiği
# Run log: tüm MARKET_PULSE NW skorları 18-36 aralığında; 65 eşiği hiçbir zaman aşılamıyor
# CATEGORY_ROUNDUP da heartbeat niteliğinde — benzer şekilde düşük eşik
QUALITY_GATE_BY_TYPE: dict = {
    "MARKET_PULSE":      35,   # velocity=0 yapısal olarak; freshness + volume yeterli
    "CATEGORY_ROUNDUP":  20,   # fallback sinyal — varlığı değerliyse yayınla
    # tüm diğer tipler için default: 65 (main.py'de tanımlı)
}

EXPIRING_SOON_MAX_H = 72
EXPIRING_SOON_MIN_H = 1
EXPIRING_UNCERTAIN_LO = 0.35
EXPIRING_UNCERTAIN_HI = 0.65

VOLUME_SURGE_RATIO = 3.0       # 3x increase triggers VOLUME_SURGE

WHALE_TRADE_MIN = 10_000
ROUNDUP_INTERVAL_S = 10800     # 3 hours between category roundups (8 per day)

MOMENTUM_MIN_CYCLES = 3
MOMENTUM_MIN_CUMUL = 0.05
CORRELATION_MIN_EVENTS = 3

# ═══════════════════════════════════════════════════════════════
# Deterministic context layer (additive; no tier/NW/publish logic change)
# Rollout: MARKET_SHOCK, VOLUME_SURGE, MOMENTUM_SHIFT — polish path only (see ai_rewriter)
# ═══════════════════════════════════════════════════════════════
DETERMINISTIC_CONTEXT_ENABLED = os.environ.get(
    "DETERMINISTIC_CONTEXT_ENABLED", "1"
).lower() in ("1", "true", "yes", "on")
DETERMINISTIC_CONTEXT_SCHEMA_VERSION = "v1"
DETERMINISTIC_CONTEXT_SIGNAL_TYPES = frozenset(
    {"MARKET_SHOCK", "VOLUME_SURGE", "MOMENTUM_SHIFT"}
)
# MARKET_SHOCK: pts = abs(change)*100; vol = volume24h (24h); single-cycle price delta vs prior state
DC_MS_FADE_PTS = 15.0
DC_MS_FADE_VOL_MAX = 35_000
DC_MS_PRESSURE_PTS = 12.0
DC_MS_PRESSURE_VOL = 75_000
DC_MS_ABSORPTION_PTS_HI = 12.0
DC_MS_ABSORPTION_VOL = 75_000
DC_MS_RANGE_PTS_MAX = 9.0
DC_MS_RANGE_VOL_MAX = 40_000
DC_MS_STAB_PTS_MAX = 8.0
DC_MS_STAB_VOL_MIN = 40_000
DC_MS_STAB_VOL_MAX = 75_000
DC_MS_FALLBACK_PRESSURE_PTS = 10.0
# VOLUME_SURGE: surge_ratio vs prior 24h vol; min ratio = VOLUME_SURGE_RATIO
DC_VS_PRESSURE_SURGE = 5.0
DC_VS_PRESSURE_VOL = 100_000
DC_VS_ABSORPTION_SURGE_HI = 5.0
DC_VS_ABSORPTION_VOL = 80_000
# MOMENTUM_SHIFT: cumulative_change = probability delta over streak; consecutive_moves from fetcher
DC_MOM_PRESSURE_CUMUL = 0.08
DC_MOM_FADE_CUMUL = 0.08
DC_MOM_RANGE_CUMUL = 0.06
DC_MOM_MIN_MOVES = 3

# ═══════════════════════════════════════════════════════════════
# Run Log Fixes — Editorial + Publishing
# ═══════════════════════════════════════════════════════════════

# EF-2/PF-6: Session category cap — tek kategoriden maksimum yayın sayısı
# Run log: Sports 7/16 (%44). Cap=4 ile Sports teorik max %25.
SESSION_CATEGORY_CAP = 4

# PF-3: Tier A proximity dedup — WHALE_ALERT ve MARKET_SHOCK için genişletilmiş pencere
# Run log: EPL Winner 09:36 → 10:42 (66dk), 1h pencereden geçti
PROXIMITY_DEDUP_MINUTES_TIER_A = 120   # 60 → 120 dakika (Tier A sinyalleri için)

# EF-3: Esports NEW_LISTING için volume eşiği ($50k — ESPORTS_HIGH_VOL_THRESHOLD ile aynı)
# Run log: CS:GO MIBR vs EYEBALLERS bot'un ilk tweeti oldu
ESPORTS_NEW_LISTING_MIN_VOL = 50_000

# EF-4: Intraday date-specific market penalty (newsworthiness.py'de kullanılır)
# "April 7", "Apr 7" gibi bugünün tarihini içeren price target marketler için freshness cezası
INTRADAY_DATE_FRESHNESS_PENALTY = 0.30

# EF-5: Candidate debug log — sıfır çıktı veren sinyal tiplerini izle
CANDIDATE_DEBUG_TYPES = {"THRESHOLD_CROSS", "VOLUME_SURGE", "EXPIRING_SOON", "MOMENTUM_SHIFT"}

# ═══════════════════════════════════════════════════════════════
# Signal Publish Tiers (A = always, B = quiet cycles, C = digest)
# ═══════════════════════════════════════════════════════════════
SIGNAL_PUBLISH_TIER = {
    # ── Tier A: Her zaman yayınla — en yüksek editorial değer ─────────
    "LIVE_SPORTS_SHOCK":        "A",   # Canlı maçta %15+ hareket
    "WHALE_ALERT":              "A",   # $10k+ bireysel pozisyon
    "MARKET_SHOCK":             "A",   # %5+ fiyat hareketi
    "THRESHOLD_CROSS":          "A",   # %50 çizgisi geçildi
    "VOLUME_SURGE":             "A",   # 3x+ hacim artışı
    "NEW_LISTING":              "A",   # Yeni market
    "MULTI_MARKET_CORRELATION": "A",   # 3+ ilişkili market aynı anda hareket — en geniş hikaye
    "RESOLUTION":               "A",   # Market çözüme kavuştu — deterministik, her market 1 kez
    # ── Tier B: Tier A boşsa yayınla ─────────────────────────────────
    "BREAKING":                 "B",
    "EXPIRING_SOON":            "B",
    "MOMENTUM_SHIFT":           "B",
    # ── Tier C: Sessiz döngülerde — heartbeat / fallback ─────────────
    "MARKET_PULSE":             "C",
    "CATEGORY_ROUNDUP":         "C",
}

# ═══════════════════════════════════════════════════════════════
# Editorial Engine
# ═══════════════════════════════════════════════════════════════
NARRATIVE_WINDOW_H = 24
CLUSTER_MIN_SIZE = 2
CLUSTER_SCORE_BOOST = 1.3
HOOK_COOLDOWN_H = 6

CATEGORY_VOLUME_BASELINES = {
    "Politics": 150_000, "Crypto": 200_000, "Sports": 100_000,
    "Finance": 80_000, "Geopolitics": 50_000, "Science": 20_000,
    "Entertainment": 30_000, "World": 40_000,
}

# ═══════════════════════════════════════════════════════════════
# Main Loop / Scheduler — Dynamic Polling
# ═══════════════════════════════════════════════════════════════
# Legacy fixed interval (used as fallback)
BASE_POLL_MIN = 580
BASE_POLL_MAX = 620

# Time-bracket polling intervals (seconds) — UTC global windows
# EU active: ~06–22 UTC  |  US active: ~13–02 UTC
#
# Hedef kitle saatleri:
#   EU sabah peak: 05–09 UTC (CET 07–11)  →  EU_MORNING agresifleşti
#   US sabah peak: 12–16 UTC (ET 08–12)   →  TRANSATLANTIC hızlı
#   US akşam peak: 21–01 UTC (ET 17–21)   →  US_EVENING 7dk → 5dk (Twitter peak)
#   Gece: 02–06 UTC her iki kıta da uyuyor →  sadece P1/P2
POLL_EU_MORNING       = (340, 380)   # 06:00–13:00 UTC  EU active, US waking     ~6 min (sıkılaştırıldı)
POLL_TRANSATLANTIC    = (280, 320)   # 13:00–22:00 UTC  EU + US both active      ~5 min
POLL_US_EVENING       = (280, 320)   # 22:00–02:00 UTC  US Twitter peak          ~5 min (7→5 dk)
POLL_GLOBAL_NIGHT     = (860, 940)   # 02:00–06:00 UTC  both sleeping            ~15 min
POLL_WEEKEND_SPORTS   = (220, 260)   # Sat-Sun 12:00-23:00 UTC  sports boost     ~4 min

# FIX-7: Asya-Pasifik Sabahı Bracket — 02:00–06:00 UTC
# AP kategorili marketler (kripto, taiwan, japonya, avustralya, güney kore) için P≤3 sinyallere izin verir.
# Diğer kategoriler hâlâ P≤2 kısıtında (gece modu korunur).
AP_MORNING_START_UTC = 2    # 02:00 UTC
AP_MORNING_END_UTC   = 6    # 06:00 UTC
AP_MORNING_RATE_LIMIT = 2   # Gece limitiyle aynı — sadece kapsam genişliyor
AP_PEAK_TOPICS = {
    "bitcoin", "ethereum", "btc", "crypto", "binance", "solana",
    "taiwan", "china", "japan", "australia", "korea", "singapore",
    "nikkei", "hang seng", "asx", "boj", "bank of japan",
    "yen", "yuan", "renminbi", "pboc",
}

CB_OPEN_THRESHOLD = 2
CB_BASE_BACKOFF = 600
CB_MAX_BACKOFF = 3600

JOURNALISM_COOLDOWN_HOURS = 0.25

# ═══════════════════════════════════════════════════════════════
# Root editorial layers (main.py — skor ağırlıklandırma, Tier-A seçiciliği)
# Olasılık / sinyal tespiti değiştirmez; yalnızca yayın önceliği ve izlenebilirlik.
# ═══════════════════════════════════════════════════════════════
ROOT_LAYER_TIER_A_MIN_SCORE = 120.0
ROOT_LAYER_HIGH_AUTHORITY_SCORE = 0.72
ROOT_LAYER_MAJOR_MOVE_ABS = 0.12
ROOT_LAYER_TIER_A_EXEMPT_TYPES = frozenset(
    {
        "LIVE_SPORTS_SHOCK",
        "WHALE_ALERT",
        "MULTI_MARKET_CORRELATION",
    }
)

# Layer 1 — editoryal öncelik (filtre değil, yalnızca skor çarpanı)
COVERAGE_PRIORITY: dict[str, float] = {
    "politics": 1.0,
    "macro": 0.95,
    "geopolitics": 0.9,
    "finance": 0.85,
    "economy": 0.85,
    "sports": 0.65,
    "crypto_major": 0.7,
    "crypto_noise": 0.45,
    "misc": 0.35,
}

# X API — direkt entegrasyon (OAuth 1.0a User Context)
# Anahtarlar api_key.env dosyasından okunur.
X_API_KEY_ENV            = "X_API_KEY"
X_API_SECRET_ENV         = "X_API_SECRET"
X_ACCESS_TOKEN_ENV       = "X_ACCESS_TOKEN"
X_ACCESS_TOKEN_SECRET_ENV = "X_ACCESS_TOKEN_SECRET"

# Hangi sinyal tipleri X'e de gönderilir
X_WEBHOOK_TYPES = {
    "BREAKING", "MARKET_SHOCK", "THRESHOLD_CROSS",
    "WHALE_ALERT", "VOLUME_SURGE", "LIVE_SPORTS_SHOCK",
}

# ═══════════════════════════════════════════════════════════════
# Tweet Controller
# ═══════════════════════════════════════════════════════════════
MAX_POSTS_PER_HOUR = 12          # legacy fallback

# Continuity publish lane (shorter body; same hourly caps as primary)
CONTINUITY_BODY_MAX_CHARS = 340
CONTINUITY_MIN_HOURS_BETWEEN = 3.0   # spacing between continuity-only publishes
CONTINUITY_TOPIC_COOLDOWN_H = 1.5    # duplicate topic key window (hours)
MAX_POSTS_TRANSATLANTIC = 6      # 13-22 UTC — peak hours, up to 6 quality posts/hr
MAX_POSTS_EU_MORNING    = 4      # 06-13 UTC
MAX_POSTS_US_EVENING    = 4      # 22-02 UTC
MAX_POSTS_GLOBAL_NIGHT  = 2      # 02-06 UTC — absolute top tier only

# ── X Premium long-form (gövde + URL ayrı; pratik üst sınır) ───────
# Ürün hedefi: rakam-odaklı tam cümleler; yapay kısa kesme yok.
TWEET_MAX_CHARS     = int(os.environ.get("TWEET_MAX_CHARS", "25000"))
TWEET_URL_OVERHEAD  = 25     # URL suffix always appended last
BODY_MAX_CHARS      = max(4000, TWEET_MAX_CHARS - TWEET_URL_OVERHEAD - 50)
# AI polish çıktısı üst sınırı (şablonla aynı gövde tavanı)
POLISH_OUTPUT_MAX_CHARS = BODY_MAX_CHARS

# Signal-type target length ranges (min, max) in characters.
# AI polish target = midpoint; template fallback = min.
# "max" replaces the old flat _POLISH_BODY_LIMIT = 260 guard.
SIGNAL_TARGET_LENGTH: dict = {
    "WHALE_ALERT":              (220, 500),
    "LIVE_SPORTS_SHOCK":        (160, 360),
    "MARKET_SHOCK":             (220, 600),
    "THRESHOLD_CROSS":          (220, 600),
    "BREAKING":                 (300, 900),
    "EXPIRING_SOON":            (260, 700),
    "NEW_LISTING":              (200, 500),
    "VOLUME_SURGE":             (200, 480),
    "MOMENTUM_SHIFT":           (250, 580),
    "MARKET_PULSE":             (160, 360),
    "CATEGORY_ROUNDUP":         (320, 800),
    "MULTI_MARKET_CORRELATION": (220, 520),
}

# AI max_tokens per signal (roughly 1 token ≈ 4 chars).
# Prevents over-generation while giving headroom for richer copy.
SIGNAL_MAX_TOKENS: dict = {
    "WHALE_ALERT":              160,
    "LIVE_SPORTS_SHOCK":        120,
    "MARKET_SHOCK":             200,
    "THRESHOLD_CROSS":          200,
    "BREAKING":                 300,
    "EXPIRING_SOON":            220,
    "NEW_LISTING":              160,
    "VOLUME_SURGE":             160,
    "MOMENTUM_SHIFT":           200,
    "MARKET_PULSE":             120,
    "CATEGORY_ROUNDUP":         280,
    "MULTI_MARKET_CORRELATION": 180,
}
DEFAULT_MAX_TOKENS = 200  # fallback for unmapped signal types

# ═══════════════════════════════════════════════════════════════
# Trending / SEO
# ═══════════════════════════════════════════════════════════════
TRENDING_CACHE_SECONDS = 1800   # 30 minutes

# ═══════════════════════════════════════════════════════════════
# Tracked Categories
# ═══════════════════════════════════════════════════════════════
# Root-fix: narrow fetch universe — editorial quality over breadth
TRACKED_CATEGORIES = [
    {"slug": "politics",      "label": "Politics",      "emoji": "🏛️"},
    {"slug": "finance",       "label": "Finance",       "emoji": "📈"},
    {"slug": "geopolitics",   "label": "Geopolitics",   "emoji": "🌍"},
    {"slug": "sports",        "label": "Sports",        "emoji": "⚽"},
]

# Domain narrowing (polymarket_fetcher + main.py defensive gate)
DOMAIN_NARROWING_ENABLED = True
ALLOWED_DOMAIN_SLUGS = frozenset({"politics", "finance", "geopolitics", "sports"})
# Sports: soccer/football + American leagues — title/tag heuristics
SPORTS_DENYLIST_KEYWORDS = [
    "tennis", "atp", "wta", "grand slam", "wimbledon", "us open", "french open",
    "mma", "ufc", "bellator", "cricket", "ipl", "formula 1", "f1 ", " f1", "nascar",
    "esports", "dota", "cs2", "cs:go", "valorant", "lol ", " league of legends",
    "olympics", "track and field", "rugby league", "afl ", "australian rules",
]
SPORTS_ALLOWLIST_KEYWORDS = [
    "nfl", "nba", "mlb", "nhl", "mls", "ncaa", "ncaaf", "ncaab", "cfb", "cfl",
    "super bowl", "playoffs", "world cup", "champions league", "premier league",
    "epl", "la liga", "bundesliga", "serie a", "uefa", "fifa", "mls cup",
    "college football", "college basketball", "march madness",
]

# Editorial marketability gate (main.py — before tier pools)
# ═══════════════════════════════════════════════════════════════
# Boş döngü — politics/sports gündem hattı (tier havuzları boşken)
# Polymarket verisi + trend / narrative / spor başlık ipuçları; dış haber yok.
# ═══════════════════════════════════════════════════════════════
# Tetik: birincil tier’dan bu cycle’da başarılı yayın yoksa (havuz boş veya tüm adaylar elendi).
EMPTY_CYCLE_AGENDA_ENABLED = os.environ.get(
    "EMPTY_CYCLE_AGENDA_ENABLED", "true"
).lower() in ("1", "true", "yes", "on")
# İzlenen domain ile hizalı — gündem/popülarite şeridi (hacim birincil değil)
EMPTY_CYCLE_AGENDA_CATEGORIES = frozenset({"politics", "sports", "finance", "geopolitics"})
EMPTY_CYCLE_AGENDA_MIN_VOLUME_24H = 5_000
# Pulse NW çoğu 18–36 bandında; zayıf pulse’ı kesmek için taban (marketability ile uyumlu)
EMPTY_CYCLE_AGENDA_MIN_NW_SCORE = 18.0
EMPTY_CYCLE_AGENDA_MIN_TITLE_QUALITY = 0.38
# False: trend yoksa bile featured / fallback ile doldurulur
EMPTY_CYCLE_AGENDA_REQUIRE_TOPIC = False
EMPTY_CYCLE_AGENDA_SPORTS_TOPIC_USE_ALLOWLIST = True
# Her taramada en az bir yayın: 0 = saatler arası bekleme yok
EMPTY_CYCLE_AGENDA_MIN_HOURS_BETWEEN = 0.0
EMPTY_CYCLE_AGENDA_TOPIC_COOLDOWN_H = 0.0
EMPTY_CYCLE_AGENDA_MARKET_PULSE_MIN_VOL = 5_000
EMPTY_CYCLE_AGENDA_PULSE_QUALITY_GATE = 25.0   # 18 → 25: "2028 seçimi" gibi düşük değerli içerik geçmesin
EMPTY_CYCLE_AGENDA_BYPASS_SESSION_CAP = True

# Horizon gate: MARKET_PULSE için çözüm penceresi eşiği
# Bu saatten uzak market → yüksek NW skoru olmadan MARKET_PULSE olarak yayınlanmaz
MARKET_PULSE_MAX_HORIZON_HOURS = 60 * 24        # 60 gün: ötesi için yüksek NW skoru şart
MARKET_PULSE_HORIZON_BYPASS_SCORE = 55          # Bu skorun üstündeyse uzak vadeli de geçer

# Garanti döngü şeridi — birincil tier başarısız olunca; X saatlik kota (iç) isteğe bağlı baypas
GUARANTEED_CYCLE_PUBLISH_ENABLED = True
GUARANTEED_CYCLE_ALWAYS = True
GUARANTEED_CYCLE_IGNORE_HOURLY_QUOTA = True
GUARANTEED_CYCLE_MIN_VOLUME_24H = 5_000
GUARANTEED_CYCLE_BYPASS_GLOBAL_NIGHT = True
GUARANTEED_CYCLE_BYPASS_STORY_DEDUP = True
GUARANTEED_CYCLE_BYPASS_MARKET_COOLDOWN = True
GUARANTEED_CYCLE_BYPASS_MARKET_ID_DEDUP = False
# main.py market_pub proximity — her döngüde basılabilsin diye baypas
GUARANTEED_CYCLE_BYPASS_PROXIMITY_DEDUP = True
GUARANTEED_CYCLE_FALLBACK_ENABLED = True

EDITORIAL_MARKETABILITY_MIN_TITLE_QUALITY = 0.38
EDITORIAL_MARKETABILITY_MIN_NW_PULSE = 38.0
EDITORIAL_MARKETABILITY_MIN_VOL_NOISE = 25_000
EDITORIAL_MARKETABILITY_MIN_AUTH_LOW_CONTEXT = 40_000
EDITORIAL_MARKETABILITY_MIN_AUTH_SCORE_LOW_BUCKET = 18.0
EDITORIAL_MARKETABILITY_MIN_TITLE_LEN = 16

# Shape repetition penalty (main.py — candidate competition)
SHAPE_FINGERPRINT_RING_MAX = 24
SHAPE_REPEAT_SCORE_MULTIPLIER = 0.72

# Monetization / value nudge (small; does not override gates)
MONETIZATION_NUDGE_ENABLED = True
MONETIZATION_MAX_NUDGE = 6.0
MONETIZATION_AUTH_THRESHOLD = 35.0
MONETIZATION_STORY_BONUS = 2.0

# Meaning polish for editorial_language_text path (ai_rewriter)
USE_MEANING_POLISH_EDITORIAL = True

# 3-layer editorial transformation (meaning → realization → validation) before template/AI polish
EDITORIAL_TRANSFORMATION_LAYERS = os.environ.get(
    "EDITORIAL_TRANSFORMATION_LAYERS", "true"
).lower() in ("1", "true", "yes", "on")
MEANING_POLISH_MAX_TOKENS = 140

# ─────────────────────────────────────────────────────────────────────────────
# X Engagement — takip edilen hesaplara Polymarket context reply
# ─────────────────────────────────────────────────────────────────────────────

# Engagement modülü aktif/pasif
ENGAGEMENT_ENABLED = True

# Her kaç ana döngüde bir engagement çalışsın (5 döngü ≈ 25-35 dakika)
ENGAGEMENT_EVERY_N_CYCLES = 5

# Her çalışmada kaç hesap kontrol edilsin (rate limit güvenliği)
ENGAGEMENT_BATCH_SIZE = 8

# Tweet ↔ market eşleşmesi için minimum ortak anahtar kelime sayısı
ENGAGEMENT_MIN_KEYWORD_OVERLAP = 2

# Tweet metninde polymarket.com/event/... linki varsa önce o slug ile market seçilir (URL önceliği).
# Reply gövdesinde onların tweet'inden kısa "Re: …" köprüsü (ana haber dili değil).
ENGAGEMENT_TWEET_ANCHOR_ENABLED = True
ENGAGEMENT_TWEET_ANCHOR_MAX_CHARS = 90
# Hesap başına çekilen son tweet sayısı (API max 100; düşük tut rate için)
ENGAGEMENT_FETCH_MAX_TWEETS = 12

# Bu @username'lerde (küçük harf) reply'da tekrarlayan "leader %" yerine ek bağlam:
# 24s/total hacim, çözüme kalan süre, varsa son pp hareketi (ana post + kendi reply'leriyle aynı rakamı kopyalamaz).
ENGAGEMENT_ADDITIVE_MODE = True
ENGAGEMENT_ADDITIVE_USERNAMES = frozenset({
    "polymarket",
    "polymarketfc",
    "polymarketsport",
    "polymarkettrade",
    "polymarketmoney",
})
# Additive reply'da bazen news_context (her turda uzun metin yok — çeşitlilik)
ENGAGEMENT_ADDITIVE_USE_NEWS_CONTEXT = True

# Günlük maksimum reply sayısı
ENGAGEMENT_MAX_DAILY_REPLIES = 15

# ── LIKE engine ──────────────────────────────────────────────────────────────
# Her kaç ana döngüde bir like çalışsın (reply'dan sık: 3 döngü ≈ 15-21 dakika)
ENGAGEMENT_LIKE_EVERY_N_CYCLES = 3
# Her like döngüsünde kaç hesap taransın
ENGAGEMENT_LIKE_BATCH_SIZE = 12
# Günlük maksimum like sayısı (X rate limit: 1000/gün; güvenlik payıyla düşük tut)
ENGAGEMENT_MAX_DAILY_LIKES = 50

# ── FOLLOW engine ─────────────────────────────────────────────────────────────
# Her kaç ana döngüde bir follow çalışsın (15 döngü ≈ 75-105 dakika)
ENGAGEMENT_FOLLOW_EVERY_N_CYCLES = 15
# Her follow döngüsünde kaç hesap takip edilsin
ENGAGEMENT_FOLLOW_BATCH_SIZE = 5
# Günlük maksimum follow sayısı (X agresif follow tespitine karşı düşük tut)
ENGAGEMENT_MAX_DAILY_FOLLOWS = 20

# ── Saatlik kombine aksiyon limiti (reply + like + follow toplamı) ─────────────
# K4: burst engagement pattern tespitini önler
ENGAGEMENT_MAX_ACTIONS_PER_HOUR = 20

# ── Reply data gate eşikleri (K1) ─────────────────────────────────────────────
# Bu üç koşuldan biri sağlanmazsa like at, reply atma
ENGAGEMENT_REPLY_MIN_VOL        = 50_000   # 24h hacim eşiği ($50k)
ENGAGEMENT_REPLY_MIN_CHANGE_PP  = 3.0      # pp hareket eşiği

# ── Mention monitoring (Ö1) ────────────────────────────────────────────────────
# Her kaç ana döngüde bir mention cycle çalışsın
ENGAGEMENT_MENTION_EVERY_N_CYCLES = 5
# Bir çalışmada kaç mention çekilsin (X limit: 5-100)
ENGAGEMENT_MENTION_MAX_RESULTS    = 20

# ── Quote tweet (Ö2) ──────────────────────────────────────────────────────────
ENGAGEMENT_QUOTE_EVERY_N_CYCLES = 10
ENGAGEMENT_QUOTE_BATCH_SIZE     = 6
ENGAGEMENT_MAX_DAILY_QUOTES     = 3

# ── Followback (Ö3) ───────────────────────────────────────────────────────────
ENGAGEMENT_FOLLOWBACK_EVERY_N_CYCLES = 8

# ── F2: Negatif sentiment like filtresi ───────────────────────────────────────
# True: negatif kelime içeren tweetler like almaz (False: filtre devre dışı)
ENGAGEMENT_LIKE_NEGATIVE_SENTIMENT_FILTER = True

# ── F4: Telegram engagement raporu ────────────────────────────────────────────
# True: her engagement cycle sonunda (en az 1 reply atıldıysa) Telegram'a rapor gitar
ENGAGEMENT_TELEGRAM_REPORT_ENABLED = True

# Çalışma dizinindeki JSON (fetch_following_verified.py çıktısı) varsa tüm liste oradan okunur.
# Boş/ yoksa aşağıdaki yedek liste kullanılır. ENV: ENGAGEMENT_ACCOUNTS_JSON=/path/to.json
_ENGAGEMENT_ACCOUNTS_FALLBACK: list[dict] = [
    {"id": "1261335549215989760", "username": "Polymarket",      "name": "Polymarket"},
    {"id": "1691545709160304640", "username": "PolymarketFC",    "name": "Polymarket FC"},
    {"id": "1800266527247106048", "username": "PolymarketSport", "name": "Polymarket Sports"},
    {"id": "1965783030062022656", "username": "PolymarketTrade", "name": "Polymarket Traders"},
    {"id": "1938262633871822848", "username": "PolymarketMoney", "name": "Polymarket Money"},
    {"id": "1960960393473388544", "username": "predictionarc",   "name": "The Prediction Arc"},
    {"id": "1942365603685134336", "username": "poly_archive",    "name": "polymarket archive"},
]


def _load_engagement_accounts() -> list[dict]:
    """PolymarketTrade following verified JSON veya yedek 7 hesap."""
    name = os.environ.get(
        "ENGAGEMENT_ACCOUNTS_JSON",
        "engagement_from_following_verified.json",
    )
    base = os.path.dirname(os.path.abspath(__file__))
    path = name if os.path.isabs(name) else os.path.join(base, name)
    if not os.path.isfile(path):
        return list(_ENGAGEMENT_ACCOUNTS_FALLBACK)
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return list(_ENGAGEMENT_ACCOUNTS_FALLBACK)
    out: list[dict] = []
    for u in raw:
        if not isinstance(u, dict) or not u.get("id"):
            continue
        out.append({
            "id": str(u["id"]),
            "username": str(u.get("username") or ""),
            "name": str(u.get("name") or ""),
        })
    return out if out else list(_ENGAGEMENT_ACCOUNTS_FALLBACK)


ENGAGEMENT_ACCOUNTS: list[dict] = _load_engagement_accounts()

