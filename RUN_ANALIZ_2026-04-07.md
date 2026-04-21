# polfiBOT — Çalıştırma Analizi & Kök Fix Listesi
**Oturum**: `2026-04-07 08:22:04` → `2026-04-07 15:00:35`
**Süre**: 6s 38d | **Döngü**: 56 | **Yayın**: 16 | **Boş döngü**: 40 (%71)

---

## EDİTÖRYEL

### Bulgular

**1 — Kategori Hakimiyeti (Sports %44)**
16 yayından 7'si Sports, 5'i Politics, 3'ü Crypto, 1'i Finance, 1'i Science. Bot stratejik tercihe değil, mevcut sinyal üretimi ve gate konfigürasyonunun yan etkisine göre hareket etti. Real Madrid/Bayern, EPL Winner, Heat/Raptors, Monte Carlo Tennis, CS:GO ile spor ağırlıklı bir feed oluştu — tek kategoriden 5 yayın üst limiti yoktu.

**2 — Aynı Story, İki Farklı Market (Story Çakışması)**
- `EPL Winner` → 09:36 MARKET_SHOCK + 10:42 WHALE_ALERT (66 dakika, ayrı sinyal tipi)
- `Bitcoin fiyat` → 13:55 MARKET_SHOCK ("April 7") + 14:42 MARKET_SHOCK ("April 6-12") (47 dakika, ayrı market ID)
- `İran` → 09:49 WHALE_ALERT (rejim düşer mi?) + 14:35 WHALE_ALERT (ABD savaşır mı?) (290 dakika, tematik örtüşme)

Market ID dedup çalıştı ama *story-level* bağlantıyı göremedi. Okuyucu tarafında aynı konu iki kez işlendi.

**3 — CS:GO ile Açılış (Esports NEW_LISTING)**
İlk yayın (08:22) bir esports maçıydı — Counter-Strike MIBR vs EYEBALLERS. Esports penalty yalnızca NW scoring'de devrede; NEW_LISTING akışı bunu devre dışı bırakmıyor. $50k altı hacimli esports NEW_LISTING için editöryal değer düşük.

**4 — Intraday "Bugünkü Fiyat" Marketi Freshness Sorunu**
"Bitcoin price on April 7?" marketi her döngüde sabit 23.5 NW skoru aldı — quality_gate'i geçemedi, ama MARKET_SHOCK olarak 13:55'te yayınlandı. Date-specific intraday market ("April 7") aynı gün haftalık versiyonuyla ("April 6-12") zaten kapsandığında fazladan noise üretiyor. BTC'nin iki kez yayınlanmasının doğrudan nedeni bu.

**5 — Hiç Çıkmayan Sinyal Tipleri**
6.5 saatlik oturumda THRESHOLD_CROSS, VOLUME_SURGE, MOMENTUM_SHIFT ve EXPIRING_SOON sıfır yayın üretti. Bu sinyallerin gate'lerde sistematik olarak bloklanıp bloklanmadığı belirsiz; tüm döngülerde aday bile üretip üretmedikleri log'dan okunmuyor.

**6 — category_rotation Kritik Haberleri Siliyor**
BREAKING politics yayınından hemen sonra category_rotation; Nobel Peace Prize ($107k+), US-Iran nuclear deal ($79k+), Russia-Ukraine ceasefire ($70k+), Pete Hegseth impeachment gibi yüksek haber değerli marketleri sistematik olarak blokluyor. MARKET_PULSE, heartbeat niteliğinde bir sinyal — category_rotation'a değil, kendi posted_events.json dedup'ına güvenmeli.

---

### Editöryal Kök Fixler

**EF-1 — Story-Level Dedup: `main.py` + `tweet_controller.py`**
Market ID değil, aynı kategoride benzer başlık içeriğine göre 2h soft block. Hedef: EPL Winner ve BTC fiyat tekrarını önle.
*Uygulama*: `_story_fingerprint(title)` → başlıktan kategori + anahtar kelime çıkar → `story_dedup_cache` dict'inde 2h pencere.

**EF-2 — Kategori Cap: `main.py`**
Aynı oturumda tek kategoriden maksimum 4 yayın (`SESSION_CATEGORY_CAP = 4`). Sayaç `session_category_counts` dict'inde tutulur, döngü başında sıfırlanmaz — bot çalıştığı sürece birikir.
*Etki*: Sports 7/16 → teorik maksimum 4/16.

**EF-3 — Esports NEW_LISTING Volume Gate: `polymarket_fetcher.py`**
NEW_LISTING sinyali üretiminde esports keyword eşleşmesi ve `vol_24h < ESPORTS_HIGH_VOL_THRESHOLD` ($50k) koşulu → sinyal skip.

**EF-4 — Intraday Date-Specific Market Penalty: `newsworthiness.py`**
Market başlığında `today.strftime("%B %-d")` veya `today.strftime("%b %-d")` (örn. "April 7") geçiyorsa `freshness_penalty += 0.30`. Daha uzun vadeli ("April 6-12") versiyon varken günlük versiyon zaten kapsanmış sayılır.

**EF-5 — Sıfır Çıktı Sinyal Tipi Audit: `main.py` loglama**
THRESHOLD_CROSS, VOLUME_SURGE, EXPIRING_SOON, MOMENTUM_SHIFT için Tier sınıflandırma öncesine `logger.debug(f"[CANDIDATE] {e_type} …")` eklenir. Böylece sonraki çalıştırmada bu sinyallerin aday olup olmadığı log'dan okunabilir.

---

## YAYIN

### Bulgular

**1 — %71 Boş Döngü (40/56)**
Döngülerin büyük çoğunluğu yayın yapamadan kapandı. Ana nedenler: quality_gate (479 hit) ve volume_gate (376 hit). Bu iki gate birlikte MARKET_PULSE'u neredeyse tamamen etkisiz kılıyor.

**2 — pulse_gate $150k Kritik Haberleri Engelliyor**
Tüm oturum boyunca pulse_gate'de bloklu kalan marketler:

| Market | Vol (24h) | Haber Değeri |
|---|---|---|
| US-Iran nuclear deal by April 30? | $79-80k | Çok Yüksek |
| Which countries will conduct military action against Israel? | $91-96k | Yüksek |
| Nobel Peace Prize Winner 2026 | $107-110k | Yüksek |
| Russia x Ukraine ceasefire by end of 2026? | $70k | Yüksek |

Dördü de $150k eşiğini aşamadı, 6.5 saat boyunca hiç yayınlanamadı. Eşiğin $60k'ya çekilmesi tüm bu marketleri serbest bırakır.

**3 — MARKET_PULSE quality_gate 65 — Yapısal Ulaşılamaz Eşik**
Oturumda gözlemlenen MARKET_PULSE NW skor aralığı: **18.8 – 36.5**. En yüksek gözlemlenen 36.5 (Counter-Strike, anlık olarak). Eşik 65. MARKET_PULSE yapısal olarak velocity=0 (aktif fiyat hareketi yok), düşük volume_anomaly — freshness tek başına 65'e ulaştıramaz. Bu sinyal tipi için 65 eşiği "asla geçilemez" anlamına geliyor. MARKET_PULSE özel eşik: **35**.

**4 — Proximity Dedup 1h Penceresi EPL Kaçırmadı — Sadece Geciktirdi**
EPL Winner 09:36'da yayınlandı → proximity dedup 10:36'ya kadar blokluyor → 10:42'de WHALE_ALERT olarak tekrar yayınlandı (66 dakika). 1h pencere yetmedi. Tier A sinyalleri için **2h** proximity dedup önerilir.

**5 — MARKET_PULSE category_rotation'a Takılıyor**
Aynı kategori kısıtı MARKET_PULSE'u da vuruyor: Politics sekmesinde Nobel Peace Prize, alien confirmation, Pete Hegseth impeachment art arda bloklandı. MARKET_PULSE her kategorinin heartbeat'i — kategori rotasyona değil, kendi 24h posted_events dedup'ına güvenmeli.

**6 — BTC/ETH "Bu Hafta Fiyat" + "Bugün Fiyat" Çift Yayın**
Haftalık versiyonu ("April 6-12") varken günlük versiyon ("April 7") ayrıca MARKET_SHOCK olarak yayınlandı. 47 dakika arayla iki BTC yayını oluştu. story-level dedup (EF-1) ve intraday penalty (EF-4) bu durumu önler.

---

### Yayın Kök Fixleri

**PF-1 — pulse_gate $150k → $60k: `config.py`**
```python
MARKET_PULSE_VOLUME_THRESHOLD = 60_000   # 150_000 → 60_000
```
*Etki*: US-Iran ($79k), Russia-Ukraine ($70k), Nobel ($107k), military action ($91k) serbest kalır.

**PF-2 — MARKET_PULSE quality_gate sinyal-özel eşik: `main.py`**
```python
QUALITY_GATE_BY_TYPE = {
    "MARKET_PULSE":    35,
    "CATEGORY_ROUNDUP": 20,
    # default: 65
}
```
MARKET_PULSE için NW skoru ≥ 35 → quality_gate geçer. 36.5 (CS:GO) ile bile yayın yapılabilir hale gelir; 18.8 (Hamas) hâlâ bloklu kalır.

**PF-3 — Tier A proximity dedup 1h → 2h: `tweet_controller.py` + `main.py`**
```python
PROXIMITY_DEDUP_MINUTES_TIER_A = 120   # 60 → 120
```
WHALE_ALERT ve MARKET_SHOCK sinyal tiplerinde market_id bazlı 2 saatlik pencere.

**PF-4 — MARKET_PULSE category_rotation muafiyeti: `main.py`**
category_rotation kontrolü: `if e_type == "MARKET_PULSE": continue  # skip rotation check`
MARKET_PULSE zaten posted_events.json 24h dedup ile korunuyor.

**PF-5 — THRESHOLD_CROSS/VOLUME_SURGE/EXPIRING_SOON candidate log: `main.py`**
Tier sınıflandırma öncesi debug log → sonraki çalıştırmada bu sinyallerin üretilip üretilmediği netleşir.

**PF-6 — Session Category Cap: `main.py`** *(EF-2 ile aynı fix — yayın katmanında da uygulanır)*
Tier seçim havuzuna girerken `session_category_counts[cat] >= SESSION_CATEGORY_CAP` kontrolü → fazlası Tier B'ye indirilir (değil atılır — en yüksek NW skoru her zaman aday kalır).

---

## Özet Tablo

| Fix | Başlık | Dosya | Etki |
|---|---|---|---|
| EF-1 | Story-level dedup | main.py, tweet_controller.py | EPL/BTC/Iran tekrarını önler |
| EF-2/PF-6 | Kategori cap (max 4) | main.py | Sports %44 → ≤%25 |
| EF-3 | Esports NEW_LISTING vol gate | polymarket_fetcher.py | CS:GO açılış sorununu giderir |
| EF-4 | Intraday date penalty | newsworthiness.py | "April 7" BTC çift yayınını önler |
| EF-5/PF-5 | Sıfır sinyal audit log | main.py | THRESHOLD_CROSS vb. kör nokta |
| PF-1 | pulse_gate $150k→$60k | config.py | Nobel/Iran/Ukraine serbest kalır |
| PF-2 | MARKET_PULSE quality eşik 65→35 | main.py | Heartbeat sinyali çalışır hale gelir |
| PF-3 | Proximity dedup 1h→2h (Tier A) | tweet_controller.py | EPL 66dk kaçağını kapatır |
| PF-4 | MARKET_PULSE rotation muafiyeti | main.py | Politics MARKET_PULSE geçer |
