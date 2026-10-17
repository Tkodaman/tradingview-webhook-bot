# TradingView veri yöntemleri ve `tradingview-mcp` incelemesi (17 Ekim 2026)

Yazıldığı kişi: bot sahibi (karar vermek için kısa özet).

## 1. Sonuç (kısa)

1. **Botun TradingView ihtiyacı bugünkü yöntemle karşılanıyor.** Bot, `scanner.tradingview.com/{crypto,america,turkey}/scan` uç noktasını oturumsuz çağırıyor; `tradingview-mcp`, `tradingview-ta` ve `tradingview-screener` de aynı uç noktayı kullanıyor. Bu yüzden onları eklemek yeni veri getirmez.
2. **Kripto zaten gecikmesiz.** Binance çiftleri TradingView'de gerçek zamanlı; gecikme yalnızca NASDAQ/BIST'te (15 dk), NASDAQ fiyatı ise Alpaca IEX ile eziliyor (göstergeler hâlâ gecikmeli).
3. **Önerilen yol:** mevcut tarayıcıyı koru; milisaniyelik fiyat gerekiyorsa **doğrudan borsa WebSocket'i** (Binance); NASDAQ göstergelerinde gecikmeyi **Alpaca 1 dk mumlarından kendi hesabımızla** kapat. WebSocket taklidi, oturum çerezi kullanımı ve tarayıcı trafiğini dinleme yöntemlerini **önermiyorum** (gerekçe 3. bölümde).
4. **Depodan alınan tek şey:** dayanıklılık fikri. Bir piyasanın isteği takılınca diğerlerinin sonucunun atılmaması botun istemcisine uygulandı (`_settle`, `tradingview_live_client.py`).

## 2. `tradingview-mcp` (MIT lisanslı) neyi var, bota ne katar

Depo, yapay zekâ asistanları için 39 araçlık bir MCP sunucusu. Veri kaynağı TradingView'in oturumsuz tarayıcısı, Yahoo Finance ve RSS.

| Depodaki özellik | Botta var mı | Karar |
| --- | --- | --- |
| Teknik göstergeler (RSI, MACD, Bollinger, ATR…) | Var (aynı tarayıcıdan, çok zaman dilimli) | Gerek yok |
| Hacim tabanı (`relative_volume_10d_calc`, `average_volume_10d_calc`) | Var, aynı sütunlar | Gerek yok |
| Retry + jitter + 60 sn önbellek + bayat önbellek | Önbellek ve 429 geri çekilmesi var; retry yok | Ölçüldü: canlıda nadir (1 uyarı); yalnız "biri takılınca hepsi düşmesin" düzeltmesi uygulandı |
| TA eşzamanlılık sınırı (4 çağrı, 0,8 sn aralık) | Gerek yok: bot piyasa başına tek istek atıyor | Yok |
| Reddit duygu + haber RSS | Var (`news_pulse`, 33 kaynak) | Gerek yok |
| MCDX / "banker fund" vekil göstergeleri | CMF, X-ray, tape zaten var | **Eklenmedi.** Depo kendisi bunları fiyat/hacim vekili olarak tanımlıyor, kurumsal akış verisi değil; kâr kanıtı yok, tahta kaydıyla ölçülmeden puana girmez |
| Backtest (9 strateji) + yürüyen pencere ve "aşırı uydurma" hükmü | Bot kendi tahta/atlas ileriye yürüyen testini kullanıyor | İleride fikir olarak alınabilir: ileriye yürüyen sonuca ROBUST/OVERFITTED etiketi |
| Yahoo fiyat, BIST/EGX sektör araçları | Bot Alpaca/TV kullanıyor | Gerek yok |

## 3. Yapıştırdığın beş yöntemin analizi

| # | Yöntem | Değerlendirme | Öneri |
| --- | --- | --- | --- |
| 1 | TradingView WebSocket protokolünü taklit etmek (misafir jeton ya da Pro `sessionid` çerezi) | Resmi bir API değil; protokol önceden haber vermeden değişir. Pro hesabın çerezini bir programa vermek hesap güvenliğini riske atar ve hizmet şartlarına aykırı olabilir. Misafir jeton gecikmeli veri verir; lisansı aşmaz | **Önermem** |
| 2 | `tradingview-ta` / `tradingview-screener` (tarayıcı REST) | Botun bugün kullandığı yöntemin aynısı; kütüphane eklemek yeni veri getirmez, yalnızca bağımlılık ekler | Mevcut yapı yeterli |
| 3 | Tarayıcı eklentisi / userscript / CDP ile trafiği yakalama | Kırılgan (sayfa güncellenince bozulur), açık bir tarayıcı gerektirir, VPS'te işletilmesi zor; TradingView verisini üçüncü bir programa aktarmak şartlara aykırı olabilir | **Önermem** |
| 4 | Pine Script + webhook | Resmi ve kararlı; mevcut webhook mimarisine uyar. Sınırlar: yalnızca bar kapanışında/uyarıda tetiklenir, tick akışı değildir, uyarı sayısı abonelik planına bağlıdır | Yalnızca özel bir indikatör gerekirse |
| 5 | Doğrudan borsa verisi (ccxt / `python-binance` WebSocket) | Kripto için kaynağın kendisi: ek gecikme yok, ücretsiz, kurallara uygun | **Milisaniyelik fiyat gerekirse en doğru yol** |

Doğrulayamadıklarım: yapıştırdığın metindeki kütüphane adlarının (`tradingview-ws`, `tradingview-ta-ws`) bağlantıları ve "100–500 ms tampon" iddiası. Bunları kendim kontrol etmedim.

## 4. Botun gerçek ihtiyacı ve önerilen sıra

Bot kripto yarışında 90 sn'lik rotasyon ve 6 sn'lik önbellekle çalışıyor; milisaniye düzeyi kararları etkilemiyor. Gerçek para çıkışları zaten borsadaki yedek stoplarla korunuyor. Sıra:

1. **Şimdi (yapıldı):** tarayıcı çağrısında piyasa bağımsızlığı. Canlıda ölçülen sıklık düşük olduğundan büyük bir yeniden yazım yapılmadı.
2. **NASDAQ göstergeleri (kâğıt):** Alpaca 1 dk mumlarından RSI/EMA/MACD/ATR'yi botun içinde hesaplamak. Hacim tabanlı göstergeler IEX'in küçük payı nedeniyle yalnızca oransal okunmalı. Onayını bekliyor.
3. **Gerekirse (kripto fiyat gecikmesi ölçülürse):** Binance WebSocket `bookTicker` ile yalnızca açık gerçek pozisyonların fiyatı. Önce gecikmenin gerçekten sorun olduğunu ölçmek gerekir.
4. **Yapılmayacaklar:** Pro çerezi/WebSocket taklidi, tarayıcı trafiği dinleme.
