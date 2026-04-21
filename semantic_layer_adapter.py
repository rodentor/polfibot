"""
Polymarket anlam katmanı — fetch sonrası event dict'ine güvenli pipeline girdisi.
Öncelik: doğrudan event alanı → raw_data (Gamma best market) → Data API (isteğe bağlı) → güvenli türev.
"""

from __future__ import annotations

import datetime
import math
import os
import time
from typing import Any

import requests

from logger_config import bot_logger
import config as cfg
from polymarket_meaning.polymarket_pipeline import run_semantic_pipeline

# Data API /trades — batch içinde condition_id başına tek istek (dedup)
_semantic_http = requests.Session()
_TRADE_STATS_CACHE: dict[str, dict | None] = {}


def _env_bool(key: str, default: bool) -> bool:
    v = os.environ.get(key)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


# Varsayılan kapalı: çok sayıda event’te rate limit; SEMANTIC_FETCH_TRADES=1 ile açılır
SEMANTIC_FETCH_TRADES_DEFAULT = False


def _get_path(obj: Any, *keys: str, default: Any = None) -> Any:
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur if cur is not None else default


def _sf(x: Any, default: float = 0.0) -> float:
    try:
        if x is None:
            return default
        return float(x)
    except (TypeError, ValueError):
        return default


def _parse_ts_to_unix(ts: Any) -> float | None:
    """match_time: unix sn, ms veya ISO string."""
    if ts is None:
        return None
    if isinstance(ts, (int, float)):
        t = float(ts)
        if t > 1e12:
            t /= 1000.0
        return t if math.isfinite(t) else None
    s = str(ts).strip()
    if not s:
        return None
    try:
        if s.isdigit():
            t = float(s)
            if t > 1e12:
                t /= 1000.0
            return t
    except ValueError:
        pass
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _hours_until_end_from_raw(raw: dict) -> float | None:
    if not raw:
        return None
    try:
        from polymarket_fetcher import _hours_until_end

        h = _hours_until_end(raw)
        if h is not None and math.isfinite(h) and h > 0:
            return float(h)
    except Exception:
        pass
    end_str = raw.get("endDate") or raw.get("closeTime") or ""
    if not end_str:
        return None
    try:
        end_dt = datetime.datetime.fromisoformat(str(end_str).replace("Z", "+00:00"))
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=datetime.timezone.utc)
        return max(1.0, (end_dt - now_dt).total_seconds() / 3600.0)
    except Exception:
        return None


def _best_market(raw: dict) -> dict | None:
    markets = raw.get("markets") or []
    if not markets:
        return None
    return max(markets, key=lambda m: float(m.get("volume24hr") or 0), default=markets[0])


def _api_metrics_from_event(event: dict) -> dict:
    m = event.get("api_metrics")
    if isinstance(m, dict) and m:
        return m
    raw = event.get("raw_data") or {}
    if not raw:
        return {}
    try:
        from polymarket_fetcher import _extract_api_metrics

        return _extract_api_metrics(raw) or {}
    except Exception:
        return {}


def _midpoint_from_raw(raw: dict) -> float | None:
    if not raw:
        return None
    try:
        from polymarket_fetcher import _event_main_price

        p = _event_main_price(raw)
        if 0 < p < 1:
            return float(p)
    except Exception:
        pass
    return None


def _spread_from_metrics_and_market(api: dict, best_m: dict | None) -> tuple[float, str]:
    """
    Returns (spread, source_tag).
    """
    sp = _sf(api.get("spread"), None) if api else None
    if sp is not None and sp > 0:
        return float(min(0.5, max(sp, 0.0001))), "api_metrics.spread"
    bb = _sf(api.get("best_bid"), None)
    ba = _sf(api.get("best_ask"), None)
    if bb is not None and ba is not None and ba > bb:
        return float(min(0.5, max(ba - bb, 0.0001))), "bestBid/bestAsk"
    if best_m:
        bbm = _sf(best_m.get("bestBid"), None)
        bam = _sf(best_m.get("bestAsk"), None)
        if bbm is not None and bam is not None and bam > bbm:
            return float(min(0.5, max(bam - bbm, 0.0001))), "raw best_market bid/ask"
        sm = _sf(best_m.get("spread"), None)
        if sm is not None and sm > 0:
            return float(min(0.5, max(sm, 0.0001))), "raw best_market.spread"
    return 0.08, "fallback_default"


def _depth_from_orderbook_and_liquidity(
    event: dict,
    best_m: dict | None,
    vol: float,
) -> tuple[float, float, float, str]:
    """
    bid_depth, ask_depth, total_depth, source_tag
    """
    ob = event.get("orderbook_depth")
    buy_wall = _sf(isinstance(ob, dict) and ob.get("buy_wall_usd"), 0.0)
    sell_wall = _sf(isinstance(ob, dict) and ob.get("sell_wall_usd"), 0.0)
    if buy_wall + sell_wall >= 50:
        bd = max(buy_wall, 1.0)
        ad = max(sell_wall, 1.0)
        return bd, ad, bd + ad, "event.orderbook_depth (CLOB)"

    liq = None
    if best_m:
        liq = _sf(best_m.get("liquidity") or best_m.get("liquidityNum"), None)
    if liq is not None and liq >= 100:
        d = float(min(120_000.0, max(2000.0, liq)))
        return d * 0.5, d * 0.5, d, "raw best_market.liquidity"

    depth = max(2000.0, min(80_000.0, vol * 0.12 + 1000.0))
    return depth * 0.5, depth * 0.5, depth, "volume_proxy"


def _resolution_hours(event: dict, raw: dict | None) -> tuple[float, str]:
    h = event.get("hours_left")
    if h is not None:
        try:
            hh = float(h)
            if math.isfinite(hh) and hh > 0:
                return hh, "event.hours_left"
        except (TypeError, ValueError):
            pass
    if raw:
        he = _hours_until_end_from_raw(raw)
        if he is not None:
            return he, "raw endDate→hours"
    bot_logger.debug(
        "[SemanticInput] resolution_hours fallback=720h id=%s",
        str(event.get("id", ""))[:24],
    )
    return 720.0, "fallback_far"


def _trade_metrics_data_api(
    condition_id: str,
    *,
    now: float | None = None,
) -> dict | None:
    """
    {count_24h, last_price_yes, last_age_hours} veya None.
    """
    if not condition_id:
        return None
    t0 = now if now is not None else time.time()
    try:
        r = _semantic_http.get(
            f"{cfg.DATA_API_URL}/trades",
            params={"market": condition_id, "limit": 500},
            timeout=12,
        )
        r.raise_for_status()
        rows = r.json()
        if not isinstance(rows, list):
            return None
    except Exception as e:
        bot_logger.debug("[SemanticInput] Data API trades failed cid=%s: %s", condition_id[:16], e)
        return None

    cutoff = t0 - 86400.0
    count_24h = 0
    latest_ts: float | None = None
    latest_price: float | None = None

    for t in rows:
        ts = _parse_ts_to_unix(t.get("match_time") or t.get("timestamp"))
        if ts is None:
            continue
        if ts >= cutoff:
            count_24h += 1
        if latest_ts is None or ts > latest_ts:
            latest_ts = ts
            try:
                latest_price = float(t.get("price"))
            except (TypeError, ValueError):
                latest_price = None

    last_age = None
    if latest_ts is not None:
        last_age = max(0.0, (t0 - latest_ts) / 3600.0)

    return {
        "count_24h": int(count_24h),
        "last_price_yes": latest_price,
        "last_age_hours": last_age,
    }


def _get_trade_block(
    event: dict,
    raw: dict | None,
    *,
    fetch_enabled: bool,
    cache: dict[str, dict | None],
) -> tuple[int | None, float | None, float | None, str]:
    """
    trade_count, last_trade_price_yes, last_trade_age_hours, provenance.
    """
    # Doğrudan event (ileride fetcher bağlanırsa)
    tc = event.get("trade_count_24h")
    if tc is not None:
        try:
            n = int(max(0, float(tc)))
            bot_logger.debug(
                "[SemanticInput] trade_count from event field=%s id=%s",
                n,
                str(event.get("id", ""))[:20],
            )
            return n, None, None, "event.trade_count_24h"
        except (TypeError, ValueError):
            pass

    ltp = event.get("last_trade_price_yes")
    lta = event.get("last_trade_age_hours")
    if ltp is not None or lta is not None:
        return (
            None,
            _sf(ltp, None) if ltp is not None else None,
            _sf(lta, None) if lta is not None else None,
            "event last_trade fields",
        )

    bm = _best_market(raw) if raw else None
    cid = (
        str(event.get("conditionId") or "")
        or (str(bm.get("conditionId") or bm.get("id") or "") if bm else "")
        or str(_get_path(raw or {}, "conditionId") or "")
    ).strip()

    if fetch_enabled and cid:
        if cid not in cache:
            cache[cid] = _trade_metrics_data_api(cid)
        tm = cache[cid]
        if tm:
            bot_logger.debug(
                "[SemanticInput] Data API trades cid=%s count_24h=%s last_age_h=%s",
                cid[:16],
                tm.get("count_24h"),
                tm.get("last_age_hours"),
            )
            return (
                int(tm["count_24h"]),
                tm.get("last_price_yes"),
                tm.get("last_age_hours"),
                "data_api.trades",
            )
        bot_logger.debug(
            "[SemanticInput] Data API trades empty/unparseable cid=%s — last_trade unavailable",
            cid[:16],
        )
    elif fetch_enabled and not cid:
        bot_logger.debug(
            "[SemanticInput] SEMANTIC_FETCH_TRADES on but no conditionId id=%s",
            str(event.get("id", ""))[:20],
        )

    vol = _sf(event.get("volume24h") or event.get("volume24hr"), 0.0)
    proxy = int(max(1, min(50_000, vol / 2_000)))
    bot_logger.debug(
        "[SemanticInput] trade_count PROXIED from volume band=%s (fetch=%s cid=%s) id=%s",
        proxy,
        fetch_enabled,
        (cid[:12] + "…") if cid else "none",
        str(event.get("id", ""))[:20],
    )
    return proxy, None, None, "volume_proxy"


def build_pipeline_input_from_event(event: dict) -> dict:
    """
    polymarket_meaning.run_semantic_pipeline için girdi.
    """
    raw = event.get("raw_data") if isinstance(event.get("raw_data"), dict) else None
    api = _api_metrics_from_event(event)
    best_m = _best_market(raw) if raw else None

    vol = _sf(event.get("volume24h") or event.get("volume24hr"), 0.0)

    _rp = event.get("curr_price")
    if _rp is None:
        _rp = event.get("new_price")
    if _rp is None:
        _rp = event.get("old_price")
    mid_yes: float | None = None
    if _rp is not None:
        try:
            mid_yes = float(_rp)
        except (TypeError, ValueError):
            mid_yes = None
    mid_src = "event price fields"
    if mid_yes is None or not (0.0 < mid_yes < 1.0):
        mp = _midpoint_from_raw(raw) if raw else None
        if mp is not None:
            mid_yes = mp
            mid_src = "raw _event_main_price"
    if mid_yes is None:
        mid_yes = 0.5
        mid_src = "fallback 0.5"
        bot_logger.debug(
            "[SemanticInput] midpoint_yes fallback 0.5 id=%s",
            str(event.get("id", ""))[:24],
        )
    mid_yes = min(0.99, max(0.01, mid_yes))
    mid_no = 1.0 - mid_yes

    spread, spread_src = _spread_from_metrics_and_market(api, best_m)
    bot_logger.debug(
        "[SemanticInput] spread=%.4f source=%s id=%s",
        spread,
        spread_src,
        str(event.get("id", ""))[:16],
    )

    bid_depth, ask_depth, depth, depth_src = _depth_from_orderbook_and_liquidity(
        event, best_m, vol
    )
    bot_logger.debug(
        "[SemanticInput] depth=%.0f bid=%.0f ask=%.0f source=%s",
        depth,
        bid_depth,
        ask_depth,
        depth_src,
    )

    fetch_trades = _env_bool("SEMANTIC_FETCH_TRADES", SEMANTIC_FETCH_TRADES_DEFAULT)
    tc_block, ltp, lta, trade_src = _get_trade_block(
        event, raw, fetch_enabled=fetch_trades, cache=_TRADE_STATS_CACHE
    )

    trade_count_24h = int(tc_block) if tc_block is not None else 0

    last_trade_price = ltp
    last_trade_age = lta
    if last_trade_price is None and last_trade_age is None:
        if trade_src.startswith("data_api"):
            pass
        else:
            bot_logger.debug(
                "[SemanticInput] last_trade_price_yes/age unavailable (source=%s) id=%s",
                trade_src,
                str(event.get("id", ""))[:20],
            )

    res_h, res_src = _resolution_hours(event, raw)
    bot_logger.debug(
        "[SemanticInput] resolution_hours=%.1f source=%s id=%s",
        res_h,
        res_src,
        str(event.get("id", ""))[:16],
    )

    pipeline_input = {
        "spread_yes": float(spread),
        "bid_depth_yes": float(bid_depth),
        "ask_depth_yes": float(ask_depth),
        "orderbook_depth_yes": float(depth),
        "midpoint_price_yes": float(mid_yes),
        "midpoint_price_no": float(mid_no),
        "last_trade_price_yes": last_trade_price,
        "last_trade_age_hours": last_trade_age,
        "trade_count_24h": int(trade_count_24h),
        "resolution_hours": float(res_h),
    }
    pipeline_input["_provenance"] = {
        "midpoint": mid_src,
        "spread": spread_src,
        "depth": depth_src,
        "trades": trade_src,
        "resolution": res_src,
        "semantic_fetch_trades": fetch_trades,
    }
    return pipeline_input


def semantic_guard_prompt_block(semantic: dict) -> str:
    """editorial prompt'a eklenecek kısa güvenlik metni (boş olabilir)."""
    if not isinstance(semantic, dict):
        return ""
    lines: list[str] = []
    if semantic.get("uncertainty_flag"):
        lines.append(
            "- Microstructure uncertainty is elevated: avoid assertive or causal claims; "
            "report prices and volume as observations."
        )
    if semantic.get("headline_safe") is False:
        lines.append(
            "- Headline-safe is FALSE: no punchy or alarmist openers; one neutral factual clause; "
            "no 'breaking' posture."
        )
    if semantic.get("narrative_strength_cap") == "soft":
        lines.append(
            "- Narrative strength capped at SOFT: tentative phrasing (e.g. prices suggest, "
            "the line reads); avoid dramatic or definitive framing."
        )
    if semantic.get("probability_confidence") == "low":
        lines.append(
            "- Probability confidence LOW: do not imply the market 'knows' the outcome; "
            "frame as priced odds, not foregone conclusions."
        )
    if not lines:
        return ""
    return (
        "SEMANTIC SAFETY (orderbook/trade-derived — obey alongside DATA LOCK):\n"
        + "\n".join(lines)
    )


def attach_semantic_to_event(event: dict) -> None:
    """event['semantic'] doldurur; hata durumunda sessizce atlanır."""
    try:
        pin = build_pipeline_input_from_event(event)
        prov = pin.pop("_provenance", {})
        sem = run_semantic_pipeline(pin)
        event["semantic"] = sem
        event["_semantic_pipeline_input"] = pin
        event["_semantic_pipeline_provenance"] = prov
        bot_logger.info(
            "[SemanticLayer] id=%s q=%s conf=%s unc=%s headline_safe=%s cap=%s | "
            "spread=%s mid=%s trades=%s res=%s",
            str(event.get("id", ""))[:32],
            (event.get("market") or "")[:50],
            sem.get("probability_confidence"),
            sem.get("uncertainty_flag"),
            sem.get("headline_safe"),
            sem.get("narrative_strength_cap"),
            prov.get("spread"),
            prov.get("midpoint"),
            prov.get("trades"),
            prov.get("resolution"),
        )
    except Exception as e:
        bot_logger.warning("[SemanticLayer] attach failed for id=%s: %s", event.get("id"), e)


def attach_semantic_layer_to_events(events: list) -> None:
    global _TRADE_STATS_CACHE
    _TRADE_STATS_CACHE = {}
    for ev in events:
        if isinstance(ev, dict):
            attach_semantic_to_event(ev)
