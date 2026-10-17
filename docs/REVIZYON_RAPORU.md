# REVİZYON RAPORU — tradingview-webhook-bot

Kapsam: tutarsızlık, çakışma, mantık hatası ve engel denetimi. Kripto (Binance TR), NASDAQ (Alpaca) ve BIST (yalnızca simülasyon) ayrı değerlendirildi. Ölçüt: kâr odaklılık (net R:R, maliyet, çıkışların asla engellenmemesi).

## ⚠️ SİZİN KARAR VERMENİZ GEREKENLER
| Konu | Şu anki ayar | Not |
|---|---|---|
| `crypto_live_override=True` | PAPER modda bile kripto **gerçek Binance TR emri** gönderir | Eski hibrit tasarımınız korundu. Test modunda gerçek para istemiyorsanız `False` yapın. |
| `alpaca_force_paper=False` | Hisse, `trading_mode`'u izler (LIVE → gerçek) | Hisseyi her zaman kâğıt hesapta tutmak için `True`. |
| NASDAQ gerçek pozisyon kotası | 4 (eskiden fiilen 12) | `quota_nasdaq` ile değişir; toplam `quota_total=10`. |
| Genişletilmiş saatler | Açık, **yarı risk**, tam sayı hisse | Ince tahta + broker tarafında bracket yok; kapatmayı değerlendirin (`alpaca_extended_hours`). |
| IP izin listesi | Kapalı (`enforce_ip_allowlist=False`) | Üretimde `True` yapıp TradingView IP'lerini tanımlayın. |
| Risk modu sayıları | Monoton tablo (AGGRESSIVE→CONSERVATIVE) | Eskiden tutarsızdı; yeni değerleri gözden geçirin. |
| Sert kurallar | Yeniden etkin (risk skoru, volatilite kilidi, makro şok) | Eskiden devre dışı bırakılmıştı. |

## Bulunan ve düzeltilen başlıca hatalar
**Kritik (para kaybettirebilecek / işlem akışını kıran)**
1. `order_router.process_order`: fonksiyon içi `import` yüzünden `UnboundLocalError`, `try/except` tarafından yutuluyor, **portföy kotası hiç çalışmıyordu**. Modül sonunda yeniden yazıldı; gölgeleme taraması test olarak eklendi.
2. Çıkış sinyalleri (SELL/CLOSE) konsey, spread, piyasa saati, flood-breaker ve koruma modunda engelleniyordu → artık **hızlı yol**: hiçbir giriş kapısına takılmaz; yerelde kayıt yoksa gerçek rotada broker'daki yetim pozisyon kapatılır.
3. Broker'a giden TP/SL ile yerel pozisyonun TP/SL'i farklı hesaplanıyordu (DESYNC). Artık tek hat; broker emri pozisyonun **nihai** seviyeleriyle gider.
4. Binance TR: sinyal/TP/SL USDT ölçeğinde, emir `_TRY` çiftine gidiyordu → OCO yanlış fiyatla kuruluyor/reddediliyordu. TRY parite oranıyla dönüştürülüyor; güvenilir oran yoksa OCO kurulmaz (yerel stop devrede).
5. Paper/Live yönlendirmesi 6 farklı yerde 6 farklı şekilde hesaplanıyordu → `settings.paper_for()` / `alpaca_paper` / `binance_paper` tek kaynak.
6. `live_stream.close_position`: yerel `logger/settings` import'ları gölgeleme riski → kaldırıldı. Hayalet pozisyon temizliği yalnızca NASDAQ + LIVE.
7. Var olmayan `utils.thought_stream` import'u (3 yer) → `services.engine.bot_thought_stream`.

**Kâr/mantık**
8. Net R:R: maliyet düşülmeden R:R hesaplanıyordu. Artık `net_rr = (TP−maliyet)/(SL+maliyet)`; piyasaya göre ayrı taban (kripto 1.5 / hisse 1.2) ve mutlak taban 1.0. `NEGATIVE_EDGE_NET_RR_x` ile reddedilir. Varlık arketipi birleşiminden sonra da `live_stream`'de TP maliyete göre yükseltilir (SL'ye, yani NEAR/arketip nefes payına dokunulmaz).
9. Pozisyon boyutu, varlık arketipinin genişlettiği gerçek SL'e göre hesaplanıyor (aksi halde gerçek risk hedeflenen %1'i aşıyordu).
10. Grid modu TP'yi 0.5×ATR, SL'yi 0.17×ATR'ye çekip gürültüde anında stop ediyordu → normal ATR hattı; maliyeti karşılamıyorsa işlem reddedilir.
11. Strateji etiketi (Mean Reversion/Arbitraj) TP geçersiz kılmaları ölü koddu → çalışıyor.
12. Bütçe: zarar sonrası bütçe küçülmüyordu → taban + gerçekleşmiş net PnL − komisyon (tabanın %50'sinde tabanlı), piyasa başına yalıtılmış.
13. Kelly: `net_pnl` yerine `pnl` okuyor, en eski 20 işlemi alıyor, gölge işlemleri sayıyordu → düzeltildi; sıfır PnL kazanç/kayıp sayılmaz.
14. Hard rules: `base_qty` küçültme çarpanları uygulanmıyordu; düşük hacim/deneyim hafızası ret yerine 0.5× küçültme.
15. FOMO kalkanı TRY/USDT para birimi uyuşmazlığında sahte ret üretiyordu → |sapma|>%50'de atlanır.
16. Tek bir `normalize_symbol` / `classify_market`: “içinde BTC geçiyorsa kripto” hatası (GBTC gibi hisse spread kontrolünden muaf kalıyordu) giderildi.
17. Spread limiti piyasaya göre ayrı (kripto %0.30, majör %0.10, hisse %0.15); quote yoksa kripto atlanır (loglanır), hisse WAIT.

**NASDAQ seans/saat**
18. ABD seansı America/New_York ile (DST, resmi tatiller, erken kapanış). Açılış 30 dk cooldown ve kapanış 30 dk koruması **yalnızca girişler** için; çıkışlar her zaman serbest.
19. Alpaca: `extended_hours` yalnızca gerçek PRE/POST seansında. Eskiden “giriş cooldown'ı” kapalı sayılınca regular seansta kesirli lot tam sayıya yuvarlanıyordu; bracket emrine `extended_hours` ekleniyordu (reddediliyordu).

**Webhook / güvenlik**
20. Kimlik doğrulama koruma modu kontrolünden önce; token ve passphrase `compare_digest`. Gecikme kontrolü ve flood-breaker yalnızca girişler için. Idempotency anahtarı WAIT'te geri alınır; bellek temizliği eklendi.
21. Şema: ms/sn/ISO zaman damgası, bool/str indikatör dönüşümü, LONG→BUY, FLAT/EXIT→CLOSE; SHORT bilinçli olarak geçersiz.
22. Varsayılan `trading_mode` artık `PAPER`; geçersiz mod reddedilir. Zayıf sırlar için başlangıç uyarısı.

## Doğrulama
`tests/test_core_logic.py` (7 test) ve `tests/test_order_router.py` (8 test) — düz assert; sandbox'ta ağır bağımlılıklar sahte modüllerle değiştirildi.
Çalıştırma: `python tests/test_core_logic.py` ve `python tests/test_order_router.py`.

**Doğrulanamayanlar (sandbox sınırı):** gerçek Alpaca/Binance TR API çağrıları, FastAPI uçtan uca çalıştırma, `core/logger.py`/`loguru` ve ağır ML bağımlılıkları. Üretime almadan önce **PAPER modda ve `crypto_live_override=False` ile** birkaç gün izleyin.

## Dokunulmayan / öneri
- Konsey, nötr veri durumunda “fail-open” davranabiliyor; veri eksikse reddetmesi daha güvenli olabilir.
- `.env` dosyasına bilerek dokunulmadı/okunmadı. Gerçek sırları (Binance/Alpaca anahtarı, passphrase) güçlü değerlerle değiştirdiğinizden emin olun.
- `requirements.txt`'e `tzdata` eklendi (Windows'ta `zoneinfo` için gerekli).

---

# 2. TUR — KONSEY DENETİMİ (3 alt komite + regresyon denetçisi)

Yöntem: Kripto Risk, NASDAQ/Alpaca ve Sistem Bütünlüğü/Kaos komiteleri bağımsız çalıştı (~140 saldırgan senaryo; `tests/scen_crypto.py`, `scen_nasdaq.py`, `scen_chaos.py`). Düzeltmeleri tek elden yaptım, ardından bağımsız bir "Regresyon Denetçisi" yeni değişiklikleri inceledi; bulduğu 7 kusur da giderildi. Kalıcı testler: `test_core_logic.py` (7) + `test_order_router.py` (18) = **25 test geçiyor**.
(`scen_*.py` keşif betikleridir; çıktılarındaki “BULGU” etiketlerinin bir kısmı bilinçli kabul edilen davranışları işaretler.)

## Düzeltilen KRİTİK bulgular
| # | Sorun | Düzeltme |
|---|---|---|
| 1 | `binance_bridge.close_position`: `.replace("BTC","")` BTC'yi boş varlığa çeviriyordu → BTC stop/SELL'i borsada **hiç kapanmıyordu** | Taban varlık sembolün ilk parçasından |
| 2 | Binance kapatma hatası yutulup yerelde “kapandı” yazılıyor, coin borsada kalıyordu | Gerçek rotada hata → `PENDING_CLOSE`, yeniden denenir (neden korunur). Ayrıca PENDING_CLOSE yeniden deneme kuyruğu eskiden hiç çalışmıyordu (`status != OPEN` kontrolü) |
| 3 | Restart'ta her kripto pozisyon **ikiye katlanıyordu** (broker `BTC_TRY` ↔ yerel `BTCUSDT`, TRY fiyatlı zombi kopya bütçeyi tüketiyordu) | Taban varlıkla eşleştirme; içe aktarılan nominal USD'ye çevrilir; fiyatı bilinmeyen toz token alınmaz |
| 4 | API hatasında (401/403/429, anahtar yok, devre kesici) `sync_open_positions` `[]` dönüyor → LIVE'da **gerçek hisse pozisyonu “hayalet” sanılıp siliniyor** | Hata → `None`; ayrıca hayalet temizliği artık broker'a kapatma emri göndermez |
| 5 | Giriş broker'da beklerken (PENDING_BROKER) gelen SELL kayboluyordu | Giriş kilidi + bekleme; çok dilimli girişte çıkış kuyruğa alınır, giriş bitince kapanır |
| 6 | Açılış cooldown/kapanış korumasında (09:30–10:00, 15:30–16:00 ET) yerel SL/TP/flash-crash değerlendirilmiyordu | `is_market_open(..., for_exit=True)` |
| 7 | State reconciler kripto/BIST'i “Alpaca'da eksik” sayıp **kalıcı sahte DESYNC → tüm girişler duruyordu** | Yalnızca NASDAQ karşılaştırılır |
| 8 | DB okuma hatasında boş durumla başlanıp sonraki kayıt gerçek pozisyonları **eziyordu** | `get_store_strict`; yükleme başarısızsa kayıt atlanır, tek bozuk kayıt diğerlerini kesmez |
| 9 | Eşzamanlı iki BUY kota/duplicate/bütçeyi aşabiliyordu (kilit yok) | Giriş kilidi (`RLock`); kota hatası artık **fail-closed**; çıkışlar kilitlenmez |

## Düzeltilen ORTA / DÜŞÜK bulgular
- **TRY kotalı sinyal** (`BTCTRY`): bütçe USD sayıldığı için nominal ~40× şişiyordu. Artık USDT'ye çevrilir (fiyat, TP, SL ve mutlak göstergeler kurla); kur alınamazsa `TRY_QUOTE_RATE_UNAVAILABLE` ile reddedilir. FOMO kalkanı da TRY fiyatı kurla çevirerek çalışır.
- **Aynı varlık, farklı kuote** (BTCUSDT/BTCTRY): duplicate, 10 dk cooldown ve zarar-kesici karantinası artık taban varlıkla çalışır.
- **Net R:R & boyutlandırma tek hat** (`services/risk_engine/levels.py`): ATR kauçuk kalkanı + varlık arketipi (NEAR %5 nefes payı, **+%2 başa-baş direktifi korunur**) + net R:R tabanı 1.2; hem boyutlandırma hem gerçek pozisyon aynı fonksiyonu kullanır (gerçek risk hedef %1'i aşmaz).
- **Başa-baş yuvarlaması**: fiyat 1–10 aralığında tetik +%1.6'ya, 1e-5 fiyatta +%0'a düşebiliyordu → fiyata duyarlı hassasiyet; tetik asla eşiğin altına inmez. BE kilidi artık gidiş-dönüş maliyetini karşılar (eskiden “başa-baş” stop net zarar yazıyordu).
- 1e-8 gibi çok küçük fiyatta giriş=TP=SL oluyordu; `qty` 0'a yuvarlanırsa pozisyon açılmaz.
- NaN/Inf: şema `allow_inf_nan=False`, `timestamp=Infinity` artık 500 değil 422, `hard_rules` ve router `_ind` NaN'a karşı kapalı (fail-closed).
- Çıkış sinyalinde `price` zorunlu değil (eksik fiyat yüzünden 422 alan çıkış kaybolmasın). Girişte zorunlu.
- Webhook: BIST girişi Alpaca makas kapısına takılmaz; spread çağrısı `to_thread` (event loop bloklanmaz); tekrar (retry) kopyaları flood sayacını şişirmez.
- Gap-down koruması (canlı fiyat sinyalin belirgin altındaysa bayat fiyattan girme).
- `trading_mode` doğrulayıcı (`live`→`LIVE`; geçersiz → `PAPER`); bilinmeyen modda pozisyon yetim kalmaz (rollback); SIMULATION'da `open_position` None ise artık “success” dönmez.
- Sistem genelinde kota/bütçe sabitleri (`auto_runner`: 12/14/10/8000/+2 bonus) → `settings.max_positions_for / stock_budget_usd / quota_total`.
- Piyasa kimliği: `open_position`, `live_stream` içindeki `"BTC" in sym` sezgileri `classify_market`'e bağlandı (BTCTRY artık kripto bütçesine/kotasına girer, GBTC hisse).
- Binance float modulo adım kaybı → `Decimal`; kısmi dolum yerel miktara yansıtılır; OCO kurulamazsa yanıtta `protected:false`. Alpaca bracket yedek düz emri `unprotected:true`.
- BRK.B/BRK-B sembolü; yarı iletken sektör haritası genişletildi (MU, AMAT, LRCX, KLAC, ASML, ARM, TXN, ADI, NXPI).

## Sentetik backtest (`tests/synthetic_backtest.py`) — DÜRÜST ÇERÇEVE
Gerçek piyasa verisine erişim yok; bu yüzden gerçek strateji kârı iddia edilemez. Test, **maliyet sonrası başabaş isabet oranını** ve rastgele yürüyüşte TP/SL olasılıklarını ölçer.

| Sembol | Eski başabaş isabet | Yeni başabaş isabet |
|---|---|---|
| BTCUSDT | %47 | %45 |
| NEARUSDT | %38 | **%45** |
| DOGEUSDT | %34 | **%41** |
| AAPL | %47 | %36 |
| NVDA | %46 | %45 |
| SMCI | %45 | %40 |

**Yorum / karar noktası:** Hisselerde yeni hat başabaşı belirgin iyileştirir. Yüksek-beta kriptoda (NEAR, DOGE) kullanıcı direktifi olan geniş yapısal SL (%5.5) nedeniyle gereken isabet oranı **yükselir** (R:R ≈1.2–1.5). Bu bilinçli tercihtir (silkelenmeyi önler, boyut küçülür, dolar riski sabit kalır); canlıda gerçek isabet oranı %45'in altında kalırsa SL'yi daraltmak veya TP'yi büyütmek (`POST_MERGE_MIN_RR` / arketip) değerlendirilmelidir.

## Dokunulmayan / bilinçli bırakılan / doğrulanamayan
- **Binance TR istemcisinde `create_oco_order` yok**: borsa tarafı stop hiç kurulmuyor. Tek koruma yerel izleme döngüsüdür; bot kapalıyken pozisyon korumasızdır. (Yanıtta artık `protected:false` bildirilir.) TR'de çalışan bir stop-limit emri uygulaması öneririm.
- Zaman-stopu / hacim-çekilmesi çıkışı (`strptime` ISO uyuşmazlığı yüzünden ölü kod) **bilerek açılmadı**: kendi DB analiziniz “Zaman Stopu”nu 2. büyük zarar kategorisi olarak gösteriyordu. İsterseniz `pos.is_paper` koşuluyla açabilirim.
- Alpaca kesirli lotta ayrı stop/limit bacakları ve bracket bacağı TIF davranışı ağ olmadığı için doğrulanamadı.
- Çıplak `LINK/SOL/BTC/ETH` gibi borsa önekisiz semboller kripto sayılır (bilinçli); önekli `NASDAQ:LINK` için ayrım yok. BIST resmi tatilleri modellenmedi (yalnızca simülasyonu etkiler).
- `core/logger.py` vb. birçok modül bu çalışma kopyasında yoktu (yalnızca bağımlı dosyalar alındı); gerçek projenizde var. Sandbox'ta bunlar sahtelenerek test edildi.

---

## 3. TUR — Darwin Arena Rotasyonu (2s Canlı Podyum + 30 dk ekstra dalga)

**Yeni:** `services/engine/darwin_arena_rotation.py` (+ `tests/test_arena_rotation.py`, 14 test).

| Özellik | Davranış |
|---|---|
| Rotasyon | TSİ çift saat başı (00,02,…) **ROTATION**: 4 Kripto / 4 NASDAQ / 2 BIST, toplam ≤ 10 |
| Ekstra dalga | Her :30 ve tek saat başı **EXTRA**: listedeki DİĞER (açık olmayan) ilk 4/4/2 |
| SS | Her dalga `data/darwin_arena_ss/ss_*.json` (Pillow kuruluysa `.png` de) |
| Gölge giriş | `open_shadow_position(reason="DARWIN_ARENA_…", bypass_quota=True)` — mevcut kota/gece kilidi/piyasa-kapalı/karantina kuralları korunur |
| Dinamik TP/SL | ATR (yoksa gün aralığı) → `finalize_levels` (tek TP/SL hattı), hedef listesi `hedef_pct` varsa TP’ye taban |
| İz sürücü | TP’nin %50’sinde kurulur, zirveden `0.6×SL` takip; 120 dk zaman aşımı |
| Yarış / doğruluk | Grup, sıra kutusu (1-4), dalga türü, muazzam fırsat ve **alfa** (evren ortalamasına karşı) — `GET /api/engine/darwin-arena/status` |
| Evrim | ≥16 sonuçta, medyan-bölme kanıtıyla gen çarpanları (±%4/adım, 0.4–2.5) ve dış sinyal ağırlıkları |
| +2 geliştirme | (1) Alfa kıyası; (2) Uyarlanabilir kısma (son 12’de isabet <%30 → ekstra kota yarıya; DEFENSE/çöküşte kripto ekstra ≤2) |

**Bulunan ve düzeltilen çakışmalar**
1. `live_stream` tick sözlüğü `volume_ratio / xray_ratio / cmf / hedef_* / confidence` alanlarını **düşürüyordu** → turnuva sıralaması fiilen sözlük sırasıydı. Alanlar artık geçiriliyor.
2. Turnuva motoru her gruptan 4 alıyordu (BIST 2 olmalı) → 4/4/2.
3. İki ayrı evrimci aynı `darwin_genetics.json` genlerini oynatıyordu (biri tek “şampiyon”a bakan gürültülü mutasyon) → turnuva mutasyonu varsayılan KAPALI (`mutation_enabled=False`), tek evrimci arena.
4. `except Exception: pass` hataları yutuyordu → loglanıyor.
5. `LiveTradeManager.market_ticks` `__init__`’te tanımsızdı (ilk fetch öncesi AttributeError) → tanımlandı.

**Doğrulanamayanlar (dürüst not):** X/sosyal/haber/ML sinyalleri için ağ erişimi yok; entegrasyon `register_signal_provider()` ve `data/external_signals.json` kancalarıyla hazır, ancak canlı veri akışını bir toplayıcı iş doldurmalı. “SS” yapısal JSON (+opsiyonel PNG) olarak üretilir; gerçek ekran görüntüsü alınmaz. Dinamik tick alanları (`volume_ratio` vb.) bu kod tabanında üretilen dosyada görünmüyor (sıralama modülü yoksa varsayılanlara düşer).

---

## 4. TUR — Makro Olay Radarı + Haber Nabzı (ücretsiz kaynaklar)

**Yeni:** `services/engine/macro_event_radar.py`, `services/engine/news_pulse.py`, `tests/test_macro_radar.py` (21 test).

**Düzeltilen hatalar**
1. `macro_fundamental_engine.is_blackout_window_active`: FED penceresi (18:45-19:10 UTC) **her hafta içi** kilitliyordu → artık yalnızca takvimdeki FOMC karar olayında. TÜFE/NFP sabit karartması kullanıcı kararıyla kapalı kalır; onlar kademeli savunma ile yönetilir. `fetch_macro_calendar` (boş `pass`) → ücretsiz takvim.
2. `social_sentiment_tracker.check_for_flash_override` hep `"NONE"` dönüyordu → haber nabzına bağlandı.
3. `news_macro_feed`: `inflation` her zaman negatifti (beklentinin altındaki enflasyon da) → yön-bağlamlı sınıflama ("above/below expectations" + olay türü). `macro_risk_score` radar seviyesini içerir.
4. Makro risk yalnızca tepkiseldi (3 varlık -%2) → radar: olay öncesi hazırlık + sürpriz + öncü gösterge.

**Savunma merdiveni** — L0 normal · L1 giriş x0.7 · L2 yeni gerçek girişler durur (`is_macro_standby`) · L3 L2 + x0.3. Açık pozisyonların SL'ine dokunulmaz.
Kaynaklar: Fed/BLS/CoinDesk/Cointelegraph/Investing/Yahoo/Reddit RSS, Bluesky, Telegram herkese açık kanallar, (isteğe bağlı) kendi RSS köprün ile X; öncü: DXY, ABD10Y, NQ/ES (Yahoo), BTC fonlama (Binance herkese açık).
Telemetri: `GET /api/engine/macro-radar/status`; elle: `POST /api/engine/macro-radar/actual`, `/event`. Ayar: `data/news_sources.json` (örnek: `news_sources.example.json`).

**Doğrulanamayanlar:** Canlı ağ erişimi yok; kaynakların güncel URL/yanıt biçimleri (özellikle Yahoo chart, Reddit RSS, Telegram önizleme) VPS'te ilk çalıştırmada `source_health` ile doğrulanmalıdır. Testler sahte HTTP ile yapıldı. Takvimdeki "gerçekleşen" değer ücretsiz kaynakta yok: başlıktan ayrıştırma veya elle giriş.

---
## 5. TUR — Dinamik Hedef Liste (muazzam fırsat) Yarışı: Adalet / Kararsızlık / Çakışma Denetimi

**Amaç (kullanıcı ilkesi):** yükselmemiş, yükselmeye en yakın aday öne geçsin; yüksekten / iğne öncesi alınmasın. Kod: `routers/market_router.py` (canlı matris + 6 dilimli oransal güven skoru + semantik durum makinesi).

### Bulgular ve düzeltmeler
| # | Bulgu (senaryo ile kanıtlandı) | Düzeltme |
|---|---|---|
| F1 | Bayat/eksik veri (`DATA_BLOCKED`) varlık durum makinesinde VCP (tier 4) çıkıp skoru 0 iken podyumda 2.-3. sıraya geçiyordu (eski kodla test edildi) | `gate_tier`: veri kapısı kapalıysa tier = -1 (en sonda) |
| F2 | Skor 5-95'e kırpılıyor; üstte eşitlik, lider histerezis/sıra şansına kalıyordu | Kırpılmamış `rank_key` ile sıralama |
| F3 | Eksik RSI 50 varsayılıp İDEAL bölgenin tam puanını (20) alıyordu | Eksik RSI nötr (0.40) |
| F4 | Yay-gerilmiş dip adayı RSI 40-46'da 0.40 alıyordu ("henüz yükselmemiş" en saf aday cezalı) | Spring kurulumunda 0.80 tabanı |
| F5 | İlk 4 dolmayınca tier<2 (geç kalınmış/izlemede) varlıklar podyuma giriyor, Darwin podyum izleyicisi onları "seçim" sayıyordu | Yalnız `podium_eligible` adaylar izlenir |
| F6 | Darwin bonusu FOMO tavanlarından SONRA ekleniyor (tavan delinirdi) ve sınırsızdı | Bonus [-8,+5] ile kırpılır ve tavan öncesi eklenir |
| F7 | `is_coiled_spring` bayrağı hep False (tier==3 kontrolü, VCP=4); `is_late_fomo` hiç saklanmıyordu (gölge giriş filtresi boşta) | Bayraklar düzeltildi ve saklanıyor |
| F8 | Toksik (meme/stable) filtre alt-string eşleşmesi: `BBBUSDT`(~BUSD), `REACTUSDT`(~ACT), NASDAQ `CAT` haksız eleniyordu | Taban varlık adı üzerinden, kısa anahtarlar birebir, yalnız kripto |
| F9 | Arena/Turnuva router'ın `confidence_score/tier/runway_pct` alanlarını hiç görmüyordu (`confidence` arıyor, 50 sabit varsayıyordu) ve `change_pct` momentum terimiyle YÜKSELMİŞ varlığı ödüllendiriyordu → podyum ile arena seçimi ayrışıyordu | `rank_bridge`: router sıralaması tek kaynak; köprü varken arena yalnız `podium_eligible` seçer, momentum terimi kapalı, TP hedefi runway'den; köprü bayatsa (120 sn) eski yol |
| F10 | Router gölge giriş bloğu: makro radar `block_new_entries`'i bilmiyordu; `continue` varlığın kalan alanlarını atlıyordu | Radar kontrolü + seans kontrolü `can_open` içine alındı |
| F11 | `darwin_learned_weights.json` yalnız okunuyordu, hiçbir yerde yazılmıyordu (Darwin→canlı skor geri beslemesi hep 0) | Eklenti-1 (aşağıda) |

Doğrulanıp **değiştirilmeyenler:** tier'ın sıralamada kapı olması (VCP > FÜZE > BİRİKİM; kullanıcı ilkesi gereği tasarım), 6 dilim ağırlıkları (20/25/20/10/15/10, toplam 100), asimetrik yumuşatma (matris 6 sn önbellekli: geçmiş istek sayısına değil zamana bağlı), histerezis (+2.5 yalnız tier 2). `services/ranking/top20_engine.py` (0.45 ceza) hiçbir yerden çağrılmıyor — ölü kod, canlı yarışı etkilemez.

### +3 eklenti
1. **Darwin → canlı skor geri beslemesi:** arena son 6 saatin kanıtlanmış sonuçlarından (≥3 örnek) sembol bazlı bonus (+2..+4) / ceza (-3..-6) yazar (`data/darwin_learned_weights.json`, süreli, 10 dk kısma).
2. **Canlı adalet denetimi:** `GET /api/engine/rank-audit` — piyasa başına uygun/bloklu/geç kalınmış sayısı, 95 tavan eşitliği, tier dağılımı, router ilk-4 ile arena açık seçimi örtüşmesi.
3. **Sıra oynaklığı (churn) ölçümü:** her yayında podyum-uygun ilk 4'ün değişim oranı (Jaccard) kaydedilir; denetim ucunda ortalama görünür (kararsızlığın sayısal kanıtı).

### Testler
`tests/test_fair_rank.py` (48 kontrol), `tests/test_router_live_matrix.py` (11 kontrol; gerçek `get_live_buy_sell_wait_matrix` uçtan uca, bağımlılıklar stub). Önceki paketler: core/order/arena(16)/radar(21) hepsi geçti.

**Doğrulanamayanlar:** canlı VPS verisiyle çalıştırılmadı; alan adları (`rank_index`, `podium_eligible`) ön yüzde kullanılmıyor (yalnız eklendi, arayüz değişmedi). Entegrasyon testi router'ın dış bağımlılıklarını (broker, deneyim hafızası, saat doğrulayıcı) stub'lar; gerçek bağımlılıklarla ilk çalıştırmada `/api/engine/rank-audit` kontrol edilmeli.

---
## 6. TUR — Kutucuk Verisi, Ön Yüz ve Geri Test (adil yarış, SAHTE VERİ YOK)

**Kural (admin):** asla fake/sahte veri olmayacak. Kutucukta gösterilen her sayı gerçek veriden gelir; yoksa `-` / `—` yazılır.

### Ön yüz bulguları (`templates/dashboard.html`) ve düzeltmeler
| # | Bulgu | Düzeltme |
|---|---|---|
| U1 | Madalya (🥇🥈🥉) sıraya göre veriliyordu; geç kalınmış/bloklu varlık da altın alabiliyordu | Madalya yalnız `podium_eligible` adaya; diğerleri gri `#N` |
| U2 | Ön yüz kendi XR kurallarıyla backend'in tekil kararını eziyordu (farklı eşikler; "FOMO TUZAĞI"/"GERÇEK BALİNA" metni rozetle çelişiyordu) | Backend rozeti+tier varsa ön yüz anlamı değiştirmez |
| U3 | "Ramak kala/füze" kuralı RSI 50-75 ve %0-5 değişimi seçiyordu: backend'in "geç kalındı" dediklerini füze ilan ediyor, VCP'yi dışlıyordu | Backend podyum kapısına (tier≥3, uygun, güven≥60) bağlandı; eski biçimde eski kural (geri uyum) |
| U4 | **SAHTE VERİ:** hisselerde XR, CMF×Hacim'den uydurulup gerçek taker verisi gibi gösteriliyordu | Tamamen kaldırıldı: gerçek veri yoksa XR gösterilmez ve karar kurallarına girmez |
| U5 | `-1.0` "yükleniyor/ban" sentinel'i satıcı baskısı sanılıp "ÖLÜMCÜL TUZAK" üretiyordu (ön yüzde ve backend `is_deadly_trap`'te) | Ön yüz + backend `sanitize_xray`: ≤0 → eksik veri |
| U6 | **SAHTE VERİ:** eksik alanlar varsayılanla kutuya sızıyordu (RSI 50, ADX 25, ATR 1.5, high/low ±1.5%) ve ATR varsayılanından hedef fiyat uydurulabiliyordu | Backend eksik alanı `None` gönderir; kutu `-`; veri kapısı kapalı veya gerçek ATR/runway yoksa hedef `—` |
| U7 | Anlamsal fazlar (VCP, BİRİKİM, GÖRECELİ GÜÇ, GEÇ KALINDI, TUZAK) için rozet yoktu; 1 numaralı aday etiketsizdi | Rozet haritası eklendi |
| U8 | API hata verirse kutular sessizce eski veriyle "canlı" görünüyordu | Canlılık rozeti: >30 sn veya 2 ardışık hata → "BAYAT VERİ", kutular solar; toparlanınca otomatik döner |
| U9 | İpucu (tooltip) 95'te kırpılmış skoru gösteriyordu | Kırpılmamış sıralama puanı, rütbe ve veri yaşı eklendi |
| B1 | Tam eşitlikte sıra girdi/dict sırasına bağlıydı (geri testte 150'de 4 anlık görüntüde sıra, girdi karıştırılınca değişti) | Sembole göre deterministik ön sıra + eşitlikte runway |

### Testler
- `tests/test_frontend_dashboard.py` — **gerçek Chromium (Playwright)** ile şablonu yükler, API'yi sahte yanıtlarla besler: 33 kontrol (sıra, madalya, rozet, XR, hedef, sentinel, füze kuralı, bayat veri, yarış sırası değişimi, JS hatası yok).
- `tests/test_router_live_matrix.py` — gerçek `get_live_buy_sell_wait_matrix` uçtan uca + **geri test**: 150 rastgele anlık görüntü × 40 varlık (yarısı "yükselmeye yakın" kurulum, %12 eksik alan, %6 bayat): uygunlar hep başta, veri-bloklu asla tier≥0 değil, podyumda yükselmiş/şişkin yok, girdi sırasından bağımsız sonuç. Özet: 102 anlık görüntüde podyum ort. değişim %+0.49 / RSI 47.0 (rütbe kapısız saf skor sıralamasında %+0.69 / RSI 49.1).
- Önceki paketler (core, order, arena 16, radar 21, fair_rank 48) geçti.

**Doğrulanamayanlar:** tarayıcı testi şablonu sahte API ile çalıştırır (gerçek VPS verisi/Chart.js CDN yok); canlıda ilk dakikalarda `/api/engine/rank-audit` ve kutuların canlılık rozeti gözle kontrol edilmeli. Podyum, uygun aday yoksa bilerek boş/kısa kalır (rastgele evrende yalnız ~%12 anlık görüntüde 4 uygun aday çıktı: kapı sıkı, zayıf varlıkla doldurulmaz).

---
## 7. TUR — X-Ray (XR) verisi: yalnız GERÇEK taker verisi

**Kaynak (kripto):** Binance kline akışındaki taker-buy / toplam quote hacmi → `wss_xray_daemon.py` → `wss_xray_cache.json` → `services/data_ingestion/xray_feed.py` → canlı matris → kutucuk. Oran = son ~45 dk (3×15 dk kline) taker alış / taker satış.

| # | Bulgu | Düzeltme |
|---|---|---|
| X1 | Daemon `sorted(...)[:100]` ile ALFABETİK ilk 100'ü dinliyordu: 'N'den sonraki varlıklar (SOL, SUI, XRP…) hiç X-Ray almıyordu | Evren sırası korunur, sınır 200 |
| X2 | Veri yokken istemci **sahte nötr 1.0** yazıp "XR: 1.00 🟢" gösteriyordu; bayat önbellek süresiz sunuluyordu | Sahte 1.0 kaldırıldı; veri yoksa/120 sn'den eskiyse `None` (kutuda XR yok) |
| X3 | XR yalnız hacim oranı ≥1.25 iken okunuyordu: sessiz birikim (VCP) adaylarında hiç görünmüyordu | Her sembol için okunur |
| X4 | Cache dosyası her sembol için yeniden okunuyordu; yazım atomik değildi | 3 sn bellek önbelleği + atomik yazım |
| X5 | Toplam hacim 0 iken veya satış 0 iken uydurma 9.99 | Hacimsiz yazılmaz; tek taraflı alım üst sınırlı ve `capped` işaretli |
| X6 | Veri yaşı/penceresi kullanıcıya gösterilmiyordu | Kutu ipucu: "Gerçek Binance taker • son N dk • N sn önce" |

**Hisse (NASDAQ/BIST):** gerçek taker verisi YOK (halka açık işlem akışı alıcı/satıcı yönünü taşımaz) → XR gösterilmez. Gerçek seçenekler: NASDAQ için Alpaca trades+quotes akışı ile Lee-Ready (quote-rule) sınıflaması = *tahmini* taker oranı (ücretsiz IEX akışı yalnız IEX hacmini kapsar; tam kapsama SIP aboneliği ister); BIST için ücretsiz tick+yön verisi yok (Matriks/Foreks/aracı kurum API'si ücretli). Hangisi seçilirse "XR" değil "tahmini" etiketiyle gösterilmeli.

**Doğrulanamayan:** `wss_xray_daemon.py`'nin VPS'te ayrı bir süreç olarak (PM2) çalıştığı koddan görünmüyor (main.py başlatmıyor). Çalışmıyorsa XR artık hiç görünmez (eskiden sahte 1.0 görünürdü). Test: `tests/test_xray_feed.py` (18 kontrol).

---
## 8. TUR — Sahte veri temizliği (veri kaynakları, haber köprüleri, X-Ray, çifte sayım)

| # | Bulgu | Düzeltme |
|---|---|---|
| S1 | `llm_market_intelligence.py` baştan sona SABİT YAZILI sahte veri: Bloomberg manşetleri, KAP bildirimleri, FinTwit tweetleri, bilanço tabloları, "GÜÇLÜ BOĞA" sentezi; API uçları ve (kripto) skor bonusu bunu sunuyordu | Gerçek `news_pulse` kayıtlarından beslenir; KAP/Bloomberg/bilanço "bağlı değil" (boş/NO_DATA); uydurma bileşik skor yok |
| S2 | `news_macro_feed`: RSS çökünce sahte "Gümrük/Merkez Bankası" haberleri makro risk skoru üretiyordu | Boş liste + `news_available=False` |
| S3 | FinBERT modeli yüklü değilken (requirements'ta yok) HER haber "positive" sayılıp karar hakeminde **lot x1.5** basıyordu | Model doğrulamadıysa duygu yok, çarpan 1.0 |
| S4 | `advanced_analytics`: sabit örnek fiyat/RSI ile sahte "ONAYLI GİRİŞ", sabit `hybrid_score 85.5`, sabit "RISK-ON" anlatısı, `price=100.0` | Canlı veri veya None; olasılık/skor uydurulmaz |
| S5 | TradingView istemcisi eksik alanı uyduruyordu: RSI 50, CMF 0, ATR 1.5, ortalama hacim yoksa hacmin kendisi (sahte oran), seans kapalıyken hacim oranı 1.0, pre/post 0.05 | Merkezi `_honest`: ham değer yoksa None + `missing_fields` (veri kapısı DATA_BLOCKED); seans kapalıyken hacim oranı "-" (SEANS_DIŞI) |
| S6 | `bid_ask_ratio` gerçek emir defteri değil, `hacim_oranı/3` idi; "derinlikte balina alımı" sanılıp +puan veriyordu (hacmi ikinci kez sayıyordu) | None (gerçek derinlik verisi bağlı değil) |
| S7 | **Hata:** kripto "muazzam fırsat" bloğunda tanımsız `chg_pct` -> koşullar tam sağlanınca NameError tüm kripto çekimini iptal ediyordu (tam fırsat anında veri donuyordu) | `chg` kullanıldı |
| S8 | X-Ray: kopuk/eski mumlar yeni mumla toplanıyor, pencere sabit "45 dk" sanılıyor (gerçekte 15-45), çok kısa veride oran üretiliyor | Bitişik mum doğrulaması, gerçek `window_min`, <5 dk veya bayat mumda oran yok, simetrik `xray_imbalance` |
| S9 | `auto_runner`: XR≥1.25 iken vektör (+12) ÜSTÜNE sabit +15 (aynı sinyal iki kez, +27); alıcı/satıcı sınırı asimetrik (-15/+12); yükselmiş varlık taker alımıyla ödüllenebiliyordu | +15 kaldırıldı, sınır ±15, değişim %3'ü aşınca pozitif vektör sönümlenir (%8'de 0); eksik çekirdek veriyle skorlama yok |
| S10 | "Balina/kurumsal/spoofing" etiketleri taker oranından çıkarılamaz (işlem boyutu yok); belirsiz ayrışmalar kesin hüküm gibi ("UZAK DUR"), "milisaniyelik emir defteri" iddiası yalan | Etiketler dürüstleştirildi ("TAKER ALIM BASKISI", "AYRIŞMA", "DAĞITIM UYARISI"); emir defteri iddiası kaldırıldı |

**Bilinçli bırakılan / karar sizde:** `tradingview_live_client` içindeki "otonom dizginleri ele alma" (XR<0.75 iken açık pozisyonu kapatma) bloğu, çağrıldığı koşul (XR≥1.20) ile çeliştiği için hiç çalışmaz (ölü kod); etkinleştirmek canlı pozisyon kapatır, bu yüzden dokunulmadı. Gerçek KAP verisi için resmi/ücretsiz kararlı API yok; Bloomberg lisanslı. Haber köprülerinden Bluesky/Telegram/X varsayılan olarak KAPALI (`data/news_sources.json` boş) — yalnız Fed/BLS/CoinDesk/Cointelegraph/Investing/Yahoo/Reddit RSS aktif.

Testler: `test_data_honesty.py` (18), `test_real_sources.py` (15), `test_council_report.py` (18); mevcut paketler geçti.

---
## 9. TUR — Gerçek haber köprüsü (sembol bazlı, sınırlı pay, etkileşimli) + XR koruma

**Canlı test edilen gerçek kaynaklar:** Yahoo Finance sembol RSS, Google Haber (EN/TR; KAP haberleri sorgusu dahil), Bloomberg HT (Bloomberg'in Türkçe baskısı), AA ekonomi, CNBC, MarketWatch + mevcut Fed/BLS/CoinDesk/Cointelegraph/Investing/Yahoo/Reddit. **KAP'ın kendisi bağlı DEĞİL** (kap.org.tr/API 404/engelli): yalnız KAP bildirimlerini haberleştiren medya, `label` ile açıkça etiketli. Uluslararası Bloomberg RSS 301/kapalı.

| # | İş | Detay |
|---|---|---|
| H1 | `symbol_news.py` | NASDAQ: Yahoo+Google; BIST: Google TR + "KAP bildirim" sorgusu; kripto: Google. Başlık/metinde ticker geçmeyen sonuç elenir (Yahoo'nun alakasız UPS/Dell manşeti NVDA'ya yazılmıyordu bile ölçüldü), ≥3 harf kuralı, tekrar ve 24 saatten eski elenir |
| H2 | Adil pay | Sıralamaya haber payı [-4,+3] puan; kanıt şartı ≥2 bilgilendirici haber VE ≥2 farklı YAYINCI (aynı olay tek yayıncıdan çok kez sayılmaz); haber yok/taranmadı=0 (ödül/ceza yok); tier kapısını değiştirmez, veri-bloklu varlığı kurtarmaz; FOMO tavanından önce eklenir |
| H3 | Adil tarama | Tüm evren dönüşümlü taranır (tur başına ≤8 sembol, 30 dk TTL); podyum adayları ve açık pozisyonlar 10 dk TTL ile öncelikli; 429'da 10 dk dinlenme |
| H4 | Yön | Başlık anahtar-kelime (EN+TR) — TAHMİNDİR, panelde belirtilir; yönsüz başlık 0 |
| H5 | Etkileşim | Kutuda 📰 rozeti (taranmadı/0/kanıt yetersiz/+pay); tıklayınca panel: başlık (http/https bağlantı, noopener), yayıncı, yaş, yön, puan payı, ↻ Yenile; HTML/`javascript:` kaçırılır. API: `/api/engine/news/{sym}[?refresh=true]`, `/api/engine/news-health` |
| H6 | İstihbarat uçları | `get_kap_disclosures` / `get_bloomberg_macro_feed` artık gerçek kayıtları (etiketli) döner |
| H7 | XR koruma | `xr_protect.py`: gerçek taker XR<0.75 (pencere≥15 dk) iken açık pozisyonun stop'u SIKILAŞIR (kârdaysa en az başa-baş), fiyatın %0.5 gerisinde kalır -> pozisyon KAPATILMAZ; eski ölü/tehlikeli blok kaldırıldı |

Testler: `test_symbol_news` (23), `test_router_live_matrix` (30, haber payı dahil), `test_frontend_dashboard` (44, gerçek Chromium: rozet+panel+XSS), `test_xr_protect` (14).
**Sınırlar:** Google Haber RSS resmi bir API değildir (kota/engelleme olabilir; hata halinde köprü atlanır, haber uydurulmaz); yön tahmini kelime tabanlıdır (FinBERT yok); SEC EDGAR 8-K akışı eklenmedi (şirket-ticker eşlemesi gerekir).

---
## 10. TUR — Zarar araştırması (gölge arena + gerçek defter): kök nedenler, düzeltmeler, Darwin Ar-Ge

**Veri:** VPS'ten çekilen 131 gölge işlem (13-14.10.2026), 100 defter kaydı (DB), 18 Darwin arena kapanışı, cüzdan durumu.

### A) Gölge arena: neden kaybediyor? (gerçek veri, maliyet düşülmüş)
| Bulgu | Sayı |
|---|---|
| Görünen isabet (çıkış>=giriş, maliyetsiz) | %56.5 |
| Gerçek: brüt isabet / **maliyet düşülmüş isabet** | %39.7 / **%20.6** |
| Brüt toplam / maliyet / **net toplam** | -%10.8 / %42.0 / **-%52.8** |
| Getiri/risk (net) | 1.11 (başa baş için isabet %47 gerekir) |
| PANIC_CRASH rejiminde giriş | 89/131 (%68): net isabet %21, net -%48.6 |
| TRENDING_BULL / MEGA_BULL | net -%5.4 / +%1.1 (kriz dışı bile maliyeti zor çıkarıyor) |
| ABD açılış penceresi 13-15 UTC girişleri | 45 işlem, net -%35 (CPI günü) |
| Birincil zarar nedenleri | kriz rejimi 54, işlem maliyeti 25, stop-loss 14 (-%26), tekrarlı giriş 6, zaman stopu 5 |
| En çok kaybettiren | SUI (5 giriş, -%5.9 net), NEAR, ALGO, MANTA, ONDO |
**Ana sonuç:** kayıp, *aşırı alım-satım × işlem maliyeti* + *kötü rejimde gevşek giriş*. 60 dk zorunlu rotasyon kazananı kırpıyor, kaybedeni stop'a kadar koşturuyor. Ayrıca `unrealized_peak_pct` aslında SON getiriydi (MFE hiç kaydedilmiyordu).

### B) Gerçek-para defteri: hayalet ve sahte kayıtlar (100 kaydın 68'i!)
| # | Bulgu | Düzeltme |
|---|---|---|
| D1 | NEAR_TRY: **38 kopya** pozisyon, hepsi **sabit yazılı 249.40 sahte girişe** göre -%5.1 "zarar" (-40.593 TRY hayalet kayıp) | Sabit giriş kaldırıldı (gerçek anlık fiyat + `entry_estimated` işareti); aynı varlığın açık kopyası `CLOSED_DUPLICATE` (PnL yazılmaz) |
| D2 | 31 NASDAQ kaydı **iki kez** günlüğe yazılmış: `RETRY_PENDING_CLOSE` durumu "CLOSED" ile başlamadığı için "zaten kapandı" korumaları görmüyor, broker'da kuyrukta bekleyen pozisyon yeniden içeri alınıp ikinci kez kapanıyordu | Durum artık `CLOSED_*`; neden SL/TP'den çıkarılır; idempotent günlükleme (aynı pos_id ikinci kez yazılmaz); yakın zamanda kapanan sembol yeniden içeri alınmaz; emir durumu enum'u normalize |
| D3 | **Birim hatası:** TRY kotalı PnL USD cüzdana çıplak ekleniyordu: cüzdan `realized_pnl=-52.911` (başlangıç 99.214), risk limitleri yanlış besleniyordu | TRY PnL ayrı defter (`realized_pnl_try`); gerçek USDT/TRY (<1 saat) varsa çevrilir |
| D4 | Özet ucunda sabit 34.2 kuru (sahte) | Gerçek kur ya da TRY ayrı (`pnl_try`) |
| D5 | **Sahte grafik:** <3 işlemde "Hata Sınıflandırması", rejim radarı, donut, scatter RASTGELE sayı üretiyordu (ekrandaki 12/14/9/5/3) | Tüm simülasyon kaldırıldı; gerçek kayıp-neden analizi (`/api/analytics/loss-analysis`) |
| D6 | Geçmişi temizleme aracı | `GET /api/positions/history/dedupe` (varsayılan KURU çalıştırma; `apply=true` yedek alır, kopyaları siler, cüzdanı/istatistiği düzeltir) — **uygulanmadı, onayınızı bekliyor** |

### C) Darwinist +4 eklenti (veriyle ölçülebilir, keşif korunur)
1. **Rejim duyarlı giriş kapısı** (`loss_guard.py`): rejimin 7 günlük NET beklentisi < -%0.05 ise (n≥15) tier≥3 + skor≥80 + piyasa başına ≤2; veri azsa kriz rejimlerinde ihtiyatlı önsel. VCP/füze + yüksek skor her zaman girebilir.
2. **Artan karantina:** aynı sembolde art arda zarar: 30 dk, 60 dk, ... en çok 4 saat (kazanç zinciri bozar).
3. **Kazananı koştur, kaybedeni kes:** maliyetin 1.5 katı kârda stop başa-baş+maliyete çekilir ve süre 150 dk'ya uzar; kalanlar 60 dk'da rotasyon. Ayrıca beklenen hareket (runway) < 3× maliyet ise giriş yok.
4. **Dürüst ölçüm:** kazanç artık maliyet düşülmüş; gerçek MFE/MAE kaydı; Darwin arena seçimlerinden endeks/stabil/TRY/ETF elendi, hiç hareket etmeyen (kapalı piyasa) seçim öğrenmeyi bozmaz (`NO_MOVEMENT`, 18 kapanışın 8'i böyleydi).

Testler: `test_loss_guard` (41), `test_router_live_matrix` (33; kapı entegrasyonu dahil). **Hata yakalandı:** `market_router.py` `logger` import etmiyordu (orijinal kodda da `logger.error` NameError verirdi) — düzeltildi.
**Sınırlar:** 2 günlük, tek rejimli örnek; "kazananı koştur" kuralının etkisi yeni MFE/MAE verisiyle (birkaç gün sonra) ölçülmeli; veri onarımı (dedupe apply) üretim DB'sini değiştirir.

---
## 11. TUR — Gölge arena = Piyasa Koklama Laboratuvarı (amaca uygun yeniden tasarım)

**Amaç (admin):** gölge arena gerçek işlem gibi otonom al-sat yaparak kendisiyle yarışır, hatalarını süzer; piyasa rejimini, saatlik/dönemsel döngüleri (Asya, Avrupa, ABD, açılış-kapanış öncesi/sonrası tepkiler) ve küresel haber akışının (savaş, salgın, tehdit...) etkisini ölçüp piyasayı **koklar**. Önceki turdaki "defansif kapı" bu amaca ters (kötü bağlamda örnek toplamayı kısıyordu) -> **PROBE**'a çevrildi (laboratuvar durmaz, düşük maruziyetle keşif sürer); gerçek para ayrı katmanda korunur.

| Parça | Ne yapar | Veri |
|---|---|---|
| `market_clock.py` | Tokyo/HK/Londra/BIST/NYSE gerçek saatleri (yaz saati), birincil seans etiketi (ASIA / EUROPE / EU_US_OVERLAP / US / OFF_HOURS), ABD açılış-öğle-kapanış fazı; her 5 dk evrenin getirisi/yaygınlığı/oynaklığı örneklenir; hafta-günü×saat ve seans bazında istatistik; endeks zinciri | canlı tick (gerçek) |
| `threat_radar.py` | Savaş, salgın, terör, yaptırım, afet, siber, bankacılık şokları + yatıştırıcı (ateşkes/aşı); "trade war" gibi yanlış alarmlar dışlanır; seviye 2 için ≥2, seviye 3 için ≥3 bağımsız kaynak; zaman sönümü; seviye≥2 mevcut makro savunmaya flaş verir | news_pulse gerçek RSS/sosyal |
| `event_reaction.py` | Olay çalışması: seans açılışları, tehdit olayları, makro olaylar sonrası +15dk/+1sa/+4sa gerçek endeks tepkisi; seri aralığı kapsamıyorsa ölçüm YOK | market_clock serisi |
| `market_sniffer.py` | Gölge işlemlere bağlam etiketi (seans/faz/rejim/tehdit/makro); arşivden (opened_at ile geriye dönük de) bağlam×piyasa maliyet-düşülmüş beklenti, küçük örnekte büzülme; `advice()`: n≥30 ise lot çarpanı [0.6,1.15], kötü bağlamda PROBE | arşiv + yukarıdakiler |
| Entegrasyon | router: bağlam etiketi + bağlam bazlı PROBE; `order_router`: ölçülmüş bağlam lot çarpanı (sınırlı); `temporal_cyclical_engine`: folklor ("Kanlı Pazartesi", "Salı trend günü", "pre-market front-running" puanları) kaldırıldı, yalnız ölçülmüş beklenti; Telegram raporuna "Piyasa koklama" bölümü; `/api/engine/market-sniffer`, `/api/engine/threat-radar` | |

**İlk koklama (VPS arşivi, 131 işlem, geriye dönük etiketlenmiş):** kripto + AB-ABD örtüşme seansı + PANIC_CRASH: n=13, net ort -%1.32, isabet %8 (en kötü bağlam); kripto OFF_HOURS ≈ nötr; NASDAQ ABD seansı +%0.42 (n=7, küçük örnek). Saatlik/seans takvimi ve olay-tepki profilleri canlı örnekle birkaç günde oluşacak.
Testler: `test_market_lab` (48; DST, örnekleme matematiği, yanlış alarmlar, olay-tepki, bağlam öğrenme, sınırlar).
**Sınırlar:** seans takvimi resmi tatilleri bilmez; tehdit sınıflaması anahtar-kelime tahminidir; bağlam beklentisi az örnekte sıfıra büzülür (n<8 nötr); olay-tepki profili için olayların birikmesi gerekir.

---
## 12. TUR — Çok zaman dilimli (MTF) adil yarış: gerçek veriyle ölçüm, katmanlı kanıt, uyarlanan pay oranları

**Soru (admin):** XR, CMF, hacim vb. veriler "ortalamaya göre mi, doğru veri mi"? Mikro 5m-15m / ara 1h / makro 2h-4h-günlük için pay oranları ölçülsün, adil yarış kurulsun, muazzam fırsat erken tespit edilsin.

### A) Mevcut yapının tespiti (kod)
RSI 15m/1h **ORTALAMASI** (0.4/0.6; NASDAQ'ta 0.30/0.35/0.35); CMF/MACD/ADX/EMA/VWAP yalnız **15m**; 4h ve günlük gösterge **hiç yok**; hacim oranı günlük birikimli; XR 30-45 dk. Makro (4h-günlük, EMA200) payı ≈ %0 (yalnız günlük değişim %10).

### B) Geri test (gerçek Binance mumları: taker alış hacmi = XR'nin tarihsel karşılığı; `tools/mtf_*.py`)
Veri: 60 likit USDT çifti; 5m (14 gün), 15m (30 gün), 1h (41 gün), 4h (166 gün), 1d (400 gün). Karar anı = tam saat, yalnız kapanmış mumlar, maliyet %0.4, yürüyen-ileri (sızıntısız).
| Bulgu | Sonuç |
|---|---|
| Mevcut skor (RSI harmanı + hacim/CMF) | sıralama IC ≈ 0 (-0.001/-0.010); muazzam hareket yakalamada lift **0.76-0.82** (<1 = rastgeleden kötü) |
| Harman (ortalama) vs ayrı zaman dilimi | harman her zaman daha zayıf/eşit; her gösterge kendi diliminde daha iyi |
| Piyasa geneline göre (idiosinkratik) vs ham | kesit yüzdeliği zaten piyasa etkisini siler; ayrıca gerekmedi |
| Tek gösterge | hiçbiri güçlü ve rejimden bağımsız değil (|IC|<0.04); **işaretler aylara göre değişiyor** (CMF 4h: Mayıs +0.11, Ekim -0.08; kısa örnekte ters, uzun örnekte düz) -> sabit ağırlık adil değil |
| XR | aşırı ucu (>= %95) faydasız/tükeniş (lift ≈ 1.0); orta bölge zayıf pozitif |
| Katmanlı + kesit yüzdelikli skor | IC **+0.017** (statik) / **+0.033, t=2.9** (uyarlanan); 166 gün 4h panelinde adaptif IC +0.047 (t=8.5) |
| Katmanların işi farklı | makro/ara: sıralama IC'si yüksek ama muazzam hareket yakalamada zayıf; **mikro tetik** muazzam hareketi yakalamada en iyisi |
| **Muazzam tetik** (hacim >= %90 ve CMF >= %70, hacim oranı >= 1.2, CMF > 0) | kendi oynaklığına göre >= 1.5σ yukarı hareketi 1sa **1.94 kat** [GA 1.68-2.20], 4sa **1.72 kat** [1.50-1.96] daha sık yakaladı; ilk/ikinci yarıda ayrı: 1.76/2.14 (1sa), 1.57/1.90 (4sa); ilk yarıda seçilen eşik ikinci yarıda 2.0 |
| Tetik sıralama desteği (+%10 ≈ 4.5 puan) | en iyi-4 fazla getiri +0.14% -> +0.31% (t 1.3 -> 2.5); zaman bölünmüşte yön aynı ama t yalnız 1.0-1.5 (anlamlılık sınırda) |
| **Maliyet sonrası kâr** | **hiçbir tasarım** %0.4 maliyeti güvenilir biçimde aşan net getiri üretmedi: bu yapı sıralama/tetik kalitesini artırır, kâr garantisi vermez |

### C) Tasarım (kod)
`mtf_evidence.py`: her gösterge **kendi zaman diliminde** (mikro 5m-15m: CMF, hacim, XR · ara 1h: MACD, CMF, RSI, EMA20 mesafesi · makro 4h-günlük: RSI, CMF, EMA200 mesafesi), piyasa grubu **kesit yüzdeliği**, katman payı mikro %40 / ara %35 / makro %25; eksik özellik atlanır (uydurma yok); kesit < 15 varlıkta yüzdelik yok (eski mutlak-bant mantığı). `feature_lab.py`: her saat kesit kaydı, +4sa getiriyle sıra korelasyonu (örtüşmesiz örnekleme), büzülmeli uyarlama; işaret çevirme yalnız >= 24 gözlem ve |t| >= 3. `tradingview_live_client.py`: 5m/4h/günlük sütunlar eklendi (`mtf` alanı). Router: RSI(20)+Hacim/CMF(25) dilimleri yerine 45 puanlık MTF dilimi; **tetik desteği tier kapısına bağlı** (rütbe 2+, giriş izni, geç kalınmamış) ve yalnız ölçülmüş piyasada (kripto). Arayüz: μ/H/M okları, 🎯 (yalnız etkin tetik), gri ⚡ (destek yok), dürüst ipuçları. Telegram raporu + `/api/engine/mtf-lab`.

### D) Konsey: bağımsız denetim ve düzeltmeler
Üç bağımsız denetçi ajan (nicel yöntem, kod/entegrasyon, adil yarış mantığı) çalıştı; nicel denetçi oturum limitine takıldı, kontrollerini (zaman bölünmüş doğrulama, bootstrap, kaynak betik) ben yaptım.
| Bulgu | Düzeltme |
|---|---|
| 🎯 tier kapısından bağımsızdı: canlı 6 tetiğin hiçbiri podyum-uygun değildi (düşenler, geç kalınmışlar) | `actionable` (rütbe/kapı) şartı; destek tier belli olduktan sonra; arayüzde 🎯 yalnız etkin tetikte |
| Yüzdelik tetik sakin günde de hep birkaç varlık işaretliyor (BIST hacim medyanı 0.74 iken 🎯) | mutlak taban (hacim oranı >= 1.2, CMF > 0) |
| Tetik yalnız kriptoda test edildi | NASDAQ/BIST "ölçülmedi": destek yok, ipucu dürüst |
| `MEASURED` sayıları kaynaksızdı | `tools/mtf_trigger_study.py` (yeniden üretilebilir, bootstrap GA, yarı yarıya) |
| Kapalı piyasa bayat veriyle tetik/kayıt üretiyordu | kapalı piyasa kesite ve panele girmez |
| Katman normalizasyonu ağırlık küçülmesini siliyordu | payda tabanı (ön ağırlığın %50'si) |
| Saatlik IC'ler 4 kat örtüşüp t'yi şişiriyordu; gürültüde işaret dönüyordu | 4 saatte bir örnekleme, işaret çevirme >= 24 gözlem ve |t| >= 3 (saf gürültü testi) |
| Bozuk panel dosyası sessizce MTF'i kapatıyordu | şema doğrulama + `weights_fn` hatasında ön bilgiye dönüş |
| Panel yazımı olay döngüsünü ~0.5 sn bloklardı; deploy canlı paneli yerel dosyayla eziyordu | arka plan iş parçacığı + 30 dk; deploy'da panel/saat/olay dosyaları hariç |
| Eksik `mtf`'de harman RSI "rsi_1h" diye etiketleniyordu | etiketlenmez; <4 özellikli varlık için kanıt yok |
| DİP AVCISI kopya satırı rank_bridge'de gerçek satırı eziyordu | kopya satır ezmez |
| Testler sahte sütun ofseti kullanıyordu (gerçek 75/81) | gerçek `fetch` ile gönderilen sütun sayısından doğrulanır; test panelleri izole |

**Bilinen sınırlar / karar sizde:** (1) Tüm sonuçlar tek rejimli ~30 günlük (kısa) ve 166 günlük (uzun) örnek; evren bugünün en likit çiftleri (hayatta kalma yanlılığı olası). (2) Günlük değişim bilgisi router'da hâlâ 4-5 yerde sayılıyor (slice_change, geç kalındı kapısı, state_bonus, FOMO tavanı, tepe geri çekilmesi): çift sayım temizliği ayrı, daha büyük bir yeniden tasarım. (3) Hisse tier kapısı (runway >= %4) hisselerde pratikte kapalı görünüyor (kapalı piyasa anlık görüntüsünde ölçüldü; açık piyasada yeniden ölçülmeli). (4) "Yükselmemiş" ilkesi ile veri çelişiyor: tetik, kendi oynaklığına göre zaten güçlü varlıklarda biraz daha iyi çalıştı (lift ~1.55-1.8 vs ~1.25-1.35); tier kapısı admin ilkesini korur, bu gerilim bilgi olarak raporlanır.
Testler: `test_mtf_evidence` (53), `test_router_live_matrix` (45), `test_frontend_dashboard` (52) + önceki tüm paketler geçti.

---
## 13. TUR — Haftalık otomatik MTF doğrulama (her Salı 13:30 TSİ)

**Amaç:** geri test tek rejimli bir örneğe dayanıyor; rejim değişince katmanlı skorun ve 🎯 tetiğin ölçülen üstünlüğü kaybolabilir. Bot bunu her hafta kendisi yeniden ölçer.
- **Zamanlama** (`services/engine/weekly_research.py`): Salı 13:30 Europe/Istanbul (UTC+3; yaz/kış saati yok). Bot o saatte kapalıysa aynı Salı günü açılınca yakalar; kaçırılan hafta sonraki Salı'ya kalır. Aynı hafta ikinci kez çalışmaz (durum dosyası `data/weekly_research_state.json`, yeniden başlatmada da korunur).
- **Hat** (`tools/mtf_weekly.py`, AYRI süreç, `nice -n 15`, en çok 100 dk): gerçek Binance mumları indir -> kısa örnek (30 gün) -> uzun örnek (166 gün) -> tetik çalışması (bootstrap GA, yarı yarıya) -> `data/research/summary.json`; ağır ara dosyalar silinir.
- **Sapma uyarısı:** tetik 4sa lift'inin %95 GA alt sınırı <= 1.0, ölçülen değerden >%25 sapma, yarı örneklerden biri < 1.1, katmanlı skor eski skordan iyi değil -> Telegram'da UYARI; ayrıca geçen haftaya göre fark.
- **Hata yolu:** hat başarısız/zaman aşımı -> Telegram'a HATA, sayı uydurulmaz; aynı hafta tekrar denenmez.
- **Uçlar:** `GET /api/engine/weekly-research` (sonraki çalışma, son sonuç), `POST /api/engine/weekly-research/run` (elle başlat; bu haftanın hakkını tüketir).
Test: `tests/test_weekly_research.py` (37: zamanlama/saat dilimi/hafta kilidi/yeniden başlatma, sapma kuralları, rapor, hata ve eşzamanlılık yolları).

---
## 14. TUR — Erken sinyal kanıtları, dinamik çıkış ve otonom öğrenme düzeneği

**Gözlem:** BERA/LDO podyumdan alındı, yükselmedi; otomatik işlemlerde isabet %38.9. Kök nedenler: VCP tanımı düz duran her varlığı yakalıyordu (katalizör/sıkışma/piyasa yönü yok), TP/SL arketip tabanından (altcoin için hep %7/%3.5) geliyordu, alındıktan sonra pozisyon yönetilmiyordu, öğrenme yalnız elle bakılan raporlardan ibaretti.

| Bileşen | Dosya | Özet |
|---|---|---|
| Erken sinyal kanıtları | `services/engine/early_signal.py` | piyasa yönü (tape/RISK_OFF kapısı), sıkışma yaşı (kendi geçmişi / akran kesiti), katalizör (tri-state), rölatif güç, ATR'den çıkış planı + yapısal stop |
| İvme kapısı | `fair_rank.accel_reasons` | 1s/4s/24s limitleri (router + arena ortak); `accel_scale` ile öğrenilmiş ölçek |
| Dinamik çıkış | `services/risk_engine/dynamic_exit.py` | SL yalnız sıkılaşır (R1-R7), TP daralır/genişler (T1-T3), +1R'de 1/3 kademe; canlı + arena AYNI kural |
| Politika yarışı | `services/risk_engine/exit_policies.py` | aynı fiyat yolunda FIXED/TRAIL/DYN/DYN_PLUS (+probe için ölçekli giriş), eşleştirilmiş fark |
| Sıralayıcı yarışı | `darwin_arena_rotation._ranker_race` | router sırası vs RS/sıkışma/mikro/katalizör-önce/rastgele, aynı havuzda 2 sa ileri getiri alfası |
| Tier-1 probe + kayıp otopsisi + kaçırılan patlama denetimi | `darwin_arena_rotation.py` | keşif slotu, kayıp nedeni etiketleri, patlayanların ön-durumu |
| Öğrenme yöneticisi | `services/engine/learning_governor.py` | 10 dk'da bir KENDİLİĞİNDEN: politika seçimi, `rs_weight`, `accel_scale`, probe/ölçekli giriş kararı, öz-denetim (sağlık) |
| Okuyucu | `services/engine/learned_params.py` | sınırlı/önbellekli; dosya yoksa varsayılanlar (sistem yöneticisiz de çalışır) |
| Fırsat maliyeti rotasyonu | `rotation_engine.evaluate_stall_rotation` | durağan + kârda/başabaş pozisyon yerine kanıtlı taze aday (SIFIR ZARAR doktrini korunur) |

**Otonomi ilkesi:** hiçbir yarış/denetim/ayar elle tetiklenmez. Arena dalgası, politika/sıralayıcı yarışları ve 2 sa denetimi mevcut döngülerin içinde çalışır; yönetici main.py'den bir kez başlatılır. Karar kuralları: asgari örnek (politika n>=40, RS n>=30, ivme n>=20/20) + anlamlılık (t) + asgari etki + küçük adım + sınır + histerezis (politika 24 sa); her karar kanıtıyla `data/learning_governor.json > history`.

**Karar sizde / sınırlar:** (1) Tüm eşikler TAHMİNDİR; yeterli kanıt birikene dek varsayılanlar geçerli. (2) Canlı çıkış politikası varsayılanı DYN_PLUS; yönetici anlamlı biçimde kötü bulursa kendiliğinden değiştirir (`/api/engine/early-signal/status`). (3) Tier-1 ölçekli giriş yalnız arenada ölçülür; canlı tier-1 giriş yolu bağlı değildir. (4) Dinamik yönetim yalnız LONG; kapatmak için `DYNAMIC_EXIT=0`. (5) Wick-shield (3 dk teyit) doktrini değişmedi.

Testler: `test_learning_loop` (18), `test_dynamic_exit` (10), `test_early_signal` (8), `test_arena_rotation` (22), `test_router_live_matrix` (52) + önceki paketler geçti. `test_order_router` içindeki 4 başarısızlık bu turdan ÖNCE de vardı.

---
## 15. TUR — Dürüst 4 saatlik değişim, kalıcı ısınma verisi, kaçırılan yükselenler şeridi

**Gözlem (canlı VPS, 2026-10-15):** podyumda yükselenler yoktu. Teşhis: (1) TradingView `change|240` sütunu `change|60` ile birebir aynı (60 kriptonun 59'unda; doğrudan sorguyla doğrulandı) → piyasa yönü, rölatif güç ve ivme kapıları yanlış besleniyordu; (2) DEVAM kapısı `is_green_candle`'ı dakikalık mumdan alıyordu (+%7 yükselen "kırmızı mum" sayılıyordu); (3) 48 sa salınım duvarı yükselenlerin yolunu %1'in altına indiriyordu (kripto medyan yol ≈ %1.3); (4) her deploy WSS daemon'ı silip yeniden başlattığı için tüm X-Ray (XR) verisi ≥5 dk boş kalıyordu.

| Bileşen | Dosya | Özet |
|---|---|---|
| Gerçek 1s/2s/4s değişim | `services/engine/rise_tracker.py` + `tradingview_live_client._mtf` | gerçek fiyat serisinden (60 sn örnek, 6 sa, **diske kalıcı**); soğuk başlangıçta Binance 5 dk mumlarıyla arka plan geri doldurma; kapsama yetmezse `None` (uydurma yok) |
| DEVAM kapısı | `fair_rank.micro_flow / breakout_runway / continuation_diagnosis`, router | yön 1 saatlik değişimden; XR/CMF yokken 5 dk hacim+CMF kanıtı; duvar altında hacimli+para girişli aday = "kırılım denemesi" (yol = ATR payının %60'ı, EMA200 duvarı varsa uygulanmaz); her elenen için **neden kodları** |
| Kalıcılık | `persistence.py`, `wall_cache.py`, `rise_tracker.py`, `missed_risers.py`, `early_signal.SqueezeTracker` | restart/deploy sonrası geçmiş diskten gelir; kalıcılık serisi ≤15 dk kesintiyi bozmaz; kapanışta (shutdown) hepsi diske yazılır |
| XR ısınma | `wss_xray_daemon._backfill_missing` | açılışta son 2 kapanmış 15 dk mum REST'ten alınır → XR hemen hazır |
| Deploy | `deploy_to_vps.bat` | WSS daemon yalnız kodu değiştiyse yeniden başlar; durum dosyaları pakete girmez (VPS verisi yerel eskiyle ezilmez) |
| Panel | `dashboard.html`, `missed_risers.py`, `/engine/missed-risers` | "Son 2 Saatin Yükselenleri" şeridi: durum, kırmızı neden etiketleri, 2 sa sonra sonuç (KAÇIRILDI/DOĞRU), kapı bazlı kanıt (yalnız tek-engelli girişler, öneri n≥30'da), "Co-Pilot'a sor" düğmesi; Co-Pilot sistem bağlamı aynı veriyi görür; KAÇIRILDI olaylar düşünce akışına düşer |

**Sınırlar:** yeni eşikler (mikro akış 1.5x/0.05, kırılım payı %60) TAHMİNDİR; şerit/defter kanıt biriktirir, hiçbir eşiği otomatik değiştirmez. Hisse/BIST 4 saatlik değişimi yalnız yeterli fiyat geçmişi birikince ölçülür (öncesinde `None`).
Testler: `test_rise_missed` (44), `test_router_live_matrix` (56), `test_frontend_dashboard` (57) + önceki paketler.

---
## 16. TUR — Veri bütünlüğü ve puanlama denetimi (iki bağımsız denetçi + canlı VPS gözlemi)

**Gözlem:** NASDAQ ve BIST kutuları "Güven %0.0 / Hac -" gösterip çöküştekileri üstte sıralıyordu. Kök nedenler: (1) market_hours ana seansı `REGULAR` döndürür, istemci `RTH` bekliyordu; (2) `is_open` GİRİŞ iznidir (açılış/kapanış 30 dk kalkanında False) ama veri katmanı bunu 'seans kapalı' sanıp hacmi None yapıyordu → tüm piyasa DATA_BLOCKED, sıralama rastgele; (3) NASDAQ seans dakikası UTC 14:30 sabitti (yaz saatinde 30x sahte hacim); (4) NASDAQ/BIST akışı 15 dk gecikmeli: seans yeni açılınca `volume` hâlâ dünün toplamı; (5) pre/post-market sütunları 66-71'den okunuyordu (günlük high/low/open'ı fiyat/değişim/hacim sanıyordu; doğru: len(columns_mtf)+0..5).

| Düzeltme | Yer |
|---|---|
| Seans adı kümesi (`RTH`/`REGULAR`), ölçüm seansa bakar (is_open'a değil), varsayılan `CLOSED`, BIST dönüşlerine `session` | `tradingview_live_client.py`, `market_hours.py` |
| DST'ye duyarlı seans dakikası, 15 dk gecikme düşümü, ilk 20 dk'da TradingView göreli hacmi yedeği, oran ≤ 8x | `_session_volume_ratio` |
| Pre/post sütun indeksleri, ET saatine göre pre/post dakikası | istemci |
| BIST tatil/arife takvimi (2026; yıllık güncelleme gerekir) | `market_hours.BIST_HOLIDAYS/HALF_DAYS` |
| Kripto hacim eşikleri $ cinsinden (adet x fiyat) | istemci |
| 429 geri çekilme (`_backoff_until`), kısmi sonuç = önbellekli diğer piyasalar korunur | istemci |
| Fiyat geçmişi yalnız seans açıkken ve gecikme düşülerek | `_session_live`, `rise_tracker` |
| `data_delay_s` alanı + panelde "⏱ Akış 15 dk gecikmeli" | istemci, router, panel |
| Bloklu satır "VERİ EKSİK" (tuzak rozeti korunur; tuzak skoru 28 tavanı) | router, panel |
| Düşen bıçak cezası (-%1.5 altı NEUTRAL/PULLBACK −8), ADX yön şartı, aşırı-satım/gün-dibi ödülleri yalnız düşüşü durmuşsa tam | router |
| Eski tick-bazlı 'tutarlılık +3' kaldırıldı (çifte sayım); tier-2 yol teşviki ve eşitlik bozucu GERÇEK yola (runway_real) bakar | router, fair_rank |
| Arena yedek yolu sert düşeni seçmez; dip avcısı kaydı açık kapı taşır; VCP/FÜZE düşünce mesajı veri kapısı kapalıyken yazılmaz | arena, router |

**Bilerek yapılmayanlar (kanıt gerekir):** yeni efektif pay tablosu, state_bonus ölçeğinin küçültülmesi, VCP/FÜZE kapısında runway_real, MTF'de RSI/EMA ters işaretleri, sosyal medya (kaynak yok — bağlı değil), makro seviyesinin puana eklenmesi (tüm adaylara eşit kayma, sıralamayı değiştirmez; giriş kapısı olarak zaten etkili).

---
## 17. TUR — Dürüst iç ses, karar izi, tek LLM geçidi, rejim konsensüsü, anahtar güvenliği

| Konu | Değişiklik |
|---|---|
| Uydurma iç ses | "Karanlık havuz +30", "derinlikte balina +15" (emir defteri bağlı değil), "7'li konsey/füze", rastgele kalıp cümleler, sabit "24 indikatör Bayes / +3.5 Darwin / 3 pozisyon / %50 lot / NQ vadeli / order-book" metinleri ve sahte model adı kaldırıldı; iç ses yalnız ölçülen alanlardan (`analytics_router._sync_autonomous_internal_monologue`) |
| Tekrar | İlk 8 kripto her 90 sn tahtanın kopyası olarak yazılıyordu → yalnız faz/rütbe/giriş-hazır DEĞİŞİMİ |
| Sistem gerçekliği | `/api/engine/system-truth`: kota, lot çarpanı, kayıp koruması, makro, piyasa yönü, Darwin, rejim konsensüsü — panel şeridi buradan okur |
| Karar izi | `services/engine/decision_trace.py`, `/api/engine/explain/{sym}`; kutucukta sağ tık / "🔍 Karar izi"; Co-Pilot mesajdaki sembolün izini alır; puan dökümüne faz/Darwin/RS/kalıcılık/hücre/tetik kalemleri eklendi |
| Rejim konsensüsü | `services/engine/regime_consensus.py`: konsey + Darwin duruşu (yalnız kripto) + rejim motoru → piyasa başına DEFANS/NÖTR/ATAK, çelişki ve Darwin kararının yaşı görünür (davranış değişmez: en temkinli kazanır) |
| Tek LLM geçidi | `services/ai/llm_gateway.py`: kimlik bilgisi yalnız .env; Co-Pilot, /api/chat, ses motoru, Telegram ajanına aynı "kanıt kartı" kuralı |
| Anahtar güvenliği | 5 dosyadaki düz `tc_live_` anahtarı .env'e (`ASTRA_API_KEY`, `ASTRA_BRIDGE_API_KEY`) taşındı. **Anahtarlar git geçmişinde açık kaldı: sağlayıcıda YENİLEYİN.** |
| Sosyal nabız | news_pulse (Reddit/Bluesky/Telegram) sembol skoru satıra ve tahta kaydına GÖZLEM olarak (puana etkisiz; etki ölçülünce pay) |
| Küçük | Kelly ADL satırı tek sefer loglanır; BIST arife seans süresi; pre/post hacim alanı yoksa None; Darwin defans mesajı yalnız eksik şartları yazar |
