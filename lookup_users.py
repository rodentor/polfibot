"""
lookup_users.py — @username → user ID arama aracı.

Kullanım:
  python lookup_users.py Reuters BBCBreaking elonmusk
"""

import sys
import os

# .env yükle
from dotenv import load_dotenv
load_dotenv("api_key.env")

from x_engagement import _load_creds, _x_get


def lookup_users(usernames: list[str]) -> None:
    creds = _load_creds()
    if not creds:
        print("Hata: X API credentials bulunamadı (api_key.env kontrol et)")
        return

    for username in usernames:
        username = username.lstrip("@").strip()
        if not username:
            continue
        data = _x_get(
            f"users/by/username/{username}",
            {"user.fields": "id,name,username"},
            creds,
        )
        if data and "data" in data:
            u = data["data"]
            print(f'  {{"id": "{u["id"]}", "username": "{u["username"]}", "name": "{u["name"]}"}},')
        else:
            print(f"  # @{username} → bulunamadı veya API erişim hatası")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Kullanım: python lookup_users.py Reuters BBCBreaking elonmusk ...")
        sys.exit(1)

    usernames = sys.argv[1:]
    print("\nBulunan hesaplar (config.py ENGAGEMENT_ACCOUNTS listesine yapıştır):\n")
    print("ENGAGEMENT_ACCOUNTS = [")
    lookup_users(usernames)
    print("]")
