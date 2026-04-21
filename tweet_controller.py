import time
import json
import os
import difflib
from logger_config import bot_logger
import config as cfg
from editorial_engine import get_time_bracket


class TweetController:
    """
    Publishing Safety and Reliability Controller.
    Gatekeeper for all publishing actions (Telegram + X).

    Cooldown tiers per event type:
    - HIGH  (60 min): BREAKING, WHALE_ALERT, MARKET_SHOCK,
                       THRESHOLD_CROSS, MULTI_MARKET_CORRELATION
    - MID   (30 min): NEW_LISTING, EXPIRING_SOON, VOLUME_SURGE, MOMENTUM_SHIFT
    - LOW   (15 min): MARKET_PULSE
    - NONE   (0 min): CATEGORY_ROUNDUP
    """

    def __init__(self, archive_file=None):
        self.archive_file       = archive_file or cfg.ARCHIVE_FILE
        self.max_posts_per_hour = cfg.MAX_POSTS_PER_HOUR
        self._cache             = None
        self._cache_ts          = 0
        self._cache_ttl         = 30  # seconds

    def _load_recent_published(self, minutes=120):
        """Returns entries published within the last N minutes, with cache."""
        now = time.time()

        if self._cache is not None and (now - self._cache_ts) < self._cache_ttl:
            cutoff = now - minutes * 60
            return [e for e in self._cache if e["_ts"] >= cutoff]

        if not os.path.exists(self.archive_file):
            self._cache = []
            self._cache_ts = now
            return []

        try:
            with open(self.archive_file) as f:
                data = json.load(f)

            parsed = []
            for entry in data[-200:]:
                if "published" not in (entry.get("status") or ""):
                    continue
                try:
                    ts = time.mktime(
                        time.strptime(entry["timestamp"], "%Y-%m-%d %H:%M:%S")
                    )
                    entry["_ts"] = ts
                    parsed.append(entry)
                except Exception:
                    pass

            self._cache = parsed
            self._cache_ts = now

            cutoff = now - minutes * 60
            return [e for e in parsed if e["_ts"] >= cutoff]

        except Exception:
            return []

    def invalidate_cache(self):
        """Call after a new entry is written to the archive."""
        self._cache = None
        self._cache_ts = 0

    def _count_engagement_replies_last_hour(self) -> int:
        """
        Conflict 1 fix: engagement_state.json'daki reply action_log'undan
        son 1 saatteki reply sayısını döndürür. Tweet controller bu sayıyı
        ana post sayısına ekleyerek gerçek write quota kullanımını hesaplar.
        """
        try:
            import json as _json
            import time as _time
            _state_path = "engagement_state.json"
            if not os.path.exists(_state_path):
                return 0
            with open(_state_path) as f:
                st = _json.load(f)
            cutoff = _time.time() - 3600
            return sum(
                1 for e in st.get("action_log", [])
                if e.get("type") == "reply" and float(e.get("ts", 0)) >= cutoff
            )
        except Exception:
            return 0

    def _count_posts_last_hour(self):
        """Ana tweet + engagement reply toplamı — gerçek write quota kullanımı."""
        main_posts = len(self._load_recent_published(minutes=60))
        eng_replies = self._count_engagement_replies_last_hour()
        return main_posts + eng_replies

    def _market_posted_recently(self, market_name: str, minutes: int) -> bool:
        if not market_name:
            return False
        recent = self._load_recent_published(minutes=minutes)
        key = market_name.lower()[:40]
        for entry in recent:
            if key in entry.get("text", "").lower():
                return True
        return False

    def _is_text_duplicate(self, text1: str, text2: str) -> bool:
        ratio = difflib.SequenceMatcher(
            None, text1.lower(), text2.lower()
        ).ratio()
        return ratio > 0.85

    def evaluate(self, post_text, context=None, attempt_info=None):
        """Decides whether to POST, HOLD, REWRITE, or VERIFY_POSTED."""
        attempt_count   = attempt_info.get("attempt_count", 0)   if attempt_info else 0
        last_error      = attempt_info.get("last_error_code")     if attempt_info else None
        consecutive_503 = attempt_info.get("consecutive_503", 0)  if attempt_info else 0

        market_name = (context or {}).get("market", "")
        event_type  = (context or {}).get("type", "")
        reasoning   = []

        # 1. Transient error / phantom-post check
        if (last_error == 503 or "503" in str(last_error)) and consecutive_503 >= 2:
            reasoning.append(
                f"Last {consecutive_503} attempts failed with transient errors."
            )
            recent = self._load_recent_published(minutes=10)
            for post in recent:
                if self._is_text_duplicate(post_text, post.get("text", "")):
                    return {
                        "action": "HOLD",
                        "reasoning_summary": [
                            "Duplicate found after repeated 503 errors.",
                            "Phantom post prevention triggered.",
                        ],
                        "retry_strategy": "None. Already posted.",
                    }
            backoff = min(2 ** attempt_count, 30)
            return {
                "action": "VERIFY_POSTED",
                "reasoning_summary": [
                    f"No phantom post found after {consecutive_503} transient errors.",
                ],
                "retry_strategy": f"Backoff: {backoff}s. Attempt {attempt_count + 1}/6",
            }

        # 2. Hourly rate limit — time-bracket aware
        bracket = get_time_bracket()
        _bracket_limits = {
            "transatlantic":  cfg.MAX_POSTS_TRANSATLANTIC,
            "eu_morning":     cfg.MAX_POSTS_EU_MORNING,
            "us_evening":     cfg.MAX_POSTS_US_EVENING,
            "global_night":   cfg.MAX_POSTS_GLOBAL_NIGHT,
            "ap_morning":     cfg.AP_MORNING_RATE_LIMIT,  # FIX-7: AP bracket
        }
        _hour_limit = _bracket_limits.get(bracket, cfg.MAX_POSTS_PER_HOUR)

        # FIX-3: Kripto muafiyeti daraltıldı — yalnızca Tier A kripto sinyalleri muaf.
        # MARKET_PULSE, MOMENTUM_SHIFT, VOLUME_SURGE kripto için de rate limitlenir.
        # Muafiyetler: LIVE_SPORTS_SHOCK, hafta sonu sporu, popüler konu, kripto HIGH_SIGNAL
        _is_live_sports  = (event_type == "LIVE_SPORTS_SHOCK")
        _is_weekend      = cfg.now().weekday() in (5, 6)
        _is_sports       = (context or {}).get("category", "").lower() == "sports"
        _market_lower    = market_name.lower()
        _is_popular      = any(kw in _market_lower for kw in cfg.ALWAYS_RELEVANT_TOPICS)
        _is_crypto       = (context or {}).get("category", "").lower() == "crypto"
        # FIX-3: Kripto muafiyeti artık sadece yüksek öncelikli sinyal tiplerinde geçerli
        _crypto_high     = _is_crypto and event_type in cfg.HIGH_SIGNAL_TYPES
        _rate_exempt     = _is_live_sports or (_is_weekend and _is_sports) or _is_popular or _crypto_high
        _guaranteed_quota_bypass = (context or {}).get("_empty_cycle_agenda_lane") and getattr(
            cfg, "GUARANTEED_CYCLE_IGNORE_HOURLY_QUOTA", False
        )

        if not _guaranteed_quota_bypass and not _rate_exempt:
            posts_this_hour = self._count_posts_last_hour()
            if posts_this_hour >= _hour_limit:
                reasoning.append(
                    f"[{bracket}] Rate limit reached ({posts_this_hour}/{_hour_limit}/h)."
                )
                return {
                    "action": "HOLD",
                    "reasoning_summary": reasoning,
                    "retry_strategy": f"Wait for next hour window ({bracket} bracket).",
                }

        # 3. Market cooldown check
        # Tier 4 (editorial) overrides event-type cooldown when available
        _editorial_tier = (context or {}).get("_editorial_tier", "")
        _TIER_COOLDOWNS = {
            "TIER_1": 30,   # Breaking — hızlı akar
            "TIER_2": 45,   # Developing
            "TIER_3": 60,   # Signal
            "TIER_4": 90,   # Routine — seyrek
        }

        HIGH_TYPES = {
            "BREAKING", "LIVE_SPORTS_SHOCK", "MARKET_SHOCK", "WHALE_ALERT",
            "THRESHOLD_CROSS", "MULTI_MARKET_CORRELATION",
        }
        MID_TYPES = {
            "NEW_LISTING", "EXPIRING_SOON",
            "VOLUME_SURGE", "MOMENTUM_SHIFT",
        }
        LOW_TYPES  = {"MARKET_PULSE"}
        ZERO_TYPES = {"CATEGORY_ROUNDUP"}

        if _editorial_tier in _TIER_COOLDOWNS:
            cooldown_minutes = _TIER_COOLDOWNS[_editorial_tier]
        elif event_type in HIGH_TYPES:
            cooldown_minutes = 60
        elif event_type in MID_TYPES:
            cooldown_minutes = 30
        elif event_type in LOW_TYPES:
            cooldown_minutes = 15
        elif event_type in ZERO_TYPES:
            cooldown_minutes = 0
        else:
            cooldown_minutes = 30

        # Contrarian signal — cooldown yarıya in: anomali öne çıkar
        if (context or {}).get("_contrarian"):
            cooldown_minutes = max(cooldown_minutes // 2, 5)
            bot_logger.debug(f"[Contrarian] Cooldown halved → {cooldown_minutes}min")

        # Root editorial layers: aktif hikâye / yüksek trend → daha kısa bekleme (frekans artmaz, sıra hızlanır)
        _ed_mult = float((context or {}).get("_editorial_cooldown_mult", 1.0))
        if _ed_mult > 0 and _ed_mult < 1.0:
            cooldown_minutes = max(int(cooldown_minutes * _ed_mult), 5)
            bot_logger.debug(f"[EditorialRoot] Cooldown ×{_ed_mult:.2f} → {cooldown_minutes}min")

        _guaranteed_cd_bypass = (context or {}).get("_empty_cycle_agenda_lane") and getattr(
            cfg, "GUARANTEED_CYCLE_BYPASS_MARKET_COOLDOWN", False
        )
        if _guaranteed_cd_bypass:
            cooldown_minutes = 0

        if cooldown_minutes > 0 and self._market_posted_recently(market_name, minutes=cooldown_minutes):
            reasoning.append(
                f"Market '{market_name[:50]}' covered within last {cooldown_minutes} min."
            )
            return {
                "action": "HOLD",
                "reasoning_summary": reasoning,
                "retry_strategy": f"Wait {cooldown_minutes}-min cooldown.",
            }

        # FIX-11: Market ID semantic duplicate — son 60 dakikada aynı market_id yayınlandıysa HOLD
        # difflib kelime bazlıdır; aynı piyasa farklı kelimelerle yazılmış haberler atlanır.
        # main.py proximity dedup (market_pub:{id}) bunu kısmen hallediyor, ancak
        # controller katmanında da güvenlik ağı ekleniyor.
        _ctx_market_id = str((context or {}).get("id") or
                             (context or {}).get("raw_data", {}).get("id", "") or "")
        _bypass_mid_dedup = (context or {}).get("_empty_cycle_agenda_lane") and getattr(
            cfg, "GUARANTEED_CYCLE_BYPASS_MARKET_ID_DEDUP", False
        )
        if _ctx_market_id and not _bypass_mid_dedup:
            recent_60 = self._load_recent_published(minutes=60)
            for _prev in recent_60:
                if str(_prev.get("market_id", "")) == _ctx_market_id:
                    reasoning.append(
                        f"Market ID '{_ctx_market_id[:20]}' published within last 60 min (semantic dedup)."
                    )
                    return {
                        "action": "HOLD",
                        "reasoning_summary": reasoning,
                        "retry_strategy": "Wait 60-min market-id cooldown.",
                    }

        # 4. Length check (body + URL already truncated by ai_rewriter)
        if len(post_text) > cfg.TWEET_MAX_CHARS:
            return {
                "action": "REWRITE",
                "final_text": post_text[:cfg.TWEET_MAX_CHARS - 3] + "...",
                "reasoning_summary": [f"Post exceeds {cfg.TWEET_MAX_CHARS} characters."],
            }

        # 5. Approve
        return {
            "action": "POST",
            "final_text": post_text,
            "reasoning_summary": [
                "Cooldown clear.",
                "Rate limit OK.",
                "Approved.",
            ],
        }


tweet_controller = TweetController()
