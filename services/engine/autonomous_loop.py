import asyncio
import time
from core.logger import logger
from core.config import settings
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.market_feed.live_stream import live_trade_manager
import ccxt.async_support as ccxt_async

FUNDING_TTL_S = 900.0           # fonlama oranı 15 dk önbellek: eskiden her 60 sn'de yüzlerce vadeli sorgusu atılıyordu
PACING_MIN = 2.0                # aşamalı alım: iki kripto girişi arası en az bu kadar dakika
PODIUM_PER_MARKET = 4           # yalnız router podyumu: market başına ilk 4 (dinamik hedef listesi)
ALLOWED_MARKETS = ("CRYPTO", "NASDAQ")
# TEK YÜRÜTÜCÜ (23 Eki 2026): otonom kâğıt girişleri ufuklu defterden (horizon_book: DYL olgunluk hunisi + dinamik SL/TP/iz sürücü) yapılır.
# Eski yol (process_order -> eski çıkış kuralları) aynı sembolü ikinci kez alıp çakışan çıkış mantığı üretiyordu; varsayılan KAPALI, .env ile açılabilir.
import os as _os
LEGACY_ENTRIES = _os.getenv("AUTONOMOUS_LEGACY_ENTRIES", "0") == "1"
# SEÇİM DURDURMA ANAHTARI (24 Eki kullanıcı kararı): data/entry_pause.flag varken YENİ otonom girişler durur; açık pozisyonların
# çıkış yönetimi (stop/TP/iz) ve gölge arena çalışmaya devam eder. Dosyayı silmek girişleri geri açar. Bayrak yerel dosya: yeniden başlatma gerekmez.
ENTRY_PAUSE_FLAG = _os.path.join("data", "entry_pause.flag")


def entries_paused() -> bool:
    return _os.path.exists(ENTRY_PAUSE_FLAG)
KILL_PAUSE_S = 3600.0      # BIST ve Binance TR (elle alınan, bot sahiplenir) bu motorun kapsamı DIŞINDA


def matrix_rows(result):
    """Router çıktısı sözlük ({'matrix': [...], 'grouped': ...}) ya da düz liste olabilir. Motor eskiden sözlüğü liste sanıp ANAHTARLAR (str) üzerinde
    dönüyordu: podyum/inisiyatif adayı hiç bulunmadı, motor işlem üretmedi (23 Eki 2026 canlı ölçüm: podyum n=0, inisiyatif n=0)."""
    if isinstance(result, dict):
        result = result.get("matrix")
    return [r for r in (result or []) if isinstance(r, dict)]


def futures_symbol(symbol: str) -> str:
    """BTCUSDT -> BTC/USDT:USDT (ccxt doğrusal vadeli sembolü). Eskiden 'BTC/USDT' (spot) gönderiliyordu: fetchFundingRate NotSupported
    verip sessizce yutuluyordu, short-squeeze radarı hiç çalışmıyordu."""
    s = str(symbol).upper()
    return f"{s[:-4]}/USDT:USDT" if s.endswith("USDT") else s


def is_engine_scope(symbol: str, market: str) -> bool:
    """Motor yalnız global kripto (kâğıt defter) ve NASDAQ hissesi (Alpaca kâğıt) alır. TRY çiftleri (Binance TR) ve BIST hariç."""
    s = str(symbol).upper()
    if s.endswith("TRY") or "_TRY" in s or s.endswith(".IS"):
        return False
    return str(market).upper() in ALLOWED_MARKETS


def podium_candidates(matrix_results, per_market: int = PODIUM_PER_MARKET):
    """Router satırlarından podyum-uygun ilk N/market (rank_index sırasıyla). Podyum dışı sembol bu motorun adayı değildir."""
    by = {}
    for it in matrix_results or []:
        if not isinstance(it, dict) or not it.get("symbol") or not it.get("podium_eligible"):
            continue
        m = str(it.get("market") or "").upper()
        if not is_engine_scope(it["symbol"], m):          # kapsam ÖNCE: TRY/BIST satırı ilk-N kontenjanını işgal etmesin
            continue
        by.setdefault(m, []).append(it)
    out = []
    for m, rows in by.items():
        rows.sort(key=lambda r: (r.get("rank_index") if r.get("rank_index") is not None else 9999))
        out.extend(r["symbol"] for r in rows[:per_market])
    return out


def minutes_since_last_open(positions, market: str = "CRYPTO"):
    """Aynı marketteki en son OPEN pozisyonun yaşı (dk) ya da None. ActivePosition'da created_at YOK, opened_at var:
    eskiden alan hiç bulunmadığı için aşamalı alım kapısı hiç çalışmıyordu (ilk başlatmada hepsi birden dolabiliyordu)."""
    from services.market_feed.live_stream import _shadow_age_min
    ages = [_shadow_age_min(p) for p in positions.values()
            if getattr(p, "market", "") == market and getattr(p, "status", "") in ("OPEN", "PENDING_BROKER") and getattr(p, "opened_at", None)]
    return float(min(ages)) if ages else None


class AutonomousEngine:
    def __init__(self):
        self.is_running = False
        self.polling_interval = 60  # Her 60 saniyede bir calis
        self.binance_futures = ccxt_async.binance({'enableRateLimit': True, 'options': {'defaultType': 'future'}})
        self.signal_cooldown = {}
        self._funding = {}          # sembol -> (ts, oran | None)
        self.entry_pause_until = 0.0   # ardışık kayıp kesicisi: yalnız YENİ girişleri durdurur, açık pozisyon yönetimi sürer
        
    async def start(self):
        """Otonom motoru baslatir."""
        if self.is_running:
            return
        self.is_running = True
        logger.info("🚀 [TIER-1 AUTONOMOUS ENGINE] Baslatiliyor...")
        
        last_retrospective_day = None
        
        while self.is_running:
            try:
                # GÜNLÜK ÖZ-ELEŞTİRİ (RETROSPECTIVE) AJANI
                from datetime import datetime, timezone
                current_day = datetime.now(timezone.utc).day
                if last_retrospective_day != current_day and datetime.now(timezone.utc).hour == 23:
                    logger.info("🧠 [RETROSPECTIVE AGENT] Günlük Savaş Raporu Analizi Başlıyor. 'Neyi daha iyi yapabilirdik?' hesaplanıyor...")
                    # Bot Trainer, geçmiş işlemleri (win/loss) analiz edip ağırlıkları günceller
                    from services.trainer.bot_trainer import bot_trainer
                    try:
                        bot_trainer.run_training_cycle(iterations=500)
                        logger.info(f"🧬 [EVRİM TAMAMLANDI] Yeni Genetik Algoritma Ağırlıkları: {bot_trainer.best_params}")
                    except Exception as train_err:
                        logger.warning(f"Öz-eleştiri hatası: {train_err}")
                    last_retrospective_day = current_day

                # ARDIŞIK KAYIP (CONSECUTIVE LOSS) DEVRE KESİCİSİ
                # Konsey R3-K2: eskiden scratch/ altındaki, hiç yazılmayan bir dosyayı okuyordu (anahtar ölüydü) ve tetiklenince kesicinin
                # dosyasını ezerdi. Artık kesici nesnesinin sayacı okunur, dosyaya yazılmaz; aynı seri için bir kez tetiklenir.
                try:
                    from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker as _clb
                    _cl = int(getattr(_clb, "consecutive_losses", 0) or 0)
                    if _cl >= 3 and _cl != getattr(self, "_kill_seen", 0):
                        self._kill_seen = _cl
                        # Eskiden döngü 1 saat UYUTULUYORDU: bu sürede açık pozisyonların stop/iz yönetimi de duruyordu.
                        logger.warning(f"🛑 [KILL SWITCH] {_cl} ardışık kayıp: YENİ girişler 1 saat durdu (açık pozisyon yönetimi sürüyor)")
                        self.entry_pause_until = time.time() + KILL_PAUSE_S
                    elif _cl < 3:
                        self._kill_seen = 0
                except Exception as _kse:
                    logger.debug(f"kill switch okunamadı: {_kse}")

                from services.engine.ha_manager import ha_manager
                if ha_manager.is_leader:
                    await self._run_cycle()
                else:
                    logger.debug("💤 [HA FOLLOWER] Otonom Avcı döngüsü atlandı, lider takip ediliyor.")
            except Exception as e:
                logger.error(f"❌ [AUTONOMOUS ENGINE] Dongu Hatasi: {e}")
            
            await asyncio.sleep(self.polling_interval)
            
    async def stop(self):
        """Otonom motoru durdurur."""
        self.is_running = False
        await self.binance_futures.close()
        logger.info("🛑 [TIER-1 AUTONOMOUS ENGINE] Durduruldu.")

    async def _run_cycle(self):
        """Karar Alma Hiyerarşisini (7 Aşamalı SOTA Zırhı) işletir."""
        # Motor YALNIZ kâğıt modda çalışır (kullanıcı kararı 17 Eki 2026): gerçek para modunda hiç emir üretmez.
        if str(settings.trading_mode).upper() != "PAPER":
            logger.warning("[OTONOM MOTOR] trading_mode PAPER değil: bu motor yalnız kâğıt modda çalışır, döngü atlandı.")
            return
        # AŞAMA 1: Otonom Veri Toplama (1h, 4h, 1D Taraması)
        live_data = await asyncio.to_thread(tradingview_live_client.fetch_live_market_data)
        
        # TIER-1 YÜKSELTMESİ: OTONOM RİSK KALKANI (FLASH CRASH HEDGE)
        try:
            from services.risk_engine.hedge_manager import hedge_manager
            from services.market_feed.live_stream import live_trade_manager
            # GERÇEK BTC 1 saatlik değişimi (eskiden 'RSI<25 ise %-3.5 düştü' diye UYDURULUYORDU); veri yoksa 0 (kalkan açılmaz)
            btc_drop_pct = 0.0
            try:
                from services.engine.darwin_arena_rotation import entry_context
                _bt = (getattr(live_trade_manager, "market_ticks", {}) or {}).get("BTCUSDT")
                _c1 = entry_context(_bt).get("chg_1h") if isinstance(_bt, dict) else None
                btc_drop_pct = float(_c1) if _c1 is not None else 0.0
            except Exception:
                btc_drop_pct = 0.0
            
            # --- TIER-1 MAKRO KALKANI (VIX KORKU ENDEKSİ) ---
            # CBOE:VIX artık TradingViewScanner tarafından canlı çekiliyor.
            vix_data = live_data.get("VIX", {})
            vix_price = vix_data.get("price", 15.0)
            is_vix_high = vix_price >= 22.0 # VIX 22 üstüyse Makro Risk yüksektir (Kalkan Tetiklenir)
            if is_vix_high:
                logger.warning(f"🌐 [MAKRO VİZYON] VIX Korku Endeksi kritik seviyede: {vix_price}! Küresel risk tespit edildi.")
                
            hedge_manager.evaluate_flash_crash_and_hedge(live_trade_manager, btc_drop_pct, is_vix_high)
        except Exception as e:
            logger.error(f"[HEDGE MANAGER ERROR] {e}")

        # TIER-2: KONSEY YÖNLENDİRMESİ (WMA +2 Ağırlıklı Sıralama)
        initiative_rows = {}
        matrix_results = []
        try:
            from routers.market_router import get_live_buy_sell_wait_matrix
            matrix_results = matrix_rows(await get_live_buy_sell_wait_matrix())
            # Konseyin en yüksek puan (WMA) verdigi siralamayi cikar
            # Adaylar YALNIZ router podyumu (dinamik hedef listesi: market başına ilk 4). Eskiden tüm evren sırayla taranıyordu ve
            # filtreyi geçen her sembol kâğıt kotasını dolduruyordu (podyum kalitesini atlayarak).
            ranked_symbols = podium_candidates(matrix_results)
            # İNİSİYATİF (kullanıcı kararı 19 Eki 2026, yalnız kâğıt): podyum dışında bot sinyali (MUAZZAM/FLASH) taşıyan, vetosuz adaylar
            # market başına en çok 2; her giriş ayrı deftere yazılır (services/engine/initiative_ledger) ve podyumdan AYRI ölçülür.
            from services.engine import initiative_ledger as _il
            _ist = _il.status(getattr(live_trade_manager, "trade_history", []) or [])
            initiative_rows = {r["symbol"]: r for r in _il.candidates(matrix_results, per_market=_ist["per_market"], scope_fn=is_engine_scope)
                               if r["symbol"] not in ranked_symbols}
            ranked_symbols = list(ranked_symbols) + list(initiative_rows)
            if initiative_rows:
                logger.info(f"🧭 [OTONOM İNİSİYATİF] ({_ist['mode']}: {_ist['why']}) podyum dışı bot sinyalli adaylar: {', '.join(initiative_rows)}")
        except Exception as e:
            logger.error(f"[KONSEY YÖNLENDİRME HATASI] {e}")
            ranked_symbols = []

        # UFUKLU DEFTER (kullanıcı kararı 23 Eki 2026, yalnız kâğıt): MUAZZAM/FLASH fırsatlara günlük/haftalık/aylık dinamik SL/TP/iz sürücüyle girer; ayrı defter
        try:
            from services.engine.horizon_book import horizon_book
            _ticks = getattr(live_trade_manager, "market_ticks", {}) or {}
            await asyncio.to_thread(horizon_book.step, _ticks, time.time())          # önce çıkışlar (her zaman)
            _opened = []
            if time.time() >= self.entry_pause_until and not entries_paused():
                _opened = await asyncio.to_thread(horizon_book.consider, matrix_results, _ticks, time.time(), is_engine_scope)
            for _p in _opened:
                logger.info(f"🕰️ [UFUKLU DEFTER] {_p['symbol']} {_p['horizon']} giriş {_p['entry']} | SL %{_p['sl0']} TP %{_p['tp0']} iz %{_p['trail_pct']} | {','.join(_p['signals'])}")
        except Exception as e:
            logger.error(f"[UFUKLU DEFTER HATASI] {e}")

        if not LEGACY_ENTRIES or time.time() < self.entry_pause_until or entries_paused():
            return
        for symbol in ranked_symbols:
            data = live_data.get(symbol)
            if not data:
                continue
                
            try:
                # NASDAQ hissesi yalnız normal ABD seansında (ön/sonra seansta fiyat donuk; 17 Eki denetimi). Kripto 7/24.
                if "USDT" not in symbol:
                    try:
                        from services.risk_engine.market_hours import market_hours_validator as _mhv
                        _ok, _m, _info = _mhv.is_market_open(symbol)
                        if not _ok or str((_info or {}).get("session", "REGULAR")) != "REGULAR":
                            continue
                    except Exception:
                        continue
                # --- ENSTRÜMAN 1: Açık Pozisyon & Fonlama Oranı (Short Squeeze Radarı) ---
                is_short_squeeze_setup = False
                if "USDT" in symbol:
                    _fc = self._funding.get(symbol)
                    if _fc is None or time.time() - _fc[0] > FUNDING_TTL_S:
                        try:
                            funding_info = await self.binance_futures.fetch_funding_rate(futures_symbol(symbol))
                            _fc = (time.time(), funding_info.get('fundingRate', 0))
                        except Exception:
                            _fc = (time.time(), None)          # bulunamazsa (vadelisi yok / bölge engeli) 15 dk tekrar sorma
                        self._funding[symbol] = _fc
                    is_short_squeeze_setup = _fc[1] is not None and _fc[1] < -0.001  # Fonlama aşırı negatifse
                
                # --- ENSTRÜMAN 2: Fraktal Zaman Uyum Filtresi (Multi-Timeframe) ---
                ema200_1h = data.get("EMA200|60", 0)
                current_price = data.get("price", 0)
                # PAPER modunda ezilmişlik töleransını %5'ten %10'a çıkarıyoruz
                ema_tolerance = 0.90 if settings.trading_mode == "PAPER" else 0.95
                if current_price < ema200_1h * ema_tolerance: 
                    logger.info(f"⏳ [AVCI] {symbol} reddedildi: Fiyat EMA200 altında çok ezilmiş.")
                    continue  # NO-TRADE
                    
                # --- ENSTRÜMAN 3: KÜRESEL PARA DÖNGÜSÜ (Seanslar Arası Sörf) ---
                from datetime import datetime, timezone, timedelta
                now_utc = datetime.now(timezone.utc)
                trt_time = now_utc + timedelta(hours=3)
                hour = trt_time.hour
                
                session_name = "BİLİNMEYEN"
                if 15 <= hour < 23:
                    session_name = "DEVLER LİGİ (ABD/AB)"
                elif 23 <= hour or hour < 2:
                    session_name = "ÖLÜ BÖLGE (Hacim Boşluğu)"
                    rsi_1h = data.get("RSI|60", 50)
                    # PAPER modunda RSI sınırını 60'tan 68'e gevşetiyoruz
                    rsi_limit = 68 if settings.trading_mode == "PAPER" else 60
                    if rsi_1h > rsi_limit:  
                        logger.info(f"⏳ [AVCI] {symbol} reddedildi: Ölü Bölge'de tepe (RSI>{rsi_limit}) alınmaz.")
                        continue
                elif 2 <= hour < 8:
                    session_name = "ASYA KAPLANLARI (FOMO)"
                    adx_1h = data.get("adx", 0)
                    # PAPER modunda Asya seansı ADX eşiğini 15'ten 10'a düşürüyoruz
                    adx_fomo = 10 if settings.trading_mode == "PAPER" else 15
                    if adx_1h < adx_fomo:
                        logger.info(f"⏳ [AVCI] {symbol} reddedildi: Asya seansında (ADX<{adx_fomo}) zayıf ivme.")
                        continue
                
                # --- SOTA ZIRHI 1: Hacim Patlaması (Volume Spike) ---
                volume_ratio = data.get("volume_ratio", 0)
                is_crypto = "USDT" in symbol
                
                # PAPER modunda hacim sınırını 1.0 yerine 0.90 yapıyoruz (Ufak kıpırdanma)
                if is_crypto:
                    min_vol = 0.90 if settings.trading_mode == "PAPER" else 1.0
                else:
                    min_vol = 0.30 if settings.trading_mode == "PAPER" else 1.0
                
                if volume_ratio < min_vol and not is_short_squeeze_setup and session_name != "ÖLÜ BÖLGE (Hacim Boşluğu)":
                    logger.info(f"⏳ [AVCI] {symbol} reddedildi: Hacim patlaması yetersiz (Vol: {volume_ratio:.2f})")
                    continue
                    
                # --- SOTA ZIRHI 2: Oynaklık (ATR) ve Düşen Bıçak Kuralı ---
                adx = data.get("adx", 0)
                
                # PAPER modunda ADX eşiğini 5 yerine 3 (Çok hafif rüzgar) olarak güncelliyoruz
                if is_crypto:
                    min_adx = 3.0 if settings.trading_mode == "PAPER" else 5.0 
                else:
                    min_adx = 10.0 if settings.trading_mode == "PAPER" else 15.0
                
                if adx < min_adx and session_name != "ÖLÜ BÖLGE (Hacim Boşluğu)":
                    logger.info(f"⏳ [AVCI] {symbol} reddedildi: Trend momentumu düşük (ADX: {adx:.1f})")
                    continue
                    
                # --- ENSTRÜMAN 3: Kelly Kriteri (Dinamik Kasa Yönetimi) ---
                win_rate = 0.55  # Sistem ortalaması
                risk_reward = 2.0
                kelly_pct = win_rate - ((1 - win_rate) / risk_reward)
                # Kelly risk sınırını %50'den max %20'ye düşürdük
                suggested_risk_pct = min(max(kelly_pct, 0.01), 0.20) 

                # --- PORTFÖY ZIRHI: Kripto Bazlı Limit (Sadece CRYPTO pozisyonları sayılır) ---
                # DÜZELTME: Eski kod TÜM pozisyonları sayıyordu (NASDAQ dahil).
                # Bu yüzden 12 NASDAQ açıkken CRYPTO sinyalleri de bloklanıyordu.
                open_positions = getattr(live_trade_manager, "positions", {})
                open_pos_count = len([
                    p for p in open_positions.values()
                    if getattr(p, "status", "") in ["OPEN", "PENDING_BROKER"]
                    and getattr(p, "market", "") == "CRYPTO"
                ])

                # --- KORELASYON KORUMASI (BTC ve ETH aynı anda açılmasın) ---
                if symbol == "ETHUSDT" and any(p for p in open_positions.values() if p.symbol == "BTCUSDT" and p.status == "OPEN"):
                    logger.info(f"🛡️ [KORELASYON KALKANI] BTC zaten açık, {symbol} reddedildi.")
                    continue
                if symbol == "BTCUSDT" and any(p for p in open_positions.values() if p.symbol == "ETHUSDT" and p.status == "OPEN"):
                    logger.info(f"🛡️ [KORELASYON KALKANI] ETH zaten açık, {symbol} reddedildi.")
                    continue

                max_allowed_positions = int(settings.max_positions_for("CRYPTO"))   # tek kaynak: PAPER'da kâğıt kotası (8), LIVE'da borsa kotası

                if open_pos_count >= max_allowed_positions:
                    logger.warning(f"[CRYPTO LIMIT] {symbol} reddedildi. Kripto pozisyon limiti dolu ({open_pos_count}/{max_allowed_positions}).")
                    continue
                    
                # --- AŞAMALI ALIM (STAGGERED ENTRY / GLOBAL PACING) ZIRHI ---
                # Kullanıcı Talebi: "İlk startta tüm pozisyonları anında doldurmak yerine izleyerek, gölge testinden süzerek sıralı alım yap"
                if is_crypto:
                    minutes_since_last = minutes_since_last_open(open_positions, "CRYPTO")
                    if minutes_since_last is not None and minutes_since_last < PACING_MIN:
                        logger.info(f"⏳ [AŞAMALI ALIM] {symbol} izlemede. Son işlemden bu yana {PACING_MIN:g} dk geçmesi bekleniyor (Mevcut: {minutes_since_last:.2f} dk).")
                        continue

                # COOLDOWN (Bekleme Süresi) Koruması: Aynı coini art arda yapay zekaya sormamak için
                now = time.time()
                if symbol in self.signal_cooldown and now - self.signal_cooldown[symbol] < 300:
                    logger.debug(f"{symbol} reddedildi: Cooldown devrede. Son sinyal üzerinden 5 dk geçmedi.")
                    continue
                
                self.signal_cooldown[symbol] = now

                try:
                    from services.risk_engine.reversal_engine import reversal_engine
                    is_reversal = symbol in [r.split(":")[-1] for r in reversal_engine.target_symbols]
                except Exception:
                    is_reversal = False
                    
                display_symbol = f"🟣 {symbol} (DİP)" if is_reversal else symbol
                logger.info(f"💎 [TIER-1 ONAYI] {display_symbol} | Squeeze: {is_short_squeeze_setup} | Risk Pct: %{suggested_risk_pct*100:.1f}")
                
                # --- SOTA ZIRHI 3 & 4 (Execution): Hard Stop & İzleyen Kâr ---
                # Sinyal kusursuz! process_order tetiklenir...
                from schemas.webhook import WebhookSignal
                from services.order_router import process_order
                
                fake_signal = WebhookSignal(
                    symbol=symbol,
                    action="BUY",
                    price=current_price,
                    timeframe="1h",
                    timestamp_ms=int(now*1000)
                )
                
                _res = await asyncio.to_thread(process_order, fake_signal)
                if symbol in initiative_rows and isinstance(_res, dict) and _res.get("status") == "success":
                    from services.engine import initiative_ledger as _il2
                    _il2.note_entry(initiative_rows[symbol], current_price)
                
            except Exception as e:
                # API Limitleri veya diğer hatalarda çökmeyi engelle
                logger.error(f"[AVCI HATA] Sembol: {symbol}, Hata: {e}")
                pass

autonomous_engine = AutonomousEngine()
