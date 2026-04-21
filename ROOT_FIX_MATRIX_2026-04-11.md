# polfiBOT — Kök Fix Aksiyon Matrisi (Genişletilmiş)
**Tarih:** 2026-04-11  
**Temel:** kaynak kodu satır bazlı okuma — `main.py`, `config.py`, `editorial_tier_routing.py`, `polymarket_fetcher.py`, `empty_cycle_agenda.py`, `continuity_publish_lane.py`, `x_engagement.py`

İlk SWOT matrisinin atladığı ya da yetersiz ele aldığı sorunlar bu belgede kök nedenine kadar inilmiş, dosya + satır referansıyla tanımlanmış ve öncelik/efor/etki üçlüsüyle sıralanmıştır.

---

## Kategoriler

| Kategori | Tanım |
|---|---|
| 🔴 **A — Sessiz Bug / Güvenlik** | Üretimde yanlış davranışa veya veri sızıntısına yol açan, şu an aktif sorun |
| 🟠 **B — Yapısal Kırılganlık** | Bozulmamış ama bir sonraki değişiklikte kırılacak |
| 🟡 **C — Teknik Borç / Kopya Kod** | Sürdürülebilirliği düşüren; bugün değil, ama birikirse tehlike |
| 🟢 **D — Fırsat / Özellik** | Değer yaratabilecek, altyapısı hazır ya da yakın |

---

## 🔴 A — Sessiz Bug / Güvenlik (Hemen)

---

### A-1 — Proximity Dedup Saatlerinin main.py ↔ continuity_publish_lane.py Uyumsuzluğu

**Neden kritik:** Aynı market, primary lane'de yayınlandıktan 61 dakika sonra continuity lane üzerinden tekrar yayınlanabilir.

**Kanıt:**

`main.py` satır 1591–1596 — sinyal tipine göre kademeli süreler:
```python
if e_type in {"WHALE_ALERT", "MARKET_SHOCK", "LIVE_SPORTS_SHOCK"}:
    _prox_secs = 2 * 3600          # 120 dk
elif e_type in {"BREAKING", "THRESHOLD_CROSS", "VOLUME_SURGE"}:
    _prox_secs = 3 * 3600          # 180 dk
else:
    _prox_secs = 4 * 3600          # 240 dk — EXPIRING_SOON, MOMENTUM_SHIFT, MARKET_PULSE
```

`continuity_publish_lane.py` satır 144–155 — farklı küme, farklı süreler:
```python
tier_a = {"WHALE_ALERT","MARKET_SHOCK","THRESHOLD_CROSS","LIVE_SPORTS_SHOCK","VOLUME_SURGE"}
prox_min = 120 if e_type in tier_a else 60  # non-tier-A: yalnızca 60 dk!
```

**Sonuç:** EXPIRING_SOON primary'de yayınlanırsa, continuity lane 61 dakika sonra aynı marketi tekrar seçip yayınlayabilir. main.py'de 4h olan pencere continuity'de 60 dk.

**Fix:** `continuity_publish_lane._market_proximity_blocks()` fonksiyonunu main.py ile tamamen aynı saat dizisini kullanacak şekilde güncelle. Tercih: her iki dosyanın da `cfg.PROXIMITY_DEDUP_SECONDS_BY_TYPE` dict'ini okuması.

**Efor:** Düşük | **Etki:** Yüksek

---

### A-2 — `_TIER_B_LIMITED` NEW_LISTING için İşlevsiz, MOMENTUM_SHIFT Üzerinde Çift Baskı

**Kanıt:**

`config.py` satır 461: `"NEW_LISTING": "A"` — Tier A olarak tanımlı.  
`main.py` satır 134: `_TIER_B_LIMITED = {"MOMENTUM_SHIFT", "NEW_LISTING"}` — günlük 15 cap altına alınmış.

NEW_LISTING, `assign_publish_pool()` tarafından `tier_1a` havuzuna atanır. Fakat `_attempt_publish()` içindeki `elif e_type in _TIER_B_LIMITED:` kontrolü havuz atamasından bağımsız olarak HER çağrıda çalışır. Bu durum iki anlamsız sonuç üretir:

1. NEW_LISTING günde 15'ten fazla yayına konu olamaz — ancak bu kısıtlama Tier A olarak belgelenmiş sinyale çakışıyor.
2. MOMENTUM_SHIFT'e hem Tier B havuzundan hem de `_TIER_B_LIMITED` daily cap'ten iki kat baskı uygulanıyor.

**Fix:** `_TIER_B_LIMITED` içinden NEW_LISTING çıkarılmalı. MOMENTUM_SHIFT için tek bir kontrol mekanizması belirlenmeli.

**Efor:** Çok Düşük | **Etki:** Orta

---

### A-3 — "Sinyal Tipi Özellik Saçılması" — 8 Bağımsız Küme

**Neden kritik:** Yeni bir sinyal tipi eklendiğinde geliştirici 5–8 farklı yerde güncelleme yapmak zorunda. Biri atlanırsa sessiz hata.

**Tespit edilen kümeler:**

| Küme Adı | Dosya | Satır Aralığı | Amaç |
|---|---|---|---|
| `_BREAKING_TYPES` | main.py | 118–124 | Cooldown bypass |
| `_TIER_B_LIMITED` | main.py | 134 | Günlük cap |
| `HIGH_SIGNAL_TYPES` | config.py | 290–294 | Kripto rate-limit muafiyeti |
| `ROOT_LAYER_TIER_A_EXEMPT_TYPES` | config.py | 533–539 | Root layer skor atlatma |
| `_BREAKING_SIGNAL_TYPES_RP` | main.py | 1179–1181 | Tekrar cezası yarıya indir |
| `_story_exempt_types` | main.py | 1543 | Story dedup bypass |
| `_cap_exempt` (inline) | main.py | 1518–1524 | Session cap bypass |
| `tweet_controller.HIGH_TYPES` | tweet_controller.py | — | 60 dk cooldown |

LIVE_SPORTS_SHOCK nerede muaf, nerede değil örnek kontrol:
- `_BREAKING_TYPES`: ✓ (cooldown bypass)
- `HIGH_SIGNAL_TYPES`: ✓ (kripto muafiyeti)
- `ROOT_LAYER_TIER_A_EXEMPT_TYPES`: ✓
- `_BREAKING_SIGNAL_TYPES_RP`: ✓
- `_story_exempt_types`: ✓
- `_cap_exempt`: ✓
- OUTCOME_EMPHASIS_EXCLUDE: ✓

Bir sonraki sinyal tipi eklendiğinde her satırın kontrol edilmesi gerekiyor.

**Fix:** `config.py` içinde `SIGNAL_TYPE_PROPERTIES` dict oluştur:
```python
SIGNAL_TYPE_PROPERTIES = {
    "WHALE_ALERT": {
        "cooldown_exempt": True,
        "rate_limit_exempt": True,
        "story_dedup_exempt": True,
        "session_cap_exempt": True,
        "repeat_penalty_halved": True,
        "root_layer_exempt": True,
        "daily_cap": None,
    },
    ...
}
```
Her küme bu dict'e tek bir lookup ile dönüşür. Yeni sinyal tipi eklemek tek bir yerde.

**Efor:** Orta | **Etki:** Çok Yüksek (bakım yükü kalıcı azalır)

---

### A-4 — `lookup_previous_coverage()` Yanlış Prefix Eşleşmesi Riski

**Kanıt:** `main.py` satır 614:
```python
if not str(entry_id).startswith(str(market_id)):
```

Market ID'ler tam sayı veya UUID formatında olabilir. `market_id = "123"` ise `entry_id = "1234_BREAKING_..."` da eşleşir. Yanlış narrative chain bağlamı AI'a beslenirse halüsinasyon olasılığı artar.

**Fix:** `startswith` yerine `str(entry_id).split("_")[0] == str(market_id)` veya `f"{market_id}_"` prefix kontrolü.

**Efor:** Çok Düşük | **Etki:** Orta

---

### A-5 — Credential Güvenliği: `api_key.env` Düz Metin

`api_key.env` disk üzerinde düz metin. `.gitignore` kontrolü yok, rotation prosedürü yok, secret manager entegrasyonu yok.

**Fix (minimum):**  
1. `git status` çalıştırarak `api_key.env`'in `.gitignore`'da olduğunu doğrula  
2. `api_key.env.example` şablon dosyası oluştur (gerçek değerler olmadan)  
3. Orta vadede: `python-dotenv` + OS environment variable overlay ile env file'ı opsiyonel yap

**Efor:** Düşük | **Etki:** Yüksek (güvenlik)

---

## 🟠 B — Yapısal Kırılganlık (Kısa Vadeli)

---

### B-1 — Tier Havuz Mantığı Çift Kaynak (main.py ↔ editorial_tier_routing.py)

**Kanıt:** `editorial_tier_routing.py` satır 4: `"Business rules mirror main.py SIGNAL_PUBLISH_TIER"`

`assign_publish_pool()` içindeki mantık, main.py'deki `for event in events:` döngüsündeki havuz atama mantığının kopyası. Fark şu: `editorial_tier_routing.py` artık `assign_publish_pool()` çağrılarak main.py içinde kullanılıyor (satır 1270). Dolayısıyla tek bir doğru kaynak var ama açıklama yorum satırında "mirror" diyor — bakım yapan biri main.py'yi değiştirirse routing.py'yi de güncellemesi gerektiğini bilmek zorunda.

Daha tehlikeli: main.py satır 1270'de `pool, tr_log = assign_publish_pool(event, e_type)` çağrısı var. Önceki satırlarda (tier_1a/tier_1b/tier_2/tier_3 assignment) `pool` sonucuna göre liste dolduruluyor. Bu ikisi sync kalmalı.

**Fix:** `editorial_tier_routing.py` içindeki yorum satırını "mirrors" yerine "single source of truth — main.py SADECE bu fonksiyonu çağırır" olarak güncelle. main.py'deki tier assignment loop'u tamamen `assign_publish_pool()` üzerine taşı. İkili kaynak yok edilmeli.

**Efor:** Orta | **Etki:** Yüksek

---

### B-2 — `_MARKET_REPEAT_DECAY` Hardcoded main.py İçinde

**Kanıt:** `main.py` satır 1174–1177:
```python
_MARKET_REPEAT_DECAY = {
    2 * 3600: -60,
    6 * 3600: -35,
    12 * 3600: -15,
}
```

Bu skor cezaları config'de değil, ana döngüde tanımlı. Tune etmek için main.py'yi değiştirmek gerekiyor.

**Fix:** `config.py`'e `MARKET_REPEAT_DECAY_SCHEDULE: dict[int, int]` olarak taşı.

**Efor:** Çok Düşük | **Etki:** Düşük (tune edilebilirlik)

---

### B-3 — `_DAILY_TIER_B_MAX` ve `_DAILY_TIER_C_MAX` Hardcoded main.py İçinde

**Kanıt:** `main.py` satır 136–137:
```python
_DAILY_TIER_B_MAX = 15
_DAILY_TIER_C_MAX = 15
```

Config'de değil. Aynı dosyanın başında `ROUTINE_COOLDOWN_HOURS = cfg.JOURNALISM_COOLDOWN_HOURS` config'den alınıyor — tutarsız.

**Fix:** `config.py`'e `DAILY_TIER_B_MAX = 15`, `DAILY_TIER_C_MAX = 15` olarak taşı.

**Efor:** Çok Düşük | **Etki:** Düşük (tutarlılık)

---

### B-4 — Volume Gate Üçlü Tanımı

Minimum yayın hacmi üç ayrı yerde farklı değerlerle hardcoded:

| Dosya | Satır | Değer | Koşul |
|---|---|---|---|
| `main.py` `_attempt_publish()` | 1623 | `25_000` veya `15_000` | primary vs continuity |
| `continuity_publish_lane._non_trivial_volume()` | 121 | `25_000` | sabit |
| `empty_cycle_agenda._passes_base_filters()` | — | `getattr(cfg, ...)` | configurable |

`continuity_publish_lane.py` satır 121'deki `25_000` main.py ile örtüşüyor ama `15_000` continuity lane için main.py'de tanımlı — continuity'nin kendi dosyasında bu ayrım yok.

**Fix:** `cfg.CONTINUITY_MIN_PUBLISH_VOLUME = 15_000` ve `cfg.PRIMARY_MIN_PUBLISH_VOLUME = 25_000` olarak merkeze çek. Her iki dosya da cfg'den okusun.

**Efor:** Düşük | **Etki:** Orta

---

### B-5 — Title Quality Check Üçlü Tanımı (Hardcoded değer)

| Dosya | Değer | Kaynak |
|---|---|---|
| `main.py passes_editorial_marketability()` | `cfg.EDITORIAL_MARKETABILITY_MIN_TITLE_QUALITY` | configurable |
| `continuity_publish_lane.py` satır 235 | `0.38` | hardcoded |
| `empty_cycle_agenda.py` | `getattr(cfg, "EMPTY_CYCLE_AGENDA_MIN_TITLE_QUALITY", 0.38)` | configurable |

`continuity_publish_lane.py`'deki `0.38` hardcoded — config güncellense bile continuity katmanı eski eşikte çalışır.

**Fix:** `continuity_publish_lane.py` satır 235: `tq < 0.38` → `tq < float(getattr(cfg, "EDITORIAL_MARKETABILITY_MIN_TITLE_QUALITY", 0.38))`

**Efor:** Çok Düşük | **Etki:** Düşük (tutarlılık)

---

### B-6 — `_attempt_publish()` `nonlocal` 5 Değişken — Nested Function ile Paylaşılan Mutable State

**Kanıt:** `main.py` satır 1425:
```python
nonlocal posted_ids, _tier_a_published, j_state, _mkt_states, _dual_publish_ok
```

`run_job()` içinde tanımlı `_attempt_publish()` fonksiyonu 5 değişkeni dış kapsamdan `nonlocal` olarak değiştiriyor. `is_continuity_publish_eligible()` de `run_job()` içinde tanımlı nested function. Bu yapı:
- Test edilemez (mock için tüm `run_job()` scope'u kurulmak zorunda)
- Gizli side effect — hangi değişkenin nerede değiştiği takip edilemez
- Refactor'a dirençli

**Fix (Faz 1):** `_attempt_publish()` ve `is_continuity_publish_eligible()` fonksiyonlarını `run_job()` dışına çıkar. Gereken değişkenleri parametre olarak geç, dönüş değerlerini açık hale getir. Bu main.py monolith'ini çözmenin ilk adımı.

**Efor:** Yüksek | **Etki:** Çok Yüksek (test edilebilirlik, bakım)

---

### B-7 — `fetch_cache_last_good.json` Config'de Kayıtlı Değil

**Kanıt:** `main.py` satır 923:
```python
_FETCH_CACHE_FILE = "fetch_cache_last_good.json"
```

Diğer tüm state dosyaları `config.py`'de tanımlı (`STATE_FILE`, `ARCHIVE_FILE`, `JOURNALISM_STATE_FILE`, vb.). Bu dosya main.py içinde hardcoded string. `safe_json_load()` ve `atomic_json_write()` kullanılıyor — doğru. Ama yol değiştirme, boyut kısıtı veya cleanup işlemleri için config görünürlüğü yok.

**Fix:** `config.py FETCH_CACHE_FILE = "fetch_cache_last_good.json"` ekle. main.py'de `cfg.FETCH_CACHE_FILE` kullan.

**Efor:** Çok Düşük | **Etki:** Düşük (tutarlılık)

---

## 🟡 C — Teknik Borç / Kopya Kod (Orta Vadeli)

---

### C-1 — RESOLUTION Akışı Bilinçli Kapalı (Tek Satır Fix)

**Kanıt:** CLAUDE.md'de belirtildiği gibi `analyze_events()` çağrısında `resolved_events=[]` geçiliyor. Tüm altyapı hazır.

**Fix:** `polymarket_fetcher.py fetch_polymarket_intelligence()` içinde:
```python
resolved = fetch_resolved_events(limit=20, max_age_hours=6)
# yerine:
resolved = []
```

**Ek:** Çıktıyı önce `--preview` modu ile test et.

**Efor:** Çok Düşük | **Etki:** Yüksek (yeni sinyal tipi, eksik gelir)

---

### C-2 — `archive_news()` 25+ Parametreli Signature

`main.py` satır 490–516. Her yeni metadata alanı yeni bir parametre oluyor. Çağrı noktaları büyüdükçe imzadan sapma riski artar.

**Fix:** `ArchiveEntry` TypedDict oluştur:
```python
class ArchiveEntry(TypedDict, total=False):
    id: str
    timestamp: str
    text: str
    status: str
    tweet_id: str
    signal_type: str
    # ... diğer alanlar
```
`archive_news(entry: ArchiveEntry)` tek parametre. Çağrı noktaları dict build eder.

**Efor:** Orta | **Etki:** Orta (bakım)

---

### C-3 — `getattr(cfg, "...", default)` Yaygın Kullanımı — Silent Config Error

`empty_cycle_agenda.py` ve `continuity_publish_lane.py` içinde 15+ adet `getattr(cfg, "GUARANTEED_CYCLE_...", ...)` çağrısı var. Config'de bu sabitler yoksa (typo, yanlış rename) sessizce default'a düşer.

**Fix:** `config.py` başına startup validation ekle:
```python
_REQUIRED_KEYS = [
    "GUARANTEED_CYCLE_FALLBACK_ENABLED",
    "GUARANTEED_CYCLE_MIN_VOLUME_24H",
    "EMPTY_CYCLE_AGENDA_CATEGORIES",
    # ...
]
for _k in _REQUIRED_KEYS:
    assert hasattr(cfg_module, _k), f"Missing required config key: {_k}"
```
Ya da `pydantic.BaseSettings` ile schema validation.

**Efor:** Düşük | **Etki:** Orta (sessiz hata önleme)

---

### C-4 — `_BREAKING_TYPES` Büyüme Eğilimi — Varsayılan Politika Yok

Şu an 10 sinyal tipi cooldown bypass kapsamında (main.py satır 118–124). Her oturumda bir veya iki yeni tipe muafiyet ekleniyor. Yeni sinyal tipi eklerken geliştiricinin "bu muafiyet almalı mı?" sorusunu sormalı ama kayıtlı bir karar çerçevesi yok.

**Fix:** Yorum satırı olarak bile olsa karar kriteri yaz:
```python
# Bir sinyal tipi _BREAKING_TYPES'a girmek için:
# 1. Deterministik event ID'si varsa (aynı sinyal zaten tekrar yayınlanmaz), VEYA
# 2. Kısa time-window ID'si varsa (2h/4h pencere zaten spam'i önler), VEYA
# 3. Gerçek zamanlı canlı bilgi taşıyorsa (LIVE_SPORTS_SHOCK)
# Bu kriterler sağlanmıyorsa → cooldown korunmalı
```
Uzun vadede: A-3'teki `SIGNAL_TYPE_PROPERTIES` dict'inde `"cooldown_exempt": bool` alanı.

**Efor:** Çok Düşük | **Etki:** Orta (uzun vadeli güvenlik)

---

### C-5 — State Dosyaları Arası Tutarlılık Kontrolü Yok

9 state dosyası var. Herhangi birinin silinmesi veya bozulması diğerleriyle tutarsızlık yaratır. Örnek: `journalism_last_posted.json` silinirse tüm proximity dedup ve session cap sıfırlanır → burst yayın riski.

**Fix:** `validate_state_consistency()` utility fonksiyonu:
- `posted_events.json` ile `news_archive.json` arasında son N yayının ID tutarlılığını kontrol et
- `market_states.json` boyut kontrolü (100k ID limitinin aşımı)
- Başlangıçta ve her 100 döngüde bir çalıştır; Telegram alert gönder

**Efor:** Orta | **Etki:** Orta

---

### C-6 — Engagement Keyword Matching Negatif Test Eksikliği

`x_engagement.find_matching_market()` stopword filtrelemesi + set intersection. Yanlış eşleşme olursa yalnızca log'da görünür; kullanıcı şikayetiyle fark edilir.

**Fix:**
1. `tests/test_engagement.py` ekle — bilinen yanlış eşleşme çiftleri için negative test
2. Minimum overlap eşiğini 2'den 3'e çıkarmayı değerlendir (`ENGAGEMENT_MIN_KEYWORD_OVERLAP`)
3. Kategori filtresi ekle: tweet'in kategorisi market'in kategorisiyle uyuşmuyorsa skip

**Efor:** Düşük | **Etki:** Orta (itibar)

---

### C-7 — `_run_self_audit()` Sadece Yayınlanan Tweet'leri Tarar — Skip Edilenler Görünmez

`main.py` satır 684. Self-audit yalnızca `status == "published_x"` filtreliyor. "skip" veya "held" durumundaki içerikler hiç taranmıyor. Bir kalite sorunu neden yayına girmemiş yerine neden geçti sorusunu yanıtlamak zor.

**Fix:** Audit'e ek bir "false negative" tarama ekle — son 50 "held" entry'de publish_guard_result nedenlerini özetle ve Telegram'a gönder.

**Efor:** Düşük | **Etki:** Orta (debug görünürlüğü)

---

## 🟢 D — Fırsat / Özellik (Orta-Uzun Vadeli)

---

### D-1 — BREAKING Tier A Terfi Mantığını Genişlet (vol ≥ $50k → diğer Tier B sinyallere)

FIX-1 BREAKING için kuruldu. Aynı mantık:
- `EXPIRING_SOON`: vol ≥ $100k + uncertainty yüksek (EXPIRING_UNCERTAIN penceresi dar) → Tier A
- `MOMENTUM_SHIFT`: vol ≥ $75k + NW ≥ 60 + ardışık cycle sayısı ≥ 4 → Tier A

**Fix:** `editorial_tier_routing.py::assign_publish_pool()` içine koşullu Tier A terfi ekle.

**Efor:** Düşük | **Etki:** Orta

---

### D-2 — main.py `_attempt_publish()` Modüle Çıkarma (ilk adım)

B-6'nın uzun vadeli çözümü. `_attempt_publish()` + `is_continuity_publish_eligible()` → `editorial_publish_executor.py` yeni dosyasına.

Parametreler açık hale gelir. Test edilebilir. main.py `run_job()` yalnızca orchestration yapar.

**Efor:** Yüksek | **Etki:** Çok Yüksek

---

### D-3 — `SIGNAL_TYPE_PROPERTIES` Merkezi Registry (A-3'ün kalıcı çözümü)

Tüm sinyal tiplerini tek bir dict'te tanımla. Her küme (`_BREAKING_TYPES`, `HIGH_SIGNAL_TYPES`, vb.) bu dict'ten türesin. Yeni sinyal tipi eklemek = tek bir yerde tanım.

**Efor:** Orta | **Etki:** Çok Yüksek

---

### D-4 — Fetch Cache Boyut ve Yaş Yönetimi

`fetch_cache_last_good.json` şu an `max_age_min < 90` kontrolü var (main.py satır 948). Ama dosya boyutu kontrolü yok; `cfg.STATE_MAX_BYTES` ile korunmuyor. Büyük cache + bozuk JSON → T1-Fallback da başarısız.

**Fix:** Cache yazarken `cfg.atomic_json_write()` + `STATE_MAX_BYTES` kontrolü. 40 event'in `raw_data` alanı budanarak yazılıyor (satır 933) — bu zaten iyi, ama boyut garantisi yok.

**Efor:** Çok Düşük | **Etki:** Orta

---

### D-5 — Domain Kör Nokta: AI / Health / Climate Kategorileri

Şu an `ALLOWED_DOMAIN_SLUGS`: politics, finance, geopolitics, sports. AI, health, climate prediction market'leri `ALWAYS_RELEVANT_TOPICS`'e keyword bazlı ekleniyor ama fetch kategorisi yok → kategorize edilmeden gelirlerse `domain_signal_allowed()` tarafından bloklanabilir.

**Fix:** Config'e `ALWAYS_RELEVANT_DOMAIN_EXCEPTION` boolean ekle — `ALWAYS_RELEVANT_TOPICS` eşleşmesi olursa domain gate atlanır (hacim eşiği yüksek tutularak).

**Efor:** Düşük | **Etki:** Orta

---

## Öncelik Sıralaması (Özet)

| # | Fix | Kategori | Efor | Etki |
|---|---|---|---|---|
| 1 | **A-1** Proximity dedup uyumsuzluğu (EXPIRING_SOON double publish) | 🔴 | Düşük | Yüksek |
| 2 | **A-5** Credential güvenliği (api_key.env) | 🔴 | Düşük | Yüksek |
| 3 | **C-1** RESOLUTION akışı aktive et | 🟡 | Çok Düşük | Yüksek |
| 4 | **A-2** `_TIER_B_LIMITED` NEW_LISTING çıkar | 🔴 | Çok Düşük | Orta |
| 5 | **A-4** `lookup_previous_coverage()` prefix bug | 🔴 | Çok Düşük | Orta |
| 6 | **B-3** `_DAILY_TIER_B/C_MAX` config'e taşı | 🟠 | Çok Düşük | Düşük |
| 7 | **B-2** `_MARKET_REPEAT_DECAY` config'e taşı | 🟠 | Çok Düşük | Düşük |
| 8 | **B-5** Title quality hardcoded 0.38 | 🟠 | Çok Düşük | Düşük |
| 9 | **B-7** `fetch_cache_last_good.json` config'e ekle | 🟠 | Çok Düşük | Düşük |
| 10 | **B-4** Volume gate üçlü tanımını merkeze çek | 🟠 | Düşük | Orta |
| 11 | **C-3** Config startup validation | 🟡 | Düşük | Orta |
| 12 | **C-6** Engagement negative test + keyword overlap artışı | 🟡 | Düşük | Orta |
| 13 | **C-4** `_BREAKING_TYPES` muafiyet kriteri yorum | 🟡 | Çok Düşük | Orta |
| 14 | **C-5** State tutarlılık kontrolü | 🟡 | Orta | Orta |
| 15 | **C-2** `archive_news()` TypedDict refactor | 🟡 | Orta | Orta |
| 16 | **B-1** Tier havuz mantığı tek kaynak | 🟠 | Orta | Yüksek |
| 17 | **A-3** Signal type property registry (D-3) | 🔴→🟢 | Orta | Çok Yüksek |
| 18 | **D-1** BREAKING terfi mantığını genişlet | 🟢 | Düşük | Orta |
| 19 | **C-7** Self-audit "held" kapsama | 🟡 | Düşük | Orta |
| 20 | **B-6 / D-2** `_attempt_publish()` modüle çıkar | 🟠→🟢 | Yüksek | Çok Yüksek |

---

## Hızlı Kazanımlar Listesi (Efor ≤ 30dk, Risk Düşük)

Bu 7 fix toplam ~2 saat iş, hiçbir davranış değişikliği yok — sadece kod sağlamlığı:

1. `A-4` — `lookup_previous_coverage()` prefix fix (1 satır)
2. `A-2` — `_TIER_B_LIMITED`'dan NEW_LISTING çıkar (1 satır)
3. `B-3` — `_DAILY_TIER_B/C_MAX` config.py'e taşı (3 satır)
4. `B-2` — `_MARKET_REPEAT_DECAY` config.py'e taşı (5 satır)
5. `B-5` — continuity_publish_lane.py satır 235 hardcoded 0.38 → cfg (1 satır)
6. `B-7` — `FETCH_CACHE_FILE` config.py'e ekle (2 satır)
7. `C-4` — `_BREAKING_TYPES` üzerine karar kriteri yorum satırı (5 satır)

---

*Analiz: Claude (Anthropic) — Cowork modu — main.py tam satır okuması tabanlı*
