"""
Polymarket ham başlık / soru metnini haber diline çevirir.

Sözleşme: Rakamlar, yüzdeler, para ve tarihler veri kaynağından birebir kalır.
Metin olarak kullanılan market sorusu ise birebir kopyalanmaz; cümle içinde
anlamlı bir özne / etiket üretilir (muhabir tonu, platform cümlesi değil).
"""
from __future__ import annotations

import re

# Tek kelimelik outcome etiketleri — dönüştürme yok
_SIMPLE_OUTCOMES = frozenset(
    {x.lower() for x in ("yes", "no", "other", "none", "pass", "fail")}
)


def naturalize_polymarket_label(raw: str | None, *, max_chars: int = 96) -> str:
    """
    Soru cümlesi veya uzun market başlığını yayın metnine uygun kısa etikete indirger.

    - Son soru ünlem işaretlerini kaldırır
    - "Will / Is / Does ..." gibi soru öneklerini düşürür
    - Oyuncu/ülke çiftlerinde " x " → tire (–) ile okunur bağlar
    - Gereksiz çoklu nokta/ellipsis temizler
    - "N (M bps)" → "N cut(s)" / "No cuts" (faiz kararı market etiketleri)
    """
    if raw is None:
        return "this market"
    s = str(raw).strip()
    if not s:
        return "this market"

    low = s.lower().strip("?.!")
    if low in _SIMPLE_OUTCOMES:
        return s[:1].upper() + s[1:].lower() if len(s) <= 3 else s

    # "N (M bps)" → okunabilir faiz etiketi
    _bps = re.match(r"^(\d+)\s*\((\d+)\s*bps\)$", s.strip(), re.I)
    if _bps:
        n = int(_bps.group(1))
        if n == 0:
            return "No cuts"
        return "1 cut" if n == 1 else f"{n} cuts"

    # "N+ (M+ bps)" or "5+" variants
    _bps_plus = re.match(r"^(\d+)\+\s*\((\d+)\+?\s*bps\)$", s.strip(), re.I)
    if _bps_plus:
        n = int(_bps_plus.group(1))
        return f"{n}+ cuts"

    # Polymarket placeholder artefaktları: "by.:", "hit__", "reach__", "touch__"
    s = re.sub(r"\s+(?:hit|reach|touch)__\b.*", "", s, flags=re.I).strip()
    s = re.sub(r"\s+by\.\:.*", "", s, flags=re.I).strip()

    s = re.sub(r"[\?\!]+$", "", s).strip()
    s = re.sub(r"\.{2,}", " ", s).strip()
    s = re.sub(
        r"^(?:Will|Does|Is|Can|Has|Are|Do|Should|Could|Would)\s+(?:the\s+)?",
        "",
        s,
        flags=re.I,
    ).strip()

    # "Russia x Ukraine ..." → "Russia–Ukraine ..." (sadece iki kelime arası x)
    s = re.sub(
        r"\b([A-Za-z][A-Za-z\-]{1,40})\s+x\s+([A-Za-z][A-Za-z\-]{1,40})\b",
        r"\1–\2",
        s,
    )

    s = re.sub(r"\s+", " ", s).strip()

    if len(s) > max_chars:
        s = s[: max_chars].rsplit(" ", 1)[0].rstrip(",;") + "…"

    return s or "this market"
