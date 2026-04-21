# main.py — SWOT Analizi
**Tarih:** 2026-04-09 | **Analiz edilen dosya:** `main.py` (2699 satır)
**Kapsam:** Tüm satırlar okunarak yapılan mimarî + kök hata analizi

---

## ✅ GÜÇLÜ YANLAR (Strengths)

### S-1 — OS Düzeyinde Tek Örnek Kilidi (Satır 149–159)
`fcntl.flock` ile `/tmp/polfibot.lock` üzerinde exclusive lock alınıyor. Python içi `threading` veya `multiprocessing` kontrolü yerine OS'a devredilmiş bir güvence — süreç çöküp yeniden başlatılırsa kilit doğal olarak serbest kalır. Production ortamında çift yayın riskini kökte kesiyor.

### S-2 — Atomik JSON Yazma (cfg.atomic_json_write her yerde)
`tempfile → fsync → os.replace` zinciri, POSIX garantili atomik yazma. `market_states.json`, `journalism_last_posted.json`, `posted_events.json`, `news_archive.json` — bunların tümü bu güvenli yoldan geçiyor. Güç kesintisi veya çökme durumunda hiçbir state dosyası yarım kalmıyor.

### S-3 — Self-Audit Döngüsü (Satır 632–746)
Her 20 yayında `quality_issues.log`'a yazıyor ve Telegram'a bildiriyor. Kontrol ettiği örüntüler gerçek değer taşıyor: placeholder sızıntısı, AI koşullu yorum, `Polymarket traders` atıfı, bet/gamble dili, 40 karakter altı tweet. Bu sistem hiçbir insan müdahalesi olmadan çıktı kalitesini izliyor.

### S-4 — Devre Kesici (Circuit Breaker, Satır 2616–2670)
Ard arda hata sayacı `cb_consecutive_errors`, `CB_OPEN_THRESHOLD`'u geçerse üstel geri çekilme başlıyor (base 600s, max 3600s). Geri çekilme sırasında Telegram'a `circuit_breaker` ping gönderiliyor. Kötü bir API günü veya rate-limit fırtınasında botun kendini mahvetmesi engelleniyor.

### S-5 — Girdi Doğrulayıcı (Input Validator, Satır 162–200)
`_validate_event_input()` AI prompt katmanına girmeden önce placeholder regex kontrolü ve fiyat alanı varlık kontrolü yapıyor. Bu, AI'ın `___` veya `<blank>` içeren market başlıklarıyla saçma haber üretmesini kökte kesiyor.

### S-6 — 4 Katmanlı Dedup Mimarisi
1. `posted_events.json` → event_id bazlı, 6h pencere
2. `market_pub:{id}` → aynı market için N dakika proximity dedup (Tier A için 2h)
3. `story_pub:*` → aynı kategori + 2 ortak kelime eşleşmesi, 2h story dedup (EF-1)
4. `tweet_controller` → semantic duplicate, 60 dakika market-bazlı HOLD

Her katman farklı boyutu kapatıyor. Birinden kaçan diğerinde yakalanıyor.

### S-7 — Shape Fingerprint Penalty (Satır 215–226)
Son 24 yayının "biçim parmak izi" (`e_type|market_type|move_type|price_bucket`) bir ring buffer'da tutuluyor. Aynı biçim tekrar edilmek istenirse `SHAPE_REPEAT_SCORE_MULTIPLIER` (0.72) ile skoru düşürülüyor. Benzer haberlerin birbiri ardına gelmesini önleyen zarif bir mekanizma.

### S-8 — Performans Geri Besleme Döngüsü (Satır 142–146, 943–962)
Her 25 döngüde bir X API'den tweet metrikleri çekiliyor (`collect_performance()`), sinyal tipi bazında ağırlıklar hesaplanıyor (`get_signal_weights()`), ve bu ağırlıklar NW scoring'e besleniyor. Bot zamanla hangi sinyal tiplerinin daha fazla etkileşim aldığını öğrenip sıralama kararlarında kullanabiliyor.

### S-9 — Yayın Hiyerarşisi: Tier A → B → 2 → 3
`all_pools` listesi ve `return` on success mantığı: üst tier başarılıysa alt tier'lar hiç çalışmıyor. Bu hem israf önlüyor hem de anlam kırıklığı yaratmıyor (CATEGORY_ROUNDUP yalnızca gerçekten haber olmadığında tetikleniyor).

### S-10 — Kapsamlı Gözlemlenebilirlik (Observability)
`publish_debug_visibility` modülünden 13 ayrı log fonksiyonu (noop fallback ile): `log_tier_pool_snapshot`, `log_candidate_eligibility`, `log_guard_evaluation`, `log_final_decision`... Modül import edilemese bile bot çalışmaya devam ediyor. `DEBUG_PUBLISH_FLOW=True` ile her gate kararı kayıt altına alınabiliyor.

### S-11 — Anlatı Sürekliliği Kontrolü (Satır 1691–1711)
`follow_up` veya `ongoing_watch` aşamasındaki bir market, gerçek bir delta (≥5pp veya ≥40% hacim artışı) olmadan tekrar yayınlanamıyor. Küçük titrememleri susturuyor, büyük gelişmelere yol açıyor.

### S-12 — Kritik Olmayan Modüller try/except ile Sarılı (Satır 54–105, 1053–1082)
`publish_debug_visibility`, `editorial_calibration`, `editorial_coverage_engine`, `editorial_continuity_coverage`, `editorial_insertion_layer` — bunların tümü import veya çalışma hatası verse bile bot durmuyor. Geri düşme yolu (noop veya skip) her birinde tanımlı.

### S-13 — API Anahtarı Başlangıç Doğrulaması (Satır 459–483)
Eksik zorunlu anahtar varsa `sys.exit(1)` — botun yanlış yapılandırmayla sessizce çalışmasını engelliyor. Opsiyonel anahtarlar için `WARNING` log seviyesinde bilgi veriliyor.

---

## ⚠️ ZAYIF YANLAR (Weaknesses)

### W-1 — `_attempt_publish()` Monolitik ~700 Satır İç Fonksiyon (Satır 1296–2391)
**Problem:** Tüm gate kontrolleri, editoryal analiz, AI üretimi, yayın ve state güncellemesi tek bir iç fonksiyonda. Closure scope üzerinden `j_state`, `now_ts`, `posted_ids`, `_mkt_states`, `_tier_a_published`, `candidates` değişkenlerine erişiyor. Unit test yazmak fiilen imkânsız — tek bir gate'i izole test etmek için botun tamamını başlatmak gerekiyor.

**Etki:** Gate sırası değiştirilmek istendiğinde, yeni bir gate eklenmek istendiğinde veya mevcut bir gate debug edilmek istendiğinde tüm fonksiyonu okumak gerekiyor. Hata kaynağı bulmak için 700 satır arasında geziniliyor.

---

### W-2 — `story_pub:*` ve `session_cat_count:*` Anahtarları Asla Temizlenmiyor
**Kod:** `save_journalism_state()` (Satır 783–807) yalnızca `routine:*`, `last_pulse:*`, `market_pub:*` (7 günden eski) ve `daily_tier_*` (dünkü) anahtarları temizliyor.

**Problem:** Bot her başarılı yayında bir `story_pub:{market_id}:{ts}` anahtarı yazıyor (Satır 2165). `session_cat_count:{cat}` anahtarları da her yayında artıyor ama bot yeniden başlatılana kadar sıfırlanmıyor. Uzun süreli çalışmalarda `journalism_last_posted.json` dosyası yavaş yavaş büyüyor. 1000 yayın = en az 1000 `story_pub:` anahtarı. Düşük kaynaklı VPS'lerde JSON okuma/yazma gecikmesi artıyor.

---

### W-3 — `now_ts` Döngü Başında Bir Kez Yakalanıyor (Satır 1084)
**Kod:** `now_ts = time.time()` satırı `run_job()` içinde bir kez çalışıyor. `_attempt_publish()` bunu closure yoluyla kullanıyor (proximity dedup satır 1441, story dedup satır 1415).

**Problem:** X API yanıtı 30-60 saniye sürerse veya reply thread göndermek gecikirse, döngü içindeki sonraki adayların proximity dedup hesaplamaları stale bir timestamp'e göre yapılıyor. "Bu market 59 dakika önce yayınlandı" okuyabilir ama gerçekte 61 dakika geçmiş olabilir → yanlış skip.

---

### W-4 — `_posts_last_hour` ve `_dual_publish_ok` Döngü Başında Donuyor (Satır 1222–1226)
**Kod:** `_posts_last_hour = tweet_controller._count_posts_last_hour()` ve `_dual_publish_ok` hesabı `run_job()` başında bir kez yapılıyor.

**Problem:** 1. Tier A yayını tamamlandıktan sonra (ki bu API çağrısı içeriyor), `_posts_last_hour` değeri güncellenmiyor. 2. adayın değerlendirilmesi sırasında "son 1 saatteki post sayısı" 1 eksik görünüyor. Gerçekte kota dolmuş olabilir, dual publish yanlışlıkla izin alabilir.

---

### W-5 — `_story_exempt_types`'ta WHALE_ALERT Eksik (Satır 1398)
**Kod:**
```python
_story_exempt_types = {"LIVE_SPORTS_SHOCK"}
```
**CLAUDE.md notu:** "WHALE_ALERT (para hareketi her zaman yeni)" — yorum satırında da muafiyet belirtiliyor (Satır 1396–1397).

**Problem:** EPL Winner marketi 90 dakika önce yayınlandıysa ve aynı markette $500k+ whale hareketi olursa, WHALE_ALERT sinyali story dedup tarafından bloklanıyor. "Her zaman akış" niyeti taşıyan bir sinyal sessizce susturuluyor.

---

### W-6 — RESOLUTION `make_event_id()` Fallback'e Düşüyor (Satır 810–863)
**Kod:** `make_event_id()` içinde RESOLUTION için özel branch yok. Satır 863'deki catch-all: `f"{raw_id}_{e_type}_{time.strftime('%Y%j%H')}"` — saatlik dönen bir key üretiyor.

**Problem:** Bir market 23:59'da çözüme kavuşuyor, bot 00:01'de yeniden başlatılıyor → yeni saat dilimi → yeni event_id → aynı resolution ikinci kez yayınlanabilir. RESOLUTION mantığı kökte "bir market sadece bir kez çözüme kavuşur" gerektiriyor; buna karşın saatlik döngüsel key üretiliyor.

---

### W-7 — `candidates` Closure Değişkeni `_attempt_publish` İçinde Kullanılıyor (Satır 1796)
**Kod:**
```python
log_candidate_generation(
    event_id,
    pool_name=pool_name,
    candidate_count=len(candidates),   # ← outer loop variable
    ...
)
```
**Problem:** `candidates` dış döngüdeki (`for pool_name, candidates in all_pools:`) bir değişken. Continuity lane'den yapılan `_attempt_publish(_ev_c, _eid_c, "Continuity", ...)` çağrısında (Satır 2517), `candidates` son iterasyonun havuzunu işaret ediyor (Tier-3 veya Tier-2 listesi) — continuity event listesini değil. Log yanlış `candidate_count` yazıyor. Eğer ilerleyen bir refactoring'de bu değişken başka amaçla kullanılırsa, sessiz bir mantık hatası olur.

---

### W-8 — `is_connected()` Google'a Ping Atıyor (Satır 749–755)
**Kod:**
```python
requests.get("https://www.google.com", timeout=5)
```
**Problem:** Google'ın erişilebilir olmadığı ağ ortamlarında (kurumsal firewall, bazı coğrafi bölgeler) bot her döngüyü atlıyor. Polymarket API ve X API erişilebilir olsa bile. Bağlantı kontrolü işlevsel olmayan bir hedefe bağımlı.

---

### W-9 — `_save_mkt_states = None` Sessizce Geçiyor (Satır 934–938)
**Kod:**
```python
except Exception:
    _mkt_states = {}
    _save_mkt_states = None
```
**Problem:** Import başarısız olduğunda `_save_mkt_states` None oluyor. Satır 2175'te `if ... _save_mkt_states:` koruması var ama state yazılmıyor. Yani `last_posted_ts` güncellenmeden geçiliyor — Layer 1 dedup (market_states.json 6h cooldown) tutarsızlaşıyor. Bot aynı marketi Layer 1'de bloklamadan tekrar tekrar sinyal üretiyor. Sessiz geçme kabul edilemez; `CRITICAL` log + degraded mode bayrağı gerekli.

---

### W-10 — j_state Döngü Başında Yükleniyor, Ortada Yazılıyor, Sonunda Tekrar Yazılıyor (Satır 1052, 1079, 2228)
**Problem:** `j_state = load_journalism_state()` satır 1052'de. Satır 1079'da editoryal kalibrasyon modülleri j_state'i değiştirip `cfg.atomic_json_write(JOURNALISM_STATE_FILE, j_state)` ile diske yazıyor. Yayın başarısız olursa satır 2228'deki `save_journalism_state(j_state)` asla çağrılmıyor — ama satır 1079'daki yarı yazma zaten gerçekleşmiş. `coverage_engine`, `continuity_coverage`, `insertion_layer` kayıtları yazıldı, yayın state kayıtları (market_pub, story_pub, session_cat_count) yazılmadı. State tutarsızlığı riski.

---

### W-11 — Bracket Label ve Poll Interval Hesapları Senkronize Değil (Satır 2618–2686)
**Kod:** `_get_poll_interval()` `06 ≤ hour < 13` için EU_MORNING, `13 ≤ hour < 22` için Transatlantic kullanıyor. Ancak aşağıdaki label bloğu (Satır 2679–2686) aynı aralıkları farklı yazıyor ve 02–06 aralığını `"night"` olarak etiketliyor, oysa `get_time_bracket()` bu aralık için `"global_night"` döndürüyor. Log'da bracket "night" yazarken system gerçekte "global_night" politikasını uyguluyor. Hata ayıklamayı zorlaştıran anlam farkı.

---

### W-12 — `archive_news()` 30+ Opsiyonel Parametre Alıyor (Satır 486–511)
`archive_news()` şu anda 30 farklı opsiyonel keyword argümanı kabul ediyor. Her yeni analitik modül eklendiğinde buraya bir parametre ekleniyor. Bu, `archive_news()` çağrısının bakımını ve okunabilirliğini zorlaştırıyor. Büyük call site'ların her biri 30 satır yer kaplıyor.

---

## 🔧 FIRSATLAR — Kök Fixler (Opportunities)

### O-1 — `_attempt_publish()` Decompose Edilmeli
Her gate'i ayrı bir pure function olarak çıkar:
- `_gate_consecutive_roundup(event, j_state) → (bool, str)`
- `_gate_global_night(event) → (bool, str)`
- `_gate_category_rotation(event, j_state) → (bool, str)`
- `_gate_session_cap(event, j_state) → (bool, str)`
- `_gate_story_dedup(event, j_state, now_ts) → (bool, str)`
- `_gate_proximity_dedup(event, j_state, now_ts) → (bool, str)`
- `_gate_volume(event, continuity_lane) → (bool, str)`
- `_gate_pulse_quality(event, continuity_lane) → (bool, str)`
- `_gate_tier_daily_cap(event, j_state) → (bool, str)`

Orchestrator fonksiyon bu gate'leri sırayla çağırır. Her gate unit test edilebilir hale gelir. `candidates` ve `now_ts` bağımlılıkları parametre olarak explicit geçilir, closure değil.

---

### O-2 — `save_journalism_state()` Temizleme Listesi Genişletilmeli
**Hedef anahtar tipleri:**
- `story_pub:*` → 2 saatten eski kayıtlar silinmeli
- `session_cat_count:*` → UTC günü değiştiğinde sıfırlanmalı (yeni gün = yeni oturum sayacı)

```python
elif k.startswith("story_pub:"):
    ts_part = float(_sv.get("ts", 0)) if isinstance(_sv, dict) else 0
    if ts_part < (_now - 7200):  # 2 saatten eski
        keys_to_delete.append(k)
elif k.startswith("session_cat_count:"):
    _saved_date = state.get("_session_cat_date", "")
    if _saved_date != _today:
        keys_to_delete.append(k)
```

---

### O-3 — WHALE_ALERT'i `_story_exempt_types`'a Ekle
**Tek satır fix (Satır 1398):**
```python
_story_exempt_types = {"LIVE_SPORTS_SHOCK", "WHALE_ALERT"}
```
Kod yorumuna (Satır 1396–1397) zaten muafiyet belirtilmiş. Sadece implementasyona eklenmemiş.

---

### O-4 — RESOLUTION İçin Deterministik `make_event_id()`
**Satır 828–831 arasına eklenecek:**
```python
if e_type == "RESOLUTION":
    return f"{raw_id}_RESOLUTION"  # Sabit ID — bir kez çözüme kavuşur
```
Saatlik döngüsel key yerine sabit bir key, aynı resolution'ın iki kez yayınlanmasını kökte engeller.

---

### O-5 — `now_ts`'i `_attempt_publish()` İçinde Tazele veya Parametre Geçir
İki seçenek:
- **Basit:** `_attempt_publish()` başında `now_ts = time.time()` yeniden yakala (closure'dan bağımsız).
- **Daha doğru:** `_attempt_publish(..., now_ts: float = None)` — parametre olarak geç, None ise içinde hesapla.

Bu değişiklik proximity dedup'ın uzun API çağrılarından etkilenmesini engelliyor.

---

### O-6 — `_posts_last_hour` 2. Tier A Yayını Öncesinde Yenilenmeli
`_dual_publish_ok` hesabı "dual_continue" dönüşünden sonra tekrar değerlendirilmeli:
```python
if _pub_res == "dual_continue":
    _posts_last_hour = tweet_controller._count_posts_last_hour()  # tazele
    _dual_publish_ok = (
        _current_bracket in ("transatlantic", "us_evening")
        and _posts_last_hour < (_bracket_limit - 1)
    )
    continue
```

---

### O-7 — `is_connected()` Polymarket API'ye Ping Atmalı
```python
def is_connected():
    try:
        requests.head("https://gamma-api.polymarket.com", timeout=5)
        return True
    except Exception:
        return False
```
Google yerine gerçekten kullanılan API endpoint. Botu Polymarket'in gerçek erişilebilirliğiyle ilişkilendiriyor.

---

### O-8 — `_save_mkt_states = None` Durumunda CRITICAL Log + Degraded Mode
```python
except Exception as _mkt_load_err:
    _mkt_states = {}
    _save_mkt_states = None
    bot_logger.critical(
        "[MktStates] Import failed — Layer 1 dedup DEGRADED: %s", _mkt_load_err
    )
```
Sessiz geçme yerine görünür uyarı. İsteğe bağlı olarak bir `_dedup_degraded` bayrağı ile MARKET_PULSE ve CATEGORY_ROUNDUP yayınları geçici olarak durdurulabilir.

---

### O-9 — `archive_news()` DataClass'a Taşınmalı
30 opsiyonel parametre yerine bir `ArchiveEntry` dataclass:
```python
@dataclass
class ArchiveEntry:
    event_id: str
    news_text: str
    status: str = "archived"
    tweet_id: str | None = None
    signal_type: str | None = None
    market_id: str | None = None
    # ... diğer alanlar
```
`archive_news(entry: ArchiveEntry)` şeklinde çağrılır. IDE otomatik tamamlama çalışır, eksik alan hataları compile-time'da yakalanır.

---

### O-10 — `session_cat_count:*` Günlük Sıfırlama Mekanizması
Mevcut durum: bot yeniden başlatılana kadar sayaç sıfırlanmıyor. Long-running session'larda sports kategorisi 4 kota dolarsa günün geri kalanında sports'tan hiç yayın yapılamaz.

`save_journalism_state()` içinde:
```python
elif k.startswith("session_cat_count:"):
    if state.get("_session_cat_date", "") != _today:
        keys_to_delete.append(k)
# Yeni günü kaydet
state["_session_cat_date"] = _today
```

---

## ☠️ TEHDİTLER (Threats)

### T-1 — j_state Dosyası Kontrol Edilemeyen Büyüme
Her başarılı yayın en az 1 `story_pub:` anahtarı + 1 `session_cat_count:` artışı yazıyor. Temizleme mekanizması yok. 7/24 çalışan bir bot, günde ortalama 16 yayın yaparsa 30 günde 480+ `story_pub:` anahtarı biriktirir. `j_state` JSON dosyasının boyutu her gün büyür. Ekstra modüller (editorial_calibration, coverage_engine) kendi state'lerini de j_state'e yazıyorsa büyüme hızlanır. SSD'si sınırlı VPS'lerde kritik bir risk.

---

### T-2 — `candidates` Closure Riski Refactoring'de Patlar
`candidates` dış döngü değişkeni, `_attempt_publish()` içinde `len(candidates)` ile kullanılıyor. Şu anda sadece log amaçlı, sessiz bir anlam hatası. Ancak ileride `candidates` başka bir amaçla kullanılırsa (örneğin 2. adayı seçmek için), continuity lane çağrısında yanlış listeye erişilir ve debugging saatler alır.

---

### T-3 — Stale `now_ts` + X API Timeout = Ghost Yayın
X API rate-limit dönemlerinde yanıt 30–90 saniye sürebilir. `now_ts` sabit. Bir market "59.5 dakika önce yayınlandı" okunan proximity dedup, API gecikmesinden sonra gerçekte "61 dakika önce" olmuş olabilir. Ama kontrol sırası nedeniyle bu market tekrar yayınlanır. `PROXIMITY_DEDUP_MINUTES_TIER_A = 120` ile bu risk azalmış olsa da BREAKING/NEW_LISTING için 60 dakikalık pencere hâlâ açık.

---

### T-4 — `wh_success is None` → "skipped_hold" Yanlış Sınıflandırması (Satır 2052–2055)
```python
if wh_success is None:
    bot_logger.info(f"x_bot HOLD on ...")
    archive_news(event_id, news_cast, status="skipped_hold")
    return "skip"
```
`post_x()` ağ hatası veya timeout durumunda da `None` dönebilir. Bu case "controller HOLD" olarak arşivleniyor. Kalite analitiği, gerçekte ağ hatası olan olayları "içerik kalitesi nedeniyle beklemeye alındı" olarak sayıyor. `self_audit` geri besleme verisi kirletilmiş oluyor.

---

### T-5 — State Dosyası Bozulursa Sessiz Sıfırlama
`cfg.safe_json_load` bozuk JSON'da boş dict/list döndürüyor. Sunucu çöküşü sırasında `market_states.json` yarım yazılmışsa, bir sonraki başlatmada tüm Layer 1 dedup sıfırlanıyor — 6h cooldown'lar uçuyor, aynı marketler sanki hiç yayınlanmamış gibi tekrar aday oluyor. Backup veya checksum mekanizması yok.

---

### T-6 — `daily_tier_*` Sayaçları UTC Gün Sınırını Farklı Hesaplıyor Olabilir
Satır 1539'da `datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")` ile `_today` alınıyor. Ancak botun başka yerlerinde `cfg.now()` kullanılıyor ki bu timezone'a göre farklı dönebilir. Eğer sunucu yerel saati UTC+N ise ve `cfg.now()` yerel saati dönüyorsa, günlük sayaçlar gece yarısında sıfırlanmak yerine N saat geç sıfırlanabilir — bir günde bir tier limitini 2 kez tüketme imkânı doğar.

---

## 📊 Özet Tablo

| # | Kategori | Başlık | Öncelik | Satır Ref. |
|---|----------|--------|---------|------------|
| S-1 | Güçlü | OS düzeyinde tek örnek kilidi | — | 149–159 |
| S-2 | Güçlü | Atomik JSON yazma her yerde | — | Tüm state dosyaları |
| S-3 | Güçlü | Self-audit döngüsü | — | 632–746 |
| S-4 | Güçlü | Devre kesici | — | 2616–2670 |
| S-5 | Güçlü | Girdi doğrulayıcı | — | 162–200 |
| S-6 | Güçlü | 4 katmanlı dedup | — | Çok yer |
| S-7 | Güçlü | Shape fingerprint penalty | — | 215–226 |
| S-8 | Güçlü | Performans geri besleme döngüsü | — | 142–146 |
| S-9 | Güçlü | Tier hiyerarşisi | — | 1230–1235 |
| S-10 | Güçlü | Kapsamlı observability | — | 74–105 |
| S-11 | Güçlü | Anlatı sürekliliği kontrolü | — | 1691–1711 |
| S-12 | Güçlü | Kritik olmayan modüller try/except | — | 54–105 |
| S-13 | Güçlü | API key startup doğrulama | — | 459–483 |
| W-1 | Zayıf | `_attempt_publish()` 700 satır monolith | 🔴 Yüksek | 1296–2391 |
| W-2 | Zayıf | `story_pub:*` asla temizlenmiyor | 🔴 Yüksek | 783–807 |
| W-3 | Zayıf | `now_ts` stale kalabiliyor | 🟡 Orta | 1084 |
| W-4 | Zayıf | `_posts_last_hour` donmuş değer | 🟡 Orta | 1222–1226 |
| W-5 | Zayıf | WHALE_ALERT story_exempt'te yok | 🟡 Orta | 1398 |
| W-6 | Zayıf | RESOLUTION saatlik event_id üretiyor | 🟡 Orta | 810–863 |
| W-7 | Zayıf | `candidates` closure bağımlılığı | 🟢 Düşük | 1796 |
| W-8 | Zayıf | `is_connected()` google.com ping | 🟢 Düşük | 749–755 |
| W-9 | Zayıf | `_save_mkt_states=None` sessiz geçiyor | 🔴 Yüksek | 934–938 |
| W-10 | Zayıf | j_state döngü ortası yazması | 🟡 Orta | 1052–1082 |
| W-11 | Zayıf | Bracket label senkronsuz | 🟢 Düşük | 2679–2686 |
| W-12 | Zayıf | `archive_news()` 30+ parametre | 🟢 Düşük | 486–511 |
| O-1 | Fırsat | `_attempt_publish()` decompose | 🔴 Yüksek | — |
| O-2 | Fırsat | State cleanup genişlet | 🔴 Yüksek | — |
| O-3 | Fırsat | WHALE_ALERT story muafiyet | 🟡 Orta | — |
| O-4 | Fırsat | RESOLUTION deterministik event_id | 🟡 Orta | — |
| O-5 | Fırsat | `now_ts` tazele veya parametre geç | 🟡 Orta | — |
| O-6 | Fırsat | `_posts_last_hour` dual publish önce yenile | 🟡 Orta | — |
| O-7 | Fırsat | `is_connected()` polymarket endpoint'e ping | 🟢 Düşük | — |
| O-8 | Fırsat | `_save_mkt_states=None` CRITICAL log | 🔴 Yüksek | — |
| O-9 | Fırsat | `archive_news()` dataclass'a taşı | 🟢 Düşük | — |
| O-10 | Fırsat | `session_cat_count:*` günlük sıfırlama | 🟡 Orta | — |
| T-1 | Tehdit | j_state kontrol edilemeyen büyüme | 🔴 Yüksek | — |
| T-2 | Tehdit | `candidates` closure patlaması | 🟡 Orta | — |
| T-3 | Tehdit | Stale `now_ts` + API timeout = ghost yayın | 🟡 Orta | — |
| T-4 | Tehdit | `wh_success=None` yanlış sınıflandırma | 🟡 Orta | 2052–2055 |
| T-5 | Tehdit | State dosyası bozulursa sessiz sıfırlama | 🔴 Yüksek | — |
| T-6 | Tehdit | `daily_tier_*` UTC/yerel saat uyumsuzluğu | 🟢 Düşük | 1539 |

---

## 🎯 Uygulama Öncelik Listesi

**Acil (hemen uygulanabilir, düşük risk):**
1. O-3 — WHALE_ALERT'i `_story_exempt_types`'a ekle (tek satır)
2. O-4 — RESOLUTION deterministik event_id (3 satır)
3. O-2 — `save_journalism_state()` cleanup genişletme (15–20 satır)
4. O-8 — `_save_mkt_states=None` CRITICAL log ekle (3 satır)

**Orta vadeli (dikkatli planlama gerekir):**
5. O-5 — `now_ts` tazele (5–10 satır, proxy test yap)
6. O-6 — `_posts_last_hour` dual publish öncesi yenile (5 satır)
7. O-7 — `is_connected()` endpoint değişikliği (3 satır)
8. O-10 — `session_cat_count:*` günlük sıfırlama (10–15 satır)

**Uzun vadeli (refactoring):**
9. O-1 — `_attempt_publish()` decompose (büyük değişiklik, test suite gerekli)
10. O-9 — `archive_news()` dataclass (bakım iyileştirme)

---

*Analiz: Tüm 2699 satır okunarak yapılmıştır. Kod değişikliği yapılmamıştır.*
