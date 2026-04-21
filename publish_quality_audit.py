"""
Otomatik yayın kalitesi denetimi — post ↔ market ilişkisi.

Bot çalışırken başarılı X yayınlarında `compute_publish_quality_audit` çağrılır;
sonuç `news_archive.json` girdisine `quality_audit` alanı olarak yazılır.
Kullanıcının manuel tablo doldurmasına gerek yok.

Çoklu outcome: beklenen %, Gamma `markets[]` içindeki açık alt-market Yes
fiyatlarının maksimumu ile hizalanır (editoryal “leads at X%” ile aynı referans).
"""
from __future__ import annotations

import difflib
import json
import re
from typing import Any

import config as cfg

# Metindeki iddialı ifadeler — semantic uncertainty_flag ile çakışınca uyarı
_ASSERTIVE_WORDS = re.compile(
    r"\b(?:definitely|certainly|guaranteed|proves?|confirms? beyond doubt)\b",
    re.I,
)


def _sf(x: Any, default: float | None = None) -> float | None:
    try:
        if x is None:
            return default
        return float(x)
    except (TypeError, ValueError):
        return default


def _strip_url_for_compare(body: str) -> str:
    """URL sonekini kaldır — başlık benzerliği gövde üzerinden."""
    t = (body or "").strip()
    if "http://" in t or "https://" in t:
        t = re.sub(r"\s*https?://\S+\s*$", "", t).strip()
    return t


def _outcome_prices_list(obj: dict) -> list[float]:
    """Polymarket outcomePrices (liste veya JSON string)."""
    raw = obj.get("outcomePrices") or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    try:
        return [float(p) for p in raw]
    except Exception:
        return []


def _markets_list(event: dict) -> list:
    m = event.get("markets") or []
    if m:
        return m
    rd = event.get("raw_data")
    if isinstance(rd, dict):
        return rd.get("markets") or []
    return []


def _probability_leader_from_event(event: dict) -> tuple[int | None, str]:
    """
    Metnin anlattığı 'lider' olasılıkla aynı kaynak: çoklu outcome'ta alt-market
    Yes fiyatlarının maksimumu; yoksa üst outcomePrices veya curr_price.

    Dönüş: (yüzde tamsayı veya None, kaynak etiketi)
    """
    mkts = _markets_list(event)
    if mkts:
        best = 0.0
        for m in mkts:
            if m.get("closed") or m.get("resolved"):
                continue
            px = _outcome_prices_list(m)
            y = float(px[0]) if px else 0.0
            if y > best:
                best = y
        if best > 0:
            if best <= 1:
                return int(round(best * 100)), "multi_submarket_max_yes"
            return int(round(best)), "multi_submarket_max_yes"

    px = _outcome_prices_list(event)
    if len(px) >= 2:
        mx = max(px)
        if 0 < mx <= 1:
            return int(round(mx * 100)), "event_outcome_prices_max"
        if 1 < mx <= 100:
            return int(round(mx)), "event_outcome_prices_max"
    if len(px) == 1:
        p = float(px[0])
        if 0 <= p <= 1:
            return int(round(p * 100)), "event_top_level_price"
        if 1 < p <= 100:
            return int(round(p)), "event_top_level_price"

    for k in ("new_price", "curr_price", "prob", "price"):
        v = event.get(k)
        if v is None:
            continue
        f = _sf(v)
        if f is None:
            continue
        if 0 <= f <= 1:
            return int(round(f * 100)), f"event_field:{k}"
        if 1 < f <= 100:
            return int(round(f)), f"event_field:{k}"
    return None, "none"


def _percents_in_text(text: str) -> list[float]:
    return [float(m) for m in re.findall(r"(\d+(?:\.\d+)?)%", text)]


def _title_similarity_check(event: dict, body: str) -> dict[str, Any]:
    title = (event.get("market") or "").strip()
    t = _strip_url_for_compare(body)
    if not title or len(title) < 10:
        return {"status": "skip", "ratio": None, "reason": "short_or_empty_title"}
    ratio = difflib.SequenceMatcher(None, t.lower(), title.lower()).ratio()
    tq = float(event.get("title_quality") or 0.0)
    _cap = float(getattr(cfg, "NEAR_TITLE_COPY_RATIO_RELAXED", 0.93))
    _strict = float(getattr(cfg, "NEAR_TITLE_COPY_RATIO", 0.90))
    _min_tq = float(getattr(cfg, "NEAR_TITLE_RELAX_MIN_TITLE_QUALITY", 0.45))
    threshold = _cap if tq >= _min_tq else _strict
    if ratio >= threshold or t.lower() == title.lower():
        return {
            "status": "fail",
            "ratio": round(ratio, 4),
            "threshold": threshold,
            "reason": "near_title_copy",
        }
    if ratio >= threshold - 0.05:
        return {
            "status": "warn",
            "ratio": round(ratio, 4),
            "threshold": threshold,
            "reason": "high_title_overlap",
        }
    return {"status": "ok", "ratio": round(ratio, 4), "threshold": threshold}


def _probability_check(event: dict, body: str, e_type: str) -> dict[str, Any]:
    skip = {
        "CATEGORY_ROUNDUP",
        "MULTI_MARKET_CORRELATION",
    }
    if e_type in skip:
        return {"status": "skip", "reason": "signal_type_exempt"}
    exp, exp_src = _probability_leader_from_event(event)
    if exp is None:
        return {"status": "skip", "reason": "no_probability_in_event"}
    found = _percents_in_text(body)
    if not found:
        return {
            "status": "warn",
            "expected_pct": exp,
            "expected_source": exp_src,
            "found": [],
            "reason": "no_percent_token_in_text",
        }
    close = any(abs(p - float(exp)) <= 4.0 for p in found)
    if close:
        return {
            "status": "ok",
            "expected_pct": exp,
            "expected_source": exp_src,
            "found": found,
        }
    return {
        "status": "warn",
        "expected_pct": exp,
        "expected_source": exp_src,
        "found": found,
        "reason": "probability_mismatch",
    }


def _url_check(event: dict, body: str) -> dict[str, Any]:
    url = (event.get("url") or "").strip()
    if not url or "polymarket.com" not in url.lower():
        return {"status": "skip", "reason": "no_polymarket_url_in_event"}
    if "polymarket.com" in body.lower():
        return {"status": "ok"}
    return {"status": "warn", "reason": "polymarket_url_missing_in_text"}


def _volume_check(event: dict, body: str, e_type: str) -> dict[str, Any]:
    vol = _sf(event.get("volume24h") or event.get("volume"))
    if vol is None or vol < 25_000:
        return {"status": "skip", "reason": "low_or_missing_volume"}
    # $ veya hacim göstergesi (k/M)
    if re.search(r"\$[\d,]+|[\d,.]+[kKmMbB]\b", body):
        return {"status": "ok"}
    return {"status": "warn", "reason": "large_volume_but_no_dollar_token"}


def _whale_check(event: dict, body: str, e_type: str) -> dict[str, Any]:
    if e_type != "WHALE_ALERT":
        return {"status": "skip", "reason": "not_whale"}
    amt = _sf(event.get("whale_amount"))
    if amt is None or amt < 1_000:
        return {"status": "skip", "reason": "no_whale_amount"}
    b = body.replace(",", "")
    raw = str(int(round(amt)))
    # Tam tutar veya binlik kısaltma
    if raw in b or f"{int(round(amt / 1000))}k" in body.lower():
        return {"status": "ok", "whale_amount": amt}
    if re.search(r"\$\s*[\d,.]+", body) or re.search(r"\d+\.?\d*\s*k\b", body, re.I):
        return {"status": "ok", "whale_amount": amt, "note": "fuzzy_money_token"}
    return {"status": "warn", "whale_amount": amt, "reason": "whale_amount_not_obvious_in_text"}


def _semantic_check(event: dict, body: str) -> dict[str, Any]:
    sem = event.get("semantic")
    if not isinstance(sem, dict):
        return {"status": "skip", "reason": "no_semantic_attachment"}
    uf = bool(sem.get("uncertainty_flag"))
    if not uf:
        return {"status": "ok", "uncertainty_flag": False}
    if _ASSERTIVE_WORDS.search(body):
        return {
            "status": "warn",
            "uncertainty_flag": True,
            "reason": "assertive_language_under_uncertainty",
        }
    return {"status": "ok", "uncertainty_flag": True}


def compute_publish_quality_audit(event: dict, published_text: str) -> dict[str, Any]:
    """
    Tek bir yayın için deterministik denetim özeti döndürür (JSON-serializable).

    overall:
      - pass  — bariz sorun yok
      - warn  — iyileştirme fırsatı
      - review — metin/market uyumu şüpheli; inceleme önerilir
    """
    body = published_text or ""
    e_type = str(event.get("type") or "UNKNOWN")

    checks: dict[str, Any] = {
        "title_similarity": _title_similarity_check(event, body),
        "probability_in_text": _probability_check(event, body, e_type),
        "polymarket_url": _url_check(event, body),
        "volume_mention": _volume_check(event, body, e_type),
        "whale_amount": _whale_check(event, body, e_type),
        "semantic_alignment": _semantic_check(event, body),
    }

    score = 100.0
    if checks["title_similarity"].get("status") == "fail":
        score -= 30
    elif checks["title_similarity"].get("status") == "warn":
        score -= 12
    if checks["probability_in_text"].get("status") == "warn":
        score -= 18
    if checks["polymarket_url"].get("status") == "warn":
        score -= 8
    if checks["volume_mention"].get("status") == "warn":
        score -= 6
    if checks["whale_amount"].get("status") == "warn":
        score -= 10
    if checks["semantic_alignment"].get("status") == "warn":
        score -= 12

    score = max(0.0, min(100.0, score))

    if score >= 82:
        overall = "pass"
    elif score >= 60:
        overall = "warn"
    else:
        overall = "review"

    publish_path = event.get("_publish_path")

    summary_line = (
        f"overall={overall} score={score:.0f} "
        f"title={checks['title_similarity'].get('status')} "
        f"prob={checks['probability_in_text'].get('status')} "
        f"url={checks['polymarket_url'].get('status')}"
    )
    if publish_path:
        summary_line += f" path={publish_path}"

    return {
        "version": 1,
        "overall": overall,
        "score": round(score, 1),
        "signal_type": e_type,
        "summary_line": summary_line,
        "checks": checks,
        "publish_path": publish_path,
    }
