# polfiBOT — Master Aksiyon Listesi
**Tarih:** 2026-04-11  
**Kaynak:** SWOT_ANALIZ + ROOT_FIX_MATRIX — iki belgenin birleşik, tekrarsız, öncelik sıralı listesi

Lejant: 🔴 Acil (sessiz bug/güvenlik) · 🟠 Kısa vadeli (yapı kırılganlığı) · 🟡 Orta vadeli (teknik borç) · 🟢 Stratejik

---

## Hızlı Kazanımlar — Toplam ~2 saat, davranış değişikliği yok

1. 🔴 `lookup_previous_coverage()` prefix bug: `startswith(market_id)` → `split("_")[0] == market_id` *(main.py sat. 614, 1 satır)*
2. 🔴 `_TIER_B_LIMITED`'dan NEW_LISTING çıkar — Tier A sinyali daily cap altında kalıyor *(main.py sat. 134, 1 satır)*
3. 🟠 `_DAILY_TIER_B_MAX = 15` ve `_DAILY_TIER_C_MAX = 15` → config.py'e taşı *(main.py sat. 136–137)*
4. 🟠 `_MARKET_REPEAT_DECAY` dict → config.py `MARKET_REPEAT_DECAY_SCHEDULE` *(main.py sat. 1174–1177)*
5. 🟠 `continuity_publish_lane.py` satır 235 hardcoded `0.38` → `cfg.EDITORIAL_MARKETABILITY_MIN_TITLE_QUALITY`
6. 🟠 `FETCH_CACHE_FILE = "fetch_cache_last_good.json"` → config.py'e ekle *(main.py sat. 923)*
7. 🟡 `_BREAKING_TYPES` üzerine muafiyet kriteri yorum satırı yaz — yeni sinyal eklerken rehber *(main.py sat. 118)*

---

## Acil — Sessiz Bug / Güvenlik

8. 🔴 **Proximity dedup uyumsuzluğu** — main.py EXPIRING_SOON için 4h koruma, continuity_publish_lane.py aynı tip için 60dk. Double publish açığı. Fix: ortak `cfg.PROXIMITY_DEDUP_SECONDS_BY_TYPE` dict, her iki dosya buradan okusun.

9. 🔴 **Credential güvenliği** — `api_key.env` düz metin, `.gitignore` kontrolü ve rotation prosedürü yok. Fix (minimum): .gitignore doğrula, `api_key.env.example` oluştur, uzun vadede OS env variable overlay.

10. 🔴 **Sinyal tipi özellik saçılması** — 8 bağımsız küme (`_BREAKING_TYPES`, `HIGH_SIGNAL_TYPES`, `ROOT_LAYER_TIER_A_EXEMPT_TYPES`, `_BREAKING_SIGNAL_TYPES_RP`, `_story_exempt_types`, `_cap_exempt` inline, `tweet_controller.HIGH_TYPES`, `OUTCOME_EMPHASIS_EXCLUDE`) farklı dosyalara dağılmış. Yeni sinyal eklenince tümü güncellenmeli — biri atlanırsa sessiz hata. Fix: `config.py SIGNAL_TYPE_PROPERTIES` merkezi dict.

---

## Kısa Vadeli — Yapısal Kırılganlık

11. 🟠 **Tier havuz mantığı çift kaynak** — `editorial_tier_routing.py` "mirrors main.py" diyor; biri değişirse ikincisi geride kalır. Fix: main.py'deki tier atama loop'u tamamen `assign_publish_pool()` üzerine taşı, ikili kaynak ortadan kaldır.

12. 🟠 **Volume gate üçlü tanımı** — minimum yayın hacmi main.py, continuity_publish_lane.py ve empty_cycle_agenda.py'de farklı değerlerle ayrı ayrı hardcoded. Fix: `cfg.CONTINUITY_MIN_PUBLISH_VOLUME = 15_000` ve `cfg.PRIMARY_MIN_PUBLISH_VOLUME = 25_000`, her dosya buradan okusun.

13. 🟠 **`_attempt_publish()` nested + 5 nonlocal** — `run_job()` içinde tanımlı, 5 değişkeni `nonlocal` ile değiştiriyor. Test edilemez, refactor'a dirençli. Fix (Faz 1): `is_continuity_publish_eligible()` ve `_attempt_publish()` fonksiyonlarını `run_job()` dışına çıkar, gereken değişkenleri parametre olarak geç.

---

## Orta Vadeli — Teknik Borç

14. 🟡 **RESOLUTION akışını aktive et** — altyapı eksiksiz hazır, tek satır değişiklik: `analyze_events(resolved_events=[])` → `fetch_resolved_events()`. Önce `--preview` modda test et.

15. 🟡 **Config startup validation** — `empty_cycle_agenda.py` ve `continuity_publish_lane.py`'de 15+ `getattr(cfg, "...", default)` çağrısı var; typo sessizce default'a düşer. Fix: `config.py` başına zorunlu key assertion listesi veya `pydantic.BaseSettings` schema.

16. 🟡 **State dosyaları arası tutarlılık kontrolü** — 9 ayrı state dosyası; biri bozulursa çapraz tutarsızlık var. Fix: başlangıçta ve her 100 döngüde çalışan `validate_state_consistency()`: `posted_events.json` ↔ `news_archive.json` son N yayın ID karşılaştırması + Telegram alert.

17. 🟡 **`archive_news()` 25+ parametreli signature** — her yeni metadata alanı yeni parametre oluyor. Fix: `ArchiveEntry(TypedDict)` oluştur, tek parametre olarak geç.

18. 🟡 **Engagement keyword matching zayıflığı** — basit set intersection, false positive riski. Fix: `ENGAGEMENT_MIN_KEYWORD_OVERLAP` 2 → 3, kategori filtresi ekle (tweet kategorisi ≠ market kategorisi → skip), `tests/test_engagement.py` negative test.

19. 🟡 **Self-audit "held" ve "skip" kapsama dışı** — yalnızca `published_x` taranıyor; neden yayına girmedi sorusu cevaplanamıyor. Fix: son 50 "held" entry için `publish_guard_result` nedenlerini özetle, Telegram alert.

20. 🟡 **`_BREAKING_TYPES` büyüme politikası** — 10 tipe ulaştı, her oturumda büyüyor, muafiyet kriteri yok. Fix: karar çerçevesi yorum satırı (7. madde) + uzun vadede A-3/10 kapsamında merkezi registry.

---

## Stratejik — Orta-Uzun Vade

21. 🟢 **`SIGNAL_TYPE_PROPERTIES` merkezi registry** — tüm sinyal tipi kümelerinin nihai çözümü (10. maddenin kalıcı versiyonu). Yeni sinyal = tek bir yerde tanım.

22. 🟢 **`_attempt_publish()` tam modüle çıkarma** — `editorial_publish_executor.py` yeni dosyası. main.py `run_job()` yalnızca orchestration yapar. Test edilebilirlik köklü artar.

23. 🟢 **BREAKING Tier A terfi mantığını genişlet** — FIX-1 sadece BREAKING için kuruldu. `EXPIRING_SOON` (vol ≥ $100k + dar uncertainty penceresi) ve `MOMENTUM_SHIFT` (vol ≥ $75k + NW ≥ 60) için de uygulanabilir.

24. 🟢 **Domain kör nokta: AI / Health / Climate** — `ALWAYS_RELEVANT_TOPICS`'e keyword eklendi ama fetch kategorisi yok; `ALLOWED_DOMAIN_SLUGS` domain gate blokluyor. Fix: `ALWAYS_RELEVANT_DOMAIN_EXCEPTION` flag — eşleşme varsa domain gate atlanır, hacim eşiği yüksek tutulur.

25. 🟢 **Fetch cache boyut yönetimi** — `fetch_cache_last_good.json` `STATE_MAX_BYTES` koruması dışında. Fix: `cfg.atomic_json_write()` + boyut kontrolü.

26. 🟢 **Performance tracker saat dilimi granülaritesi** — signal_weights sinyal tipine göre hesaplanıyor, saat dilimine göre değil. AP/US/EU peak saatlerinde hangi sinyal tipi daha fazla etkileşim alıyor? Bu veri editorial stratejiyi clock-aware yapabilir.

27. 🟢 **Engagement reply AI zenginleştirmesi** — şu an sabit template. Groq ile 1 cümle bağlam ekleme ("Market moved {pp}pp in 24h.") — organic reach artışı.

28. 🟢 **Polymarket bağımsızlığı — alternatif veri kaynağı araştırması** — tüm sinyal üretimi tek platforma bağlı. Kalshi veya Manifold API uyumluluğu araştırılabilir.

29. 🟢 **Multi-platform yayın** — Farcaster deprecated. Bluesky AT Protocol büyüyor, prediction market topluluğu için ilgili kitle var. `x_bot.py` üzerine adapter görece düşük eforla eklenebilir.

---

*29 madde · 7 hızlı kazanım (~2h) · 3 acil · 3 kısa vadeli yapısal · 7 teknik borç · 9 stratejik*
