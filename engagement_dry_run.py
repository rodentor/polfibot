#!/usr/bin/env python3
"""
Engagement dry-run: config'deki hesapların son tweetlerini X API ile çeker,
Polymarket listesiyle eşleştirir, üretilecek reply metnini gösterir.

  Reply GÖNDERİLMEZ; engagement_state.json değişmez.

Kullanım:
  cd /path/to/polfiBOT && python3 engagement_dry_run.py
  python3 engagement_dry_run.py --max-accounts 3 --json
  python3 engagement_dry_run.py --no-fetch   # sadece boş market listesiyle (eşleşme çıkmaz)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent
load_dotenv(_ROOT / "api_key.env")

# Logger/config polymarket_fetcher'dan önce yüklensin
import config as cfg  # noqa: E402
from logger_config import bot_logger  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="Engagement dry-run (no POST, no state write)")
    p.add_argument(
        "--max-accounts",
        type=int,
        default=None,
        help="Taranacak hesap sayısı (varsayılan: ENGAGEMENT_BATCH_SIZE)",
    )
    p.add_argument(
        "--production-since",
        action="store_true",
        help="since_id kullan (engagement_state.json okunur; üretimle aynı tweet penceresi)",
    )
    p.add_argument(
        "--no-fetch",
        action="store_true",
        help="Polymarket çekme; market listesi boş (eşleşme beklenmez)",
    )
    p.add_argument("--json", action="store_true", help="Sadece JSON çıktı")
    args = p.parse_args()

    events: list = []
    if not args.no_fetch:
        from polymarket_fetcher import fetch_polymarket_intelligence  # noqa: E402

        bot_logger.info("Dry-run: Polymarket intelligence çekiliyor...")
        events = fetch_polymarket_intelligence()
        if not args.json:
            print(f"[Dry-run] Market/event sayısı: {len(events)}", file=sys.stderr)

    from x_engagement import dry_run_engagement_cycle  # noqa: E402

    report = dry_run_engagement_cycle(
        events,
        max_accounts=args.max_accounts,
        ignore_since_id=not args.production_since,
    )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("creds_ok") else 1

    print("\n=== Engagement dry-run ===")
    print(f"creds_ok={report.get('creds_ok')}  accounts_configured={report.get('accounts_configured')}")
    print(f"accounts_scanned={report.get('accounts_scanned')}  markets_supplied={report.get('markets_supplied')}")
    print(f"tweets_fetched={report.get('tweets_fetched')}")
    for err in report.get("errors") or []:
        print(f"  ERROR: {err}")

    wr = report.get("would_reply") or []
    if wr:
        print(f"\n--- Eşleşen ve reply üretilecek ({len(wr)}) ---")
        for i, item in enumerate(wr, 1):
            print(f"\n{i}) @{item['username']}  tweet_id={item['tweet_id']}  additive={item.get('additive')}")
            print(f"   market: {item.get('market', '')[:100]}")
            print(f"   tweet:  {item.get('tweet_preview', '')[:160]}...")
            print(f"   reply:\n   {item.get('reply_preview', '')}")
    else:
        print("\n(Bu koşutta eşleşen tweet yok — URL veya kelime örtüşmesi gerekir.)")

    nm = report.get("no_match_samples") or []
    if nm:
        print(f"\n--- Eşleşmeyen örnek tweetler (ilk {len(nm)}) ---")
        for s in nm:
            print(f"  @{s['username']}: {s.get('text_preview', '')[:100]}...")

    print("\nNot: Gerçek reply için `python3 main.py` — ana döngüde her N cycle engagement çalışır.")
    return 0 if report.get("creds_ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
