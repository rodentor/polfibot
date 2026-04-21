"""
editorial_root_layers.py — Sözleşmeli, bileşen bazlı kök editoryal + Polymarket-native zekâ.

Mimari: gizli serbest değişken yok; her geçiş açık girdi/çıktı; kısmi hata = yalnızca
o bileşen için fallback + sağlık kaydı. Tüm katmanın sessizce çökmesi yok.
"""

from __future__ import annotations

import difflib
import hashlib
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import config as cfg
from logger_config import bot_logger
from editorial_contracts import ensure_numeric_score, json_safe

STORY_STATE_FILE = "story_editorial_state.json"
MARKET_FAMILY_STATE_FILE = "market_family_state.json"

_POLY_MULT_MIN = 0.55
_POLY_MULT_MAX = 1.18

_RES_IMMINENT_H = 24.0
_RES_NEAR_H = 72.0
_RES_MID_H = 168.0

_MACRO_KW = (
    "fed ", "fed rate", "federal reserve", "cpi", "inflation", "recession",
    "gdp", "unemployment", "rate cut", "rate hike", "interest rate",
    "treasury", "jobs report", "nonfarm", "fomc",
)
_CRYPTO_MAJOR_KW = (
    "bitcoin", "btc", "ethereum", "eth", "solana", "sol ",
    "coinbase", "blackrock", "etf",
)

# ── Canonical title API (no ad-hoc `titles` lists) ───────────────────────────


def get_event_title(event: dict) -> str:
    """Tek kaynak: market veya title alanı."""
    if not isinstance(event, dict):
        return ""
    return (event.get("market") or event.get("title") or "").strip()


def get_batch_titles(batch_events: list[dict]) -> list[str]:
    """Batch için deterministik başlık listesi — dış kapsamdan `titles` yok."""
    if not batch_events:
        return []
    return [get_event_title(e) for e in batch_events]


def get_family_title_candidates(
    event: dict,
    batch_events: list[dict],
    family_state: dict[str, Any],
) -> list[str]:
    """Aynı family_id + state canonical + batch eşleşen başlıklar."""
    out: list[str] = []
    fid = event.get("market_family_id")
    if fid:
        fam = (family_state.get("families") or {}).get(fid) or {}
        ct = fam.get("canonical_title")
        if ct:
            out.append(str(ct))
    for e in batch_events:
        if e is event:
            continue
        if e.get("market_family_id") == fid and fid:
            t = get_event_title(e)
            if t:
                out.append(t)
    seen: set[str] = set()
    uniq: list[str] = []
    for t in out:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def _norm_title(title: str) -> str:
    t = (title or "").lower()
    t = re.sub(r"[^\w\s]", " ", t)
    return " ".join(t.split())


# ── Input contract (normalized dict — tek kez oluşturulur) ─────────────────────


def build_editorial_root_context(
    batch_events: list[dict],
    story_state: dict[str, Any],
    family_state: dict[str, Any],
    category_weights: dict[str, float],
    market_weights: dict[str, float],
    archive_slice: list[dict] | None,
    now_ts: float,
) -> dict[str, Any]:
    """
    Tüm geçişler için açık bağlam. archive_slice şimdilik isteğe bağlı (gelecek kullanım).
    """
    return {
        "batch_events": batch_events,
        "story_state": story_state,
        "family_state": family_state,
        "category_weights": category_weights if isinstance(category_weights, dict) else {},
        "market_weights": market_weights if isinstance(market_weights, dict) else {},
        "archive_slice": archive_slice if isinstance(archive_slice, list) else [],
        "now_ts": float(now_ts),
        "batch_titles": get_batch_titles(batch_events),
    }


@dataclass
class ComponentResult:
    """Tek bileşen çıktısı: değer + kaynak + sağlık."""

    value: Any
    source: str  # "inferred" | "fallback"
    status: str  # "ok" | "degraded"


def _pass_log(pass_name: str, status: str, detail: str = "") -> None:
    extra = f" {detail}" if detail else ""
    bot_logger.info(f"[EditorialRootPass] pass={pass_name} status={status}{extra}")


def _run_pass(
    pass_name: str,
    fn: Callable[..., Any],
    default: Any,
    *,
    log_exc: bool = True,
    **fn_kwargs: Any,
) -> ComponentResult:
    """Bileşen yerel hata: yalnızca bu geçiş fallback; katman çökmez."""
    try:
        val = fn(**fn_kwargs)
        _pass_log(pass_name, "ok")
        return ComponentResult(val, "inferred", "ok")
    except Exception as e:
        if log_exc:
            bot_logger.warning(
                f"[EditorialRootPass] pass={pass_name} status=degraded "
                f"exc={type(e).__name__} reason={e!s}"
            )
        return ComponentResult(default, "fallback", "degraded")


def _merge_health(
    health: dict[str, str],
    source_map: dict[str, str],
    failed: list[str],
    applied: list[str],
    component: str,
    cr: ComponentResult,
) -> None:
    health[component] = cr.status
    source_map[component] = cr.source
    applied.append(component)
    if cr.status == "degraded":
        failed.append(component)


# ── Story / family / time (mevcut mantık, açık parametrelerle) ─────────────────


def map_coverage_bucket(event: dict) -> str:
    cat = (event.get("category") or event.get("cat_slug") or "").lower()
    blob = " ".join([
        get_event_title(event),
        (event.get("description") or ""),
    ]).lower()

    if cat == "crypto":
        vol = float(event.get("volume24h") or 0)
        if vol >= 250_000 or any(k in blob for k in _CRYPTO_MAJOR_KW):
            return "crypto_major"
        return "crypto_noise"

    if cat == "politics":
        return "politics"
    if cat == "geopolitics":
        return "geopolitics"
    if cat == "sports":
        return "sports"

    if cat == "finance":
        if any(k in blob for k in _MACRO_KW):
            return "macro"
        return "finance"

    if cat in ("business",):
        return "economy"

    if cat == "world" and any(k in blob for k in _MACRO_KW):
        return "macro"
    if cat == "world":
        return "geopolitics"

    if any(k in blob for k in _MACRO_KW):
        return "macro"

    return "misc"


def coverage_weight(event: dict) -> float:
    b = map_coverage_bucket(event)
    cp = cfg.COVERAGE_PRIORITY
    return float(cp.get(b, cp["misc"]))


def _end_bucket(event: dict) -> str:
    raw = event.get("raw_data") or {}
    end = event.get("end_date") or raw.get("endDate") or raw.get("closeTime") or ""
    if not end:
        return "open"
    try:
        return end[:10] if len(end) >= 10 else end[:8]
    except Exception:
        return "open"


def _story_fingerprint(event: dict) -> str:
    cat = (event.get("category") or "").lower()
    nt = _norm_title(get_event_title(event))[:96]
    return f"{cat}|{nt}|{_end_bucket(event)}"


def _make_story_id(event: dict) -> str:
    fp = _story_fingerprint(event)
    return hashlib.sha256(fp.encode("utf-8")).hexdigest()[:14]


def _match_existing_cluster(
    norm_title: str,
    category: str,
    clusters: dict[str, dict[str, Any]],
) -> str | None:
    best_id = None
    best_r = 0.0
    for sid, meta in clusters.items():
        if (meta.get("category") or "").lower() != category.lower():
            continue
        core = meta.get("title_core") or ""
        r = difflib.SequenceMatcher(None, norm_title[:80], core[:80]).ratio()
        if r > best_r:
            best_r = r
            best_id = sid
    if best_id is not None and best_r >= 0.55:
        return best_id
    return None


def load_story_state() -> dict[str, Any]:
    data = cfg.safe_json_load(STORY_STATE_FILE, default=dict)
    if not isinstance(data, dict):
        return {"clusters": {}, "story_last_publish_ts": {}, "story_aliases": {}}
    data.setdefault("clusters", {})
    data.setdefault("story_last_publish_ts", {})
    data.setdefault("story_aliases", {})
    return data


def save_story_state(state: dict[str, Any]) -> None:
    cfg.atomic_json_write(STORY_STATE_FILE, state)


def load_family_state() -> dict[str, Any]:
    data = cfg.safe_json_load(MARKET_FAMILY_STATE_FILE, default=dict)
    if not isinstance(data, dict):
        return {"families": {}, "price_snapshots": {}, "family_aliases": {}}
    data.setdefault("families", {})
    data.setdefault("price_snapshots", {})
    data.setdefault("family_aliases", {})
    return data


def save_family_state(state: dict[str, Any]) -> None:
    cfg.atomic_json_write(MARKET_FAMILY_STATE_FILE, state)


def _parse_event_end_dt(event: dict) -> datetime | None:
    raw = event.get("raw_data") or {}
    s = event.get("end_date") or raw.get("endDate") or raw.get("closeTime") or ""
    if not s or not isinstance(s, str):
        return None
    s = s.strip()
    try:
        s_iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(s_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def hours_to_resolution(event: dict) -> float | None:
    end = _parse_event_end_dt(event)
    if not end:
        return None
    return max(0.0, (end - datetime.now(timezone.utc)).total_seconds() / 3600.0)


def resolution_band(hours: float | None) -> str:
    if hours is None:
        return "unknown"
    if hours <= _RES_IMMINENT_H:
        return "imminent"
    if hours <= _RES_NEAR_H:
        return "near"
    if hours <= _RES_MID_H:
        return "mid"
    return "far"


def resolution_score_multiplier(band: str, abs_change: float) -> float:
    ac = abs_change
    if band == "imminent":
        return 1.08 if ac < 0.08 else 1.05
    if band == "near":
        return 1.05 if ac < 0.08 else 1.03
    if band == "mid":
        return 1.0
    if band == "far":
        return 0.96 if ac < 0.06 else 1.0
    return 1.0


def _sig_tokens(title: str) -> tuple[str, ...]:
    toks = [w for w in _norm_title(title).split() if len(w) > 2]
    return tuple(sorted(set(toks))[:12])


def _event_market_id(ev: dict) -> str:
    return str(ev.get("id") or (ev.get("raw_data") or {}).get("id") or "")


def _union_find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def _union_merge(parent: list[int], i: int, j: int) -> None:
    ri, rj = _union_find(parent, i), _union_find(parent, j)
    if ri != rj:
        parent[rj] = ri


def _family_id_fallback_single(event: dict) -> str:
    cat = (event.get("category") or "x").lower()
    nt = _norm_title(get_event_title(event))
    eb = _end_bucket(event)
    raw = f"{cat}|{nt}|{eb}"
    return "fam_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:14]


def assign_market_family_ids_impl(
    events: list[dict],
    family_state: dict[str, Any],
) -> None:
    """Aile ataması — batch içi union-find; `titles` yok."""
    n = len(events)
    if n == 0:
        return
    parent = list(range(n))

    def _end_key(ev: dict) -> str:
        return _end_bucket(ev)

    for i in range(n):
        for j in range(i + 1, n):
            a, b = events[i], events[j]
            ca = (a.get("category") or "").lower()
            cb = (b.get("category") or "").lower()
            if ca != cb or not ca:
                continue
            if _end_key(a) != _end_key(b):
                ea, eb = _parse_event_end_dt(a), _parse_event_end_dt(b)
                if ea and eb:
                    dh = abs((ea - eb).total_seconds()) / 3600.0
                    if dh > 48:
                        continue
                else:
                    continue
            ta = _norm_title(get_event_title(a))[:100]
            tb = _norm_title(get_event_title(b))[:100]
            if not ta or not tb:
                continue
            r = difflib.SequenceMatcher(None, ta, tb).ratio()
            tok_a, tok_b = set(_sig_tokens(ta)), set(_sig_tokens(tb))
            overlap = len(tok_a & tok_b) / max(len(tok_a | tok_b), 1)
            if r >= 0.48 or overlap >= 0.28:
                _union_merge(parent, i, j)

    roots: dict[int, list[int]] = {}
    for i in range(n):
        r = _union_find(parent, i)
        roots.setdefault(r, []).append(i)

    fam_registry = family_state.setdefault("families", {})
    family_state.setdefault("family_aliases", {})
    for _root, idxs in roots.items():
        rep = events[idxs[0]]
        cat = (rep.get("category") or "x").lower()
        eb = _end_bucket(rep)
        core = _norm_title(get_event_title(rep))[:80]
        raw_fp = "|".join(sorted({_event_market_id(events[i]) for i in idxs})) + f"|{cat}|{eb}"
        fid = "fam_" + hashlib.sha256(raw_fp.encode("utf-8")).hexdigest()[:14]
        for i in idxs:
            events[i]["market_family_id"] = fid
        meta = fam_registry.setdefault(fid, {})
        meta["canonical_title"] = meta.get("canonical_title") or core
        meta["category"] = cat
        meta["end_bucket"] = eb
        meta["last_seen"] = time.time()
        mids = set(meta.get("member_market_ids", []))
        for i in idxs:
            mid = _event_market_id(events[i])
            if mid:
                mids.add(mid)
        meta["member_market_ids"] = list(mids)[:500]


def pass_family_inference_batch(
    events: list[dict],
    family_state: dict[str, Any],
) -> ComponentResult:
    try:
        assign_market_family_ids_impl(events, family_state)
        for ev in events:
            if not ev.get("market_family_id"):
                ev["market_family_id"] = _family_id_fallback_single(ev)
        return ComponentResult(True, "inferred", "ok")
    except Exception as e:
        bot_logger.warning(
            f"[EditorialRootPass] pass=family_inference status=degraded "
            f"exc={type(e).__name__} reason={e!s}"
        )
        for ev in events:
            ev["market_family_id"] = _family_id_fallback_single(ev)
        return ComponentResult(False, "fallback", "degraded")


def _compute_move_quality_impl(event: dict) -> tuple[str, float]:
    vol = float(event.get("volume24h") or 0)
    liq = float(
        event.get("liquidity")
        or event.get("liquidityNum")
        or event.get("totalLiquidity")
        or 0
    )
    ch = abs(float(event.get("change") or 0))
    curr = float(event.get("curr_price") or event.get("new_price") or 0)
    prev = float(event.get("prev_price") or 0)

    reversal = bool(prev > 0 and curr > 0 and ch >= 0.04 and abs(curr - prev) > 0.08)

    thin = (
        ch >= 0.07
        and vol < 45_000
        and (liq < 25_000 or liq == 0)
    ) or (reversal and vol < 60_000)

    strong = vol >= 180_000 or (liq >= 90_000 and ch >= 0.04) or (vol >= 80_000 and ch >= 0.06)

    if strong and not thin:
        return "strong", 1.06
    if thin:
        return "thin", 0.90
    return "uncertain", 1.0


def _compute_flow_impl(event: dict) -> tuple[float, float, float, float, float]:
    vol = float(event.get("volume24h") or 0)
    prev_v = float(event.get("prev_vol24") or 0)
    liq = float(
        event.get("liquidity")
        or event.get("liquidityNum")
        or event.get("totalLiquidity")
        or max(vol * 0.08, 1.0)
    )
    prob_delta = abs(float(event.get("change") or 0))
    volume_delta = vol - prev_v
    trade_size_proxy = vol / max(liq, 1.0)

    fs = (
        min(1.0, math.log1p(trade_size_proxy) / 8.0) * 0.42
        + min(1.0, prob_delta * 6.0) * 0.38
        + min(1.0, abs(volume_delta) / max(vol, 1.0) * 4.0) * 0.20
    )
    fs = max(0.0, min(1.0, fs))
    flow_boost = 0.84 + 0.18 * fs
    return trade_size_proxy, volume_delta, prob_delta, fs, flow_boost


def _market_quality_impl(event: dict) -> tuple[float, float]:
    vol = float(event.get("volume24h") or 0)
    liq = float(
        event.get("liquidity")
        or event.get("liquidityNum")
        or event.get("totalLiquidity")
        or 0
    )
    spread = float(event.get("spread") or 0.5)
    raw = event.get("raw_data") or {}
    created = raw.get("createdAt") or raw.get("startDate") or ""
    age_days = 30.0
    if isinstance(created, str) and len(created) >= 10:
        try:
            cdt = datetime.fromisoformat(created.replace("Z", "+00:00"))
            age_days = max(1.0, (datetime.now(timezone.utc) - cdt).total_seconds() / 86400.0)
        except Exception:
            pass

    v_norm = min(math.log10(vol + 10.0) / math.log10(2_000_000.0), 1.0)
    l_norm = min(math.log10(liq + 100.0) / math.log10(5_000_000.0), 1.0) if liq > 0 else v_norm * 0.75
    spread_norm = max(0.0, min(1.0, 1.0 - min(spread, 0.5) * 2.0))
    age_norm = max(0.0, min(1.0, 1.0 - min(age_days, 365.0) / 365.0))
    part = min(1.0, (vol / max(liq, 1.0)) / 150.0)

    mq = 0.32 * v_norm + 0.28 * l_norm + 0.14 * spread_norm + 0.14 * age_norm + 0.12 * part
    mq = max(0.0, min(1.0, mq))
    mw = 0.74 + 0.26 * mq
    return mq, mw


def _title_quality_penalty_impl(title: str) -> tuple[float, float]:
    t = (title or "").strip()
    if len(t) < 18:
        return 0.35, 0.88
    vague = ("something", "various", "misc", "other outcome", "tbd")
    pen = 1.0
    low = t.lower()
    if any(v in low for v in vague):
        pen -= 0.08
    if low.count("?") >= 2 and len(t) > 80:
        pen -= 0.05
    if len(t.split()) < 5:
        pen -= 0.06
    tq = max(0.2, min(1.0, pen))
    return tq, 0.86 + 0.14 * tq


def _classify_move_type_impl(
    event: dict,
    move_quality: str,
    flow_strength: float,
    cascade_flag: bool,
) -> tuple[str, float]:
    ch = abs(float(event.get("change") or 0))
    vol = float(event.get("volume24h") or 0)
    prev_v = float(event.get("prev_vol24") or 0)
    rel_vd = abs(vol - prev_v) / max(vol, 1.0)

    if cascade_flag or flow_strength >= 0.5 or (move_quality == "strong" and ch >= 0.05):
        return "news", 1.06
    if ch < 0.035 and rel_vd < 0.08:
        return "repricing", 0.93
    if move_quality == "thin":
        return "noise", 0.95
    return "repricing", 0.98


def _duplicate_penalty_for_batch(events: list[dict]) -> dict[str, float]:
    by_fam: dict[str, list[dict]] = {}
    for ev in events:
        fid = ev.get("market_family_id") or "solo"
        by_fam.setdefault(fid, []).append(ev)
    out: dict[str, float] = {}
    for _fid, group in by_fam.items():
        if len(group) <= 1:
            mid = _event_market_id(group[0])
            out[mid] = 1.0
            continue
        sorted_g = sorted(
            group,
            key=lambda e: float(e.get("score", 0)),
            reverse=True,
        )
        for rank, ev in enumerate(sorted_g):
            mid = _event_market_id(ev)
            if rank == 0:
                out[mid] = 1.0
            else:
                cascade = bool(ev.get("cascade_flag"))
                out[mid] = 0.96 if cascade else 0.92
    return out


def pass_cascade_batch(events: list[dict]) -> None:
    for ev in events:
        ev["cascade_flag"] = False
    by_fam: dict[str, list[dict]] = {}
    for ev in events:
        fid = ev.get("market_family_id")
        if not fid:
            continue
        by_fam.setdefault(fid, []).append(ev)
    for group in by_fam.values():
        movers = sum(1 for e in group if abs(float(e.get("change") or 0)) >= 0.03)
        flag = movers >= 2
        for e in group:
            e["cascade_flag"] = flag


def pass_bridge_batch(events: list[dict], family_state: dict[str, Any]) -> None:
    """Köprü / dışlama — yalnızca `group` ve get_event_title; `titles` yok."""
    for ev in events:
        ev.setdefault("_bridge_market_ids", [])
        ev.setdefault("mutual_exclusion_hint", False)
    by_fam: dict[str, list[dict]] = {}
    for ev in events:
        fid = ev.get("market_family_id")
        if fid:
            by_fam.setdefault(fid, []).append(ev)
    neg = (" no ", " not ", " lose", " won't", " defeat")
    for group in by_fam.values():
        if len(group) < 2:
            continue
        mids = [_event_market_id(e) for e in group if _event_market_id(e)]
        norm_titles_in_group = [_norm_title(get_event_title(e)) for e in group]
        for ev in group:
            mid = _event_market_id(ev)
            others = [m for m in mids if m and m != mid]
            ev["_bridge_market_ids"] = others[:12]
            t0 = _norm_title(get_event_title(ev))
            mutual = len(group) >= 2 and any(
                any(n in nt for n in neg) for nt in norm_titles_in_group
            )
            ev["mutual_exclusion_hint"] = mutual


def assign_story_id(event: dict, state: dict[str, Any]) -> str:
    clusters: dict[str, dict[str, Any]] = state.setdefault("clusters", {})
    aliases: dict[str, str] = state.setdefault("story_aliases", {})
    cat = (event.get("category") or "general").lower()
    nt = _norm_title(get_event_title(event))
    raw_fp_id = _make_story_id(event)
    matched = _match_existing_cluster(nt, cat, clusters)
    if matched:
        if raw_fp_id != matched:
            aliases[raw_fp_id] = matched
        event["canonical_story_id"] = matched
        event["story_id_alias_from"] = raw_fp_id if raw_fp_id != matched else None
        meta = clusters[matched]
        meta["last_seen"] = time.time()
        meta["signal_count"] = int(meta.get("signal_count", 0)) + 1
        if len(nt) > len(meta.get("title_core", "")):
            meta["title_core"] = nt[:120]
        return matched

    sid = raw_fp_id
    event["canonical_story_id"] = sid
    event["story_id_alias_from"] = None
    if sid in clusters:
        meta = clusters[sid]
        meta["last_seen"] = time.time()
        meta["signal_count"] = int(meta.get("signal_count", 0)) + 1
        return sid

    clusters[sid] = {
        "title_core": nt[:120],
        "category": cat,
        "end_bucket": _end_bucket(event),
        "last_seen": time.time(),
        "signal_count": 1,
        "trend_score": 0.0,
    }
    return sid


def update_story_trend(event: dict, story_id: str, state: dict[str, Any]) -> float:
    clusters = state.setdefault("clusters", {})
    meta = clusters.setdefault(story_id, {})
    tr = float(meta.get("trend_score", 0.0))
    ch = abs(float(event.get("change") or 0))
    tr += 1.0
    if ch >= 0.05:
        tr += 2.0
    if ch >= 0.12:
        tr += 2.0
    prev = float(event.get("prev_vol24") or 0)
    vol = float(event.get("volume24h") or 0)
    if prev > 0 and vol / prev >= 2.0:
        tr += 1.5
    meta["trend_score"] = min(tr, 80.0)
    return meta["trend_score"]


def decay_story_clusters(state: dict[str, Any], max_age_s: float = 86400 * 5) -> None:
    now = time.time()
    clusters = state.get("clusters") or {}
    drop = [sid for sid, m in clusters.items() if now - float(m.get("last_seen", 0)) > max_age_s]
    for sid in drop:
        del clusters[sid]


def story_is_active(story_id: str, state: dict[str, Any]) -> bool:
    meta = (state.get("clusters") or {}).get(story_id) or {}
    sc = int(meta.get("signal_count", 0))
    tr = float(meta.get("trend_score", 0.0))
    last = float(meta.get("last_seen", 0))
    if time.time() - last > 72 * 3600:
        return False
    return sc >= 2 or tr >= 8.0


def compute_authority(
    event: dict,
    category_weights: dict[str, float],
    market_weights: dict[str, float],
) -> tuple[float, float]:
    vol = float(event.get("volume24h") or 0)
    vol_norm = min(math.log10(vol + 10.0) / math.log10(2_000_000.0), 1.0)
    liq = float(
        event.get("liquidity")
        or event.get("liquidityNum")
        or event.get("totalLiquidity")
        or 0
    )
    liq_norm = min(math.log10(liq + 100.0) / math.log10(5_000_000.0), 1.0) if liq > 0 else vol_norm * 0.85

    bucket = map_coverage_bucket(event)
    cat_imp = float(cfg.COVERAGE_PRIORITY.get(bucket, 0.35))

    mid = str(event.get("id") or (event.get("raw_data") or {}).get("id") or "")
    cat = (event.get("category") or "general").lower()
    mw = float(market_weights.get(mid, 1.0)) if mid else 1.0
    cw = float(category_weights.get(cat, 1.0))

    eng = (min(mw, 2.0) + min(cw, 2.0)) / 4.0

    authority_score = (
        0.34 * vol_norm
        + 0.12 * liq_norm
        + 0.22 * cat_imp
        + 0.22 * eng
        + 0.10 * min(vol / 1_000_000.0, 1.0)
    )
    authority_score = max(0.0, min(1.0, authority_score))

    authority_weight = 0.68 + 0.32 * authority_score
    return authority_score, authority_weight


def compute_noise_penalty(
    event: dict,
    story_id: str | None,
    state: dict[str, Any],
    seen_story_ids: list[str],
) -> float:
    p = 1.0
    vol = float(event.get("volume24h") or 0)
    if vol < 35_000:
        p *= 0.94
    ch = abs(float(event.get("change") or 0))
    et = event.get("type", "")
    if et == "MARKET_SHOCK" and ch < 0.03:
        p *= 0.9

    if story_id and seen_story_ids.count(story_id) > 1:
        p *= 0.88

    if vol < 50_000 and ch < 0.04 and et not in ("WHALE_ALERT", "NEW_LISTING"):
        p *= 0.93

    return max(p, 0.45)


def compute_story_boosts(story_id: str, state: dict[str, Any]) -> tuple[float, float]:
    meta = (state.get("clusters") or {}).get(story_id) or {}
    sc = int(meta.get("signal_count", 0))
    tr = float(meta.get("trend_score", 0.0))
    active = story_is_active(story_id, state)

    story_boost = 0.0
    if active:
        story_boost = min(22.0, 4.0 * math.log1p(sc) + 3.0)

    trend_boost = min(18.0, tr * 0.55)
    return story_boost, trend_boost


def major_probability_jump(event: dict) -> bool:
    ch = abs(float(event.get("change") or 0))
    return ch >= float(cfg.ROOT_LAYER_MAJOR_MOVE_ABS)


def qualifies_tier_a_selective(event: dict, final_score: float, authority_score: float) -> bool:
    et = event.get("type", "")
    if et in cfg.ROOT_LAYER_TIER_A_EXEMPT_TYPES:
        return True
    if final_score > float(cfg.ROOT_LAYER_TIER_A_MIN_SCORE):
        return True
    if event.get("story_active"):
        return True
    if authority_score >= float(cfg.ROOT_LAYER_HIGH_AUTHORITY_SCORE):
        return True
    if major_probability_jump(event):
        return True
    if event.get("cascade_flag") and float(event.get("flow_strength", 0)) >= 0.32:
        return True
    if event.get("move_type") == "news" and float(event.get("flow_strength", 0)) >= 0.38:
        return True
    return False


def _overall_status(failed: list[str], applied: list[str]) -> tuple[str, list[str]]:
    if not failed:
        return "ok", []
    if applied and len(failed) == len(applied):
        return "degraded", failed
    return "partial", failed


def validate_decision_log(d: dict[str, Any]) -> dict[str, Any]:
    """Ensure numeric scores and JSON-serializable decision_log."""
    out = dict(d)
    out["final_score"] = ensure_numeric_score(out.get("final_score"), 0.0)
    out["base_score"] = ensure_numeric_score(out.get("base_score"), 0.0)
    out["schema_version"] = 1
    return json_safe(out)


def _assemble_decision_log(
    *,
    s0: float,
    cov: float,
    auth_s: float,
    auth_w: float,
    noise: float,
    poly_mult: float,
    sb: float,
    tb: float,
    sid: str,
    story_active: bool,
    tier_ok: bool,
    cascade_b: float,
    bridge_b: float,
    s2: float,
    component_meta: dict[str, Any],
    poly_fields: dict[str, Any],
) -> dict[str, Any]:
    return {
        "base_score": round(s0, 4),
        "coverage_weight": round(cov, 4),
        "coverage_bucket": component_meta.get("coverage_bucket", ""),
        "authority_score": round(auth_s, 4),
        "authority_weight": round(auth_w, 4),
        "noise_penalty": round(noise, 4),
        "story_boost": round(sb, 4),
        "trend_boost": round(tb, 4),
        "story_id": sid,
        "story_active": story_active,
        "tier_a_selective_ok": tier_ok,
        "poly_mult": round(poly_mult, 4),
        "cascade_boost": round(cascade_b, 4),
        "bridge_boost": round(bridge_b, 4),
        "component_fallback_flags": component_meta.get("fallback_flags", {}),
        "component_health": component_meta.get("component_health", {}),
        "failed_components": component_meta.get("failed_components", []),
        "applied_components": component_meta.get("applied_components", []),
        "final_score": round(s2, 4),
        **{k: v for k, v in poly_fields.items() if k != "component_health"},
    }


def apply_root_editorial_layers(
    events: list[dict],
    state: dict[str, Any],
    category_weights: dict[str, float],
    market_weights: dict[str, float],
    archive_slice: list[dict] | None = None,
) -> None:
    """
    Ana giriş: istisna yükseltmez; batch/IO hataları loglanır, olaylar yine işlenir.
    """
    if not events:
        return

    now_ts = time.time()
    decay_story_clusters(state)

    family_state = load_family_state()
    ctx = build_editorial_root_context(
        events, state, family_state, category_weights, market_weights, archive_slice, now_ts
    )

    # ── Batch geçişleri (her biri kendi fallback'i) ───────────────────────────
    fam_cr = pass_family_inference_batch(events, family_state)
    _pass_log("family_inference", fam_cr.status)

    try:
        pass_cascade_batch(events)
        _pass_log("cascade_inference", "ok")
    except Exception as e:
        bot_logger.warning(
            f"[EditorialRootPass] pass=cascade_inference status=degraded exc={type(e).__name__}"
        )
        for ev in events:
            ev["cascade_flag"] = False

    try:
        pass_bridge_batch(events, family_state)
        _pass_log("bridge_exclusion", "ok")
    except Exception as e:
        bot_logger.warning(
            f"[EditorialRootPass] pass=bridge_exclusion status=degraded exc={type(e).__name__}"
        )
        for ev in events:
            ev.setdefault("_bridge_market_ids", [])
            ev.setdefault("mutual_exclusion_hint", False)

    dup_map: dict[str, float] = {}
    try:
        dup_map = _duplicate_penalty_for_batch(events)
        _pass_log("duplicate_inference", "ok")
    except Exception as e:
        bot_logger.warning(
            f"[EditorialRootPass] pass=duplicate_inference status=degraded exc={type(e).__name__}"
        )
        dup_map = {_event_market_id(ev): 1.0 for ev in events}

    seen_sids: list[str] = []

    for ev in events:
        failed: list[str] = []
        applied: list[str] = []
        fallback_flags: dict[str, bool] = {}
        health: dict[str, str] = {}
        source: dict[str, str] = {}  # component -> inferred|fallback

        s0 = float(ev.get("score", 0.0))

        cr_cov = _run_pass("coverage", lambda: coverage_weight(ev), 1.0)
        cov = float(cr_cov.value)
        _merge_health(health, source, failed, applied, "coverage", cr_cov)
        fallback_flags["coverage"] = cr_cov.source == "fallback"

        def _auth_pair() -> tuple[float, float]:
            return compute_authority(ev, ctx["category_weights"], ctx["market_weights"])

        cr_auth = _run_pass("authority", _auth_pair, (0.5, 0.84))
        if isinstance(cr_auth.value, tuple) and len(cr_auth.value) == 2:
            auth_s, auth_w = float(cr_auth.value[0]), float(cr_auth.value[1])
        else:
            auth_s, auth_w = 0.5, 0.84
        _merge_health(health, source, failed, applied, "authority", cr_auth)
        fallback_flags["authority"] = cr_auth.source == "fallback"

        sid = assign_story_id(ev, state)
        seen_sids.append(sid)
        tr = update_story_trend(ev, sid, state)
        ev["story_id"] = sid
        ev["story_trend_score"] = tr
        ev["story_active"] = story_is_active(sid, state)

        noise = compute_noise_penalty(ev, sid, state, seen_sids)
        sb, tb = compute_story_boosts(sid, state)

        # Poly bileşenleri — tek tek
        mqv = _run_pass("move_quality", lambda: _compute_move_quality_impl(ev), ("uncertain", 1.0))
        move_q, mq_mult = mqv.value if isinstance(mqv.value, tuple) else ("uncertain", 1.0)
        _merge_health(health, source, failed, applied, "move_quality", mqv)
        fallback_flags["move_quality"] = mqv.source == "fallback"

        fl = _run_pass("flow", lambda: _compute_flow_impl(ev), (0.0, 0.0, 0.0, 0.0, 1.0))
        tsp, vd, pd, fs, flow_boost = fl.value if isinstance(fl.value, tuple) else (0.0, 0.0, 0.0, 0.0, 1.0)
        _merge_health(health, source, failed, applied, "flow", fl)
        fallback_flags["flow"] = fl.source == "fallback"

        mqual = _run_pass("market_quality", lambda: _market_quality_impl(ev), (0.5, 0.87))
        mq_sc, mq_w = mqual.value if isinstance(mqual.value, tuple) else (0.5, 0.87)
        _merge_health(health, source, failed, applied, "market_quality", mqual)
        fallback_flags["market_quality"] = mqual.source == "fallback"

        tq_res = _run_pass(
            "title_quality",
            lambda: _title_quality_penalty_impl(get_event_title(ev)),
            (0.5, 1.0),
        )
        tq, title_pen = tq_res.value if isinstance(tq_res.value, tuple) else (0.5, 1.0)
        _merge_health(health, source, failed, applied, "title_quality", tq_res)
        fallback_flags["title_quality"] = tq_res.source == "fallback"

        hres = _run_pass("resolution", lambda: (hours_to_resolution(ev), resolution_band(hours_to_resolution(ev))), (None, "unknown"))
        h2r, band = hres.value if isinstance(hres.value, tuple) else (None, "unknown")
        res_mult = resolution_score_multiplier(band, abs(float(ev.get("change") or 0)))
        if hres.source == "fallback":
            res_mult = 1.0
        _merge_health(health, source, failed, applied, "resolution", hres)
        fallback_flags["resolution"] = hres.source == "fallback"

        dup_pen = dup_map.get(_event_market_id(ev), 1.0)

        cascade_b = 6.0 if ev.get("cascade_flag") else 0.0
        bridge_b = (
            2.5
            if (ev.get("_bridge_market_ids") and abs(float(ev.get("change") or 0)) >= 0.03)
            else 0.0
        )

        mtype = _run_pass(
            "move_type",
            lambda: _classify_move_type_impl(ev, move_q, fs, bool(ev.get("cascade_flag"))),
            ("repricing", 0.98),
        )
        mt, mt_mult = mtype.value if isinstance(mtype.value, tuple) else ("repricing", 0.98)
        _merge_health(health, source, failed, applied, "move_type", mtype)
        fallback_flags["move_type"] = mtype.source == "fallback"

        poly_mult = mq_mult * flow_boost * res_mult * dup_pen * mq_w * title_pen * mt_mult
        poly_mult = max(_POLY_MULT_MIN, min(_POLY_MULT_MAX, poly_mult))

        s1 = s0 * cov * auth_w * noise * poly_mult
        s2 = s1 + sb + tb + cascade_b + bridge_b

        ev["move_quality"] = move_q
        ev["flow_strength"] = fs
        ev["flow_boost"] = flow_boost
        ev["trade_size_proxy"] = tsp
        ev["volume_delta"] = vd
        ev["probability_delta"] = pd
        ev["time_to_resolution_h"] = h2r
        ev["time_to_resolution_band"] = band
        ev["market_quality_score"] = mq_sc
        ev["move_type"] = mt
        ev["duplicate_penalty"] = dup_pen
        ev["title_quality"] = tq
        ev["title_quality_penalty"] = title_pen

        overall, _f = _overall_status(failed, applied)

        ev["_editorial_root_health"] = {
            "family_inference": fam_cr.status,
            "component_health": dict(health),
            "component_source": dict(source),
        }
        ev["_editorial_root_status"] = {
            "overall": overall,
            "failed_components": list(failed),
            "applied_components": list(applied),
            "family_batch": fam_cr.status,
        }

        ev["_poly_native"] = {
            "market_family_id": ev.get("market_family_id"),
            "move_quality": move_q,
            "flow_strength": fs,
            "flow_boost": flow_boost,
            "trade_size_proxy": tsp,
            "volume_delta": vd,
            "probability_delta": pd,
            "time_to_resolution_h": h2r,
            "time_to_resolution_band": band,
            "resolution_mult": res_mult,
            "market_quality_score": mq_sc,
            "market_quality_weight": mq_w,
            "move_type": mt,
            "cascade_flag": bool(ev.get("cascade_flag")),
            "title_quality": tq,
            "title_quality_penalty": title_pen,
            "duplicate_penalty": dup_pen,
            "bridge_market_ids": ev.get("_bridge_market_ids") or [],
            "mutual_exclusion_hint": bool(ev.get("mutual_exclusion_hint")),
            "fallback_flags": fallback_flags,
        }

        tier_ok = qualifies_tier_a_selective(ev, s2, auth_s)
        ev["_tier_a_selective_ok"] = tier_ok
        ev["score"] = s2

        poly_fields_detail = {
            "market_family_id": ev.get("market_family_id"),
            "move_quality": move_q,
            "move_quality_source": mqv.source,
            "flow_strength": round(fs, 4),
            "flow_source": fl.source,
            "flow_boost": round(flow_boost, 4),
            "trade_size_proxy": round(tsp, 4),
            "volume_delta": round(vd, 2),
            "probability_delta": round(pd, 4),
            "time_to_resolution_h": round(h2r, 2) if h2r is not None else None,
            "time_to_resolution_band": band,
            "resolution_mult": round(res_mult, 4),
            "resolution_source": hres.source,
            "market_quality_score": round(mq_sc, 4),
            "market_quality_weight": round(mq_w, 4),
            "move_type": mt,
            "move_type_source": mtype.source,
            "cascade_flag": bool(ev.get("cascade_flag")),
            "title_quality": round(tq, 4),
            "title_quality_penalty": round(title_pen, 4),
            "title_quality_source": tq_res.source,
            "duplicate_penalty": round(dup_pen, 4),
        }

        ev["decision_log"] = validate_decision_log(
            _assemble_decision_log(
                s0=s0,
                cov=cov,
                auth_s=auth_s,
                auth_w=auth_w,
                noise=noise,
                poly_mult=poly_mult,
                sb=sb,
                tb=tb,
                sid=sid,
                story_active=ev["story_active"],
                tier_ok=tier_ok,
                cascade_b=cascade_b,
                bridge_b=bridge_b,
                s2=s2,
                component_meta={
                    "coverage_bucket": map_coverage_bucket(ev),
                    "fallback_flags": fallback_flags,
                    "failed_components": failed,
                    "applied_components": applied,
                    "component_health": dict(health),
                },
                poly_fields=poly_fields_detail,
            )
        )

        bot_logger.info(
            f"[EditorialRootStatus] overall={overall} failed={','.join(failed) if failed else 'none'} "
            f"story={sid} poly={poly_mult:.2f} final={s2:.1f}"
        )

    try:
        save_family_state(family_state)
    except Exception as e:
        bot_logger.error(f"[EditorialRoot] save_family_state failed: {type(e).__name__} {e}")

    try:
        save_story_state(state)
    except Exception as e:
        bot_logger.error(f"[EditorialRoot] save_story_state failed: {type(e).__name__} {e}")


# Geriye dönük isim
assign_market_family_ids = assign_market_family_ids_impl


def note_story_published(story_id: str | None, state: dict[str, Any] | None = None) -> None:
    if not story_id:
        return
    st = state if state is not None else load_story_state()
    m = st.setdefault("story_last_publish_ts", {})
    m[story_id] = time.time()
    save_story_state(st)


def editorial_cooldown_multiplier(event: dict) -> float:
    m = 1.0
    if event.get("story_active"):
        m = 0.62
    elif float(event.get("story_trend_score", 0)) >= 12.0:
        m = 0.72
    if event.get("cascade_flag"):
        m = min(m, 0.58)
    if event.get("_bridge_market_ids"):
        m = min(m, 0.85)
    # Gündem + continuity coverage: soft temporal relaxation (does not bypass cooldown)
    ce = event.get("coverage_engine") or {}
    try:
        relax_cov = float(ce.get("temporal_relaxation") or 0.0)
    except (TypeError, ValueError):
        relax_cov = 0.0
    ccov = event.get("continuity_coverage") or {}
    try:
        relax_cont = float(ccov.get("temporal_relaxation") or 0.0)
    except (TypeError, ValueError):
        relax_cont = 0.0
    ins = event.get("editorial_insertion") or {}
    try:
        relax_ins = float(ins.get("temporal_relaxation") or 0.0)
    except (TypeError, ValueError):
        relax_ins = 0.0
    relax = max(relax_cov, relax_cont, relax_ins)
    if relax > 0 and m < 1.0:
        m = min(1.0, m + (1.0 - m) * min(relax, 0.12))
    return m


def get_feedback_weights() -> tuple[dict[str, float], dict[str, float]]:
    try:
        from performance_tracker import PERF_FILE as _PF
    except Exception:
        _PF = "tweet_performance.json"
    data = cfg.safe_json_load(_PF, default=dict)
    if not isinstance(data, dict):
        return {}, {}
    cw = data.get("category_weights") if isinstance(data.get("category_weights"), dict) else {}
    mw = data.get("market_weights") if isinstance(data.get("market_weights"), dict) else {}
    out_c = {str(k): float(v) for k, v in cw.items()}
    out_m = {str(k): float(v) for k, v in mw.items()}
    return out_c, out_m
