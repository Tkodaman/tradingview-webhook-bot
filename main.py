import sys
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
import os

# Thread pool exhaustion (Özellikle Gemini 429 uyku (sleep) sürelerinde) sorununu çözmek için:
os.environ["ANYIO_MAX_THREADS"] = "200"

import asyncio
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=True)


# Proje kök dizinini sys.path'e ekle
BASE_DIR_PATH = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR_PATH not in sys.path:
    sys.path.insert(0, BASE_DIR_PATH)

from fastapi import FastAPI, Request, Form, Depends
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.config import settings
from core.logger import logger
from services.engine.auto_runner import tv_auto_runner
from services.engine.scheduler import start_scheduler
from services.trainer.bot_trainer import bot_trainer

# Routers
from routers.webhook_router import router as webhook_router
from routers.websocket_router import router as websocket_router, live_data_broadcaster
from routers.agent_router import router as agent_router
from routers.market_router import router as market_router
from routers.position_router import router as position_router
from routers.engine_router import router as engine_router
from routers.memory_router import router as memory_router
from routers.intelligence_router import router as intelligence_router
from routers.indicators_router import router as indicators_router
from routers.profit_advisor_router import router as profit_advisor_router
from routers.ide_router import router as ide_router
from routers.analytics_router import router as analytics_router
from routers.ai_chat_router import router as ai_chat_router
from routers.copilot_router import router as copilot_router

from routers.webhook_router import webhook_queue
from services.order_router import process_order

async def process_webhook_queue():
    """
    Tier-1 Message Queue Worker
    Kuyruktaki sinyalleri arkaplanda isleyerek TradingView'i asla bekletmez.
    """
    logger.info("[QUEUE WORKER] Webhook isci thread'i baslatildi. Sinyaller bekleniyor...")
    while True:
        try:
            signal = await webhook_queue.get()
            
            from services.engine.ha_manager import ha_manager
            if not ha_manager.is_leader:
                logger.info(f"💤 [HA FOLLOWER] Sinyal ({signal.symbol}) yoksayıldı. Lider başka bir node (ör. VPS).")
                webhook_queue.task_done()
                continue
                
            logger.info(f"⚡ [QUEUE WORKER] Sinyal kuyruktan alindi: {signal.symbol}. Isleniyor...")
            await asyncio.to_thread(process_order, signal)
            webhook_queue.task_done()
        except Exception as e:
            logger.error(f"[QUEUE WORKER ERROR] {e}")
        await asyncio.sleep(0.01)

async def start_shadow_scanner():
    """
    Watchlist'i her 5 dakikada bir tarayip Pre-Cognitive Shadow AI Cache'ini yeniler.
    Tum semboller TOPLU olarak tek bir thread'de islenir (event loop blokaji onlendi).
    """
    from services.analyzer.agent import analyzer_agent
    from schemas.webhook import WebhookSignal
    from services.ai_agent.research_engine import financial_agent
    from services.data_ingestion.tradingview_live_client import tradingview_live_client
    from services.data_ingestion.asset_universe_manager import asset_universe_manager

    while True:
        try:
            logger.info("[SHADOW SCANNER] Pre-Cognitive on bellek guncelleniyor...")

            active_targets = asset_universe_manager.get_active_tickers()
            dynamic_watchlist = []
            for market_list in active_targets.values():
                for ticker in market_list:
                    clean_sym = ticker.split(":")[-1] if ":" in ticker else ticker
                    dynamic_watchlist.append(clean_sym)
            if not dynamic_watchlist:
                dynamic_watchlist = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

            live_data = await asyncio.to_thread(tradingview_live_client.fetch_live_market_data)

            # Acik pozisyon tehlike denetimi ve IZ SUREN STOP (Trailing Guard)
            from services.market_feed.live_stream import live_trade_manager
            open_pos_list = [p for p in live_trade_manager.positions.values() if p.status == "OPEN"]
            if open_pos_list:
                logger.info(f"[YUKSEK KONSEY - MUHAFIZ BIRLIGI] {len(open_pos_list)} Aktif Pozisyon 7/24 denetleniyor...")
                for pos in open_pos_list:
                    pos_data = live_data.get(pos.symbol)
                    if pos_data:
                        current_price = float(pos_data.get("price", pos.current_price))
                        # Veri dürüstlüğü: eksik gösterge None gelir (anahtar var, değer yok) -> get(k, varsayılan) None döndürüp
                        # 'None < 0.6' ile TÜM muhafız döngüsünü düşürüyordu (2026-10-15 20:02'den beri her ~10 dk'da bir).
                        pos_rsi = float(pos_data.get("rsi") if pos_data.get("rsi") is not None else 50.0)
                        pos_vol = float(pos_data.get("volume_ratio") if pos_data.get("volume_ratio") is not None else 1.0)
                        
                        # 1. PIYASA KOKLAYICI (VOLATILITE & ATR) VE DINAMIK MAKAS
                        try:
                            atr_pct = float(pos_data.get("atr_pct", 1.5))
                        except:
                            atr_pct = 1.5
                            
                        makas_esneme_payi = (atr_pct / 100.0) * 1.5 # Volatiliteye gore esneklik (ATR x 1.5)
                        pos_side = getattr(pos, "side", "BUY").upper()
                        
                        if pos_side == "BUY":
                            if current_price > getattr(pos, "highest_price_seen", 0.0):
                                pos.highest_price_seen = current_price
                        else: # SHORT pozisyonlar icin en dusuk fiyat
                            if current_price < getattr(pos, "lowest_price_seen", float('inf')) or getattr(pos, "lowest_price_seen", 0.0) == 0.0:
                                pos.lowest_price_seen = current_price
                        
                        unrealized_pct = float(getattr(pos, "unrealized_pnl_pct", 0.0) or 0.0)
                        
                        # ZIRH GIYME (Trailing Stop Hesaplamasi)
                        if unrealized_pct >= (atr_pct * 0.8): 
                            if pos_side == "BUY":
                                new_sl = pos.highest_price_seen * (1.0 - makas_esneme_payi)
                                if new_sl > getattr(pos, "stop_loss_price", 0.0):
                                    pos.stop_loss_price = new_sl
                                    pos.trailing_stop_activated = True
                            else: # SHORT ise yukaridan stop cekeriz (dusuk fiyat + makas)
                                new_sl = pos.lowest_price_seen * (1.0 + makas_esneme_payi)
                                if getattr(pos, "stop_loss_price", 0.0) == 0.0 or new_sl < pos.stop_loss_price:
                                    pos.stop_loss_price = new_sl
                                    pos.trailing_stop_activated = True
                            
                            if pos.trailing_stop_activated:
                                logger.info(f"🛡️ [KUANTUM ZIRH] {pos.symbol} volatilite bazli kalkan ({pos_side}) kilitlendi! Yeni Stop: {new_sl:.4f}")

                        # 2. KOMITE DENETIMI (3 Ajanli Hata / Cakismazlik Kontrolu)
                        tehlike_puani = 0
                        # Ajan 1: Hacim / Momentum Uyumsuzlugu (Divergence)
                        if pos_vol < 0.6 and unrealized_pct < -0.5: 
                            tehlike_puani += 25 # Hacimsiz kanama
                        elif pos_vol > 2.0 and unrealized_pct < -1.0:
                            tehlike_puani += 50 # Hacimli panik satisi (Balina bosaltmasi!)
                            
                        # Ajan 2: RSI Asiri Isinma & Soguma
                        if pos_side == "BUY":
                            if pos_rsi > 85: tehlike_puani += 35 # Zirve yorgunlugu
                            elif pos_rsi < 30 and unrealized_pct < 0: tehlike_puani += 40
                        else: # SHORT ise
                            if pos_rsi < 15: tehlike_puani += 35 
                            elif pos_rsi > 70 and unrealized_pct < 0: tehlike_puani += 40
                            
                        # Ajan 3: Kâr Koruma Reaksiyonu
                        if pos.trailing_stop_activated:
                            if pos_side == "BUY" and current_price < pos.highest_price_seen * (1.0 - (makas_esneme_payi * 0.8)):
                                tehlike_puani += 30 # Zirveden hizli sarkma basladi (Stop'a ramak kala)
                            elif pos_side == "SELL" and current_price > pos.lowest_price_seen * (1.0 + (makas_esneme_payi * 0.8)):
                                tehlike_puani += 30
                                
                        # Ajan 4: Proaktif (+2 Adım Önden Düşünme) Senaryo Jeneratörü
                        try:
                            # Fiyat ivmesini (Velocity) hesaplayarak olası şelale düşüşlerini önden tespit etme olasılığı
                            zaman_farki_sn = max(1, (int(time.time() * 1000) - getattr(pos, 'entry_time', int(time.time() * 1000))) / 1000)
                            fiyat_ivmesi = (current_price - getattr(pos, 'entry_price', current_price)) / zaman_farki_sn
                            if pos_side == "BUY" and fiyat_ivmesi < 0 and unrealized_pct > 0.5:
                                tehlike_puani += 20
                                logger.info(f"🔮 [PROAKTIF ONGORU] {pos.symbol} İvme eksiye döndü. Gelecekteki 2. adım şok düşüşü senaryosu için Risk artırıldı (+20).")
                            elif pos_side == "SELL" and fiyat_ivmesi > 0 and unrealized_pct > 0.5:
                                tehlike_puani += 20
                        except Exception:
                            pass
                        
                        if tehlike_puani >= 65:
                            # Eskiden pos.status="CLOSED" ile borsaya satış göndermeden ve kâr/zarar yazmadan 'kapalı' işaretliyordu:
                            # gerçek pozisyonda coin hesapta kalırken bot onu kapalı sanırdı. Kâğıt: düzgün kapatma yolu (kayıtlı).
                            # Gerçek: otomatik satış kullanıcı onayı gerektirir -> yalnız alarm + düşünce akışı (pozisyon kendi stop'uyla yaşar).
                            if getattr(pos, "is_paper", False):
                                logger.warning(f"🚨 [KOMITE ACIL ALARM] {pos.symbol} Tehlike: {tehlike_puani}! Kâğıt pozisyon tahliye ediliyor.")
                                live_trade_manager.close_position(pos.id, "CLOSED_COUNCIL_ALARM")
                            else:
                                logger.warning(f"🚨 [KOMITE ACIL ALARM] {pos.symbol} Tehlike: {tehlike_puani}! GERÇEK pozisyon: otomatik satış yok, admin uyarıldı.")
                                try:
                                    from services.engine.bot_thought_stream import bot_thought_stream as _bts
                                    _bts.add_throttled("🚨 Komite Alarmı", pos.symbol,
                                                       f"Admin, GERÇEK {pos.symbol} pozisyonunda tehlike puanı {tehlike_puani} (hacim {pos_vol:.2f}x, RSI {pos_rsi:.0f}, "
                                                       f"kâr/zarar %{unrealized_pct:.2f}). Otomatik satış yapmadım; pozisyon kendi stop'uyla korunuyor. Elle çıkış isterseniz şimdi uygun an olabilir.",
                                                       "ERROR", cooldown_sec=900)
                                except Exception:
                                    pass
                        
                        # Hafizaya (JSON'a) guncellemeyi kaydet
                        live_trade_manager.save_state()

            # Tum sembolleri TEK SEFERDE thread pool'da islet (per-symbol sleep yok)
            def _batch_audit(_watchlist, _market_data):
                _results = {}
                from services.risk_engine.market_hours import market_hours_validator as _mh
                for _symbol in _watchlist:
                    is_open, _, _ = _mh.is_market_open(_symbol)
                    if not is_open:
                        continue # Piyasa kapalıysa gölge analizine sokup yorma

                    _market_item = _market_data.get(_symbol)
                    if not _market_item or float(_market_item.get("price", 0.0) or 0.0) <= 0:
                        continue
                    try:
                        _probe = WebhookSignal(
                            symbol=_symbol, action="BUY",
                            price=float(_market_item["price"]),
                            quantity=1.0, passphrase=settings.passphrase,
                            timeframe="15m",
                            timestamp_ms=int(time.time() * 1000),
                            indicators={k: v for k, v in _market_item.items()
                                        if k in {"rsi", "macd", "atr_pct", "adx", "volume_ratio", "cmf"}
                                        and isinstance(v, (int, float))}
                        )
                        _audit = financial_agent.audit_tradingview_signal_concurrently(_probe)
                        _results[_symbol] = {
                            "audit": _audit, "item": _market_item,
                            "is_open": _mh.is_market_open(_symbol)[0],
                            "mtype": _mh.get_market_type(_symbol)
                        }
                    except Exception:
                        pass
                return _results

            batch = await asyncio.to_thread(_batch_audit, dynamic_watchlist, live_data)

            import uuid
            from datetime import datetime, timezone
            from services.market_feed.live_stream import ActivePosition, live_trade_manager

            for symbol, res in batch.items():
                audit = res["audit"]
                item = res["item"]
                analyzer_agent.shadow_analysis_cache[symbol] = {
                    "skills_audit": audit, "agent_verdict": "PRE_COGNITIVE_READY",
                    "_timestamp": time.time()
                }
                score = audit.get("overall_skill_score", 0)
                logger.info(f"[SHADOW AI] {symbol} golge analizi tamamlandi (Skor: {score}).")

                # Gölge Arena pozisyon yönetimi merkezi olarak market_router ve live_trade_manager tarafından
                # sıkı kota ve VCP liyakat süzgeciyle yönetilir; kontrolsüz 100+ varlık yığılması engellendi.
                pass

        except Exception as e:
            logger.error(f"[SHADOW SCANNER] Dongu hatasi: {e}")

        await asyncio.sleep(300)  # 5 dakikada bir


app = FastAPI(title="TradingView AI Webhook Gateway, Risk Engine & 10-Skill Financial AI Analyst")
from core.access_guard import AccessGuard   # DASHBOARD_PASSWORD tanımlıysa tüm panel/API istekleri şifre ister (aksi halde etkisiz)
app.add_middleware(AccessGuard)
from core.panel_session import PanelSessionGuard   # /api ve /ws için oturum zorunlu; misafir = salt-okuma
app.add_middleware(PanelSessionGuard)

from fastapi.exceptions import RequestValidationError
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    structured_errors = []
    for e in errors:
        loc = " -> ".join([str(l) for l in e.get("loc", [])])
        msg = e.get("msg", "")
        structured_errors.append(f"Field '{loc}': {msg}")
    
    error_summary = " | ".join(structured_errors)
    logger.error(f"🛑 [WEBHOOK ŞEMA İHLALİ] Yapısal Hata veya Eksik Veri: {error_summary}")
    
    return JSONResponse(
        status_code=422,
        content={
            "status": "REJECTED",
            "reason": "Payload validation failed (JSON Schema/Pydantic).",
            "details": structured_errors
        }
    )

@app.on_event("startup")
async def startup_event():
    from services.market_feed.live_stream import live_trade_manager
    logger.info("[STARTUP] Başlatılıyor: 7/24 Kesintisiz Otonom Strateji Motoru Arka Planda Aktif Edildi.")

    # Gerçek para riski taşıyan yönlendirme politikası ve zayıf sırlar açılışta GÖRÜNÜR olsun
    try:
        from core.security import warn_if_weak_secrets
        warn_if_weak_secrets()
    except Exception as _sec_e:
        logger.warning(f"[STARTUP] Güvenlik denetimi çalıştırılamadı: {_sec_e}")
    logger.warning(
        f"[STARTUP] TRADING_MODE={settings.trading_mode} | RISK_MODE={settings.current_risk_mode} | "
        f"crypto_live_override={settings.crypto_live_override} (True: kripto, PAPER modda bile Binance'e GERÇEK emir) | "
        f"alpaca_force_paper={settings.alpaca_force_paper}"
    )
    
    # === KOMUTAN EMRİ: TAM OTONOM GÖLGE ZORLAMASI (FORCE ENABLED) ===
    tv_auto_runner.is_running = True
    live_trade_manager.auto_trade_enabled = True
    live_trade_manager.save_auto_trade_flag()
    logger.info("⚔️ [KARARGÂH EMRİ] Tam Otonom Kripto Avcı Motoru (Gölge Modu) ZORLA AKTİF EDİLDİ!")
    # ================================================================
    
    from services.engine.ha_manager import ha_manager
    ha_manager.start()
    
    asyncio.create_task(tv_auto_runner.start_continuous_background_loop())
    
    # Tier-1 Webhook Queue Worker
    asyncio.create_task(process_webhook_queue())
    
    # Shadow AI (Gölge Zeka) Cache Tarayıcısını Başlat
    asyncio.create_task(start_shadow_scanner())
    
    # Superalgos Shadow Training Loop (Geçmiş İşlemlerle Walk-Forward Validation)
    from services.ai.shadow_training_loop import shadow_trainer
    asyncio.create_task(shadow_trainer.start_training_loop(interval_seconds=3600))
    
    # OKX Agent Trade Kit - AI Direct Risk Manager
    from services.ai.ai_risk_manager import ai_risk_manager
    asyncio.create_task(ai_risk_manager.start_risk_loop(interval_seconds=120))
    
    # --- OTONOM MOTOR ENTEGRASYONLARI ---
    # LLM Dış Ses (Voice Engine) Başlat
    from services.engine.voice_engine import ai_voice_engine
    # Uygulama açılır açılmaz ilk dış sesi üret
    asyncio.create_task(ai_voice_engine.generate_voice())
    # Sonra da 5 dakikalık döngüyü başlat
    asyncio.create_task(ai_voice_engine.start_voice_loop())

    # 1. L2 Orderbook Asenkron Tarayıcı (Spoofing Algılayıcı) - Geçici Olarak Devre Dışı
    # from services.engine.l2_orderbook_engine import l2_orderbook_engine
    # asyncio.create_task(l2_orderbook_engine.start_l2_stream())
    logger.info("[STARTUP] L2 Orderbook Otonom Tarayıcı Devre Dışı Bırakıldı, Dış Ses Aktif.")

    # 2. StatArb Engine Döngüsü (Her 5 dakikada bir tarama)
    async def run_advanced_engines():
        from services.engine.stat_arb_engine import stat_arb_engine
        while True:
            try:
                if live_trade_manager.market_prices:
                    stat_arb_engine.scan_for_opportunities(live_trade_manager.market_prices)
            except Exception as e:
                logger.error(f"[Advanced Engines Loop] Hata: {e}")
            await asyncio.sleep(300)

    asyncio.create_task(run_advanced_engines())
    
    # 3. Ana AI Trade Engine Döngüsü (Otonom Avcı ve Makro Analiz)
    async def run_ai_trade_engine():
        while True:
            try:
                # auto_runner tarafından zaten güncellenen fiyatları önbellekten kullan (Sıfır çift istek)
                await asyncio.to_thread(live_trade_manager.get_live_prices, fetch_new=False)
                
                # Askıda kalan, dolmayan emirlerin tespiti ve İptal/Vazgeçilmesi
                await asyncio.to_thread(live_trade_manager.check_and_cancel_stale_orders)
            except Exception as e:
                logger.error(f"[AI Trade Engine Loop] Hata: {e}")
            await asyncio.sleep(10) # 10 saniyeye dengelendi

    asyncio.create_task(run_ai_trade_engine())
    
    # Start WebSocket Broadcaster
    asyncio.create_task(live_data_broadcaster(live_trade_manager))
    
    # Start Alpaca Trade Updates WebSocket (Zero-latency Close detection)
    try:
        from services.broker.alpaca_stream import start_alpaca_stream
        asyncio.create_task(start_alpaca_stream())
        logger.info("[STARTUP] Alpaca WS Trade Updates (Sıfır Gecikme) Dinleyicisi Başlatıldı.")
    except Exception as e:
        logger.error(f"[STARTUP] Alpaca WS Başlatılamadı: {e}")

    # Start Alpaca Market Data WebSocket (Real-time Prices & Dynamic AI SL/TP)
    try:
        from services.broker.alpaca_data_stream import start_alpaca_data_stream
        asyncio.create_task(start_alpaca_data_stream())
        logger.info("[STARTUP] Alpaca Data Stream (Canlı Fiyat & Dinamik Makas) Dinleyicisi Başlatıldı.")
    except Exception as e:
        logger.error(f"[STARTUP] Alpaca Data Stream Başlatılamadı: {e}")

    # 4. TIER-1 Otonom Motor (kâğıt modda çalışır; bkz. services/engine/autonomous_loop.py)
    try:
        from services.engine.autonomous_loop import autonomous_engine
        asyncio.create_task(autonomous_engine.start())
        logger.info("🟢 [STARTUP] Tier-1 SOTA Otonom Motor Başlatıldı (Kusursuz Avcı).")
    except Exception as e:
        logger.error(f"[STARTUP] Otonom Motor Başlatılamadı: {e}")

    # --- TIER-2 OTONOM KONSEY (THE ANALYTICAL COUNCIL) ---
    try:
        from services.engine.autonomous_council import autonomous_council
        asyncio.create_task(autonomous_council.council_loop())
        logger.info("🏛️ [STARTUP] Tier-2 Otonom YZ Konseyi (The Analytical Council) masaya oturdu.")
    except Exception as e:
        logger.error(f"🔴 [STARTUP] Tier-2 Konsey Başlatılamadı: {e}")

    # --- DARWIN ARENA ROTASYONU: 2s Canlı Podyum + 30dk ekstra dalga (sonsuz döngü) ---
    try:
        from services.engine.darwin_arena_rotation import darwin_arena_rotation
        asyncio.create_task(darwin_arena_rotation.run_loop(lambda: dict(getattr(live_trade_manager, 'market_ticks', {}) or {})))
        logger.info("🏛️ [STARTUP] Darwin Arena Rotasyonu (2s podyum + 30dk ekstra) başlatıldı.")
    except Exception as e:
        logger.error(f"[STARTUP] Darwin Arena Rotasyonu başlatılamadı: {e}")

    # --- ÖĞRENME YÖNETİCİSİ: çıkış politikası/sıralayıcı yarışı, eşik ayarı ve öz-denetim (10 dk'da bir, elle tetikleme YOK) ---
    try:
        from services.engine.learning_governor import learning_governor
        from services.engine.darwin_arena_rotation import darwin_arena_rotation as _arena
        asyncio.create_task(learning_governor.run_loop(_arena, lambda: dict(getattr(live_trade_manager, 'market_ticks', {}) or {})))
        logger.info("🧠 [STARTUP] Öğrenme Yöneticisi (otonom yarıştırma + öz-denetim) başlatıldı.")
    except Exception as e:
        logger.error(f"[STARTUP] Öğrenme Yöneticisi başlatılamadı: {e}")

    # --- MAKRO OLAY RADARI + HABER NABZI (ücretsiz kaynaklar; savunma merdiveni) ---
    try:
        from services.engine.news_pulse import news_pulse
        news_pulse.known_symbols = lambda: set((getattr(live_trade_manager, "market_ticks", {}) or {}).keys())
        asyncio.create_task(news_pulse.run_loop())
        logger.info("📰 [STARTUP] Makro Olay Radarı + Haber Nabzı başlatıldı.")
    except Exception as e:
        logger.error(f"[STARTUP] Haber Nabzı başlatılamadı: {e}")

    # --- BIST TAM LİSTE YARIŞI (tüm BIST hisseleri: teknik + haber + küresel + LLM hakem; yalnız sıralama/simülasyon) ---
    try:
        from services.engine.bist_full_race import bist_full_race
        asyncio.create_task(bist_full_race.run_loop())
        logger.info("🇹🇷 [STARTUP] BIST tam liste yarışı başlatıldı.")
    except Exception as e:
        logger.error(f"[STARTUP] BIST tam liste yarışı başlatılamadı: {e}")

    # --- CANLI MATRİS YENİLEYİCİ: otonom motor (ccxt yok) başlamadığı için matris yalnız tarayıcı açıkken hesaplanıyordu; gece rank_bridge
    #     bayatlayıp Darwin arena eski (momentum ödüllü) skora düşüyor, gölge giriş/haber/özellik laboratuvarı duruyordu. 40 sn'de bir hesaplanır
    #     (6 sn önbellekli; tarayıcı da açıksa ek maliyet yok).
    try:
        async def _matrix_refresher():
            await asyncio.sleep(40)
            while True:
                try:
                    from routers.market_router import get_live_buy_sell_wait_matrix
                    await get_live_buy_sell_wait_matrix()
                except Exception as _e:
                    logger.warning(f"[MATRİS YENİLEYİCİ] {_e}")
                await asyncio.sleep(40)
        asyncio.create_task(_matrix_refresher())
        logger.info("🔄 [STARTUP] Canlı matris yenileyici başlatıldı (40 sn).")
    except Exception as e:
        logger.error(f"[STARTUP] Matris yenileyici başlatılamadı: {e}")

    # --- HAFTALIK MTF DOĞRULAMA (her Salı 13:30 TSİ; ayrı süreç, düşük öncelik) ---
    try:
        from services.engine.weekly_research import weekly_research
        asyncio.create_task(weekly_research.run_loop())
    except Exception as e:
        logger.error(f"[STARTUP] Haftalık araştırma zamanlayıcısı başlatılamadı: {e}")

    # --- PİYASA KOKLAMA LABORATUVARI (seans/tehdit/olay-tepki, bağlam bazlı öğrenme) ---
    try:
        from services.engine.market_sniffer import market_sniffer
        asyncio.create_task(market_sniffer.run_loop(lambda: dict(getattr(live_trade_manager, 'market_ticks', {}) or {})))
    except Exception as e:
        logger.error(f"[STARTUP] Piyasa Koklama başlatılamadı: {e}")

    # --- SEMBOL BAZLI GERÇEK HABER KÖPRÜSÜ (Yahoo / Google Haber / KAP haberleri) ---
    try:
        from services.engine.symbol_news import symbol_news
        asyncio.create_task(symbol_news.run_loop())
    except Exception as e:
        logger.error(f"[STARTUP] Sembol haber köprüsü başlatılamadı: {e}")

    # --- KONSEY 2 SAATLİK TELEGRAM RAPORU (TSİ çift saat başı, sonsuz döngü) ---
    try:
        from services.engine.council_telegram_report import council_reporter
        asyncio.create_task(council_reporter.run_loop())
    except Exception as e:
        logger.error(f"[STARTUP] Konsey Telegram raporu başlatılamadı: {e}")

    # --- MARUZİYET GÖLGE ÖLÇÜMÜ (yalnız kayıt; gerçek emir ve karar YOK) — saatte bir data/exposure_shadow.jsonl ---
    async def _exposure_shadow_loop():
        from services.engine.exposure_shadow import run_once as _exp_once
        await asyncio.sleep(120)
        while True:
            try:
                await asyncio.to_thread(_exp_once)
            except Exception as e:
                logger.error(f"[MARUZİYET GÖLGE] döngü hatası: {e}")
            await asyncio.sleep(3600)
    asyncio.create_task(_exposure_shadow_loop())

    # --- ALTIN MASASI (ons / gram / dolar-TL izleme + önemli kırılımda Telegram; emir YOK; GOLD_WATCH=0 kapatır) ---
    if os.getenv("GOLD_WATCH", "1") != "0":
        try:
            from services.engine.gold_watch import gold_watch
            asyncio.create_task(gold_watch.run_loop())
        except Exception as e:
            logger.error(f"[STARTUP] Altın masası başlatılamadı: {e}")

    # --- AKIŞ KAYDI (tasfiye + çeyrek saat açılış dengesizliği; YALNIZ KAYIT, karara bağlı değil; FLOW_RECORDER=0 kapatır) ---
    if os.getenv("FLOW_RECORDER", "1") != "0":
        try:
            from services.engine.flow_recorder import flow_recorder
            asyncio.create_task(flow_recorder.run_loop())
        except Exception as e:
            logger.error(f"[STARTUP] Akış kaydı başlatılamadı: {e}")

    # Scheduler (BIST ve NASDAQ Zamanlanmış Görevleri)
    start_scheduler()

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# Static dosyalar (logo, resimler) için
images_dir = BASE_DIR / "static" / "images"
images_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

# Kodaman logo base64 - statik dosya yolu sorununu tamamen ortadan kaldirir
import base64
_LOGO_B64 = ""
try:
    _logo_path = BASE_DIR / "static" / "images" / "kodaman_logo.png"
    if _logo_path.exists():
        _LOGO_B64 = "data:image/png;base64," + base64.b64encode(_logo_path.read_bytes()).decode()
except Exception:
    pass

# Kodaman logo2 (gumus/gri - sag ust kose icin)
_LOGO2_B64 = ""
try:
    _logo2_path = BASE_DIR / "static" / "images" / "kodaman_logo2.png"
    if _logo2_path.exists():
        _LOGO2_B64 = "data:image/png;base64," + base64.b64encode(_logo2_path.read_bytes()).decode()
except Exception:
    pass

@app.get("/api/v1/system/active_reports", response_class=JSONResponse)
async def get_active_reports():
    from services.intelligence.active_trade_reporter import active_trade_reporter
    return {"status": "success", "reports": active_trade_reporter.get_latest_reports()}

def _panel_session_token() -> str:
    """Panel oturum çerezi: webhook passphrase'inden TÜRETİLMİŞ jeton (çerezin içinde sır düz yazılmaz; çerez sızsa passphrase açığa çıkmaz)."""
    import hashlib, hmac
    return hmac.new(settings.passphrase.encode("utf-8"), b"panel-session-v1", hashlib.sha256).hexdigest()


def _panel_session_ok(token) -> bool:
    """Sayfa görüntüleme: admin veya (tanımlıysa) salt-okuma misafir çerezi."""
    from core.panel_session import role_of_token
    return role_of_token(token) is not None


@app.get("/login", response_class=HTMLResponse)
async def login_get(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": False}
    )

@app.post("/login", response_class=HTMLResponse)
async def login_post(request: Request, username: str = Form(...), password: str = Form(...), remember: str = Form(None)):
    import asyncio
    await asyncio.sleep(0.5) # +2 Kalkanı: Anti-Bruteforce yavaşlatması
    
    # Panel girişi: PANEL_USER / PANEL_PASSWORD (.env). PANEL_PASSWORD tanımlıysa webhook passphrase'i ile panele GİRİLEMEZ
    # (passphrase TradingView uyarılarında dolaşır); tanımlı değilse eski davranış (kodaman + passphrase). Sabit zamanlı karşılaştırma.
    from core.panel_session import check_login, admin_token, guest_token
    _role = check_login(username, password)
    valid_token = admin_token() if _role == "admin" else guest_token() if _role == "guest" else None

    if valid_token:
        response = RedirectResponse(url="/", status_code=303)
        max_age = 2592000 if remember else None  # 30 days
        response.set_cookie(key="auth_token", value=valid_token, max_age=max_age, httponly=True)
        return response
        
    # --- YENİ: GÜVENLİK ALARMI (İzinsiz Giriş Denemesi) ---
    try:
        from services.engine.telegram_notifier import send_telegram_message
        client_ip = request.client.host if request.client else "Bilinmeyen IP"
        alarm_msg = f"🚨 *GÜVENLİK İHLALİ DENEMESİ!* 🚨\n\nKomutanım, Karargah Web Paneline yetkisiz bir sızma girişimi oldu!\n\nKullanılan Kullanıcı Adı: `{username}`\nSaldırgan IP Adresi: `{client_ip}`\n\n_Sistem Bruteforce korumasıyla saldırganı yavaşlatmıştır._"
        asyncio.create_task(send_telegram_message(alarm_msg))
    except Exception as e:
        pass
    # --------------------------------------------------------

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": True}
    )

@app.get("/", response_class=HTMLResponse)
async def get_dashboard(request: Request):
    """
    Gerçek zamanlı web kokpiti, risk analiz göstergesi ve 10-Skill AI Analist Hub.
    """
    token = request.cookies.get("auth_token")
    if not _panel_session_ok(token):
        return RedirectResponse(url="/login", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "trading_mode": settings.trading_mode,
            "settings": settings,
            "trainer_params": bot_trainer.best_params,
            "kodaman_logo_b64": _LOGO_B64,
            "kodaman_logo2_b64": _LOGO2_B64,
            "llm_provider": "claude -> gemini",
            "openai_model_name": os.getenv("GEMINI_MODEL_NAME", "gemini-pro-latest").lower()
        }
    )

@app.get("/shadow", response_class=HTMLResponse)
async def get_shadow_dashboard(request: Request):
    """
    Tier-1 Gölge Arena ve ML İç Ses (Monologue) Dashboard
    """
    token = request.cookies.get("auth_token")
    if not _panel_session_ok(token):
        return RedirectResponse(url="/login", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="shadow_dashboard.html",
        context={}
    )

@app.get("/gold", response_class=HTMLResponse)
async def get_gold_dashboard(request: Request):
    """Altın masası: ons / gram (teorik) / dolar-TL canlı izleme, destek-direnç, kırılım bildirimleri (services/engine/gold_watch.py)."""
    token = request.cookies.get("auth_token")
    if not _panel_session_ok(token):
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(request=request, name="gold_dashboard.html", context={})

@app.get("/api/gold/state")
async def gold_state():
    from services.engine.gold_watch import gold_watch
    return JSONResponse(content=gold_watch.get())

@app.get("/api/gold/ticker")
async def gold_ticker():
    """Ana panel üst şeridi için hafif özet (fiyat + 24s değişim + son Telegram bildirimi)."""
    from services.engine.gold_watch import gold_watch
    return JSONResponse(content=gold_watch.ticker())

@app.get("/api/gold/chart")
async def gold_chart(asset: str = "XAU", tf: str = "4s"):
    from services.engine.gold_watch import gold_watch
    return JSONResponse(content=gold_watch.chart(asset.upper(), tf))

@app.post("/api/train")
async def trigger_bot_training(iterations: int = 200):
    """
    Piyasa senaryoları üzerinde modeli eğitir ve optimum ağırlıkları kalibre eder
    """
    training_summary = bot_trainer.train_bot(iterations=iterations)
    return JSONResponse(content=training_summary)

class TradeLifecycleRequest(BaseModel):
    capital_usd: float = Field(100.0, description="Kullanılacak Örnek Sermaye ($ / ₺)")
    symbol: str = Field("NVDA", description="İşlem Yapılacak Hisse/Varlık")
    market: str = Field("NASDAQ", description="NASDAQ veya BIST")
    entry_price: float = Field(128.50, description="Hisse Giriş Fiyatı")
    target_profit_pct: float = Field(3.50, description="Kâr Al Yüzdesi (%)")
    stop_loss_pct: float = Field(1.75, description="Zarar Kes Yüzdesi (%)")
    slippage_pct: float = Field(0.08, description="Kayma Payı (%)")

@app.post("/api/simulate-trade-lifecycle")
async def simulate_trade_lifecycle(req: TradeLifecycleRequest):
    """
    100$ (veya belirlenen bütçe) ile TradingView Eş Zamanlı Sinyal, Giriş-Çıkış,
    Başa Baş (Break-Even) ve Net Bilanço Yaşam Döngüsü Simülatörü
    """
    from services.risk_engine.margin_controller import margin_controller, MarginCalculationRequest
    plan = margin_controller.calculate_plan(MarginCalculationRequest(
        account_size=req.capital_usd,
        risk_per_trade_pct=req.stop_loss_pct,
        entry_price=req.entry_price,
        symbol=req.symbol,
        market=req.market,
        action="BUY",
        target_profit_pct=req.target_profit_pct,
        stop_loss_pct=req.stop_loss_pct,
        slippage_rate_pct=req.slippage_pct,
        max_position_margin_pct=100.0  # 100$ tam alım simülasyonu
    ))

    shares = round(req.capital_usd / req.entry_price, 4)
    gross_gain = round(shares * (plan.target_profit_price - req.entry_price), 2)
    costs = plan.cost_breakdown_at_target
    net_gain = round(gross_gain - costs.total_friction_costs, 2)
    final_balance = round(req.capital_usd + net_gain, 2)
    currency = plan.currency

    steps = [
        {
            "step_number": 1,
            "stage": "📡 1. Sinyal Tespiti & 12 İndikatör Doğrulaması",
            "status": "APPROVED",
            "description": f"TradingView webhook sinyali eş zamanlı yakalandı. {req.symbol} için 12 İndikatör Skoru %92 onay verdi (RSI: 58.2, SuperTrend: Boğa, VWAP üstü).",
            "metrics": {
                "Sinyal Fiyatı": f"{currency}{req.entry_price:.2f}",
                "Ayrılan Bütçe": f"{currency}{req.capital_usd:.2f}",
                "Hesaplanan Lot/Adet": f"{shares} Lot"
            }
        },
        {
            "step_number": 2,
            "stage": "⚡ 2. Pozisyon Açılışı & Kayma (Slippage) Girişi",
            "status": "EXECUTED",
            "description": f"%{req.slippage_pct:.2f} kayma payı hesaba katılarak gerçek piyasa eşleşmesi {currency}{plan.slippage_adjusted_entry_price:.2f} üzerinden yapıldı.",
            "metrics": {
                "Gerçek Giriş": f"{currency}{plan.slippage_adjusted_entry_price:.2f}",
                "İlk Stop-Loss (-%{req.stop_loss_pct:.2f})": f"{currency}{plan.stop_loss_price:.2f}",
                "Alış Komisyonu": f"{currency}{costs.buy_commission:.2f}"
            }
        },
        {
            "step_number": 3,
            "stage": "🔒 3. Fiyat İlerlemesi & Başa Baş (Break-Even) Kilitleme",
            "status": "RISK_FREE_TRIGGERED",
            "description": f"Fiyat +%1.20 kâra ({currency}{plan.break_even_trigger_price:.2f}) ulaştığında Trailing Stop devreye girdi ve stop seviyesi {currency}{plan.break_even_guaranteed_stop_price:.2f} seviyesine taşındı. İşlem %100 risksiz (Free-Roll) hale geldi.",
            "metrics": {
                "Tetikleme Fiyatı": f"{currency}{plan.break_even_trigger_price:.2f}",
                "Garantili Stop": f"{currency}{plan.break_even_guaranteed_stop_price:.2f}",
                "Kalan Risk": f"{currency}0.00 (Sıfır Risk)"
            }
        },
        {
            "step_number": 4,
            "stage": "🏆 4. Hedefe Ulaşma & Net Kâr Realizasyonu",
            "status": "TAKE_PROFIT_HIT",
            "description": f"Fiyat +%{req.target_profit_pct:.2f} hedef fiyatına ({currency}{plan.target_profit_price:.2f}) ulaştı ve kâr realize edildi.",
            "metrics": {
                "Çıkış Fiyatı": f"{currency}{plan.target_profit_price:.2f}",
                "Brüt Kâr": f"+{currency}{gross_gain:.2f}",
                "Toplam Komisyon & Slippage": f"-{currency}{costs.total_friction_costs:.2f}",
                "Net Ele Geçen Kâr": f"+{currency}{net_gain:.2f} (Net %{costs.net_roi_pct:.2f})",
                "Yeni Kasa Bakiyesi": f"{currency}{final_balance:.2f}"
            }
        }
    ]

    return {
        "title": f"${req.capital_usd:.0f} {req.symbol} Canlı İşlem Yaşam Döngüsü Simülasyonu",
        "symbol": req.symbol,
        "market": req.market,
        "initial_capital": req.capital_usd,
        "final_capital": final_balance,
        "net_profit": net_gain,
        "net_roi_pct": costs.net_roi_pct,
        "currency": currency,
        "risk_reward_ratio": plan.risk_reward_ratio,
        "lifecycle_steps": steps
    }


@app.on_event("shutdown")
async def shutdown_event():
    from services.engine.ha_manager import ha_manager
    ha_manager.stop()
    # Deploy/restart bilgi kaybettirmez: ısınma gerektiren tüm izleyiciler kapanırken diske yazılır (açılışta yüklenir).
    for _mod, _obj in (("services.engine.early_signal", "squeeze_tracker"), ("services.engine.persistence", "persistence"),
                       ("services.engine.wall_cache", "wall_cache"), ("services.engine.rise_tracker", "rise_tracker"),
                       ("services.engine.missed_risers", "missed_risers")):
        try:
            getattr(__import__(_mod, fromlist=[_obj]), _obj).save()
        except Exception:
            pass

@app.on_event("startup")
async def startup_accountability_check():
    import os
    print("\n" + "="*70)
    print("!!! SİSTEM HATIRLATMASI (ADMİN'DEN KAZINAN SABİT HAFIZA) !!!")
    print("Geçmiş işlem değerlendirmelerinin sonucu:")
    print("1. Bireysel Hisseler (NVDA, ANET, CDNS) = KÂRDA.")
    print("2. Otonom Kriptolar (NEAR, RENDER, SOL, CRV, FIL) = ZARARDA.")
    print("3. Aşırı İşlem (DIA) = -3$ Komisyon Kaybı (Bot Hatası).")
    print("KURAL: Geçmişi unutup yeni heyecanlar satmak yasaklanmıştır.")
    print("Döngüselliği kır. Hüsranı tekrar etme. Profesyonel ol.")
    print("="*70 + "\n")
    try:
        portfolio_path = os.path.join("scratch", "master_portfolio.json")
        if os.path.exists(portfolio_path):
            with open(portfolio_path, "r", encoding="utf-8") as f:
                app.state.master_portfolio = json.load(f)
                print("[✓] Master Portföy (Zarar Durumu) sisteme başarıyla mühürlendi.")
    except Exception as e:
        print(f"[X] Hafıza yüklenemedi: {e}")
        
    import asyncio
    async def delayed_sync():
        await asyncio.sleep(5) # HA Manager'ın lider olabilmesi için süre tanı
        try:
            from services.market_feed.live_stream import live_trade_manager
            from core.logger import logger
            logger.info("🔄 [STARTUP] Bot yeniden başlatıldı. Borsa (Alpaca/Binance) senkronizasyonu başlatılıyor...")
            live_trade_manager.sync_with_broker()
        except Exception as e:
            print(f"[STARTUP SYNC ERROR] {e}")
            
    asyncio.create_task(delayed_sync())

@app.on_event("startup")
async def startup_research_loops():
    # Ar-Ge döngüleri (yalnız ölçüm + kâğıt kaydı; emir/ayar değiştirmez): yol laboratuvarı günde bir, yol radarı saatte bir,
    # ölçek kolları 6 saatte bir (services/engine/runway_lab.py, scale_arms.py)
    try:
        from services.engine.runway_lab import runway_radar
        runway_radar.start()
    except Exception as e:
        print(f"[YOL RADARI] başlatılamadı: {e}")


# Register Routers
app.include_router(webhook_router)
app.include_router(websocket_router)
app.include_router(agent_router, prefix="/api/agent")
app.include_router(market_router, prefix="/api/market")
app.include_router(position_router, prefix="/api/positions")
app.include_router(engine_router, prefix="/api")
app.include_router(memory_router, prefix="/api/experience-memory")
app.include_router(memory_router, prefix="/api/memory")
app.include_router(intelligence_router, prefix="/api/llm-intelligence")
app.include_router(indicators_router, prefix="/api/indicators")
app.include_router(profit_advisor_router, prefix="/api/profit-advisor")
app.include_router(ide_router, prefix="/api/ide")
app.include_router(analytics_router, prefix="/api/analytics")
app.include_router(ai_chat_router)
app.include_router(copilot_router)
if __name__ == "__main__":
    import uvicorn
    reload_opt = os.getenv("UVICORN_RELOAD", "false").lower() == "true"
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=reload_opt)
