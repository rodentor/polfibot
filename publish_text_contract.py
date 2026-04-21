"""
Yayın metni sistem sözleşmesi (market / sinyal bağımsız)

Amaç: 7/24 üretimde tüm çıkış yollarının (şablon, AI polish, editorial language,
continuity, reply) aynı deterministik invariantlardan geçmesi. Örnek-özel düzeltme
yerine tek katman: onarılabilir kırık kalıplar + gözlemlenebilir uyarılar.

Bu modül ai_rewriter veya belirli bir sinyal tipine bağımlı olmamalıdır.
"""
from __future__ import annotations

import re
from typing import Any

import config as cfg

CONTRACT_VERSION = 1


def normalize_unicode_dashes(text: str) -> str:
    """
    Em dash (U+2014) ve en dash (U+2013) yayında kullanılmaz; düz ' - ' ile değiştirilir.
    Tüm X/Telegram gövdeleri apply_system_repairs veya post öncesi buradan geçmeli.
    """
    if not text:
        return text
    t = re.sub(r"\s*[\u2014\u2013]\s*", " - ", text)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


# (açıklama, regex flags, pattern, replacement) — sırayla uygulanır
_SYSTEM_REPAIR_RULES: tuple[tuple[str, int, str, str], ...] = (
    (
        "orphan_still_rather_than",
        re.I,
        r"\bstill\s+rather than\b",
        "still adjusting rather than",
    ),
    (
        "double_space_after_comma",
        0,
        r",\s{2,}",
        ", ",
    ),
)

# Onarımdan sonra hâlâ varsa uyarı (bloklamıyoruz; operasyonel süreklilik)
_STILL_RATHER_WARN = re.compile(r"\bstill\s+rather than\b", re.I)


def _compile_rules() -> list[tuple[str, re.Pattern, str]]:
    out: list[tuple[str, re.Pattern, str]] = []
    for name, flags, pat, repl in _SYSTEM_REPAIR_RULES:
        out.append((name, re.compile(pat, flags), repl))
    return out


_RULES = _compile_rules()


def apply_system_repairs(text: str) -> tuple[str, list[str]]:
    """Deterministik metin onarımları; uygulanan kural adlarını döndürür."""
    t = (text or "").strip()
    applied: list[str] = []
    t0 = t
    t = normalize_unicode_dashes(t)
    if t != t0:
        applied.append("unicode_dash_normalize")
    for name, rx, repl in _RULES:
        new_t, n = rx.subn(repl, t)
        if n:
            applied.append(name)
            t = new_t
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t, applied


def evaluate_integrity_warnings(text: str) -> list[str]:
    """Onarım sonrası kalan şüpheli kalıplar (log / arşiv meta için)."""
    t = text or ""
    warns: list[str] = []
    if _STILL_RATHER_WARN.search(t):
        warns.append("still_rather_than")
    return warns


def apply_publish_text_contract(
    text: str,
    event_data: dict | None = None,
    *,
    mode: str = "main",
) -> tuple[str, dict[str, Any]]:
    """
    Tüm yayın gövdeleri için tek giriş noktası (ana post veya reply gövdesi, URL hariç).

    Returns:
        (metin, meta) — meta: repairs, warnings, ok, contract_version, mode
    """
    if not getattr(cfg, "PUBLISH_TEXT_CONTRACT_ENABLED", True):
        return (text or "").strip(), {
            "contract_version": CONTRACT_VERSION,
            "skipped": True,
            "mode": mode,
        }

    repaired, repairs = apply_system_repairs(text)
    warnings = evaluate_integrity_warnings(repaired)
    ok = len(warnings) == 0

    meta: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "mode": mode,
        "repairs_applied": repairs,
        "integrity_warnings": warnings,
        "integrity_ok": ok,
    }
    if event_data is not None:
        try:
            # Ana metin ve reply aynı event üzerinde üretilebilir; üst üste binmesin
            event_data[f"_publish_text_contract_{mode}"] = meta
        except Exception:
            pass

    if warnings and getattr(cfg, "LOG_PUBLISH_CONTRACT_WARNINGS", True):
        try:
            import logging

            logging.getLogger("PolFiBot").warning(
                "[PublishTextContract] mode=%s warnings=%s preview=%s",
                mode,
                warnings,
                (repaired or "")[:160],
            )
        except Exception:
            pass

    return repaired, meta
