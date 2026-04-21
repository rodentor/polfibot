# polfiBOT — Proje Hafızası

## Proje Özeti
Polymarket OSINT botu. Prediction market verilerini tarar, AI ile haber metnine dönüştürür, X (Twitter) ve Telegram'a yayınlar.

---

## Temel Mimari

### Veri Akışı
```
Polymarket API (gamma-api, data-api)
    ↓
polymarket_fetcher.py → Sinyal üretimi
    ↓
newsworthiness.py → Haber değeri skoru (YENİ)
    ↓
main.py → Skor bazlı rekabet, dedup, tier gate
    ↓
editorial_engine.py → 8 katman editöryal analiz
    ↓
ai_rewriter.py → AI haber metni (Groq→Gemini→Template)
    ↓
x_bot.py → X API v2 direkt yayın (OAuth 1.0a)
    ↓
telegram_bot.py → Telegram monitoring + opsiyonel kanal yayını
```

### API'ler
- Polymarket: gamma-api.polymarket.com + data-api.polymarket.com (ücretsiz, auth yok)
- Polymarket CLOB: data-api.polymarket.com/trades (WHALE_ALERT için büyük trade tespiti, auth yok)
- X API: v2 POST /2/tweets, OAuth 1.0a (stdlib: hmac, hashlib, base64)
- Telegram: Bot API — TELEGRAM_CHAT_ID (monitoring) + TELEGRAM_CHANNEL_ID (opsiyonel kanal yayını)
- AI: Groq (birincil) → Gemini → Template fallback
- Google Trends: RSS multi-endpoint (US→GB→Global)

---

## Kritik Dosyalar

| Dosya | Görev |
|---|---|
| `main.py` | Ana döngü, publish kararı, dedup |
| `polymarket_fetcher.py` | Market tarama, sinyal üretimi, state tracking |
| `newsworthiness.py` | Haber değeri bileşik skoru (YENİ) |
| `ai_rewriter.py` | Prompt oluşturma, AI çağrısı, template fallback |
| `editorial_engine.py` | 8 katman editöryal analiz |
| `x_bot.py` | X API OAuth 1.0a, Make.com fallback |
| `trending_fetcher.py` | Google Trends RSS, 6h stale cache |
| `config.py` | Tüm sabitler, eşikler, dosya yolları |
| `api_key.env` | API anahtarları |

### State Dosyaları
| Dosya | İçerik |
|---|---|
| `market_states.json` | Market başına son fiyat/zaman + first-seen ID listesi |
| `posted_events.json` | Yayınlanan event ID'leri (dedup) |
| `news_archive.json` | Tüm üretilen haberler (son 1000) |
| `journalism_last_posted.json` | Routine sinyal cooldown |
| `editorial_state.json` | Editorial engine state |
| `roundup_state.json` | Category roundup timing |

---

## Sinyal Tipleri (Öncelik Sırasıyla)

| Sinyal | Öncelik | Açıklama |
|---|---|---|
| LIVE_SPORTS_SHOCK | P1 | Canlı spor maçı (endDate 0-3h) + %15+ fiyat hareketi |
| BREAKING | P1 | featured=true marketler (Polymarket editöryal) |
| WHALE_ALERT | P1 | CLOB data-api'den $10k+ bireysel trade tespiti (vol24 >= $100k markette) |
| MARKET_SHOCK | P2 | %5+ fiyat değişimi |
| THRESHOLD_CROSS | P2 | %50 eşiği geçişi |
| NEW_LISTING | P2-4 | Yeni market (first-seen veya 48h içi) |
| EXPIRING_SOON | P4 | 24-72 saat içinde kapanacak belirsiz market |
| VOLUME_SURGE | P5 | 3x+ hacim artışı |
| MOMENTUM_SHIFT | P5 | Ardışık fiyat hareketi |
| MARKET_PULSE | P8 | Kategori başına en yüksek hacim (heartbeat) |
| CATEGORY_ROUNDUP | P9 | Kategori özeti (fallback) |

---

## Market Arketipleri (7 adet)
BINARY, CANDIDATE_RACE, TIMELINE, PRICE_TARGET, QUANTITATIVE, SPORTS_MATCH, RANKING

---

## Dedup Sistemi (2 Katman)
1. `market_states.json` (polymarket_fetcher) — 6h cooldown, 15pp bypass
2. `posted_events.json` (main.py) — event ID bazlı, 6h zaman penceresi

---

## Yayın Tier Sistemi
- **Tier A**: LIVE_SPORTS_SHOCK, WHALE_ALERT, MARKET_SHOCK, THRESHOLD_CROSS, VOLUME_SURGE, NEW_LISTING → her zaman yayınla
- **Tier B**: BREAKING, EXPIRING_SOON, MOMENTUM_SHIFT → A yoksa yayınla
- **Tier C**: MARKET_PULSE, CATEGORY_ROUNDUP, CONSENSUS_LOCK → sessiz döngülerde

---

## Dynamic Polling (UTC)
- 06-13: ~7 dak (EU sabahı)
- 13-22: ~5 dak (Transatlantik aktif)
- 22-02: ~7 dak (US akşamı)
- 02-06: ~15 dak (gece)
- Hafta sonu 12-23: ~4 dak (spor boost)

---

## Yapılan Temel Değişiklikler (Oturum Geçmişi)

### Farcaster Kaldırıldı
- `deprecated/` klasörü silindi (farcaster_bot.py, typefully_bot.py, eski x_bot.py)
- `webhook_bot.py` silindi

### X API Direkt Entegrasyon
- `x_bot.py` YENİDEN YAZILDI
- OAuth 1.0a from scratch (hmac, hashlib, base64, urllib.parse)
- Tweepy yok, sadece `requests`
- Make.com webhook opsiyonel fallback olarak kaldı

### Google Trends Sürekliliği
- `trending_fetcher.py` YENİDEN YAZILDI
- Multi-endpoint: US→GB→Global
- Per-endpoint 1h quarantine (404/410 için)
- Stale cache 30min → 6 saat

### Haber Akışı Çeşitlilik Güncellemesi (Son Oturum)

**Başlık 1 — Kategori Yapısı Sadeleştirme** (`config.py`)
- iran, israel, middle-east → geopolitics altında birleştirildi
- TRACKED_CATEGORIES: 11 → 8 kategori

**Başlık 2 — Tarama Havuzu Genişletme** (`config.py` + `polymarket_fetcher.py`)
- EVENTS_PER_CATEGORY: 5 → 20
- Dual fetch: volume24hr + startDate (her kategori için 2 ayrı sorgu, merge+dedup)
- `fetch_category_events_recent()` eklendi

**Başlık 3 — Newsworthiness Scoring Engine** (`newsworthiness.py` YENİ)
- Bileşenler: velocity (0.30) + volume_anomaly (0.25) + freshness (0.25) + trend_match (0.10) - coverage_decay (0.10)
- 0-100 arası float skor
- Kısıtlama değil, rekabet: en yüksek skor yayınlanır

**Başlık 4 — Rekabetçi Seçim Havuzu** (`main.py`)
- `nw_calculate_score()` import edildi
- Her event için NW skoru hesaplanıp mevcut score'a ekleniyor
- `event["nw_score"]` field ekleniyor

**Başlık 5 — Price-Block ID Düzeltmesi** (`main.py`)
- MARKET_SHOCK/VOLUME_SURGE/THRESHOLD_CROSS için ID: price_block → 6h zaman penceresi
- Aynı market her 10pp harekette tekrar aday olmaz

**Başlık 6 — BREAKING Cooldown Muafiyeti Daraltma** (`polymarket_fetcher.py`)
- BREAKING artık cooldown'dan muaf değil
- BREAKING için 3h cooldown eklendi (routine 6h'den kısa)
- 15pp bypass korundu (gerçek büyük hareket her zaman geçer)
- GDACS hâlâ muaf

**Başlık 7 — Gerçek Zamanlı Yeni Market Tespiti** (`polymarket_fetcher.py`)
- `_seen_market_ids_` key'i market_states.json'da tutuluyor
- Daha önce hiç görülmemiş market_id → anında NEW_LISTING sinyali
- Popüler kategoriler (TIER_1) priority=2, diğerleri priority=4
- Max 100.000 ID saklanır

---

## Önemli Teknik Notlar

### make_event_id Mantığı (main.py)
- LIVE_SPORTS_SHOCK → `{id}_LIVE_SHOCK_{2h_window}`
- BREAKING → `{id}_BREAKING` (sabit)
- MARKET_SHOCK/VOLUME_SURGE/THRESHOLD_CROSS → `{id}_{type}_{6h_window}` (düzeltildi)
- EXPIRING_SOON → `{id}_EXPIRING_{1h_window}`
- MOMENTUM_SHIFT → `{id}_MOMENTUM_{2h_window}`
- MARKET_PULSE → `{id}_MARKET_PULSE_{12h_window}`
- GDACS → `{id}_GDACS`

### analyze_events Cooldown (polymarket_fetcher.py)
- 15pp+ hareket → her zaman geçer (tüm tipler)
- BREAKING → 3h cooldown
- Diğer tipler → 6h cooldown
- GDACS, CATEGORY_ROUNDUP → muaf

### Anti-Hallucination
- Data Binding: her sayı prompt'ta source field'a bağlı
- 5W1H scoring (max 7)
- Banned word dictionary
- Fabrication pattern regex
- Archetype Integrity Check

### Circuit Breaker
- 2+ ardışık hata → backoff başlar
- Base: 600s, Max: 3600s, Exponential

### Atomic JSON Write
- tempfile → fsync → os.replace (POSIX güvenli)

---

### Canlı Spor Marketi Tespiti (Son Oturum)

**Başlık 1 — endDate Bazlı Canlı Tespit** (`polymarket_fetcher.py`)
- `_hours_until_end(ev)` fonksiyonu kullanılır (zaten mevcut)
- `endDate` 0-3 saat içindeyse market "canlı" sayılır
- `LIVE_SPORTS_WINDOW_H = 3` (config.py)

**Başlık 2 — LIVE_SPORTS_SHOCK Sinyali** (`polymarket_fetcher.py`)
- Sports kategorisi + canlı maç + abs(raw_change) >= 0.15 → LIVE_SPORTS_SHOCK
- priority=1 (BREAKING ile aynı seviye)
- `is_live=True`, `hours_left` alanları eklenir
- `_add()` kullanılır (cooldown'dan muaf — signal_stop bypass)
- MARKET_SHOCK'tan önce kontrol edilir, fires → `continue`

**Başlık 3 — Motor Entegrasyonu** (`main.py`)
- `LIVE_SPORTS_SHOCK` → `_BREAKING_TYPES`'a eklendi (cooldown muafiyeti)
- `make_event_id`: `{id}_LIVE_SHOCK_{2h_window}` (2 saatte bir tekrar yayınlanabilir)
- Tier 1 havuzuna girer, en yüksek skorlu olarak sıralanır

**Başlık 4 — Sadece Sports Kategorisi** (`polymarket_fetcher.py`)
- `if slug == "sports"` koşulu: başka kategorileri etkilemez

**config.py Değişiklikleri**
- `LIVE_SPORTS_SHOCK_THRESHOLD = 0.15`
- `LIVE_SPORTS_WINDOW_H = 3`
- `SIGNAL_PUBLISH_TIER["LIVE_SPORTS_SHOCK"] = "A"`
- `X_WEBHOOK_TYPES`'a eklendi

---

---

## Yayın Motoru Bug Fixleri (Son Oturum)

### Sorun: "No events returned from any fetcher" — Sessiz Döngüler

Burst yayınların ardından birbirine zincirlenen 3 bug nedeniyle bot saatlerce sessiz kalıyordu.

**Bug 1 (MARKET_PULSE 6h cooldown)** — `polymarket_fetcher.py` `_add()` fonksiyonu
- MARKET_PULSE, heartbeat sinyali olmasına rağmen CATEGORY_ROUNDUP ve GDACS ile birlikte cooldown muafiyeti listesinde değildi
- Sonuç: Bir market pulse'landıktan sonra 6h boyunca tekrar pulse üretemiyordu
- **Fix**: `obj["type"] not in ("CATEGORY_ROUNDUP", "GDACS", "MARKET_PULSE")` — MARKET_PULSE eklendi
- Cooldown main.py katmanında yönetilir: `posted_events.json` 24h dedup + 30min score penalty

**Bug 2 (pulse_pool kategori slot tüketimi)** — `polymarket_fetcher.py` pulse_pool döngüsü
- `_add()` cooldown nedeniyle reddetse bile `added_cat_pulse.add(cat_lbl)` çalışıyordu
- Sonuç: Kategorinin en yüksek hacimli marketi bloklandığında 2. market hiç denenmiyordu
- **Fix**: `before = len(news_events)` / `_add(pev)` / `if len(news_events) > before:` kontrolü — sadece gerçekten eklenince slot tüketilir

**Bug 3 (CATEGORY_ROUNDUP force modu)** — `polymarket_fetcher.py` `_pick_roundup_category()`
- `force=True` global cooldown'u atlıyordu ama per-kategori cooldown hâlâ aktifti
- Sonuç: 8 kategorinin tümü son 3 saat içinde roundup gördüyse `best_cat = None` → roundup üretilemiyordu
- **Fix**: `force=True` modda per-kategori cooldown da atlanır; sadece en eski timestamp'e göre rotasyon korunur

---

## Son Oturum Değişiklikleri (Sinyal Bütünlüğü Fixleri)

### LIVE_SPORTS_SHOCK — 3 Eksik Entegrasyon Tamamlandı
- `editorial_engine.py`: `TIER_1_BREAKING` tier eklendi (WHALE_ALERT bloğunun hemen altına)
- `ai_rewriter.py`: Template handler eklendi → `"{subj} {surges/drops} {pts}pp to {curr_p}% mid-match. {h}h remaining. {vol} 24h volume."`
- `tweet_controller.py`: `HIGH_TYPES`'a eklendi (60 dk cooldown)

### NW Trending Keywords Bağlantısı Düzeltildi
- `main.py`: `get_trending_keywords()` NW scoring öncesine taşındı, `_nw_trending` değişkenine atandı
- `nw_calculate_score()` çağrısına `trending_keywords=_nw_trending` parametresi eklendi
- Eski satır 753 artık `_nw_trending`'i yeniden kullanıyor (çift API çağrısı yok)
- Sonuç: `_trend_match()` artık gerçek veri alıyor, trend ağırlığı (%10) aktif

### RESOLUTION Sinyali Formalize Edildi
- `config.py SIGNAL_PUBLISH_TIER`: `"RESOLUTION": "A"` eklendi
- `editorial_engine.py`: Tier 2 bloğuna `elif e_type == "RESOLUTION": tier = TIER_2_DEVELOPING` eklendi
- `tweet_controller.py HIGH_TYPES`: `"RESOLUTION"` eklendi (60 dk cooldown)
- `main.py _BREAKING_TYPES`: `"RESOLUTION"` eklendi
- `main.py make_event_id`: `{raw_id}_RESOLUTION` sabit ID (market sadece bir kez çözüme kavuşur)
- **Not**: `analyze_events()` satır 1727'de `resolved_events=[]` olarak geçiliyor — önceki oturumda bilinçli olarak kapatılmış. Altyapı hazır, açmak için `resolved_events=fetch_resolved_events()` yeterli.

### Ölü Kod Durumu
- `list_markets.py`: Standalone debug/utility script, pipeline dışı — **korundu** (manuel kullanım için yararlı)
- `fetch_resolved_events()` (`polymarket_fetcher.py`): RESOLUTION akışı hazır ama `analyze_events()` çağrısında boş liste geçiliyor — **bilinçli kapalı**

---

## Kök Editöryal Strateji Fixleri (Son Oturum)

### Fix #1 — Geri Besleme Döngüsü
- `archive_news()` (`main.py`): `tweet_id` + `signal_type` alanları eklendi
- `archive_news()` çağrısı: başarılı X yayınında tweet_id ve sinyal tipi kaydediliyor
- **YENİ**: `performance_tracker.py` — X API v2 GET /2/tweets/:id ile public_metrics çeker
  - `collect_performance()`: son 48h yayınlanan tweet'lerin metriklerini (like, retweet, reply, impression) çeker
  - `get_signal_weights()`: sinyal tipi bazında ağırlık multiplier'ları döndürür
  - Her PERF_COLLECT_EVERY_N=50 döngüde bir çalışır (~4-6 saatte bir)
  - Sonuçlar `tweet_performance.json`'a yazılır
- `newsworthiness.py`: `signal_weights` parametresi eklendi — yüksek etkileşim alan sinyal tipleri NW scoring'de avantaj kazanır
- `main.py`: `_signal_weights` global cache, NW scoring'e besleniyor

### Fix #2+#4 — Kitle Tanımı + İçerik Ses Profilleri
- `ai_rewriter.py`: `_get_signal_voice_directive(e_type)` eklendi — 12 sinyal tipi için ayrı ses direktifi
- `_generate_ai_polish()`: per-signal system prompt = `POLISH_SYSTEM_PROMPT + voice_directive`
  - WHALE_ALERT: investigative, "lead with the money"
  - LIVE_SPORTS_SHOCK: present-tense, real-time intelligence
  - RESOLUTION: definitive, past-tense, closure
  - BREAKING: newswire authority
  - MARKET_SHOCK: "the move IS the story"
  - THRESHOLD_CROSS: tipping-point framing
  - ve diğerleri — her sinyal tipi farklı editoryal ses

### Fix #3 — "Neden Şimdi, Neden Önemli" WHY Context
- `_generate_ai_polish()`: `trending_keywords` parametresi eklendi
- `generate_news_cast()`: `trending_keywords=trending_keywords` artık AI polish'e geçiyor
- AI prompt'a iki yeni blok eklendi:
  - **TRENDING block**: eğer market başlığı bir Google Trends keyword'üyle eşleşiyorsa AI'a iletiliyor
  - **VOLUME CONTEXT block**: `surge_ratio >= 2.0` ise "X.Xx above-normal volume" notu ekleniyor
- MARKET_SHOCK template: `"rises/falls {pts}pp to {curr_p}%"` → `"rises/falls from {old_p}% to {curr_p}% ({pts}pp)"` (nereden nereye bağlamı)

### Fix #5 — AI Katmanı Validasyonu Güçlendirildi
- `_mandatory_numbers(template, event_data)` eklendi: sinyal tipine göre mutlaka korunması gereken sayı seti
  - MARKET_SHOCK/LIVE_SPORTS_SHOCK: % ve pp değerleri zorunlu
  - WHALE_ALERT: $ ve % değerleri zorunlu
  - THRESHOLD_CROSS: her iki % değeri zorunlu
  - VOLUME_SURGE: çarpan (x) ve hacim ($) zorunlu
- `_numbers_consistent()`: imzası `event_data` parametresi aldı
  - Rule 1 (eski): AI invented number → reject
  - Rule 2 (YENİ): mandatory numbers dropped → reject
  - Rule 3 (YENİ): template >= 80ch iken polished > 1.5x template → padding, reject
- Tüm `_numbers_consistent()` çağrıları `event_data=event_data` ile güncellendi

### Kritik Dosyalar (YENİ)
| Dosya | Görev |
|---|---|
| `performance_tracker.py` | Tweet metrik toplama, sinyal ağırlık hesaplama |
| `tweet_performance.json` | Sinyal tipi bazında etkileşim ağırlıkları (runtime) |

---

## Son Oturum Değişiklikleri (Tier Mimarisi + Editoryal Derinlik)

### Tier A/B Ayrımı — `main.py`
- `tier_1_candidates` → `tier_1a_candidates` (Tier A) + `tier_1b_candidates` (Tier B) olarak bölündü
- Her event `cfg.SIGNAL_PUBLISH_TIER.get(e_type)` ile sınıflandırılıyor
- `all_pools` sırası: Tier-A → Tier-B → Tier-2 (Pulse) → Tier-3 (Roundup)
- `return` on success mekanizması sayesinde Tier B, yalnızca Tier A hiçbir şey yayınlayamazsa çalışıyor
- Etki: BREAKING/EXPIRING_SOON/MOMENTUM_SHIFT artık MARKET_SHOCK/WHALE_ALERT ile aynı sort pool'da rekabet etmiyor

### SIGNAL_PUBLISH_TIER Güncellemeleri — `config.py`
- `WHALE_ALERT`: Tier A'ya eklendi (eksikti)
- `MULTI_MARKET_CORRELATION`: B → A'ya yükseltildi
- `RESOLUTION`: Tier A olarak formalize edildi

### Persona Tanımı — `ai_rewriter.py` POLISH_SYSTEM_PROMPT
- `═══ FEED IDENTITY & AUDIENCE ═══` bloğu eklendi
- Kitle: prediction market trader + policy/finance analist + crypto/spekülasyon topluluğu + geniş haber okuyucu
- AI yönergesi: Polymarket insider jargonu kullanma, sayı-odaklı yaz, önceki bağlamı varsayma

### Anlatı Zinciri (Narrative Chain) — `main.py` + `ai_rewriter.py`
- **YENİ**: `lookup_previous_coverage(market_id, lookback_hours=48)` — `news_archive.json`'dan aynı market için son yayınlanan tweet'i döndürür
- `main.py`: `generate_news_cast()` çağrısından önce `_previous_coverage` aranıyor
- `generate_news_cast()`: `previous_coverage` parametresi eklendi
- `_generate_ai_polish()`: `previous_coverage` parametresi eklendi
- AI prompt'a `PREVIOUS COVERAGE` bloğu ekleniyor — AI önceki haberi tekrar etmeden güncelleme çerçevesi kuruyor

### MULTI_MARKET_CORRELATION NW Velocity Fix — `polymarket_fetcher.py`
- Eski durum: `change=0`, `curr_price=0.5` → `_velocity()=0` → NW skoru çok düşük → Tier A'ya terfi etse de hiç seçilmiyordu
- Fix: Correlated eventlerin en büyük `change` değeri hesaplanıp `change` ve `max_change` alanları sinyale ekleniyor
- `change`: dominant yönde imzalı max değer (bullish=pozitif, bearish=negatif)
- `max_change`: mutlak değer (NW template fallback için)
- Sonuç: NW velocity bileşeni (%30 ağırlık) artık gerçek piyasa hareketini yansıtıyor

---

## Tartışılan Ama Henüz Uygulanmayan Konular

### Haber Dili Zenginleştirme
- Kullanıcının isteği: "net, anlaşılır, bilgilendirici verilerin haber metnine dönüştürülmesi"
- Yok, manipülasyon yok, süslü dil yok
- Mevcut prompt'ta eksik veriler: last_posted_prob, volume değişim oranı (routine sinyallerde)
- Henüz onay alınmadı, implement edilmedi

### RESOLUTION Akışı Aktivasyonu
- `polymarket_fetcher.py` satır 1727: `analyze_events(featured, new_evs, [], expiring, cat_events)` → `[]` yerine `fetch_resolved_events()` geçilirse aktive olur
- Altyapı tam hazır (config/editorial/controller/make_event_id hepsi eklendi)
- Kullanıcı kararı bekleniyor

---

## Kategoriler ve Eşikler

### Volume Eşikleri
- Tier 1 (politics/crypto/finance/geopolitics/world/sports): min $50k
- Tier 2 (science/entertainment): min $250k
- New Listing hot category: min $500
- New Listing other: min $5k
- Market Pulse: min $1k

### HOT_TOPIC_CATEGORIES
politics, crypto, finance, geopolitics, world

### TIER_1_CATEGORIES
politics, crypto, finance, geopolitics, world, sports

### TIER_2_CATEGORIES
science, entertainment, pop-culture, business

---

## Son Oturum Değişiklikleri (Editoryal İçerik Kontrolü)

### Strateji: "Daha Az AI, Daha Fazla Kod Kontrolü"
Template = varsayılan çıktı. AI polish = istisnai, yüksek değerli sinyallere özel.
Kod deterministik olarak zorunlu kuralları uygular — AI'ya bırakılmaz.

### Başlık 1 — Koşullu Hashtag Bloğu Kaldırıldı (`ai_rewriter.py`)
- `generate_news_cast()` içindeki hashtag ekleme bloğu (trending_keywords + ALWAYS_RELEVANT_TOPICS eşleşmesi) tamamen silindi
- `#Election`, `#Bitcoin` vb. artık hiçbir koşulda tweet'e eklenmiyor
- **Neden**: POLISH_SYSTEM_PROMPT "No hashtags" diyordu ama kod arkasından hashtag basıyordu — doğrudan `#Election` hatasının kaynağı
- `_sanitize_text()` upstream hashtag stripping'i hâlâ aktif (AI çıktısı için)

### Başlık 2 — `_content_guard()` Son Geçit Fonksiyonu (`ai_rewriter.py`)
- URL append'den hemen önce, tüm yayın yollarında (template veya polished) çalışır
- Hashtag strip: `re.sub(r'\s*#\w+', '', text)` — istisnasız
- Emoji strip: 8 Unicode aralığı (emoticons, symbols, pictographs, flags, supplemental)
- Whitespace cleanup: ardışık boşluk + baştaki virgül/noktalı virgül
- **Mimari**: Belt-and-suspenders — upstream bir şey kaçırsa bile bu geçit yakalar

### Başlık 3 — `_TEMPLATE_ONLY_SIGNAL_TYPES` Genişletildi (`ai_rewriter.py`)
- **Önceki**: `{"MULTI_MARKET_CORRELATION"}`
- **Sonraki**: `{"MULTI_MARKET_CORRELATION", "CATEGORY_ROUNDUP", "MARKET_PULSE", "VOLUME_SURGE", "MOMENTUM_SHIFT"}`
- AI polish artık sadece 7 sinyal tipinde: `BREAKING`, `WHALE_ALERT`, `LIVE_SPORTS_SHOCK`, `NEW_LISTING`, `MARKET_SHOCK`, `THRESHOLD_CROSS`, `EXPIRING_SOON`
- Gerekçe:
  - CATEGORY_ROUNDUP: liste formatı, AI filler ekliyor
  - MARKET_PULSE: heartbeat, tek satır, AI padding yapıyor
  - VOLUME_SURGE: oran + market adı, AI bilinmediği "neden"i uyduruyor
  - MOMENTUM_SHIFT: veri zayıf, ardışık döngü verisi AI için yetersiz
  - NEW_LISTING: AI "Simultaneously, 5..." gibi truncation'a uğrayan ikinci cümle üretiyor; template daha güvenilir

### Temizlenen Ghost Sinyaller (Önceki Oturum — Tamamlandı)
RESOLUTION, LIQUIDITY_ALERT, CONSENSUS_LOCK, PRICE_DRIFT, GDACS (çoğu bağlam), Make.com fallback tüm dosyalardan temizlendi.
Silinen dosyalar: `osint_fetcher.py`, `dashboard.py`, `telegram_editor.py`, `stattoPOLY_profile_texts.md`, `swot_analysis.md`, `editorial_strategy.md`, `PROGRESS.md`, `polymarket_markets.txt`
Proje: 7.384 → 6.863 satır.

---

## Son Oturum Değişiklikleri (İçerik Strateji Motoru + Dev/Prod + Test Suite)

### YENİ Dosyalar
| Dosya | Görev |
|---|---|
| `content_strategy.py` | AIXBT tarzı kategori rotasyonu, yapı varyasyonu, lateral chaining |
| `strategy_state.json` | Kategori kullanım sayaçları, son yapı, lateral pivot (runtime) |
| `fixtures/sample_market.json` | Fed rate cut fixture — preview/test için |
| `tests/test_template.py` | Template üretimi, fixture yükleme, banned content testleri |
| `tests/test_cache.py` | Cache key mantığı, hit/miss, clear testleri |
| `tests/test_backoff.py` | 429 retry, exponential wait, Retry-After header testleri |
| `tests/test_golden.py` | Editorial kurallar, banned phrase, number invention, template-only testleri |
| `tests/test_strategy.py` | Strateji motoru unit testleri (42 test) |
| `README.md` | Preview/publish/status kullanımı, env var tablosu, test komutları |

### İçerik Strateji Motoru (`content_strategy.py`)
- **5 kategori**: QUICK_PULSE (sabah), SENTIMENT_NARRATIVE (öğle), PATTERN_DISCOVERY (öğleden sonra), CAPITAL_FLOW (akşam), LATERAL_DISCOVERY (gece)
- **5 yapı**: SINGLE_SENTENCE, STAT_LED, QUESTION_END, DECLARATIVE, CONTEXT_NOTE
- **Zaman dilimi rotasyonu**: `eu_morning` / `transatlantic` / `us_evening` / `global_night` → `editorial_engine.get_time_bracket()` ile otomatik tespit
- **Round-robin**: aynı slot'ta aynı kategori tekrarlanmaz; tie-break = en az kullanılan
- **Otomatik lateral**: Her 8 yayında LATERAL_DISCOVERY zorlanır
- **Lateral pivot chaining**: Son yayınlanan market başlığı `lateral_pivot_market` olarak saklanır, sonraki LATERAL_DISCOVERY sinyalinde AI'a verilir
- **Broad/narrow alternasyon**: Çift yayın sayısı → broad prompt, tek → narrow (iteratif daraltma)
- **State**: `strategy_state.json` — atomic write (tempfile → fsync → os.replace)

### main.py Entegrasyonu
- `from content_strategy import select_strategy, record_strategy_used, build_strategy_directive` import eklendi
- `run_job()` içinde `editorial_analyze()` hemen ardından `select_strategy()` çağrılıyor
- `editorial_context["_strategy_directive"]` → `build_editorial_prompt_block()` sonuna enjekte ediliyor
- Başarılı X yayını sonrasında `record_strategy_used()` çağrılıyor (rotasyon state güncelleniyor)
- Her ikisi de `try/except` ile sarılı — strateji hataları yayını durdurmaz

### editorial_engine.py Entegrasyonu
- `build_editorial_prompt_block()` sonuna strateji direktifi enjeksiyonu eklendi:
  ```python
  strategy_directive = editorial_context.get("_strategy_directive")
  if strategy_directive:
      blocks.append(strategy_directive)
  ```
- Data direktifleri her zaman strateji direktifinden önce gelir — veri kuralları stil kurallarından önce işlenir

### Dev/Prod CLI Ayrımı (`main.py`)
- `--preview`: yayın yok, API çağrısı yok, 5 metin varyantı üretir; `SKIP_AI=True` → tüm AI latency sıfır
- `--publish`: normal production döngüsü (default)
- `--status`: canlı sağlık snapshot (API key durumu, posted count, last signal, strategy stats)
- `--fixture PATH`: özel fixture JSON'u yükler (preview mod için)

### ai_rewriter.py Eklemeleri
- `import time as _time` — modül seviyesinde (mock edilebilir)
- `_GENERATION_CACHE`, `_cache_key()`, `cache_clear()` — in-memory önbellek
- `SKIP_AI` bayrağı — preview modda tüm AI çağrılarını atlar
- `_local_rewrite()` — deterministik filler-kelime/pasif-yapı temizliği (AI öncesi)
- `_ai_call_with_backoff()` — HTTP 429'da exponential backoff (1s→2s→4s→8s), Retry-After başlığı desteği
- `LOCAL_MODEL=true` env var — sadece local rewrite, Groq/Gemini atlanır
- `_TEMPLATE_ONLY_SIGNAL_TYPES` genişletildi: 6 tip (NEW_LISTING eklendi)
- `_content_guard()` — URL append öncesi zorunlu son geçit (hashtag + emoji strip)

### Kritik Teknik Notlar
- `strategy_state.json` çalışma dizininde tutulur (CLAUDE.md ile aynı seviye)
- `get_strategy_stats()` → `--status` çıktısında gösterilir
- `_strategy_ctx` `editorial_context` dict'inde taşınır — `generate_news_cast()` katmanına kadar ulaşır
- Test suite: `pytest tests/` — 5 modül, toplam 88 test

---

## Son Oturum Değişiklikleri (Kök Editöryal Prompt Mimarisi)

### Strateji: "4 Katmanlı Prompt Öncelik Yığını"
Önceki sorun: 15+ direktif bloğu eşit ağırlıkla yarışıyordu → AI her şeyin ortalamasını alıyordu.
Çözüm: DATA LOCK → VOICE → STRUCTURE → CONTEXT öncelik hiyerarşisi. Model önce veriyi okur, sonra sesi, sonra yapıyı, sonra bağlamı.

### C1 — X Premium Karakter Limiti (`config.py`)
- `TWEET_MAX_CHARS = 4000`, `BODY_MAX_CHARS = 3900`
- `SIGNAL_TARGET_LENGTH` dict: sinyal tipine göre (min, max) tuple
- `SIGNAL_MAX_TOKENS` dict: sinyal tipine göre AI max_tokens
- `DEFAULT_MAX_TOKENS = 200`
- Eski 260/280/500 char limitleri kaldırıldı

### B1+B2 — Polymarket News Context (`polymarket_fetcher.py`)
- `_extract_news_context(event)`: description → çözüm kriterleri çıkarılır, max 500 char gerçek haber bağlamı
- `_extract_article_headlines(event)`: articles[] → max 3 başlık
- Tüm sinyal tiplerinde `news_context` + `article_headlines` alanları ekleniyor
- AI bağlam uydurmak yerine gerçek description'ı kullanıyor

### E1 — Cluster Directive Fix (`editorial_engine.py`)
- Eski: "Simultaneously, N markets moved" → `_FABRICATED_PATTERNS` tarafından silindi
- Yeni: "CLUSTER CONTEXT: N {cat} markets moved this cycle. Combined {vol}." → sanitizer geçiyor

### E2 — 4-Tier Narrative Depth Scale (`editorial_engine.py`)
- Eski: flat 3 tier (first_mention / follow_up / ongoing_watch)
- Yeni: establish → update → deepening → concise (4 tier)
- Her tier için `depth_tier` ve farklı `narrative_directive`

### D2 — Hook-Strateji Birleştirmesi (`editorial_engine.py`)
- `select_engagement_hook()`: `strategy_category: str | None = None` parametresi eklendi
- `_CATEGORY_PREFERRED_HOOK` dict: ContentCategory.value → preferred hook type
- `analyze()`: `strategy_category` parametresi eklendi, hook'a aktarıyor
- `main.py`: select_strategy() BEFORE editorial_analyze() (D2 için hoist edildi)

### D1 — Sinyal-Kategori Matrisi (`content_strategy.py`)
- `_SIGNAL_NATURAL_CATEGORY` dict: sinyal tipine göre doğal ContentCategory
- `_ALWAYS_NARROW_SIGNALS`: WHALE_ALERT, LIVE_SPORTS_SHOCK, MARKET_SHOCK → her zaman narrow
- `_ALWAYS_BROAD_SIGNALS`: NEW_LISTING, CATEGORY_ROUNDUP, LATERAL_DISCOVERY → her zaman broad
- `_select_category()` ve `_select_prompt_mode()` signal_type parametresi aldı

### E3 — Lateral Pivot Semantik Validasyonu (`content_strategy.py`)
- `lateral_pivot_market`: `str` → `{"title": str, "category": str}` dict formatına geçildi
- `select_strategy()`: kategori eşleşmesi veya her ikisi HOT_TOPIC → pivot aktarılır, aksi hâlde suppress
- `record_strategy_used()`: `published_category` parametresi eklendi (E3 için)
- Legacy string format geriye dönük uyumlu
- Test `test_stores_lateral_pivot_market` dict formatı için güncellendi

### A1+A2+A3 — AI Prompt Yeniden Mimarisi (`ai_rewriter.py`)
- **A1**: `_generate_ai_polish()` — 4-katmanlı prompt öncelik mimarisi
  - Layer 1 (DATA LOCK): temporal contrast + WHY context (A3)
  - Layer 2 (VOICE): zaman dilimi direktifi (max 2 satır)
  - Layer 3 (STRUCTURE): cümle slot modeli (A2)
  - Layer 4 (CONTEXT): narrative chain + lateral pivot (max 2 blok)
  - NEWS ANCHOR: news_context + article_headlines
  - EDITORIAL LENS: content strategy lens
- **A2**: `_build_sentence_slot_directive(e_type, strategy_structure)` — S1/S2 tanımı sinyal tipine göre
- **A3**: `_build_why_context(event_data, trending_keywords)` — max 3 blok, surge_ratio sadece 1 kez

### C2 — POLISH_SYSTEM_PROMPT Güncelleme (`ai_rewriter.py`)
- "Keep under 550 characters" kaldırıldı
- "2 sentences max" kaldırıldı
- Yeni: "LENGTH: Follow the Sentence Slot directive. Do not pad. Do not truncate prematurely."
- FEED IDENTITY & AUDIENCE bloğu eklendi (kitle tanımı)

### F1 — VOCABULARY Dict Injection Kaldırıldı (`ai_rewriter.py`)
- Category vocab (verbs/nouns/tone) enjeksiyonu system prompt'tan silindi
- Gerekçe: AI'a kategori jargonu vermek prompt bloat yarattı, gerçek haber dilini engelledi

### F2 — Incomplete Sentence Detector Bug Fix (`ai_rewriter.py`)
- Eski (hatalı): `_no_period = not text.strip().split('\n')[-1].strip()[-1] in ('.', '!', '?')`
- Yeni: `_last_line = text.strip().split('\n')[-1].strip(); _no_period = not bool(_last_line) or _last_line[-1] not in ('.', '!', '?')`

### F3 — "as the X market" Regex Daralması (`ai_rewriter.py`)
- Eski: `as the (?:\w+ ){0,4}market\b(?:[^.!?\d]){0,50}` — meşru cümleleri de siliyordu
- Yeni: sadece `gains?|moves?|shifts?|adjusts?|reprices?|reacts?` gibi belirsiz fiiller takip edince

### NEWS ANCHOR + max_tokens + SKIP_AI (`ai_rewriter.py`)
- `event_data["news_context"]` → AI prompt'a NEWS ANCHOR bloğu olarak enjekte edildi
- `event_data["article_headlines"]` → fallback headline context
- `max_tokens = cfg.SIGNAL_MAX_TOKENS.get(e_type, cfg.DEFAULT_MAX_TOKENS)` (hardcoded 400 kaldırıldı)
- `SKIP_AI: bool = False` — test/preview modda AI bypass
- `_GENERATION_CACHE`, `_cache_key()`, `cache_clear()` — template-only için in-memory cache
- `_local_rewrite()` — deterministik filler-kelime temizliği
- `_ai_call_with_backoff()` — HTTP 429 exponential backoff
- `_TEMPLATE_ONLY_SIGNAL_TYPES`: MARKET_PULSE, VOLUME_SURGE, MOMENTUM_SHIFT eklendi (toplam 5)

### editorial_templates.json Fix
- MARKET_SHOCK havuzundaki 2 şablon `{old_p}` ve `{vol_note}` içermiyordu
- Tüm 6 şablon tutarlı hale getirildi (direction, old_p, curr_p, pts, vol_note hepsi mevcut)

### Test Suite Güncellemeleri
- `tests/test_strategy.py`: `test_stores_lateral_pivot_market` → dict format için güncellendi
- `tests/test_template.py`: `test_market_pulse_template_only` → probability yerine non-empty check
- Test sayısı: 50+ → 88 test, 0 failure

---

### Kritik Teknik Notlar (Güncelleme)
- `select_strategy()` artık `signal_type` parametresi alıyor (D1 sinyal matrisi)
- `main.py` akışı: select_strategy() → editorial_analyze(strategy_category=...) → build_strategy_directive()
- `lateral_pivot_market` state formatı: `{"title": str, "category": str}` (E3)
- `_GENERATION_CACHE` sadece `_TEMPLATE_ONLY_SIGNAL_TYPES` için yazılır
- Test suite: `pytest tests/` — 5 modül, 88 test

---

## Son Oturum Değişiklikleri (SWOT Kök Fix Entegrasyonu)

### SWOT Analizi
`SWOT_ANALIZ.md` oluşturuldu — 10 Güçlü Yan, 12 Zayıflık, 10 Fırsat, 9 Tehdit ve 12 kök fix listesi.

### FIX-1 — BREAKING Koşullu Tier A Terfi (`main.py`)
- `vol_24h >= 50_000` olan BREAKING sinyalleri Tier A'ya alınır
- Düşük hacimli BREAKING (< $50k) hâlâ Tier B'de
- Log: `[FIX-1] BREAKING Tier A terfi: vol=$X '...'`

### FIX-2 — RESOLUTION Akışı Aktivasyonu (`polymarket_fetcher.py`)
- `fetch_resolved_events(limit=20, max_age_hours=6)` eklendi — gamma-api closed=true query
- `analyze_events()` imzası güncellendi: `resolved_events: list | None = None`
- RESOLUTION sinyal bloğu eklendi (satır ~1606): winning_outcome tespiti, vol gate $5k+
- `fetch_polymarket_intelligence()`: `fetch_resolved_events()` çağrısı eklendi
- Sinyal logging'e RESOLUTION ve LIVE_SPORTS_SHOCK eklendi

### FIX-3 — Kripto Rate-Limit Muafiyeti Daraltma (`tweet_controller.py` + `config.py`)
- `config.py`: `HIGH_SIGNAL_TYPES` set tanımlandı (LIVE_SPORTS_SHOCK, BREAKING, WHALE_ALERT, vb.)
- `tweet_controller.py`: `_is_crypto` → `_crypto_high = _is_crypto and event_type in cfg.HIGH_SIGNAL_TYPES`
- MARKET_PULSE, MOMENTUM_SHIFT, VOLUME_SURGE kripto için de rate limitlenir

### FIX-4 — Trend_match Ağırlığı Artırma (`newsworthiness.py`)
- `W_TREND: 0.10 → 0.15`
- `W_FRESHNESS: 0.25 → 0.20`
- Toplam ağırlık hâlâ 1.0

### FIX-5 — Dinamik Trending Keyword Boost (`main.py`)
- `_nw_trending` keyword'leri topic boost döngüsünde kontrol ediliyor
- Eşleşme → +10 skor (statik ALWAYS_RELEVANT_TOPICS'den daha hafif)
- Tek eşleşme per market (stacking engeli)

### FIX-6 — coverage_decay Cap Artırma (`newsworthiness.py`)
- `COVERAGE_DECAY_MAX: 0.3 → 0.5`
- Aynı market tekrar baskılaması güçlendi

### FIX-7 — Asya-Pasifik Sabahı Bracket (`config.py` + `editorial_engine.py` + `main.py`)
- `config.py`: `AP_PEAK_TOPICS` kümesi, `AP_MORNING_START/END_UTC`, `AP_MORNING_RATE_LIMIT=2`
- `editorial_engine.py`: `_BRACKET_DIRECTIVES`'e `"ap_morning"` eklendi
- `is_night_mode(event)`: AP topic içeren marketler 02-06 UTC gece modundan muaf
- `tweet_controller.py`: bracket_limits'e `"ap_morning": cfg.AP_MORNING_RATE_LIMIT` eklendi
- `main.py`: `is_night_mode(event)` → event parametresiyle çağrılıyor

### FIX-8 — Performance Feedback Sıklığı (`main.py`)
- `PERF_COLLECT_EVERY_N: 50 → 25`
- Feedback döngüsü ~4-6 saat → ~2-3 saat

### FIX-9 — ESPORTS Penaltı Koşullu (`polymarket_fetcher.py` + `config.py`)
- `config.py`: `ESPORTS_HIGH_VOL_THRESHOLD = 50_000`
- `polymarket_fetcher.py`: `vol_24h >= 50k` esports → penaltı yok
- Büyük turnuva finalleri ($50k+) tam NW puanıyla rekabet eder

### FIX-10 — Tier A Çift Yayın (`main.py`)
- Transatlantik/US_evening bracket + kota uygunsa (`posts_last_hour < bracket_limit - 1`) → 2. Tier A
- 2. aday nw_score >= 55 koşulu zorunlu
- `_tier_a_published` sayacı; alt tier'lar atlama mekanizması

### FIX-11 — Controller Katmanı Semantic Duplicate (`tweet_controller.py` + `main.py`)
- `tweet_controller.py`: market_id bazlı 60-dakika HOLD — `archive_news` entries'inde `market_id` aranıyor
- `main.py archive_news()`: `market_id` parametresi eklendi
- Yayın başarısında `market_id` archive entry'e yazılıyor

### FIX-12 — ALWAYS_RELEVANT Boost Kademelendirmesi (`config.py` + `main.py`)
- `config.py`: `TOPIC_RELEVANCE_SCORE_TIERS = {100_000: 20.0, 20_000: 12.0, 0: 5.0}`
- `main.py`: Düz +20 yerine vol_24h'a göre kademeli boost uygulanıyor
- Küçük ilgili market büyük alakasız marketi sistematik olarak bastıramaz

### Test Durumu
- 88 test, 0 hata (pytest tests/ — tüm fix'ler sonrası geçiyor)

---

## Son Oturum Değişiklikleri (Run Log Analizi + Editöryal/Yayın Fix'leri)

### Analiz Kaynağı
`2026-04-07 08:22:04` → `2026-04-07 15:00:35` çalıştırma oturumu (56 döngü, 16 yayın, %71 boş döngü).
Tam analiz: `RUN_ANALIZ_2026-04-07.md`

### RF Serisi Tamamlandı (ai_rewriter.py)

**RF-1 — RESOLUTION Template**
- `_generate_with_template()`: `"RESOLVED: {market} — {winning}.${vol} total volume."` şablonu eklendi

**RF-2 — RESOLUTION Voice Directive**
- `_get_signal_voice_directive()`: "definitive, past-tense, closure" direktifi eklendi

**RF-3 — WHEN Scoring (resolved/confirmed/settled)**
- `_score_5w1h()` `time_words` listesine: `"resolved"`, `"confirmed"`, `"settled"`, `"outcome"`, `"final"` eklendi

**RF-4 — Synthetic news_context Fallback (RESOLUTION)**
- `news_context == ""` iken RESOLUTION sinyali için: `f"Market: {title}. Outcome: {winning_outcome}."` enjekte edilir

**RF-5 — _mandatory_numbers RESOLUTION Case**
- RESOLUTION için zorunlu sayı = toplam hacim (`$`) — `winning_outcome` metin, sayı değil

**RF-6 — article_headlines Disclaimer**
- ARTICLE HEADLINES bloğuna "may be stale or tangentially related" uyarısı eklendi
- "Do NOT quote or attribute. Do NOT treat as confirmed fact." zorunlu yönergesi eklendi

### EF/PF Serisi (Run Log Fix'leri)

**EF-1 — Story-Level Dedup (`main.py`)**
- `_story_title_words`: başlıktan anahtar kelime kümesi çıkarılır
- Son 2 saatteki `story_pub:*` key'leri: aynı kategori + ≥2 ortak kelime → "StoryDedup" skip
- Yayın sonrası `story_pub:{market_id}:{ts}` key'i `j_state`'e yazılır
- Muaf: `LIVE_SPORTS_SHOCK`

**EF-2/PF-6 — Session Category Cap (`config.py` + `main.py`)**
- `SESSION_CATEGORY_CAP = 4` — tek kategoriden oturumda maksimum 4 yayın
- `session_cat_count:{cat}` sayacı `j_state`'de tutulur
- Muaf: `WHALE_ALERT`, `LIVE_SPORTS_SHOCK`, `BREAKING`, score ≥ 70

**EF-3 — Esports NEW_LISTING Volume Gate (`polymarket_fetcher.py` + `config.py`)**
- `ESPORTS_NEW_LISTING_MIN_VOL = 50_000`
- Hem standart NEW_LISTING döngüsünde hem Başlık 7 (first-seen) akışında kontrol edilir
- $50k altı esports NEW_LISTING → skip (log: `[EF-3]`)

**EF-4 — Intraday Date-Specific Market Penalty (`newsworthiness.py` + `config.py`)**
- `INTRADAY_DATE_FRESHNESS_PENALTY = 0.30`
- `_intraday_date_penalty(event)`: başlıkta "April 7" (bugünün tarihi) + price_target keywords → `fresh -= 0.30`
- Haftalık versiyon ("April 6-12") muaf
- Test: "April 7" → 0.30 penalty, "April 6-12" → 0.0

**EF-5/PF-5 — Candidate Debug Log (`main.py` + `config.py`)**
- `CANDIDATE_DEBUG_TYPES = {"THRESHOLD_CROSS", "VOLUME_SURGE", "EXPIRING_SOON", "MOMENTUM_SHIFT"}`
- Tier sınıflandırma öncesi `[CandidateAudit]` debug log → sıfır çıktı veren sinyaller izlenebilir

**PF-1 — pulse_gate $150k → $60k (`config.py`)**
- `MARKET_PULSE_MIN_VOLUME_PUBLISH = 60_000`
- US-Iran nuclear deal ($79k), Russia-Ukraine ceasefire ($70k), Nobel Peace Prize ($107k), military action ($91k) artık geçer

**PF-2 — MARKET_PULSE Quality Gate 65 → 35 (`config.py` + `main.py`)**
- `QUALITY_GATE_BY_TYPE = {"MARKET_PULSE": 35, "CATEGORY_ROUNDUP": 20}`
- `_qh = _quality_gates.get(e_type, 65)` — sinyal-özel eşik
- Run log: tüm MARKET_PULSE NW skorları 18-36 aralığında; 65 eşiği yapısal olarak ulaşılamıyordu

**PF-3 — Tier A Proximity Dedup 1h → 2h (`config.py` + `main.py`)**
- `PROXIMITY_DEDUP_MINUTES_TIER_A = 120`
- `_tier_a_types = {"WHALE_ALERT", "MARKET_SHOCK", "THRESHOLD_CROSS", "LIVE_SPORTS_SHOCK", "VOLUME_SURGE"}`
- Bu tipler için `_prox_secs = 7200` (2 saat); diğerleri hâlâ 3600

**PF-4 — MARKET_PULSE Category Rotation Muafiyeti (`main.py`)**
- `_rot_exempt`: `e_type == "MARKET_PULSE"` koşulu eklendi
- MARKET_PULSE kendi `posted_events.json` 24h dedup'ına güvenir; category_rotation'a muaf

### Kritik Sabitler (Güncel)
| Sabit | Değer | Dosya |
|---|---|---|
| `MARKET_PULSE_MIN_VOLUME_PUBLISH` | `60_000` | config.py |
| `QUALITY_GATE_BY_TYPE["MARKET_PULSE"]` | `35` | config.py |
| `SESSION_CATEGORY_CAP` | `4` | config.py |
| `PROXIMITY_DEDUP_MINUTES_TIER_A` | `120` | config.py |
| `ESPORTS_NEW_LISTING_MIN_VOL` | `50_000` | config.py |
| `INTRADAY_DATE_FRESHNESS_PENALTY` | `0.30` | config.py |

### Test Durumu (Güncel)
- 89 test, 0 hata (pytest tests/ — tüm run log + RF fix'leri sonrası)
