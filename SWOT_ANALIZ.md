# polfiBOT — Market Paylaşım Stratejisi SWOT Analizi
*Tarih: 2026-04-06 | Kapsam: Sinyal seçimi, içerik üretimi, yayın kararı, kitle etkileşimi*

---

## GÜÇLÜ YANLAR (Strengths)

### S1 — Çok Katmanlı Sinyal Öncelik Mimarisi
11 sinyal tipi P1-P9 öncelik sıralamasıyla çalışır. Tier A (her zaman yayınla), Tier B (sessiz döngülerde), Tier C (heartbeat) ayrımı gerçek zamanlı editoryal karar hiyerarşisi oluşturur. LIVE_SPORTS_SHOCK, WHALE_ALERT ve MARKET_SHOCK her zaman rekabete girer.

### S2 — Newsworthiness Bileşik Skoru
`velocity(0.30) + volume_anomaly(0.25) + freshness(0.25) + trend_match(0.10) - coverage_decay(0.10)` — sezgisel eşik yerine veri güdümlü rekabet. Aynı döngüde birden fazla güçlü sinyal varsa en yüksek skor kazanır. TOPIC_RELEVANCE_SCORE_BOOST (+20) ve US/EU peak boost (+12/+8) context-aware amplifikasyon sağlar.

### S3 — 2 Katmanlı Dedup Sistemi
`market_states.json` (6h cooldown, 15pp bypass) + `posted_events.json` (event ID bazlı, 6h pencere). İki katman bağımsız çalıştığı için tek bir dedup arızası yayını tetiklemez.

### S4 — AI Zinciri Dayanıklılığı
Groq → Gemini → Template 3-kademe fallback. Template her zaman mevcut olduğundan bot hiçbir zaman boş çıktı üretmez. `_TEMPLATE_ONLY_SIGNAL_TYPES` 5 sinyal tipini doğrudan template'e yönlendirir — AI latency ve hallucination riski sıfıra indirilir.

### S5 — Editoryal İçerik Kalitesi Altyapısı
- 4-katmanlı prompt öncelik yığını (DATA LOCK → VOICE → STRUCTURE → CONTEXT)
- `_mandatory_numbers()` + `_numbers_consistent()` anti-hallucination validasyonu
- `_content_guard()` son geçit (hashtag + emoji strip)
- Narrative chain (48h önceki yayın bağlamı)
- `_build_why_context()` WHY/volume context enjeksiyonu

### S6 — Dinamik Polling ve Zaman Dilimi Farkındalığı
EU sabah ~6 dak, Transatlantik ~5 dak, US akşam ~5 dak, gece ~15 dak, hafta sonu spor ~4 dak. Kitle aktivite penceresiyle uyumlu; gece saatlerinde API yükü minimumda.

### S7 — İçerik Çeşitlilik Motoru
`content_strategy.py` — 5 kategori, 5 yapı, zaman dilimi rotasyonu, round-robin tekrar engeli, her 8 yayında LATERAL_DISCOVERY zorlaması, broad/narrow alternasyon. Aynı ses tonu veya yapı tekrarı engellenir.

### S8 — Gerçek Zamanlı Veri Kaynakları
Polymarket gamma-api + data-api + CLOB (whale trade tespiti) + Google Trends RSS multi-endpoint. Market description'dan `news_context` + `article_headlines` çıkarımı — AI'a ham veri verilir, uydurma riski azalır.

### S9 — Performance Feedback Loop
`performance_tracker.py` her 50 döngüde tweet metriklerini çeker (like/retweet/reply/impression), sinyal ağırlıklarını hesaplar ve NW scoring'e besler. Yüksek etkileşim alan sinyal tipleri zamanla avantaj kazanır.

### S10 — Yayın Güvenliği Katmanı
`TweetController` phantom-post tespiti (503 ardışık hata + difflib %85 benzerlik), zaman dilimi bazlı hourly rate limit (2-6 post/saat), editorial tier bazlı market cooldown (30-90 dak). Çift yayın ve spam riski minimize edilmiş.

---

## ZAYIF YANLAR (Weaknesses)

### W1 — Döngü Başına Tek Yayın Darboğazı
`run_job()` bir döngüde en fazla 1 event yayınlar. Transatlantik penceresinde ~5 dakika polling × saat başı 6 post limiti teorik olarak yeterli, **ancak** aynı döngüde birden fazla Tier A sinyali varsa (örn. hem WHALE_ALERT hem MARKET_SHOCK) yalnızca en yüksek NW skorlu yayınlanır. Diğeri bir sonraki döngüye taşınır — ancak o döngüde yeni rakipler çıkabilir.

### W2 — BREAKING Tier B'ye İndirgendi
Polymarket editorial ekibinin `featured=True` işaretlediği marketler Tier B'dedir. Herhangi bir MARKET_SHOCK ($5k hacimli bir crypto marketinde küçük bir hareket bile) BREAKING'i döngüden çıkarabilir. Polymarket'in öne çıkardığı markette gerçek bir haber varken bot sessiz kalabilir.

### W3 — RESOLUTION Tamamen Kapalı
`analyze_events()` satır 1727'de `resolved_events=[]` geçiliyor. Market resolution — bir öngörünün doğrulandığı veya yanlışlandığı an — prediction market içeriğinin en yüksek anlatı değeri taşıyan momentidir. Bu sinyalin yokluğu, botun en dramatik olayları atlaması anlamına gelir.

### W4 — Kripto Rate-Limit Muafiyeti
`tweet_controller.py` satır 145: `_rate_exempt = ... or _is_crypto`. Crypto kategorisi hourly rate limit'ten tamamen muaf. Kripto boğa/ayı dönemlerinde feed kripto postlarıyla dolup taşabilir; diğer kategoriler baskılanır.

### W5 — Bilim/Eğlence Yapısal Kısıtı
`CATEGORY_VOLUME_BASELINES: Science=$20k, Entertainment=$30k`. Bu kategorilerin çoğu marketi `$25k` mutlak yayın eşiğini zor geçer. Sonuç: Science/entertainment içeriği sistematik olarak baskılanır — dengeli kategori dağılımı sağlanamaz.

### W6 — Trend_match Ağırlığı Düşük (%10)
NW scoring formülünde trend_match sadece %10. Google Trends'de anlık patlayan bir konu, bot'un sinyal seçimini yalnızca 10 puan etkiler. Viral momentlarda discourse'la uyum zayıf.

### W7 — ALWAYS_RELEVANT_TOPICS Statik Liste
60+ keyword manuel tanımlı. Yeni jeopolitik gelişmeler (yeni çatışma bölgesi, beklenmedik siyasetçi), büyük şirket olayları (ani CEO değişikliği, konkordato) veya yeni kripto projeleri listeye eklenene kadar boost almaz. Emergent topics penceresi kapanmış.

### W8 — coverage_decay Maksimum Cap'i Düşük
`COVERAGE_DECAY_MAX = 0.3` — aynı market üst üste 3 kez yayınlansa bile NW penaltısı maksimum 30 puan. $200k+ hacimli popüler bir market günlerce tekrarlanabilir; konu çeşitliliği azalır.

### W9 — Gece 02-06 UTC Asya-Pasifik Körü
`POLL_GLOBAL_NIGHT = (860, 940)` — 15 dakika polling, sadece P≤2 sinyallere izin var. Kripto, Tayvan, Japonya, Avustralya ekonomisi ile ilgili marketler bu pencerede hareket etse bile sistematik olarak atlanır.

### W10 — Performans Geri Besleme Döngüsü Yavaş
`performance_tracker.py` her 50 döngüde çalışır (~4-6 saat). Sinyal ağırlıkları 4-6 saatte bir güncellenir. Kısa ömürlü trend olaylarında (bir günlük viral haber) feedback faydalı olmadan olayın üstünden geçer.

### W11 — Tek X Hesabı, Sıfır Kitle Segmentasyonu
Kripto trader, jeopolitik analist, spor tutkunusu ve finans okuyucusu aynı feed'de. Kitle heterojenliği yüksek; her paylaşım tüm kitleye yayınlanır. Farklı beklentilere sahip kullanıcılar aynı akışta buluşmak zorunda kalır.

### W12 — ESPORTS Hard Penaltısı
`ESPORTS_SCORE_PENALTY = -30` — esports market'leri NW skorundan 30 puan çıkarılır. Esports, genç crypto/web3 kitlesiyle kesişim noktasındaki büyük bir pazardır ve bu penalty kapsamı gelişen bağlamı yansıtmıyor.

---

## FIRSATLAR (Opportunities)

### O1 — RESOLUTION Aktivasyonu (Hazır, Tek Satır)
`analyze_events()` çağrısında `[]` yerine `fetch_resolved_events()` geçilince aktive olur. Altyapı tam hazır (config/editorial/controller/make_event_id). Resolution postları "market çözümlendi, sonuç X" anlatısı = prediction feed'in en güçlü içeriği.

### O2 — Tier A için Çoklu Yayın
Aynı döngüde birden fazla Tier A sinyali varsa ikisini de yayınlamak mümkün. X Premium zaten 6 post/saat Transatlantik limitine izin veriyor. Döngü başına 1 Tier A + 1 Tier B kombinasyonu kolayca uygulanabilir.

### O3 — BREAKING Tier A'ya İade
Polymarket editorial featured=True işareti gerçek editorial değer taşıdığında (örn. `vol_24h >= $100k` koşuluna bağlanarak) Tier A'ya taşınabilir. Böylece yüksek hacimli BREAKING, MARKET_SHOCK ile eşit önceliğe kavuşur.

### O4 — Trend_match Ağırlığını Artırma
`trend_match` %10 → %15-18 ve buna karşılık `freshness` %25 → %20. Gerçek zamanlı discourse uyumu güçlenir; viral momentlarda botun zamanlaması iyileşir.

### O5 — Dinamik ALWAYS_RELEVANT_TOPICS
Statik keyword setini Google Trends API çıktısıyla her 6 saatte bir otomatik güncelleme. Mevcut `trending_fetcher.py` altyapısı kullanılabilir — trending keyword'ler `ALWAYS_RELEVANT_TOPICS`'e geçici olarak enjekte edilir.

### O6 — Asya-Pasifik Sabahı Penceresi (AP_MORNING)
02-06 UTC arası için AP_MORNING bracket: kripto, Taiwan, Asya piyasaları, AU/JP ekonomisi içeren marketler için P3+ sinyallere izin verilir; diğer kategoriler hâlâ P≤2 kısıtında. `US_PEAK_TOPICS`'e paralel `AP_PEAK_TOPICS` kümesi.

### O7 — ESPORTS Penaltısını Koşullu Hâle Getirme
`ESPORTS_SCORE_PENALTY` → sadece düşük hacimli esports marketlerine uygulansın (örn. `vol_24h < $50k`). Büyük turnuva final marketleri bu penaltıdan muaf tutulur.

### O8 — coverage_decay Kap'ini Artırma
`COVERAGE_DECAY_MAX = 0.3` → `0.5`. Aynı market 3 kez yayınlandıktan sonra çok daha agresif baskılanır; konu çeşitliliği artar.

### O9 — Performance Feedback Sıklığını Artırma
`PERF_COLLECT_EVERY_N = 50` → `25`. Feedback döngüsü 4-6 saat → 2-3 saate iner. Kısa ömürlü trend olaylarında sinyal ağırlık güncellemeleri daha zamanında gerçekleşir.

### O10 — Kripto Rate-Limit Muafiyetini Kısıtlama
Kripto muafiyeti tam kaldırılmak yerine **sadece Tier A kripto sinyallerine** uygulanır. Kripto `MARKET_PULSE` ve `MOMENTUM_SHIFT` hâlâ rate limitle çalışır.

---

## TEHDİTLER (Threats)

### T1 — Polymarket API Kırılganlığı
Ücretsiz, auth gerektirmeyen API. Rate limit, endpoint değişikliği veya kalıcı erişim kısıtlaması riskleri kontrol dışında. İkincil veri kaynağı yoktur (alternatif prediction market API'si yok).

### T2 — X API Hesap Riski
Yüksek frekanslı posting ve otomasyon algılama. X botu politikaları değişkendir; hesap ask/suspend riski her zaman mevcuttur. `tweet_controller.py` rate limiti zaten ele alıyor ancak hesap itibarı daha geniş bir değişkene bağlıdır.

### T3 — AI Sağlayıcı Bağımlılığı
Groq → Gemini zinciri. Her iki sağlayıcı da anlık kota kısıtlaması veya API değişikliği yaşayabilir. Template fallback vardır ancak kalite AI polish seviyesinin altında kalır; BREAKING gibi yüksek değerli sinyallerde düşüş hissedilebilir.

### T4 — Semantic Duplicate Körlüğü
`_is_text_duplicate()` `difflib.SequenceMatcher` %85 eşik kullanır. Farklı kelimelerle yazılmış anlamsal kopyaları tespit etmez. "Bitcoin hits $100k" ve "BTC crosses six figures for the first time" aynı haber olmasına rağmen sistem bu ikisini farklı sayar.

### T5 — Google Trends RSS Kırılganlığı
3-endpoint fallback var ama RSS yapısı teknik değişiklikle anında kırılabilir. 6h stale cache nedeniyle 6 saate kadar trend-blind çalışma riski. `trend_match` sadece %10 ağırlık taşıdığı için etki sınırlı, ancak O4 ile ağırlık artırılırsa bu tehdit büyür.

### T6 — Hacim Kapısı Erken Sinyal Körlüğü
`$25k` mutlak yayın eşiği, yeni listelenen önemli marketlerin ilk saatlerinde (`vol_24h` henüz düşükken) devre dışı bırakılmasına yol açar. Market henüz likidite çekmemişken, ancak konusu viral olabilirken, bot sessiz kalır.

### T7 — ALWAYS_RELEVANT_TOPICS Aşırı Boost Riski
`TOPIC_RELEVANCE_SCORE_BOOST = +20`, `TOPIC_VOLUME_DISCOUNT = 0.5` ve `US/EU peak +12/+8`. Bu üç etki birleşince aynı 60-keyword listesindeki konular tüm rakipleri sistematik olarak bastırır. Öngörülemeyen köşe vakalar (listelenmemiş büyük olay) asla rekabet edemez.

### T8 — Kripto Feed Satürasyonu
Kripto rate-limit muafiyeti + ALWAYS_RELEVANT_TOPICS boost (bitcoin, ethereum, btc, etf approval) + kripto volatilite dönemleri üçlüsü birleşince feed kripto-dominant hale gelebilir. Non-crypto kitle çözülür.

### T9 — Performans Metrik Gecikmesi
X API v2 GET /2/tweets/:id public_metrics verileri düşük etkileşim dönemlerinde gerçek etkileşimi yansıtmaz. "Viral" tweet metriği geç olgunlaşır; `get_signal_weights()` ilk saatteki düşük sayılara göre sinyal ağırlığını yanlış hesaplayabilir.

---

## KÖK FİX LİSTESİ (SWOT'tan Üretilen)

Her fix koda bağlıdır — bağımsız uygulanabilir, öncelik sırasına göre sıralanmıştır.

---

### FIX-1 (W2 → O3) — BREAKING Tier Koşullu Terfi
**Dosya**: `config.py`
**Sorun**: `BREAKING` Tier B → her MARKET_SHOCK BREAKING'i döngüden çıkarabilir.
**Fix**: `vol_24h >= 50_000` olan BREAKING sinyallerine Tier A muamelesi. `main.py` tier sınıflandırma bloğunda `e_type == "BREAKING" and ev.get("vol_24h", 0) >= 50_000` → `tier_1a_candidates`.

---

### FIX-2 (W3 → O1) — RESOLUTION Akışı Aktivasyonu
**Dosya**: `main.py` satır ~1727
**Sorun**: `analyze_events(featured, new_evs, [], expiring, cat_events)` — 3. parametre boş liste.
**Fix**: `[]` → `fetch_resolved_events()`. Altyapı tam hazır; tek değişiklik bu çağrı.

---

### FIX-3 (W4 → O10) — Kripto Rate-Limit Muafiyeti Daraltma
**Dosya**: `tweet_controller.py` satır 145
**Sorun**: Kripto kategorisi tüm sinyal tiplerinde rate-limit muafiyetine sahip.
**Fix**: `_is_crypto` koşulunu `_is_crypto and event_type in cfg.HIGH_SIGNAL_TYPES` ile sınırla. `MARKET_PULSE`, `MOMENTUM_SHIFT`, `VOLUME_SURGE` kripto için hâlâ rate limitle çalışır.

---

### FIX-4 (W6 → O4) — Trend_match Ağırlığı Artırma
**Dosya**: `newsworthiness.py`
**Sorun**: `trend_match` %10 — viral momentlarda discourse uyumu zayıf.
**Fix**: `w_trend=0.10 → 0.15`, `w_freshness=0.25 → 0.20`. Ağırlıklar toplamı 1.0'da kalır.

---

### FIX-5 (W7 → O5) — Dinamik ALWAYS_RELEVANT_TOPICS Güncelleme
**Dosya**: `trending_fetcher.py` + `config.py` + `main.py`
**Sorun**: ALWAYS_RELEVANT_TOPICS statik, emerging topics boost almaz.
**Fix**: `trending_fetcher.get_trending_keywords()` çıktısını `DYNAMIC_RELEVANT_TOPICS` kümesine yaz. `newsworthiness.py` `_trend_match()`: hem `ALWAYS_RELEVANT_TOPICS` hem `DYNAMIC_RELEVANT_TOPICS` kontrol edilsin. Boost miktarı statik (+20) vs dinamik (+10) ayrıştırılabilir.

---

### FIX-6 (W8 → O8) — coverage_decay Cap'i Artırma
**Dosya**: `newsworthiness.py`
**Sorun**: `COVERAGE_DECAY_MAX = 0.3` — aynı market 3+ kez yayınlanmaya devam edebilir.
**Fix**: `COVERAGE_DECAY_MAX = 0.3 → 0.5`. Ayrıca config.py'a taşınabilir (şu an hardcoded).

---

### FIX-7 (W9 → O6) — Asya-Pasifik Sabahı Bracket
**Dosya**: `config.py` + `main.py` + `editorial_engine.py`
**Sorun**: 02-06 UTC yalnızca P≤2, AP saatleri tamamen kör.
**Fix**: `AP_MORNING = (02, 06)` bracket tanımla. Bu bracket'ta kripto, `"taiwan"`, `"japan"`, `"australia"`, `"korea"` keyword'leri içeren marketler için P≤3 sinyallere izin ver. `get_time_bracket()` güncellenir.

---

### FIX-8 (W10 → O9) — Performance Feedback Sıklığı
**Dosya**: `main.py` (veya `performance_tracker.py`)
**Sorun**: `PERF_COLLECT_EVERY_N = 50` (~4-6 saat), kısa ömürlü viral olaylarda geç.
**Fix**: `PERF_COLLECT_EVERY_N = 25`. Feedback döngüsü ~2-3 saate iner.

---

### FIX-9 (W12 → O7) — ESPORTS Penaltısını Koşullu Hâle Getirme
**Dosya**: `polymarket_fetcher.py` veya `newsworthiness.py`
**Sorun**: `ESPORTS_SCORE_PENALTY = -30` tüm esports marketlere uygulanır.
**Fix**: Penaltı sadece `vol_24h < 50_000` olan esports marketlere. Büyük turnuva finalleri ($50k+) penaltısız çalışır.

---

### FIX-10 (W1 → O2) — Tier A için Çift Yayın
**Dosya**: `main.py` `run_job()` fonksiyonu
**Sorun**: Döngü başına 1 yayın; aynı döngüde 2 güçlü Tier A sinyali varsa biri atlanır.
**Fix**: Transatlantik + US_evening bracket'larında, `hourly_count < (bracket_limit - 1)` koşulunu sağlayan döngülerde Tier A'dan en fazla 2 yayın yapılır. Second event en az `nw_score >= 55` koşulunu karşılamalı.

---

### FIX-11 (T4) — Semantic Duplicate Detector
**Dosya**: `tweet_controller.py` `_is_text_duplicate()` veya `ai_rewriter.py`
**Sorun**: `difflib` kelime bazlı, anlamsal kopyaları atlar.
**Fix**: Ek kontrol — son 30 dakikadaki yayınlarda aynı `market_id` var mı? `posted_events.json` zaten bu veriyi tutar; `TweetController` aynı market_id'i `cooldown_minutes` içinde bir kez daha gördüğünde HOLD döner. (Mevcut proximity dedup main.py'da var, controller katmanında da güçlendirilmeli.)

---

### FIX-12 (T7) — ALWAYS_RELEVANT_TOPICS Boost Kademesi
**Dosya**: `config.py` + `newsworthiness.py`
**Sorun**: +20 boost tüm matching market'lere eşit uygulanır; küçük ilgili bir market büyük alakasız marketi systemic olarak bastırır.
**Fix**: Boost `vol_24h`'a göre kademelendirme:
- `vol_24h >= 100_000` → +20 (mevcut)
- `vol_24h 20k-100k` → +12
- `vol_24h < 20k` → +5

---

### Öncelik Özeti

| Fix | Etki | Zorluk | Öncelik |
|-----|------|--------|---------|
| FIX-2 — RESOLUTION aktivasyonu | Çok Yüksek | Çok Düşük (1 satır) | 🔴 Kritik |
| FIX-1 — BREAKING Tier koşullu terfi | Yüksek | Düşük | 🔴 Kritik |
| FIX-3 — Kripto rate-limit kısıtlama | Yüksek | Düşük | 🟠 Yüksek |
| FIX-6 — coverage_decay cap artırma | Orta | Çok Düşük | 🟠 Yüksek |
| FIX-4 — trend_match ağırlık artırma | Orta | Çok Düşük | 🟠 Yüksek |
| FIX-12 — ALWAYS_RELEVANT boost kademesi | Yüksek | Düşük | 🟠 Yüksek |
| FIX-10 — Tier A çift yayın | Orta | Orta | 🟡 Orta |
| FIX-9 — ESPORTS penaltı koşullu | Düşük-Orta | Düşük | 🟡 Orta |
| FIX-8 — Performance feedback sıklığı | Düşük | Çok Düşük | 🟡 Orta |
| FIX-5 — Dinamik ALWAYS_RELEVANT_TOPICS | Orta | Orta | 🟡 Orta |
| FIX-7 — AP sabahı bracket | Orta | Orta | 🟢 Düşük |
| FIX-11 — Semantic duplicate controller | Düşük | Düşük | 🟢 Düşük |
