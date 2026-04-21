"""
Okuyucu dostu metin — bot/ticker hissi azaltır.

- Em/en dash: publish_text_contract.normalize_unicode_dashes (ContentGuard son adımında)
  tüm gövdeyi ' - ' yapar; burada tekrar etmiyoruz.
- `28pp` → `28 percentage points` (açıklamasız kısaltma yok).
- `5.8x` çarpanı → `5.8 times` (`5.8x avg` → `5.8 times the average`).
- `24h` → `24-hour` (ör. `24-hour volume`).
- $663k / $3.5M gibi rakam biçimleri korunur (kelimeyle yazılmaz — ürün kararı).

Üretimde config.READER_COMFORT_ENABLED ile açılır; testlerde conftest ile varsayılan kapalı.
"""
from __future__ import annotations

import re

import config as cfg


def apply_reader_comfort(text: str) -> str:
    if not text or not getattr(cfg, "READER_COMFORT_ENABLED", True):
        return text

    t = text

    # Açıklamasız pp (probability points)
    t = re.sub(
        r"\b(\d+(?:\.\d+)?)pp\b",
        r"\1 percentage points",
        t,
        flags=re.IGNORECASE,
    )

    # Çarpan: 3x, 5.8x → times (kelime sınırı; harf+x değil)
    t = re.sub(r"\b(\d+(?:\.\d+)?)x\b", r"\1 times", t, flags=re.IGNORECASE)

    # "times avg" → tam ifade
    t = re.sub(r"\btimes\s+avg\b", "times the average", t, flags=re.IGNORECASE)

    # "in Nh" at end of sentence / before punctuation → "in N hours" (standalone)
    # e.g. "traded in 24h." → "traded in 24 hours."  but "in 24h volume" stays for rule below
    t = re.sub(r"\bin\s+(\d+)h\s*([.,!?\n])", lambda m: f"in {m.group(1)} hours{m.group(2)}", t)
    t = re.sub(r"\bin\s+(\d+)h\s*$", r"in \1 hours", t)
    # "24h ..." → "24-hour ..." (compound adjective before noun or any remaining position)
    t = re.sub(r"\b(\d+)h\b", r"\1-hour", t)

    # Çift boşluk / yanlış nokta dizisi
    t = re.sub(r"  +", " ", t)
    t = re.sub(r"\.\s+\.", ".", t)

    return t.strip()
