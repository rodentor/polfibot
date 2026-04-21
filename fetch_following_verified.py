#!/usr/bin/env python3
"""
Bir X hesabının takip ettiklerini API ile çeker; doğrulanmış (verified) olanları
config.py ENGAGEMENT_ACCOUNTS formatında yazdırır.

Gerekli: api_key.env içinde OAuth 1.0a (X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN,
X_ACCESS_TOKEN_SECRET). X API planında GET /2/users/:id/following erişimi olmalı
(Basic ve üzeri; Free tier’da bu endpoint çoğu zaman kapalıdır).

Kullanım:
  python fetch_following_verified.py
  python fetch_following_verified.py --user-id 1965783030062022656
  python fetch_following_verified.py --include-unverified   # filtre yok, tüm takip

Kaynak: https://developer.twitter.com/en/docs/twitter-api/users/follows/api-reference/get-users-following
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv("api_key.env")

# Proje kökünden çalışsın
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from x_engagement import _load_creds, _x_get

# config.py ile aynı — PolymarketTrade
DEFAULT_SOURCE_USER_ID = "1965783030062022656"


def _is_verified(u: dict) -> bool:
    if u.get("verified") is True:
        return True
    vt = u.get("verified_type")
    if vt and str(vt).lower() not in ("none", ""):
        return True
    return False


def fetch_following_pages(user_id: str, creds: dict) -> list[dict]:
    """Tüm sayfaları çeker (max 1000/sayfa)."""
    all_rows: list[dict] = []
    pagination_token = None
    while True:
        params: dict = {
            "max_results": 1000,
            "user.fields": "id,name,username,verified,verified_type",
        }
        if pagination_token:
            params["pagination_token"] = pagination_token
        data = _x_get(f"users/{user_id}/following", params, creds)
        if not data:
            break
        chunk = data.get("data") or []
        for u in chunk:
            all_rows.append(
                {
                    "id": u["id"],
                    "username": u.get("username", ""),
                    "name": u.get("name", ""),
                    "verified": u.get("verified"),
                    "verified_type": u.get("verified_type"),
                }
            )
        meta = data.get("meta") or {}
        pagination_token = meta.get("next_token")
        if not pagination_token:
            break
    return all_rows


def main() -> None:
    ap = argparse.ArgumentParser(description="Takip listesinden verified hesapları listele")
    ap.add_argument(
        "--user-id",
        default=DEFAULT_SOURCE_USER_ID,
        help=f"Kaynak hesap user id (varsayılan PolymarketTrade={DEFAULT_SOURCE_USER_ID})",
    )
    ap.add_argument(
        "--include-unverified",
        action="store_true",
        help="Verified filtresi uygulama; tüm takip edilenleri yazdır",
    )
    args = ap.parse_args()

    creds = _load_creds()
    if not creds:
        print("Hata: OAuth kimlik bilgisi yok (api_key.env).", file=sys.stderr)
        sys.exit(1)

    print(f"Kaynak user_id={args.user_id} — takip listesi çekiliyor...", file=sys.stderr)
    rows = fetch_following_pages(args.user_id, creds)
    if not rows:
        print(
            "Liste boş veya API reddetti. Planında /users/:id/following açık mı kontrol et.",
            file=sys.stderr,
        )
        sys.exit(2)

    if args.include_unverified:
        picked = rows
    else:
        picked = [r for r in rows if _is_verified({**r})]

    print(f"Toplam takip: {len(rows)} | Seçilen: {len(picked)}", file=sys.stderr)
    # Config satırları
    lines = ["ENGAGEMENT_ACCOUNTS: list[dict] = ["]
    for r in picked:
        name = str(r["name"]).replace('"', '\\"')
        lines.append(
            f'    {{"id": "{r["id"]}", "username": "{r["username"]}", "name": "{name}"}},'
        )
    lines.append("]")
    print("\n".join(lines))

    # JSON yedek
    dump_path = "engagement_from_following_verified.json"
    with open(dump_path, "w", encoding="utf-8") as f:
        json.dump(picked, f, ensure_ascii=False, indent=2)
    print(f"\n(JSON yedek: {dump_path})", file=sys.stderr)


if __name__ == "__main__":
    main()
