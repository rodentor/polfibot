# polfiBOT — SWOT Analizi
**Tarih:** 2026-04-11  
**Kapsam:** `main.py`, `config.py`, `editorial_tier_routing.py`, `polymarket_fetcher.py`, `empty_cycle_agenda.py`, `continuity_publish_lane.py`, `x_engagement.py`

---

## Yöntem Notu

Bu analiz söz konusu 7 dosyanın kaynak kodu doğrudan okunarak üretilmiştir. Her madde kod kanıtına dayandırılmış; CLAUDE.md proje belleğiyle çapraz doğrulanmıştır.

---

## GÜÇLÜ YANLAR (Strengths)

### Mimari ve Sağlamlık

**S-1 — Net modüler sorumluluk dağılımı**  
Her dosya tek bir işlev kümesine sahip. `editorial_tier_routing.py` yalnızca havuz ataması yapar; `empty_cycle_agenda.py` yalnızca boş döngü seçimini; `continuity_publish_lane.py` yalnızca hikaye sürekliliğini yönetir. Bu yapı test edilebilirliği ve değişim izolasyonunu güçlendirir.

**S-2 — Deterministik tier routing**  
`editorial_tier_routing.py::assign_publish_pool()` "same inputs → same outputs" garantisi verir. Havuz ataması `config.SIGNAL_PUBLISH_TIER` + `_tier_a_selective_ok` + BREAKING hacim koşuluna dayalıdır; rastgelelik yoktur. `compute_tier_routing()` her kararı yapılandırılmış log sözlüğüne döker — üretim debug'ı ve audit izi için kritik.

**S-3 — Atomic JSON I/O**  
`config.atomic_json_write()` tempfile → fsync → os.replace zinciriyle POSIX garantili yazma sağlar. `safe_json_load()` JSONDecodeError'da otomatik .bak backup oluşturur, 10 MB cap ile aşırı büyümeyi engeller. State dosyası kaybı riski pratikte sıfır.

**S-4 — Çok katmanlı dedup sistemi**  
Spam ve tekrar önleme 6 bağımsız katmanda çalışır:
1. `market_states.json` 6h cooldown + 15pp bypass (polymarket_fetcher)
2. `posted_events.json` event-ID bazlı 6h pencere (main.py)
3. Story-level title-word dedup: aynı kategori + ≥2 ortak kelime → 2h pencere (EF-1)
4. Proximity dedup: Tier A için 120dk, diğerleri 60dk (PF-3)
5. Market proximity: `market_pub:{id}` j_state kaydı (FIX-11)
6. Shape fingerprint ring: son 24 parmak izine göre skor çarpanı (0.72×)

**S-5 — Circuit breaker**  
2+ ardışık hata → exponential backoff (base 600s, max 3600s). Bot süresiz hata döngüsüne girmez.

**S-6 — Boş döngü güvencesi — 4 kademeli fallback**  
Yayın her zaman şu zincirde aranır:
1. Tier A → Tier B → Tier C (birincil havuzlar)
2. `empty_cycle_agenda.py::select_empty_cycle_agenda_candidate()` (gündem skoru + NW)
3. `select_guaranteed_fallback_candidate()` (relaxed threshold, son çare)
4. `continuity_publish_lane.py::select_continuity_candidate()` (hikaye sürekliliği)
Bu yapı "hiçbir şey yayınlanmadı" sorununu sistematik olarak çözer.

**S-7 — Dynamic polling**  
5 UTC zaman dilimi: eu_morning (340–380s), transatlantic (280–320s), us_evening (280–320s), global_night (860–940s), weekend_sports (220–260s). AP morning bracket: kripto/APJ konular gece modundan muaf. Hafta sonu spor boost'u.

**S-8 — Single instance lock**  
`fcntl.LOCK_EX | LOCK_NB` ile çift çalışma önlendi. Aynı makineye yanlışlıkla iki instance başlatılması önlenir.

---

### Sinyal ve İçerik Kalitesi

**S-9 — NW scoring: 5 bileşenli bileşik skor**  
velocity (0.30) + volume_anomaly (0.25) + freshness (0.25) + trend_match (0.15) − coverage_decay (0.10). Ağırlıklar `performance_tracker` feedback loop'una bağlıdır: yüksek etkileşim alan sinyal tipleri NW scoring'de otomatik avantaj kazanır (FIX-8: ~2-3 saatte bir güncelleme).

**S-10 — Domain narrowing ile odak korunması**  
`ALLOWED_DOMAIN_SLUGS` ve `SPORTS_DENYLIST/ALLOWLIST_KEYWORDS` sayesinde yalnızca politics, finance, geopolitics, sports izleniyor. Spor içinde esports (CS:GO, Valorant vb.) $50k altında bloklanıyor (FIX-9). Kapsam bilinçli dar, sinyal-gürültü oranı yüksek.

**S-11 — Anti-hallucination katmanları**  
- Data binding: her sayı prompt'ta kaynak field'a bağlı  
- `_mandatory_numbers()`: sinyal tipine göre zorunlu sayı seti — AI drop ederse reject  
- Fabrication pattern regex: "Simultaneously, N markets…" benzeri kalıplar taranır  
- Near-title copy ratio (0.90): AI market başlığını kopyalarsa reject  
- `_content_guard()`: son geçit — hashtag strip + emoji strip tüm yayın yollarında

**S-12 — Per-signal voice directives**  
12 sinyal tipine özel ses profili. WHALE_ALERT: "lead with the money"; LIVE_SPORTS_SHOCK: present-tense, real-time; RESOLUTION: definitive, past-tense; MARKET_SHOCK: "the move IS the story." Tek tip jargon yerine bağlama uygun editoryal ses.

**S-13 — Narrative exception**  
Hacim eşiğini geçemeyen ama yüksek narrative değere sahip marketler için alternatif çıkış yolu. `narrative_exception_score()` + editorial kalite kontrolü zorunlu — kapı geniş değil, seçici.

**S-14 — Narrative priority boost kademelendirmesi**  
`TOPIC_RELEVANCE_SCORE_TIERS` = {$100k+: +20, $20k–100k: +12, <$20k: +5}. Küçük ilgili marketlerin büyük alakasız marketleri sistematik bastırması engellenir (FIX-12).

**S-15 — 7 market arketipi desteği**  
BINARY, CANDIDATE_RACE, TIMELINE, PRICE_TARGET, QUANTITATIVE, SPORTS_MATCH, RANKING. `_extract_outcome_ladder()` ve `_event_biggest_mover()` ile her arketipte doğru fiyat/isim çiftleri. Aday ismi / fiyat uyumsuzluğu (sub-market bug) giderilmiş.

---

### Editoryal Strateji ve Gözlemlenebilirlik

**S-16 — Content strategy engine**  
5 zaman dilimi kategorisi × 5 yapı türü × round-robin rotasyonu. Her 8 yayında LATERAL_DISCOVERY zorlanır. Broad/narrow alternasyon. `strategy_state.json` atomik yazılır. Yayın tekdüzeliği kırılır.

**S-17 — Anlatı zinciri (narrative chain)**  
`lookup_previous_coverage()` aynı market için son 48h yayınını çeker; AI "update çerçevesi" kurar, tekrar etmez. Continuity lane'de story_id / market_family_id zinciri.

**S-18 — archive_news() zengin metadata**  
25+ field: tweet_id, signal_type, decision_log, tier_routing_log, score_lineage, copy_contract_log, editorial_strategy_contract, publish_guard_result, quality_audit, feedback_attribution... Tam audit izi, geriye dönük analiz mümkün.

**S-19 — Telegram health ping**  
Her ~12 döngüde bir: uptime, cycles, published, errors. Sessiz bot'lar hemen fark edilir.

**S-20 — 89 test, 0 hata**  
5 modül (test_template, test_cache, test_backoff, test_golden, test_strategy). Template üretimi, banned content, cache mantığı, 429 retry, editorial kural ihlalleri kapsanmış.

**S-21 — x_engagement motoru**  
Takip edilen hesapların tweetlerine Polymarket bağlamı ile otomatik reply. 24h cache (following list), rotasyon-bazlı batch, since_id dedup, günlük 15 reply kotası. Organic reach artırımı için düşük maliyetli kanal.

---

## ZAYIF YANLAR (Weaknesses)

### Yapısal

**W-1 — main.py monolith**  
40k+ token, 20+ import. Tüm publish flow tek dosyada: tier atama, dedup, NW scoring, editorial analiz, AI rewrite, guard değerlendirme, arşivleme, engagement çağrısı. Test edilmesi zor; bir hata tüm akışı durdurabilir. `editorial_tier_routing.py` gibi yeni dosyalara taşıma başlamış ama tamamlanmamış.

**W-2 — Tier mantığı çift kaynak**  
`editorial_tier_routing.py::assign_publish_pool()` içinde "must match main.py categorization" yorumu var. Yani aynı iş mantığı iki yerde sync edilmek zorunda. Birinde değişiklik yapılırsa diğeri geride kalabilir ve silently diverge eder.

**W-3 — Config merkezileştirme tutarsızlığı**  
`_TIER_B_LIMITED`, `_DAILY_TIER_B_MAX = 15`, `_DAILY_TIER_C_MAX = 15` main.py içinde hardcoded tanımlı — config.py'de değil. `ROUTINE_COOLDOWN_HOURS` config'den alınıyor ama eşi olan tier daily cap'ler config'de yok.

**W-4 — `getattr(cfg, "...", default)` yaygın kullanımı**  
empty_cycle_agenda.py ve continuity_publish_lane.py'de `getattr(cfg, "GUARANTEED_CYCLE_FALLBACK_ENABLED", True)` gibi çok sayıda runtime config erişimi var. Typo veya eksik attribute sessizce default'a düşer; IDE type checking çalışmaz; prod'da hata yakalanması zorlaşır.

**W-5 — Logic duplicasyonu: empty_cycle_agenda ↔ continuity_publish_lane**  
İki dosyada bağımsız olarak: min_vol kontrolü, title_quality (tq < 0.38) kontrolü, MARKET_PULSE hacim eşiği (`_pulse_volume_publishable`), proximity dedup hesabı. Birinde değişiklik diğerine yansıtılmak zorunda.

**W-6 — archive_news() signature büyümesi**  
25+ parametreli fonksiyon. Her yeni alan bir parametre olarak ekleniyor. Çağrım noktaları çoğaldıkça bakım zorlaşır; pozisyonel argüman karışması riski. Dataclass veya TypedDict ile sarılmalı.

**W-7 — x_engagement.py kendi state yazımını kullanıyor**  
`_save_state()` kendi tempfile implementasyonunu kullaniyor ama `os.fsync()` mevcut. `cfg.atomic_json_write()` yerine tekrarlı kod. Küçük divergence riski.

**W-8 — Engagement keyword matching basitliği**  
Sadece stopword filtrelemesi + set intersection (`tweet_kw & market_kw`). NLP veya semantic similarity yok. "Iran nuclear talks" tweeti "Nuclear Power Plant" marketiyle eşleşebilir. Yanlış reply marka itibarını zedeler.

**W-9 — 9 ayrı state dosyası**  
market_states.json, posted_events.json, news_archive.json, journalism_last_posted.json, editorial_state.json, roundup_state.json, engagement_state.json, tweet_performance.json, strategy_state.json. Cross-file consistency yönetimi yoktur; eş zamanlı corruption tespiti olanaksız.

**W-10 — RESOLUTION akışı bilinçli kapalı**  
Altyapı tam hazır (config, editorial_engine, tweet_controller, make_event_id hepsi güncel) ama `analyze_events()` çağrısında `resolved_events=[]` geçiliyor. Prediction market haberciliğinin en değerli formatı devre dışı — birikmiş teknik borç.

**W-11 — `_tier_a_selective_ok` flag gizli bağımlılığı**  
`editorial_tier_routing.py::assign_publish_pool()` bu flag'i event dict'ten okuyor. Nerede set edildiği dosya dışından anlaşılmıyor. `editorial_root_layers.py`'de set edildiği tahmin edilebiliyor ama bağlantı doğrudan görünür değil.

**W-12 — SUPPRESS_SIGNAL_TYPES etkinliği belirsiz**  
`config.py SUPPRESS_SIGNAL_TYPES = {"CATEGORY_ROUNDUP"}` tanımlı ama CATEGORY_ROUNDUP zaten: `empty_cycle_agenda.py`'de ayrıca filtreleniyor, `continuity_publish_lane.py`'de ayrıca filtreleniyor, tier_3 pool'unda izole ediliyor. Bir suppression layer ne zaman gerçekten tetikleniyor belirsiz; dead code olabilir.

---

## FIRSATLAR (Opportunities)

### Hızlı Kazanımlar

**O-1 — RESOLUTION akışını aktive etmek**  
Tek satır değişiklik: `analyze_events(resolved_events=[])` → `analyze_events(resolved_events=fetch_resolved_events())`. Altyapı eksiksiz. Market çözümü — prediction market haberciliğinin en net, en veri-odaklı formatı. ROI/effort oranı en yüksek açık madde.

**O-2 — BREAKING için Tier A terfi mantığını genişletmek**  
FIX-1 BREAKING için vol ≥ $50k → Tier A mantığını kurdu. Aynı mantık EXPIRING_SOON (vol ≥ $100k + uncertainty yüksek) ve MOMENTUM_SHIFT (vol ≥ $75k + NW ≥ 60) için de uygulanabilir.

**O-3 — Session category cap dinamikleştirme**  
`SESSION_CATEGORY_CAP = 4` sabit. Hot story dönemlerinde (büyük seçim, kriz) tek kategoriye 6–8 yayına izin vermek; düşük aktiviteli dönemlerde 2'ye düşürmek editorial değeri artırır.

**O-4 — Config merkezileştirme tamamlama**  
`_TIER_B_LIMITED`, `_DAILY_TIER_B_MAX`, `_DAILY_TIER_C_MAX` config.py'e taşınmalı. Tek değişiklik noktası, tunable sabitler test'te mock edilebilir.

**O-5 — Publish quality audit analizi**  
`PUBLISH_QUALITY_AUDIT_ENABLED=True` aktif. Bu çıktılar news_archive.json'a yazılıyor. Dönemsel analiz: hangi sinyal tipleri quality audit'ten kaçıyor? Template vs AI polish kalite farkı nedir? Bu veri editorial stratejiyi güçlendirmeye hazır.

---

### Orta Vadeli İyileştirmeler

**O-6 — Engagement reply AI zenginleştirmesi**  
Şu an: "Prediction markets price '{topic}' at {pct}%. {vol} traded in 24h." basit template. Groq ile 1 cümle ekleme: "This mirrors {trend}." veya "Market moved {pp} in the past 24h." — engagement oranı artabilir.

**O-7 — Polymarket CLOB API derin kullanımı**  
WHALE_ALERT şu an volume spike + single trade detection üzerinden çalışıyor. Order book imbalance (büyük bid/ask tarafı), limit order concentration → daha erken sinyal mümkün.

**O-8 — market_family_id / story_id sistematik zinciri**  
Continuity lane'de story_id / market_family_id kullanılıyor ama bu ID'ler polymarket_fetcher'dan ne kadar dolduruluyor? Sistematik sub-market grouping ile anlatı zinciri güçlendirilebilir.

**O-9 — AP morning bracket editorial ses**  
Bracket var (02:00–06:00 UTC, kripto/APJ muafiyet) ama AP-specific ses direktifi yok. Asya saatlerinde daha kasıtlı bir editoryal ton — kripto-odaklı, APJ aktörleri öne çıkarılmış — düşünülebilir.

**O-10 — Performance tracker granülaritesi**  
Signal_weights NW'ye besleniyor. Saat dilimine göre breakdown da eklenirse (akşam saatinde WHALE_ALERT daha mı yüksek etkileşim alıyor?) sinyal-saat matrisi oluşturulabilir. Editorial strateji clock-aware hale gelir.

**O-11 — Multi-platform genişleme**  
Farcaster deprecated edildi; altyapı hazır değil. Bluesky AT Protocol büyüyor ve prediction market topluluğu için ilgili kitle var. x_bot.py üzerine yeni adapter görece düşük eforla eklenebilir.

---

## TEHDİTLER (Threats)

### Dış Bağımlılıklar

**T-1 — X API tier değişiklikleri**  
Free/Basic tier kısıtlamaları sürekli değişiyor. Following list API şimdiden bazı planlarda çalışmıyor (x_engagement.py fallback'i var ama sınırlı). Reply kota kısıtlamaları veya POST fiyatlandırması engagement motorunu tamamen devre dışı bırakabilir.

**T-2 — Polymarket API stabilitesi**  
`gamma-api.polymarket.com` ve `data-api.polymarket.com` resmi olarak dokümante edilmiş API değil. Field rename, endpoint deprecation veya auth zorunluluğu sessizce tüm veri akışını kırar. Fallback data kaynağı yok.

**T-3 — AI API outage zinciri**  
Groq → Gemini → Template fallback var. Tüm AI katmanları düştüğünde template kalitesi dramatik düşer, özellikle AI polish gerektiren sinyal tipleri için (BREAKING, WHALE_ALERT, MARKET_SHOCK). Outage uzarsa içerik monotonlaşır.

**T-4 — Google Trends RSS endpoint kararsızlığı**  
Zaten per-endpoint 1h quarantine + stale cache 6h var. Ama US→GB→Global tüm endpoint'ler kapanırsa trend_match devre dışı kalır → NW scoring'de %15 ağırlık yitirilir, editorial hook sistemi körleşir.

**T-5 — Credential güvenliği**  
`api_key.env` düz metin, disk'te. Rotation prosedürü, secret manager entegrasyonu, env var leak koruması yok. Makine erişimi = tüm API key erişimi.

---

### İç Riskler

**T-6 — main.py büyüme eğilimi**  
Her oturumda yeni modüller ekleniyor ama core loop main.py'de. 40k+ token zaten IDE navigasyonunu zorlaştırıyor. Integration test olmadan bu ölçekte refactor riski yüksek.

**T-7 — State dosyaları arası tutarsızlık cascade**  
9 state dosyasından biri bozulursa diğerleriyle tutarsızlık oluşabilir. Örnek: posted_events.json silinirse → 6h window sıfırlanır → aynı market tekrar yayınlanabilir. Cross-file consistency check mekanizması yok.

**T-8 — _BREAKING_TYPES genişleme riski**  
Şu an 10 sinyal tipi cooldown bypass kapsamında. Liste büyüdükçe cooldown sisteminin koruma gücü zayıflar. Yeni sinyal tipi eklendiğinde varsayılan davranış "cooldown muafiyet" olmamalı.

**T-9 — Engagement false matching**  
Basit keyword overlap ile yanlış eşleşme: bot, alakasız bir tweet'e Polymarket bağlamı ekleyerek reply atar. Günlük 15 kota küçük ama yanlış reply → viral negatif → itibar hasarı.

**T-10 — Teknik borç birikimi**  
CLAUDE.md'de "tartışılan ama henüz uygulanmayan" bölümü büyüyor. RESOLUTION kapalı, haber dili zenginleştirme onay bekliyor, engagement reply AI bekliyor. Backlog büyüdükçe kod tabanının zihinsel modeli ile gerçek davranış arasındaki mesafe açılır.

**T-11 — Tek veri kaynağı riski (Polymarket)**  
Tüm sinyal üretimi Polymarket'e bağlı. Alternatif kaynak (Kalshi, Metaculus, Manifold) yok. Platform kapanır, erişim kısıtlanır veya taşınır → bot durur.

**T-12 — Domain narrowing kör noktaları**  
Şu an izlenen 4 kategori: politics, finance, geopolitics, sports. Hızlı büyüyen prediction market alanları AI/tech, health (mpox, pandemic), climate → şu an sistematik olarak gözden kaçıyor. ALWAYS_RELEVANT_TOPICS'e eklenmiş ama kategori-bazlı fetch yok.

---

## Öncelikli Aksiyon Matrisi

| # | Madde | Etki | Efor | Öncelik |
|---|---|---|---|---|
| 1 | RESOLUTION akışını aktive et | Yüksek | Çok Düşük | 🔴 Acil |
| 2 | `_DAILY_TIER_B/C_MAX` config'e taşı | Orta | Çok Düşük | 🟡 Hızlı |
| 3 | archive_news() signature refactor (TypedDict) | Orta | Düşük | 🟡 Hızlı |
| 4 | Credential güvenliği (secret manager / .gitignore check) | Yüksek | Düşük | 🔴 Acil |
| 5 | Engagement keyword matching — negative filter iyileştirmesi | Orta | Düşük | 🟡 Orta |
| 6 | SUPPRESS_SIGNAL_TYPES dead code tespiti | Düşük | Çok Düşük | 🟢 Cleanup |
| 7 | BREAKING Tier A terfi → EXPIRING_SOON / MOMENTUM_SHIFT'e genişlet | Orta | Düşük | 🟡 Orta |
| 8 | Polymarket fallback veri kaynağı araştırması (Kalshi API?) | Yüksek | Yüksek | 🔵 Stratejik |
| 9 | main.py publish flow modüle çıkarma (ilk adım: dedup katmanı) | Yüksek | Yüksek | 🔵 Stratejik |
| 10 | Cross-state consistency check script | Orta | Orta | 🟡 Orta |

---

*Analiz: Claude (Anthropic) — Cowork modu — kaynak kod incelemesi tabanlı*
