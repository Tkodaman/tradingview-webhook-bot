"""
Otonom TradingView Canli Strateji ve Tetikleyici Motoru
Ders Cikarimli Olasilik Odakli Kendini Kalibre Eden Islem Algoritmasi (Self-Learning Execution Engine)
"""


import time
import asyncio
from typing import Dict, Any, List
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.market_feed.live_stream import live_trade_manager
from services.engine.experience_memory_engine import experience_memory_engine
from services.engine.trade_journal_learning import trade_journal_engine
from services.ai_agent.system_prompt import RISK_PARAMS
from schemas.webhook import WebhookSignal
from services.order_router import process_order
from services.engine.ha_manager import ha_manager
from services.engine.mtf_evidence import paper_lane_active
from services.risk_engine.market_hours import market_hours_validator
from core.config import settings
from core.logger import logger
from services.intelligence.llm_market_intelligence import LLMMarketIntelligenceEngine
# === YENI MODULLER (7 Kritik Yukseltme) ===
from services.intelligence.fear_greed_index import fear_greed_client
from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker
from services.risk_engine.correlation_filter import correlation_filter
from services.intelligence.market_regime_detector import market_regime_detector
from services.risk_engine.dynamic_sl_tp import calculate_atr_based_tp_sl
from services.trainer.ml_signal_predictor import ml_predictor
from services.risk_engine.fakeout_guard import fakeout_guard
from services.engine.market_regime_engine import regime_engine
from services.engine.bot_thought_stream import bot_thought_stream
from services.engine import admin_narrator as _narr
from services.engine.macro_fundamental_engine import macro_fundamental_engine
from services.engine.kelly_criterion import kelly_engine
from services.intelligence.yuce_divan_oracle import yuce_divan
from services.intelligence.active_trade_reporter import active_trade_reporter
# Global instances
llm_intelligence = LLMMarketIntelligenceEngine()
from services.intelligence.quant_alpha_engine import QuantAlphaEngine
quant_alpha = QuantAlphaEngine()

VIRTUAL_COST_PCT = 0.4          # sanal kayıt karnesi gidiş-dönüş maliyet varsayımı (scale_arms ile aynı)

class TradingViewAutoStrategyRunner:
    def __init__(self):
        self.is_running: bool = True
        self.scan_interval_seconds: float = 3.0
        self.min_score_required: int = 3  # HUNTER MODE: Eşik 6→3 (avcı modu)
        self.last_evaluated_signals: Dict[str, float] = {}
        self._loop_task: Any = None
        self.SYMBOL_COOLDOWN_SECONDS: float = 120.0  # 300s→120s (daha sık tarar)
        self._closed_trades_since_last_advisor: int = 0
        self._profit_advisor_interval: int = 10
        self.incubation_pool: Dict[str, Dict[str, Any]] = {}
        self._load_virtual_trades()

    def _load_virtual_trades(self):
        import os, json
        self.v_path = "data/virtual_paper_trades.json"
        if os.path.exists(self.v_path):
            try:
                with open(self.v_path, 'r', encoding='utf-8') as f:
                    self.virtual_paper_trades = json.load(f)
            except:
                self.virtual_paper_trades = {}
        else:
            self.virtual_paper_trades = {}

    def _vtally_add(self, net_pct: float) -> None:
        """Sanal kayıt karnesi: kazanç/kayıp/zaman aşımı hepsi (yalnız kazananlar anlatılıp kaybedenler gizlenmesin). Dosya: data/virtual_tally.json."""
        import json, os
        path = "data/virtual_tally.json"
        try:
            xs = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else []
        except Exception:
            xs = []
        xs = (list(xs) + [round(float(net_pct), 3)])[-300:]
        try:
            os.makedirs("data", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(xs, f)
        except Exception:
            pass

    def _vtally_text(self) -> str:
        import json, os
        try:
            xs = json.load(open("data/virtual_tally.json", encoding="utf-8")) if os.path.exists("data/virtual_tally.json") else []
        except Exception:
            xs = []
        if not xs:
            return "Sanal karne: henüz kayıt yok."
        return f"Sanal karne: {len(xs)} kayıt, net>0 %{100.0 * sum(1 for x in xs if x > 0) / len(xs):.0f}, ort. net %{sum(xs) / len(xs):+.2f}."

    def _save_virtual_trades(self):
        import json, os
        os.makedirs("data", exist_ok=True)
        try:
            with open(self.v_path, 'w', encoding='utf-8') as f:
                json.dump(self.virtual_paper_trades, f, indent=4)
        except Exception as e:
            pass

    def _run_scenario_playbook(self) -> None:
        """🎭 SENARYO OYUN KİTABI: ham rejim + konsensüs -> onaylı senaryo (defansa anında, atağa onaylı). Girişler kapalıyken de
        çalışır (çöküşte kâr kilidi gibi savunma hamleleri giriş yasaklarından bağımsızdır). Hata akışı durdurmaz."""
        try:
            from services.engine.scenario_playbook import scenario_playbook, SCENARIOS, profit_locks
            if time.time() - regime_engine._last_update > 60:
                regime_engine.compute_regime(live_trade_manager.market_prices)
            raw = {str(k).upper(): v for k, v in (regime_engine.current_regimes or {}).items()}
            try:
                from services.engine import regime_consensus as _rc
                stances = {}
                for mk, d in (_rc.current().get("by_market") or {}).items():
                    d = d or {}
                    if d.get("darwin_stale") and "darwin" in (d.get("sources") or {}):
                        # 3 saatten eski Darwin kararı 'çelişkide bekle' kuralını sonsuza dek tetiklemesin (donukluk): onsuz yeniden karar
                        src = {k: v for k, v in (d.get("sources") or {}).items() if k != "darwin"}
                        d = _rc.decide(src)
                    stances[mk] = d.get("stance")
            except Exception:
                stances = {}
            for ch in scenario_playbook.update(raw, stances):
                logger.warning(f"🎭 [SENARYO] {ch['market']}: {ch['from']} -> {ch['to']} | {ch['why']}")
                bot_thought_stream.add_throttled(
                    f"🎭 SENARYO: {ch['to']}", ch["market"],
                    f"Admin, {ch['market']} oyun planını {ch['from']} -> <b>{ch['to']}</b> olarak değiştirdim. Neden: {ch['why']}. Doktrin: {ch['doctrine']}",
                    "WARNING" if SCENARIOS[ch["to"]]["rank"] < SCENARIOS[ch["from"]]["rank"] else "SUCCESS", cooldown_sec=60)
            # DEFANS: kârdaki pozisyonların stop'u maliyet+pay seviyesine yükseltilir (yalnız yükseltir; satış emri vermez)
            for mk in ("CRYPTO", "NASDAQ", "BIST"):
                if not scenario_playbook.get(mk).get("protect_profits"):
                    continue
                cost = float(settings.crypto_round_trip_cost_pct if mk == "CRYPTO" else settings.stock_round_trip_cost_pct)
                locks = profit_locks(list(live_trade_manager.positions.values()), mk, cost)
                for pos, new_sl in locks:
                    old_sl = pos.stop_loss_price
                    pos.stop_loss_price = new_sl
                    pos.trailing_stop_activated = True
                    logger.warning(f"🛡️ [SENARYO KÂR KİLİDİ] {pos.symbol} ({scenario_playbook.scenario(mk)}): %{pos.unrealized_pnl_pct:.2f} kârda; SL {old_sl} -> {new_sl}")
                    bot_thought_stream.add_throttled(
                        "🛡️ Kâr Kilidi", pos.symbol,
                        f"Admin, piyasa {scenario_playbook.scenario(mk)} senaryosunda (savunma). <b>{pos.symbol}</b> %{pos.unrealized_pnl_pct:.2f} kârdaydı; "
                        f"stop'u {old_sl} -> <b>{new_sl}</b> seviyesine (giriş + maliyet) taşıdım. Kötü senaryoda bile bu işlem zararla kapanmaz; "
                        f"yükseliş sürerse iz sürücü kârı büyütmeye devam eder.", "SUCCESS", cooldown_sec=600)
                    try:
                        from services.market_feed.live_stream import _sim_crypto
                        if not _sim_crypto(pos):
                            from services.broker.factory import get_broker
                            get_broker("BINANCE" if pos.market == "CRYPTO" else "ALPACA").update_bracket_orders(
                                pos.symbol, take_profit_price=pos.target_profit_price, stop_loss_price=pos.stop_loss_price)
                    except Exception as _be:
                        logger.debug(f"[SENARYO KÂR KİLİDİ] {pos.symbol} borsa stop güncellemesi: {_be}")
                if locks:
                    live_trade_manager.save_state()
        except Exception as e:
            logger.warning(f"[SENARYO] oyun kitabı güncellenemedi: {e}")

    async def start_continuous_background_loop(self):
        """
        Hunter Mode v3 — Analiz Felci Kırıldı.
        Hard Block'lar → Puan Cezasına Dönüştürüldü.
        """
        logger.info("[AUTO-RUNNER v3 HUNTER] Avcı Modu Başlatıldı — Analiz Felci Kırıldı.")
        while True:
            try:
                # Düşünce Akışı (Thought Stream) ve Sanal Puanlama için DAİMA çalışır.
                # (Gerçek al-sat koruması evaluate_live_market_and_trigger içindedir)
                await asyncio.to_thread(live_trade_manager.get_live_prices)
                await self.evaluate_live_market_and_trigger()
            except Exception as e:
                import traceback
                logger.error(f"[AUTO-RUNNER ERROR] {e}\n{traceback.format_exc()}")
            await asyncio.sleep(self.scan_interval_seconds)

    async def evaluate_live_market_and_trigger(self) -> List[Dict[str, Any]]:
        """
        Hunter Mode v3: Hard Block'lar kaldırıldı, puan cezasına dönüştürüldü.
        Sadece 3 gerçek HARD STOP: (1) Toxic Asset, (2) Piyasa kapalı, (3) Fiyat=0
        """

        # is_running False bile olsa (otonom al-sat kapalı olsa bile) piyasayı izlemeye devam et!
        # Çünkü kullanıcı botun düşünce akışını ve neyi fırsat gördüğünü bilmek istiyor.
            
        # === DİNAMİK STATE INJECTION (Hot-Reload) ===
        # Gece Bekçisi'nin (Walk-Forward Calibrator) öğrendiği güncel kuralları anlık yükler.
        import json, os
        thresholds_path = "data/dynamic_thresholds.json"
        dyn_params = {}
        if os.path.exists(thresholds_path):
            try:
                with open(thresholds_path, "r", encoding="utf-8") as f:
                    dyn_params = json.load(f)
                self.min_score_required = dyn_params.get("min_score_threshold", self.min_score_required)
            except Exception:
                pass

        self._run_scenario_playbook()

        paused, pause_reason = consecutive_loss_breaker.is_trading_paused()
        if paused:
            logger.warning(f"[LOSS BREAKER] Tum alimlar durakladi: {pause_reason}")
            return []

        # 🛑 Makro Karartma Kalkanı (Macro Blackout Freeze)
        blackout_active, blackout_reason = macro_fundamental_engine.is_blackout_window_active()
        if blackout_active:
            logger.warning(f"🛑 [BLACKOUT] İşlem Alımları DONDURULDU: {blackout_reason}")
            bot_thought_stream.add_throttled(
                "🔥 MAKRO KARARTMA KİLİDİ", "GLOBAL", 
                f"Admin, FED toplantısı veya kritik makroekonomik veri açıklaması var. Piyasa yapıcıların manipülasyonundan (Whipsaw) korunmak için tüm alımları geçici olarak durdurdum. Sadece açık pozisyonların TP/SL süreçlerini yönetiyorum. Neden: {blackout_reason}", 
                "WARNING", cooldown_sec=600
            )
            return []

        now_ts = time.time()
        self.last_evaluated_signals = {
            k: v for k, v in self.last_evaluated_signals.items()
            if now_ts - v < self.SYMBOL_COOLDOWN_SECONDS
        }

        # === PİYASA VİTESİ (AUTO FEAR & GREED SHIFTER) ===
        import asyncio
        from core.config import settings
        fg_assessment = await asyncio.to_thread(fear_greed_client.get_assessment)
        fg_score = fg_assessment.score
        
        old_mode = settings.current_risk_mode
        if fg_score >= 80: # Çöküş öncesi tepedeki coşku
            settings.current_risk_mode = "TIGHT"
            if old_mode != "TIGHT": logger.warning(f"🚨 [AUTO SHIFTER] Piyasa Aşırı Açgözlü (F&G: {fg_score}). Vites 'TIGHT' (Sıkı Koruma) moduna küçültüldü!")
        elif fg_score <= 25: # Kan banyosu, dip fırsatları
            settings.current_risk_mode = "AGGRESSIVE"
            if old_mode != "AGGRESSIVE": logger.info(f"🟢 [AUTO SHIFTER] Piyasa Aşırı Korku İçinde (F&G: {fg_score}). Fırsat zamanı! Vites 'AGGRESSIVE' (Saldırgan) moduna yükseltildi!")
        else:
            settings.current_risk_mode = "NORMAL"
        
        fg_lot_penalty = 0.5 if fg_score >= 80 else 1.0

        market_data_raw_unfiltered = await asyncio.to_thread(tradingview_live_client.fetch_live_market_data)
        
        # === OTC & JUNK STOCK FILTER + HUNTER MODE (Kullanıcı Koruması) ===
        # TradingView'dan gelen anlamsız (Alpaca'da olmayan) OTC hisselerini engeller.
        from services.data_ingestion.asset_universe_manager import asset_universe_manager
        valid_symbols = set(
            [s.split(":")[-1] for s in asset_universe_manager.master_crypto_universe] +
            [s.split(":")[-1] for s in asset_universe_manager.master_nasdaq_universe] +
            [s.split(":")[-1] for s in asset_universe_manager.master_bist_universe]
        )
        
        # 🦅 [AVCI MODU (HUNTER MODE) ENTEGRASYONU]
        import os, json
        hunter_targets = []
        hunter_path = "data/hunter_targets.json"
        if os.path.exists(hunter_path):
            try:
                with open(hunter_path, "r", encoding="utf-8") as f:
                    hunter_data = json.load(f)
                hunter_targets = [t.strip().upper() for t in hunter_data.get("targets", []) if t.strip() and t.strip().upper() != "GENEL"]
            except Exception as e:
                pass
        
        market_data_raw = {}
        for sym, data in market_data_raw_unfiltered.items():
            clean_sym = sym.replace("USDT", "USD").split(":")[-1] if "USDT" in sym else sym
            
            # Eğer Avcı modu aktifse ve hedef listede değilse, ACIMASIZCA ES GEÇ (Sadece Avlara odaklan)!
            if hunter_targets and not any(ht in sym.upper() for ht in hunter_targets):
                # =======================================================
                # 🚨 ANOMALY-SWEEP (PROAKTİF RADAR VE FIRSAT BİLDİRİMİ)
                # =======================================================
                vol_ratio = float(data.get("volume_ratio", 0) or 0)
                change_pct = float(data.get("change_pct", 0) or 0)
                cmf = float(data.get("cmf", 0) or 0)
                
                # Anomali Şartı: Hacim aşırı patlamış (>4.0x) ve para girişi var (CMF > 0.1) ve yükselişte (>%1.5)
                if vol_ratio > 4.0 and cmf > 0.1 and change_pct > 1.5:
                    if not hasattr(self, "anomaly_cooldowns"):
                        self.anomaly_cooldowns = {}
                    
                    now_ts = int(time.time())
                    last_alert_ts = self.anomaly_cooldowns.get(sym, 0)
                    if (now_ts - last_alert_ts) > 3600: # 1 Saat Cooldown (Kullanıcıyı darlamasın)
                        self.anomaly_cooldowns[sym] = now_ts
                        bot_thought_stream.add_throttled("⚡ ANOMALİ (Proaktif)", sym, f"[{sym}] Hunter listesinde yok ama devasa bir para girişi (Hacim: {vol_ratio}x, CMF: {cmf}) tespit ettim. Komutana iletildi.", "WARNING", cooldown_sec=3600)
                        
                        tg_token = os.getenv("TELEGRAM_BOT_TOKEN")
                        tg_chat = os.getenv("TELEGRAM_CHAT_ID")
                        if tg_token and tg_chat:
                            msg_text = f"⚠️ *RADAR ANOMALİSİ (PROAKTİF SWEEP)*\n\nKomutanım, *{sym}* tahtasında olağanüstü bir hareket tespit ettim.\n\n📊 *Hacim:* {vol_ratio}x\n💸 *Para Girişi (CMF):* {cmf}\n📈 *Değişim:* %{change_pct}\n\nBu varlık Hunter (Avcı) listenizde yok. Ancak otonom motor girmeyi şiddetle tavsiye ediyor. Radara almak için 'Avcı moduna geç, {sym} tara' yazabilirsiniz."
                            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
                            payload = {"chat_id": tg_chat, "text": msg_text, "parse_mode": "Markdown"}
                            try:
                                import requests, asyncio
                                asyncio.create_task(asyncio.to_thread(requests.post, url, json=payload, timeout=3))
                            except Exception as e:
                                logger.error(f"Anomaly Telegram Send Error: {e}")
                
                continue
                
            # Kripto son eklerini ve BIST/NASDAQ kontrolünü esnek yap
            if any(valid in sym for valid in valid_symbols) or "USD" in sym:
                market_data_raw[sym] = data
            else:
                # Eger hicbir listede yoksa yoksay.
                pass

        executed_triggers = []

        # === 1. HAFIZA HAVUZU (Rolling History Buffer) ===
        if not hasattr(self, "_mtf_trend_memory"):
            self._mtf_trend_memory = {}
            
        current_ts = int(time.time())
        
        for sym, d in market_data_raw.items():
            if sym not in self._mtf_trend_memory:
                self._mtf_trend_memory[sym] = []
            
            self._mtf_trend_memory[sym].append({
                "ts": current_ts,
                "rsi": float(d.get("rsi", 0.0) or 0.0),
                "vol": float(d.get("volume_ratio", 0.0) or 0.0),
                "chg": float(d.get("change_pct", 0.0) or 0.0)
            })
            
            # Hafızadaki 2 saatten (7200sn) eski verileri temizle
            self._mtf_trend_memory[sym] = [x for x in self._mtf_trend_memory[sym] if current_ts - x["ts"] <= 7200]

        def _get_avg(sym, minutes):
            history = self._mtf_trend_memory.get(sym, [])
            cutoff_ts = current_ts - (minutes * 60)
            valid_items = [x for x in history if x["ts"] >= cutoff_ts]
            if not valid_items:
                return 0.0, 0.0, 0.0
            rsi_avg = sum(x["rsi"] for x in valid_items) / len(valid_items)
            vol_avg = sum(x["vol"] for x in valid_items) / len(valid_items)
            chg_avg = sum(x["chg"] for x in valid_items) / len(valid_items)
            return rsi_avg, vol_avg, chg_avg

        # === 2. ERKEBİŞİM YARIŞI (SNIPER RACE KEY) — MTF YUMUŞATMA ===
        def _rsi_race_key(item):
            sym, d = item
            
            rsi_val  = float(d.get("rsi", 0.0) or 0.0)
            vol_val  = float(d.get("volume_ratio", 0.0) or 0.0)
            chg_val  = float(d.get("change_pct", 0.0) or 0.0)
            
            rsi_15, vol_15, chg_15 = _get_avg(sym, 15)
            rsi_60, vol_60, chg_60 = _get_avg(sym, 60)
            
            def _score_rsi(r): return 10.0 - abs(r - 50.0) * 0.3
                
            # Kripto-Sniper MTF: %40 Anlık Hız, %45 15dk Trend Onayı, %15 60dk Makro Yön
            final_rsi_score = (_score_rsi(rsi_val) * 0.40) + (_score_rsi(rsi_15) * 0.45) + (_score_rsi(rsi_60) * 0.15)
            final_vol_score = (vol_val * 0.40) + (vol_15 * 0.45) + (vol_60 * 0.15)
            final_chg_score = (chg_val * 0.40) + (chg_15 * 0.45) + (chg_60 * 0.15)
            
            # YALANCI KIRILIM CEZASI (Fakeout Penalty)
            penalty = 0.0
            if vol_val > 2.5 and vol_15 < 1.0:
                penalty -= 15.0 # Aniden patlayan balon hacime ağır ceza!
                
            return final_rsi_score + (final_vol_score * 5.0) + (final_chg_score * 1.0) + penalty

        market_data = dict(sorted(market_data_raw.items(), key=_rsi_race_key, reverse=True))

        # Top-5 RSI yarışçısını logla (Sabitlenmiş Avlar)
        top5_race = []
        for s, d in list(market_data.items())[:5]:
            rsi_15, vol_15, _ = _get_avg(s, 15)
            top5_race.append((s, round(float(d.get('rsi', 0) or 0), 1), round(rsi_15, 1), round(float(d.get('volume_ratio', 0) or 0), 2), round(vol_15, 2)))
            
        if top5_race:
            race_str = " | ".join([f"{s}(RSI:{r}/{r15} VOL:{v}x/{v15}x)" for s, r, r15, v, v15 in top5_race])
            logger.info(f"[MTF YARIŞI] Sabitlenmiş Av Fırsatları: {race_str}")

        # === VIRTUAL PAPER TRADES EVALUATION (Ben Demiştim / Özgüven) ===
        completed_virtuals = []
        for v_sym, v_data in list(self.virtual_paper_trades.items()):
            if v_sym in market_data_raw:
                current_price = market_data_raw[v_sym].get("price", 0.0)
                if current_price > 0:
                    entry_price = v_data["entry_price"]
                    profit_pct = ((current_price - entry_price) / entry_price) * 100
                    elapsed_min = int((now_ts - v_data["timestamp"]) / 60)
                    
                    if profit_pct >= 1.5:
                        _net = profit_pct - VIRTUAL_COST_PCT; self._vtally_add(_net)
                        thought = (f"Sanal kayıt (kâğıt, emir değil): {v_sym} {elapsed_min} dk önce '{v_data['block_reason']}' nedeniyle beklemeye alınmıştı; "
                                   f"girişe göre şimdi +%{profit_pct:.2f} (maliyet sonrası ≈ %{_net:+.2f}). {self._vtally_text()} Tek örnek kanıt sayılmaz.")
                        bot_thought_stream.add_throttled("🧠 Otonom Zeka", v_sym, f"[{v_sym}] {thought}", "INFO", cooldown_sec=600)
                        
                        try:
                            experience_memory_engine.record_completed_trade(
                                symbol=v_sym,
                                action="VIRTUAL_BUY",
                                entry_price=entry_price,
                                exit_price=current_price,
                                pnl_pct=profit_pct,
                                market_regime="VIRTUAL_PAPER",
                                indicators=v_data["indicators"],
                                duration_minutes=elapsed_min,
                                exit_reason="VIRTUAL_TARGET_HIT",
                                ai_score_raw=v_data["score"]   # ham otonom skor (üst sınırsız); eskiden x12.5 'güven %' diye yazılıp %600'e çıkıyordu
                            )
                        except Exception as e:
                            logger.error(f"[VIRTUAL PNL RECORD ERROR] {e}")
                        completed_virtuals.append(v_sym)
                        
                    elif profit_pct <= -2.0:
                        _net = profit_pct - VIRTUAL_COST_PCT; self._vtally_add(_net)
                        thought = (f"Sanal kayıt (kâğıt, emir değil): {v_sym} {elapsed_min} dk önce izlemeye alınmıştı; girişe göre -%{abs(profit_pct):.2f} (maliyet sonrası ≈ %{_net:+.2f}). "
                                   f"Bekleme doğru çıktı. {self._vtally_text()}")
                        bot_thought_stream.add_throttled("🧠 Otonom Zeka", v_sym, f"[{v_sym}] {thought}", "WARNING", cooldown_sec=600)
                        
                        try:
                            experience_memory_engine.record_completed_trade(
                                symbol=v_sym,
                                action="VIRTUAL_BUY",
                                entry_price=entry_price,
                                exit_price=current_price,
                                pnl_pct=profit_pct,
                                market_regime="VIRTUAL_PAPER",
                                indicators=v_data["indicators"],
                                duration_minutes=elapsed_min,
                                exit_reason="VIRTUAL_STOP_HIT",
                                ai_score_raw=v_data["score"]   # ham otonom skor (üst sınırsız); eskiden x12.5 'güven %' diye yazılıp %600'e çıkıyordu
                            )
                        except Exception as e:
                            logger.error(f"[VIRTUAL PNL RECORD ERROR] {e}")
                        completed_virtuals.append(v_sym)
                        
                    elif elapsed_min > 120:
                        self._vtally_add(profit_pct - VIRTUAL_COST_PCT)      # 120 dk içinde hedef/stop yok: son fiyatla kapanmış sayılır (karne yalnız kazananları saymasın)
                        completed_virtuals.append(v_sym)
                        
        for v_sym in completed_virtuals:
            if v_sym in self.virtual_paper_trades:
                del self.virtual_paper_trades[v_sym]
        if completed_virtuals:
            self._save_virtual_trades()

        self._current_best_candidate = {"sym": None, "score": -999, "rsi": 0, "vol": 0, "cmf": 0, "price": 0, "block_reason": ""}
        _blocked_now: Dict[str, str] = {}      # bu turda karantinaya takılanlar: 'hedef' mesajında gösterilmez

        for sym, data in market_data.items():
            # === FIX-2: Duplicate guard — Aynı sembol için cooldown süresi dolmadan geçme ===
            if sym in self.last_evaluated_signals:
                elapsed = now_ts - self.last_evaluated_signals[sym]
                if elapsed < self.SYMBOL_COOLDOWN_SECONDS:
                    logger.debug(f"[DUPLICATE GUARD] {sym} cooldown aktif ({int(self.SYMBOL_COOLDOWN_SECONDS - elapsed)}s kaldi). Atlanıyor.")
                    continue
            # === TOXIC ASSET GUARD (Stablecoins & Pegged Assets) ===
            # PAXG (Gold peg), stablecoins (USDC, USDT, TUSD), and fiat pegs are highly illiquid/low-volatility 
            # and suffer massive spread slippage. Auto-runner MUST ignore them.
            toxic_keywords = ["PAXG", "USDTUSD", "USDC", "TUSD", "BUSD", "DAI", "FDUSD", "XAUT", "EURUSD", "GBPUSD", "HYPER", "DOWN", "UP", "BEAR", "BULL"]
            s_up = sym.upper()
            if any(toxic in s_up for toxic in toxic_keywords):
                logger.debug(f"[TOXIC ASSET GUARD] {sym} is blacklisted (stablecoin/fiat/gold/toxic). Atlanıyor.")
                continue

            # Piyasa calisma saati kontrolu: BIST veya NASDAQ kapali ise kesinlikle alim yapma
            is_open, mkt_msg, _ = market_hours_validator.is_market_open(sym)
            if not is_open:
                continue

            price = data.get("price", 0.0)
            if price <= 0:
                continue

            # Veri tazeliği: 120s (eski 15s aşırı katıydı) — eskiyse skor cezası
            snapshot_ts = data.get("last_updated_ts") or data.get("source_timestamp")
            if not snapshot_ts:
                snapshot_ts = now_ts  # Damga yoksa şimdiki zaman, bloklama yapma
            snapshot_age = now_ts - snapshot_ts
            stale_penalty = -2 if snapshot_age > 120 else 0
            if stale_penalty:
                logger.warning(f"[STALE-SOFT] {sym} veri yaşı {snapshot_age:.0f}s — devam, -2 skor")

            # [SAHTE VERİ YOK] Kritik gösterge ölçülemediyse (istemci artık None gönderir) uydurma varsayılanla
            # (RSI 50, ATR 1.5, hacim 0.5, CMF 0) işlem skorlanmaz: varlık bu turda atlanır.
            _missing_core = [f for f in ("rsi", "volume_ratio", "cmf", "atr_pct") if data.get(f) is None]
            if _missing_core:
                logger.debug(f"[VERİ EKSİK] {sym} atlandı (ölçülemeyen: {','.join(_missing_core)}) — uydurma varsayılan yok.")
                continue

            # Temel göstergeler
            rsi = float(data.get("rsi") or 50.0)
            macd = float(data.get("macd") or 0.0)
            ema_golden = bool(data.get("ema_golden_cross", False))
            supertrend_bullish = bool(data.get("supertrend_bullish", True))
            vwap_bull = bool(data.get("vwap_bullish", False))
            # Decision Arbiter: artık hard block değil, puan sistemini etkiler
            # (async await kaldırıldı — sadece lot çarpanı soft etkisi)

            trend_conflict = (ema_golden != supertrend_bullish)

            # Göstergeler (None→varsayılan, hard block yok)
            vol_ratio   = float(data.get("volume_ratio") or 0.5)
            stoch_k     = float(data.get("stoch_k") or 50.0)
            adx         = float(data.get("adx") or 25.0)
            atr_pct     = float(data.get("atr_pct") or 1.5)
            chg_pct     = float(data.get("change_pct") or 0.0)
            cmf         = float(data.get("cmf") or 0.0)
            rs_score    = float(data.get("rs_score") or 0.0)
            bid_ask_ratio = float(data.get("bid_ask_ratio") or 0.5)
            prev_high_1 = float(data.get("prev_high_1") or 0.0)
            prev_high_2 = float(data.get("prev_high_2") or 0.0)
            candle_open = float(data.get("candle_open") or price)
            candle_high = float(data.get("candle_high") or price)
            candle_low  = float(data.get("candle_low")  or price)

            # HUNTER: AŞIRI-UÇ FOMO'YU ENGELLE — KOMİTE SIKILEŞME KARARI
            # Eski: RSI>90 + chg>10% (çok gevşek, RSI=89+%9.5 bile geçiyordu)
            # Yeni: RSI>85 + chg>7.0% (daha gerçekçi ve erken engelleme)
            if rsi > 85.0 and chg_pct >= 7.0:
                logger.info(f"[FOMO HARD] {sym} RSI={rsi:.0f}+CHG={chg_pct:.1f}% — aşırı FOMO pump, atlanıyor.")
                continue

            # ================================================================
            # 🏙️ KONSEY DİNAMİK FİLTRE KATMANI v1.0 — Sabah Analizi + Tecrübe
            # Kural 1: SPIKE TEİYAT FİLTRESİ (AR/EGLD gözlemi)
            # Kural 2: NEGATİF CMF LOT KÜÇÜLTME (ETH gözlemi)
            # Kural 3: GECE MODU 00–09 TRT — Likidite düşük
            # Kural 4: TEMİZ SETUP ÖDÜLÜ (FLOW/PENDLE gözlemi)
            # Kural 5: SHADOW ARENA ÖN TECT (Spike uyarısı varsa)
            # ================================================================
            import datetime as _dt
            _council_lot_mult   = 1.0
            _council_shadow_first = False
            _council_note       = ""

            # K1: Tek gün spike — CMF teyidi zayıf
            if chg_pct >= 4.5 and cmf < 0.10:
                _council_lot_mult     = 0.50
                _council_shadow_first = True
                _council_note = f"SPIKE_WEAK_CMF(chg={chg_pct:.1f}%,CMF={cmf:.3f})"
                logger.warning(f"⚡ [KONSEY-SPIKE] {sym} +{chg_pct:.1f}% ama CMF={cmf:.3f} — sahte spike riski. Lot %50, shadow önce.")

            # K2: Negatif CMF + yüksek RSI (gizli dağıtım)
            elif cmf < 0.0 and rsi >= 55.0:
                _council_lot_mult = 0.65
                _council_note = f"CMF_DISTRIB(CMF={cmf:.3f},RSI={rsi:.0f})"
                logger.warning(f"💧 [KONSEY-CMF] {sym} CMF={cmf:.3f} negatif + RSI={rsi:.0f} — dağıtım riski. Lot %65.")

            # K3: Gece modu 00:00–09:00 TRT
            _now_tr_h = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=3))).hour
            if 0 <= _now_tr_h < 9:
                _council_lot_mult = min(_council_lot_mult, 0.50)
                from services.risk_engine.session_guards import warn_throttled
                warn_throttled(logger, "GECE MODU", sym, f"🌙 [GECE MODU] {sym} TRT={_now_tr_h:02d}h — düşük likidite. Max lot %50.", every_s=3600, level="info")

            # K4: Temiz setup ödülü — erken birikim (FLOW/PENDLE tipi)
            if 50.0 <= rsi <= 65.0 and cmf >= 0.20:
                _council_lot_mult     = min(1.25, _council_lot_mult + 0.25)
                _council_shadow_first = False
                _council_note += f" CLEAN_SETUP(RSI={rsi:.0f},CMF={cmf:.3f})"
                logger.info(f"✅ [KONSEY-CLEAN] {sym} RSI={rsi:.0f}+CMF={cmf:.3f} — temiz birikim. Lot bonusu +%25.")

            # K5: Shadow arena önce bildir
            if _council_shadow_first:
                logger.info(f"🔬 [KONSEY-SHADOW-ÖNCE] {sym} önce gölge arenada test. ({_council_note})")


            # ============================================================
            # YENİ: MAKRO & TEMEL ANALİZ KALKANI + STOCKCIRCLE CASUSU
            # ============================================================
            fundamental_data = macro_fundamental_engine.evaluate_fundamentals(sym)
            smart_money_data = macro_fundamental_engine.track_smart_money_flow(sym)
            
            # Eğer şirket nakit yakıyorsa ve temel analiz riskliyse:
            if not fundamental_data["can_trade_aggressively"]:
                logger.warning(f"[TEMEL ANALİZ REDDİ] {sym} kasası boş/borçlu. Zarara tahammül yok, pas geçiliyor.")
                continue # Kısır döngü kırıldı: Kötü şirkete ASLA girme.
                
            fundamental_bonus = fundamental_data["score_modifier"]
            smart_money_bonus = smart_money_data["smart_money_modifier"]

            # Dinamik Piyasa Rejimi (Market Regime) Hesaplama
            ema_gc = data.get("ema_golden_cross", False)
            if ema_gc and rsi > 60.0:
                dynamic_regime = "GÜÇLÜ BOĞA (Golden Cross & RSI > 60)"
            elif ema_gc and rsi <= 60.0:
                dynamic_regime = "KADEMELİ BOĞA (Golden Cross & RSI Düşük)"
            elif not ema_gc and rsi < 40.0:
                dynamic_regime = "AŞIRI SATIM DESTEĞİ (Bearish & RSI < 40)"
            else:
                dynamic_regime = "NÖTR YATAY PİYASA"

            # Sembol toksik blok (korunur — 24 saat gerçek zarar koruması)
            sym_paused, sym_pause_reason = consecutive_loss_breaker.is_trading_paused(symbol=sym)
            if sym_paused:
                from services.risk_engine.session_guards import warn_throttled
                warn_throttled(logger, "KARANTİNA-LB", sym, f"🛡️ [TOKSİK KARANTİNA - LOSS BREAKER] {sym} bloklu: {sym_pause_reason}")
                _blocked_now[sym] = "kayıp kesici"
                continue

            # MEMORY SHIELD: 24 Saatlik Toksik Karantina ve Ardışık Zarar Kilidi
            indicators_map = {"rsi": rsi, "volume_ratio": vol_ratio, "atr_pct": atr_pct}
            # 🧪 MUAZZAM KÂĞIT ŞERİDİ (yalnız PAPER + kripto + ölçülmüş & uygulanabilir tetik, rejim çöküş değilse).
            # Darwin duruşu, rejim kapısı ve hafıza karantinası bu şeritte atlanır; giriş GERÇEK BORSAYA değil gölge defterine yazılır.
            from services.engine.darwin_evolution_engine import darwin_evolution_engine as _dw
            _paper_lane = paper_lane_active(settings.trading_mode, market_hours_validator.get_market_type(sym),
                                            data.get("mtf") or {}, getattr(_dw, "_last_known_regime", ""))
            mem_check = experience_memory_engine.evaluate_signal_against_memory(sym, "BUY", indicators_map, dynamic_regime)
            if not _paper_lane and not mem_check.get("is_safe", True):
                mem_reason = mem_check.get("reason", "Hafıza Karantinası")
                from services.risk_engine.session_guards import warn_throttled   # karar aynı; log sembol başına 15 dk'da bir
                warn_throttled(logger, "KARANTİNA-MEM", sym, f"🛡️ [TOKSİK KARANTİNA - MEMORY ENGINE] {sym} alım engellendi: {mem_reason}")
                _blocked_now[sym] = "hafıza karantinası"
                continue

            # (PORTFOLIO CAP KONTROLÜ AŞAĞIYA TAŞINDI - DÜŞÜNCE AKIŞI KESİLMESİN DİYE)
            open_positions_list = [p for p in live_trade_manager.positions.values() if p.status == "OPEN"]

            # KORELASYON KALKANI (Kullanıcı İsteği: Kesin 2 Limit Sınırı)
            corr_ok, corr_reason = correlation_filter.check(sym, open_positions_list)
            corr_lot_mult = 1.0
            if not corr_ok:
                logger.warning(f"[CORRELATION GUARD] {sym} Reddedildi: {corr_reason}. Cüzdan tek yöne yığılamaz!")
                continue # KESİN BLOKLAMA (Sepet/Hedging kuralı)

            # Piyasa rejimi: RANGING'de bile giriş var, lot sadece çok hafif küçülür
            hurst = float(data.get("hurst_exponent") or 0.55)
            keltner_sq = data.get("keltner_squeeze_status", "NEUTRAL")
            regime_result = market_regime_detector.detect(
                adx=adx, atr_pct=atr_pct, hurst_exponent=hurst,
                keltner_squeeze=keltner_sq, rsi=rsi
            )
            regime_lot_multiplier = regime_result.lot_multiplier
            market_regime_detector.last_results[sym] = regime_result
            # RANGING: Analiz Felci Kırıldı — Hard Block yerine lot küçültme (%75) ve akış sağlama
            if regime_result.should_skip_momentum:
                regime_lot_multiplier = min(regime_lot_multiplier, 0.75)
                logger.info(f"ℹ️ [REGIME ADAPTIVE] {sym} RANGING/Konsolidasyon rejiminde. Felç kırıldı, lot %75'e çekilerek fırsat akışı sağlandı.")

            # FAKEOUT GUARD: Yalnızca Kesin Yüksek Güvenli (>=%95) Tuzaklarda Blokla, diğerlerinde yumuşak skor indirimi
            pullback_penalty = 0
            _candle_range = candle_high - candle_low
            _candle_body  = abs(price - candle_open)
            _body_ratio_early = (_candle_body / _candle_range) if _candle_range > 0 else 0.5
            fakeout_res = fakeout_guard.check(
                symbol=sym, price=price, change_pct=chg_pct, vol_ratio=vol_ratio,
                rsi=rsi, cmf=cmf, stoch_k=stoch_k, atr_pct=atr_pct,
                body_ratio=_body_ratio_early, bid_ask_ratio=bid_ask_ratio
            )
            if fakeout_res.is_fakeout:
                if fakeout_res.confidence >= 0.95:
                    logger.info(f"🚫 [FAKEOUT HIGH-RISK] {sym}: {fakeout_res.reason} — Kesin Sahte Kırılım, İşlem İptal.")
                    continue
                else:
                    # Soft fakeout: Hard block yerine skor cezası
                    pullback_penalty -= 2.0
                    logger.info(f"⚠️ [FAKEOUT SOFT] {sym}: {fakeout_res.reason} — -2.0 Puan cezası verildi, akış kesilmedi.")

            # ============================================================
            # MİKRO GERİ ÇEKİLME (PULLBACK) AVCISI - "Tepeden Alma" Koruması
            # ============================================================
            # Eğer fiyat şu an mumun en tepesindeyse (veya çok yakınsa) ve RSI şişmişse:
            if rsi >= 65.0:
                dist_to_high = (candle_high - price) / price * 100
                if dist_to_high < 0.15: # Fiyat mumun en tepesine %0.15'ten daha yakın
                    pullback_penalty -= 2.0
                    logger.info(f"[PULLBACK HUNTER] {sym} RSI={rsi:.1f} ve fiyat tam tepede. Mikro geri çekilme bekleniyor (-2 Skor cezası).")

            # VOL GUARD: 0.5→0.2 (gerçekten sıfır hacim)
            if vol_ratio < 0.20:
                logger.info(f"[VOL HARD] {sym} vol={vol_ratio:.2f} — sıfır hacim, atlanıyor.")
                continue

            # ============================================================
            # 📊 İNDİKATÖR PUANLAMA BLOĞU (15 İndikatör — Sıralı)
            # Filtre Değil: Her indikatör puan EKLER veya hafifçe düşürür.
            # Geçiş eşiği: required_score (mod'a göre 3–8 arası)
            # ============================================================
            score = 0
            
            # ÖNERİ 1: MTF (Multi-Timeframe) Makro Trend Filtresi / Kalkanı
            # Not: Sinyaldeki 200 EMA ile fiyatı kıyaslayıp makro (büyük) trendi buluyoruz
            is_crypto = sym.endswith("USDT") or sym in ["BTC", "ETH", "SOL", "BNB"]
            if is_crypto:
                ema_200 = float(data.get("ema200") or 0.0)
                if ema_200 > 0.0:
                    dist_to_ema200 = ((price - ema_200) / ema_200) * 100.0
                    if dist_to_ema200 < -3.0:
                        score -= 4.0
                        logger.warning(f"📉 [MTF MAKRO TREND] {sym} Ana Trend Çok Kötü (200-EMA'nın %{abs(dist_to_ema200):.1f} altında). Düşen Bıçak Kalkanı -> -4 Puan Cezası")
                    elif dist_to_ema200 > 1.5:
                        score += 3.0
                        logger.info(f"📈 [MTF MAKRO TREND] {sym} Ana Trend Çok Güçlü (200-EMA'nın %{dist_to_ema200:.1f} üstünde). Rüzgar Arkamızda -> +3 Puan Bonusu")


            # === ATR BAZLI DINAMIK TP/SL + REJIM MATRISI ===
            is_crypto = sym.endswith("USDT") or sym in ["BTC", "ETH", "SOL", "BNB"]
            is_mean_reversion_buy = False
            is_arbitrage_buy = False
            atr_absolute = price * (atr_pct / 100.0)

            # Rejim Motorunu guncelle (sadece her 60s'de bir tam hesapla)

            if time.time() - regime_engine._last_update > 60:
                try:
                    regime_engine.compute_regime(live_trade_manager.market_prices)
                except Exception as _re:
                    logger.warning(f"[REGIME ENGINE] Hesaplama hatasi: {_re}")

            # Piyasa tipini al, rejim profilini cek
            _mtype_for_regime = market_hours_validator.get_market_type(sym)
            _regime_profile = regime_engine.get_trade_profile(settings.current_risk_mode, _mtype_for_regime)
            base_tp = _regime_profile["tp_pct"]
            base_sl = _regime_profile["sl_pct"]
            logger.debug(f"[REGIME PROFILE] {sym} {_mtype_for_regime}/{settings.current_risk_mode}/{_regime_profile['regime']} -> TP={base_tp}% SL={base_sl}%")

            # --- Varlık tipine göre ağırlık profili ---
            mkt_type = market_hours_validator.get_market_type(sym)
            weights = {
                "rsi_early":    2 if mkt_type != "CRYPTO" else 1,
                "rsi_mid":      1 if mkt_type != "CRYPTO" else 0,
                "vwap":         2 if mkt_type == "NASDAQ" else 3,  # MTF sonrası VWAP teyidi çok daha değerli (Kripto +3)
                "volume_surge": 3.5 if mkt_type == "CRYPTO" else 1.5, # Hacim teyidinin Kripto çarpanı artırıldı
                "volume_norm":  1.0,
                "adx":          1.5 if mkt_type == "NASDAQ" else 2.5, # MTF sonrası trend onayı çok güvenilir (Kripto +2.5)
            }

            # I1: RSI - ERKEN KIRILIM VE DİPTEN YAKALAMA PRENSİBİ (Late Entry Kalkanı)
            # Kullanıcı isteği: Patlamış varlıklara değil, dipten toparlanan veya patlamaya hazır (RSI 40-55) varlıklara odaklan.
            if 25.0 <= rsi <= 35.0:
                score += 4.0  # Aşırı satım (Dip bölgesi) - Büyük Fırsat (Aşağıdan alma)
                logger.debug(f"[I1 RSI] {sym} RSI={rsi:.1f} dip bölgesi (Aşırı satım) -> +4.0 (Erken keşif)")
            elif 35.0 < rsi <= 50.0:
                score += 3.0 # Erken toparlanma fazı
                logger.debug(f"[I1 RSI] {sym} RSI={rsi:.1f} dipten dönüş / potansiyel patlama -> +3.0")
            elif 50.0 < rsi <= 60.0:
                score += 1.5
                logger.debug(f"[I1 RSI] {sym} RSI={rsi:.1f} erken kırılım bandı -> +1.5")
            elif 60.0 < rsi < 68.0:
                score -= 1.0 # Artık trend olgunlaştı, iğne riski
                logger.debug(f"[I1 RSI] {sym} RSI={rsi:.1f} olgun trend (iğne yeme riski başlıyor) -> -1.0")
            elif rsi >= 68.0:
                # Kesin şişkinlik ve iğne yeme ihtimali çok yüksek
                if adx >= 35.0 and vol_ratio >= 2.0 and chg_pct < 2.0:
                    score += 1.0
                    logger.info(f"🔥 [I1 RSI MOMENTUM] {sym} RSI={rsi:.1f} ama CHG henüz düşük, Hacim coşmuş! Kırılım -> +1.0")
                else:
                    score -= 6.0
                    logger.warning(f"[I1 RSI - ÖNDEN DÜŞÜN KALKANI] {sym} RSI={rsi:.1f} YORGUN/ŞİŞKİN! Tepeden girme riski -> -6.0")

            # ----------------------------------------------------------
            # İ2 — MACD (Moving Average Convergence/Divergence)
            #       Histogram pozitif veya sıfır = momentum yönü doğru (+1)
            # ----------------------------------------------------------
            if macd >= 0.0:
                score += 1
                logger.debug(f"[İ2 MACD] {sym} MACD={macd:.4f} pozitif → +1")

            # ----------------------------------------------------------
            # İ3 — EMA Golden Cross (20 > 50 > 200)
            #       Üç EMA sıralı → güçlü trend teyidi (+2)
            # ----------------------------------------------------------
            if ema_golden:
                score += 2
                logger.debug(f"[İ3 EMA] {sym} Golden Cross aktif → +2")

            # ----------------------------------------------------------
            # İ4 — VWAP (Volume Weighted Average Price)
            #       Fiyat VWAP üstünde = kurumsal alım bölgesi (+2 NASDAQ / +1 diğer)
            # ----------------------------------------------------------
            if vwap_bull:
                score += weights["vwap"]
                logger.debug(f"[İ4 VWAP] {sym} VWAP üstü → +{weights['vwap']}")

            # I5: Hacim Orani
            # HATA 3 (Hacimsiz Yukselis) ve HATA 1 (Erken Stop) icin:
            # Dusuk hacimde yukselen pozisyona girilmesi -> SL kesiyor
            if vol_ratio >= 1.5:
                score += weights["volume_surge"]
                logger.debug(f"[I5 VOL] {sym} Hacim patlamasi vol={vol_ratio:.2f} -> +{weights['volume_surge']}")
            elif vol_ratio >= 0.80:
                score += weights["volume_norm"]
                logger.debug(f"[I5 VOL] {sym} Normal hacim vol={vol_ratio:.2f} -> +{weights['volume_norm']}")
            elif 0.30 <= vol_ratio < 0.80 and cmf > 0.0:
                # +++ DUZELTME: Sessiz birikim (balina gizli alim) - hacim dusuk ama CMF pozitif
                score += 0.5
                logger.debug(f"[I5 VOL] {sym} Sessiz birikim (vol={vol_ratio:.2f} CMF={cmf:.3f}) -> +0.5")
            elif vol_ratio < 0.80 and chg_pct > 2.0:
                # +++ HATA 3 FAKEOUT: Hacimsiz yukselis tespit edildi — ceza
                score -= 2
                logger.warning(f"[I5 PUMP] {sym} HACMSIZ YUKSELIS: vol={vol_ratio:.2f} chg={chg_pct:.2f}% -> -2 (sahte pump riski)")

            # ----------------------------------------------------------
            # İ6 — Stochastic %K
            #       20–80 arası = aşırı alım/satım bölgesinde değil (+1)
            # ----------------------------------------------------------
            if 20.0 <= stoch_k <= 80.0:
                score += 1
                logger.debug(f"[İ6 STOCH] {sym} Stoch K={stoch_k:.1f} nötr bölge → +1")

            # I7: ADX Trend Gucu
            # +++ DUZELTME: ADX 15-20 arasi kor nokta giderildi (trend oncesi erken giris)
            if adx >= 25.0:
                score += weights["adx"]
                logger.debug(f"[I7 ADX] {sym} ADX={adx:.1f} trend guclu -> +{weights['adx']}")
            elif 15.0 <= adx < 20.0:
                score += 0.5  # Trend heniiz olusmuyor = erken giris firsati
                logger.debug(f"[I7 ADX] {sym} ADX={adx:.1f} trend oncesi -> +0.5")
            elif 20.0 <= adx < 25.0:
                score += weights["adx"] * 0.7
                logger.debug(f"[I7 ADX] {sym} ADX={adx:.1f} trend gelisiyor -> +{weights['adx']*0.7:.1f}")

            # ----------------------------------------------------------
            # İ8 — CMF / OBV (Chaikin Money Flow)
            #       >0.05 = para girişi var, kurumsal birikim (+1)
            # ----------------------------------------------------------
            if cmf > 0.05:
                score += 1
                logger.debug(f"[İ8 CMF] {sym} CMF={cmf:.3f} para girişi → +1")

            # ----------------------------------------------------------
            # İ9 — RS Line (Relative Strength vs Benchmark)
            #       Pozitif = benchmark'ı geçiyor, lider hisse (+1)
            # ----------------------------------------------------------
            if rs_score > 0.0:
                score += 1
                logger.debug(f"[İ9 RS] {sym} RS={rs_score:.2f} benchmark üstü → +1")

            is_strong_obv_rs = (cmf > 0.05 and rs_score > 0.0)

            # ----------------------------------------------------------
            # İ10 — Higher-High Pattern (Momentum Gücü Teyidi)
            #        Son tick high > önceki tick high = yükselen tepe serisi
            #        FreqAI/FinRL verilerinde %73+ başarı oranı görülen pattern
            #        Kripto → +2 | Hisse/BIST → +1.5
            # ----------------------------------------------------------
            higher_high_pattern = False
            if prev_high_1 > 0 and prev_high_2 > 0:
                higher_high_pattern = (price >= prev_high_1 >= prev_high_2)
            elif prev_high_1 > 0:
                higher_high_pattern = (price >= prev_high_1 * 1.001)
            else:
                higher_high_pattern = (chg_pct > 0.3)  # Veri yoksa değişim proxy

            if higher_high_pattern:
                hh_bonus = 4 if mkt_type == "CRYPTO" else 1.5  # MTF sonrası 15m+1h Higher High çok zor kırılır, ödülü +4
                score += hh_bonus
                logger.info(f"[İ10 HH] {sym} Yükselen tepe pattern → +{hh_bonus} (Score: {score})")

            # ----------------------------------------------------------
            # İ11 — Candle Body Ratio (Güçlü Mum Gövdesi)
            #        Gövde / Aralık ≥ %65 = alıcılar kazandı, güçlü kapanış (+1)
            #        Gövde / Aralık ≤ %30 = fitil ağırlıklı, fakeout riski   (-1)
            # ----------------------------------------------------------
            candle_range = candle_high - candle_low
            candle_body  = abs(price - candle_open)
            body_ratio   = (candle_body / candle_range) if candle_range > 0 else 0.5

            if body_ratio >= 0.65:
                score += 1
                logger.info(f"[I11 BODY] {sym} Guclu mum govdesi (Ratio: {body_ratio:.2f}) -> +1")
            elif body_ratio <= 0.30 and candle_range > 0:
                # +++ HATA 2 (Sahte Kirilim): Fitil agirlikli mum = fakeout isaretci
                # Ceza -1'den -2'ye yukseldi (grafikteki en buyuk hata kategorisi)
                score -= 2
                logger.warning(f"[I11 BODY] {sym} FITIL AGIRLIKLI mum (Ratio: {body_ratio:.2f}) -> -2 (Sahte Kirilim riski!)")

            # ----------------------------------------------------------
            # İ12 — Orderbook Pressure / Bid-Ask Imbalance
            #        Alıcı/Toplam oranı ≥ 0.60 = kurumsal talep baskısı
            #        Kripto/NASDAQ → +2 | BIST → +1
            #        Satıcı baskısı ≤ 0.40 → -1 (zayıf sinyal uyarısı)
            # ----------------------------------------------------------
            if bid_ask_ratio >= 0.60:
                ob_bonus = 3 if mkt_type == "CRYPTO" else (2 if mkt_type == "NASDAQ" else 1) # Kripto'da alıcı üstünlüğü sağlam ödüllendirildi
                score += ob_bonus
                logger.info(f"[İ12 OBK] {sym} Güçlü alıcı baskısı (Bid/Ask: {bid_ask_ratio:.2f}) → +{ob_bonus}")
            elif bid_ask_ratio >= 0.55:
                score += 1
                logger.info(f"[İ12 OBK] {sym} Hafif alıcı baskısı (Bid/Ask: {bid_ask_ratio:.2f}) → +1")
            elif bid_ask_ratio <= 0.40:
                score -= 1
                logger.info(f"[İ12 OBK] {sym} Satıcı baskısı mevcut (Bid/Ask: {bid_ask_ratio:.2f}) → -1")

            # ----------------------------------------------------------
            # BONUS İ13 — Momentum Kırılım Onayı (Vol + Değişim Çarpanı)
            #        Hacim ≥1.5 & Değişim ≥%1.2 = %85+ başarı olasılığı (+3)
            # ----------------------------------------------------------
            if vol_ratio >= 1.5 and chg_pct >= 1.2:
                # +++ YUKARIDAN (TEPEDEN) ALMA KORUMASI (User Request) +++
                # KOMİTE KARARI REVİZYONU: Kripto'da %4 çok dar olabilir, gerçek bir ralli yeni başlıyor olabilir. 
                # Kripto için sınır %6.0, Hisse için %3.0 olarak esnetildi. (Kullanıcı +2 Opsiyonu)
                pump_threshold = 6.0 if is_crypto else 3.0
                
                if chg_pct >= pump_threshold:
                    score -= 10 # KESİN İPTAL - GEÇ KALINDI
                    logger.warning(f"[I13 TEPEDEN ALMA KORUMASI] {sym} ZATEN PATLAMIŞ (Değişim: %{chg_pct:.2f}). Zirveden maliyetlenmemek için İPTAL -> -10 Ceza")
                elif vol_ratio >= 2.5 and chg_pct >= (pump_threshold * 0.7):
                    score -= 2
                    logger.warning(f"[I13 PUMP RİSKİ] {sym} AŞIRI HACİM VE YÜKSELİŞ: vol={vol_ratio:.2f} chg={chg_pct:.2f}% -> -2 Ceza (İğne Yeme Riski Aktif)")
                else:
                    score += 5 # Kripto'da sağlam kırılım teyidi eskisinden çok daha güvenilir
                    logger.info(f"[I13 MOM] {sym} Erken Hacim+Değişim kırılım onayı -> +5 (Score: {score})")

            # ----------------------------------------------------------
            # BONUS İ14 — Kripto: RSI Oversold Bounce / Bollinger Squeeze
            # ----------------------------------------------------------
            if is_crypto:
                # +++ HATA 2 DUZELTME: I14 Oversold Bounce - chg>0.5 sartiyla gercek dip kaciyor
                # Eski: chg > 0.5 AND vol > 1.2 (cok katiydi)
                # Yeni: RSI dip bolgesi + vol > 0.60 yeterli (chg henuz donmedi olabilir)
                if 30.0 <= rsi <= 45.0 and vol_ratio > 0.60:
                    score += 1.5
                    logger.info(f"[I14 RSI-W] {sym} Oversold Bounce (RSI={rsi:.1f} vol={vol_ratio:.2f}) -> +1.5")
                if atr_pct > 2.0 and chg_pct > 1.5 and vol_ratio >= 1.5:
                    score += 2
                    logger.info(f"[İ14 BB-SQ] {sym} Bollinger Squeeze kırılımı → +2")

            # ----------------------------------------------------------
            # BONUS İ15 — LLM Duygu Analizi (Sadece Kripto)
            #        Sosyal medya / haber duygusu ≥85 → +2
            # ----------------------------------------------------------
            llm_sentiment_bonus = 0
            if is_crypto:
                tweets = llm_intelligence.get_fintwit_social_sentiment(sym)
                if tweets:
                    avg_score = sum(t.get("sentiment_score", 0) for t in tweets) / len(tweets)
                    if avg_score >= 85.0:
                        llm_sentiment_bonus = 2
                        logger.info(f"[İ15 LLM] {sym} Pozitif duygu skoru={avg_score:.0f} → +2")
            score += llm_sentiment_bonus

            # ----------------------------------------------------------
            # BONUS — Deneyim Hafızası ML Çarpanı & Fear/Greed
            # ----------------------------------------------------------
            ml_modifier = mem_check.get("confidence_modifier", 0.0)
            score += int(ml_modifier * 10.0)

            if fg_assessment.bonus_score > 0:
                score += int(fg_assessment.bonus_score)
                logger.debug(f"[FG BONUS] {sym} Fear&Greed={fg_assessment.score}/100 → +{int(fg_assessment.bonus_score)}")

            # ----------------------------------------------------------
            # YENİ BONUS — TEMEL ANALİZ (BİLANÇO) VE STOCKCIRCLE (SMART MONEY)
            # ----------------------------------------------------------
            score += fundamental_bonus
            score += smart_money_bonus
            if fundamental_bonus > 0:
                logger.debug(f"[FUNDAMENTAL] {sym} Güçlü Bilanço/Nakit → +{fundamental_bonus}")
            if smart_money_bonus > 0:
                logger.debug(f"[SMART MONEY] {sym} StockCircle Kurumsal Toplama → +{smart_money_bonus}")

            logger.debug(
                f"[SKOR ÖZET] {sym} | Toplam={score} | "
                f"HH={higher_high_pattern} | Body={body_ratio:.2f} | "
                f"Bid/Ask={bid_ask_ratio:.2f} | CMF={cmf:.3f} | RS={rs_score:.2f}"
            )

            # ──────────────────────────────────────────────────────────────────
            # REJIM MATRISI & YENİ KATMANLARIN (2, 4, 5) ENTEGRASYONU
            # ──────────────────────────────────────────────────────────────────
            current_mode = settings.current_risk_mode.upper()
            _mtype_local = market_hours_validator.get_market_type(sym)
            _rp = regime_engine.get_trade_profile(current_mode, _mtype_local)

            # --- ZAMANSAL VE DÖNGÜSEL (TEMPORAL) ÖĞRENİM ENTEGRASYONU ---
            try:
                from services.engine.temporal_cyclical_engine import temporal_cyclical_engine
                temp_mods = temporal_cyclical_engine.get_temporal_modifiers(sym, _mtype_local)
                if temp_mods["score_bonus"] != 0:
                    score += temp_mods["score_bonus"]
                    logger.debug(f"[TEMPORAL] {sym} Zaman Çarpanı: {temp_mods['score_bonus']} -> Nedeni: {temp_mods['temporal_reason']}")
            except Exception as e:
                logger.debug(f"[TEMPORAL ERR] {e}")

            # Giris izni kontrolu (Yalnızca PANIC_CRASH/ÇÖKÜŞ rejiminde sert blokaj uygulanır)
            if not _rp.get("entry_allowed", True) and _rp.get("regime") in ["PANIC_CRASH", "CRASH", "CAPITULATION"]:
                logger.info(f"🚫 [REGIME STRICT] {sym} ({_mtype_local}) {_rp['regime']} çöküş rejiminde alım kilitli.")
                continue

            # --- TIER-2 OTONOM KONSEY (DYNAMIC THRESHOLDS) ---
            from services.engine.autonomous_council import autonomous_council
            dyn_conf = autonomous_council.current_state.get("min_confidence", 65)
            dyn_vol_adj = autonomous_council.current_state.get("min_volume_ratio", 1.0)

            # ANALİZ FELCİ KIRILDI: Skor barajı yapay 10.0-11.0 seviyesinden gerçekçi ve dinamik 3.5-5.0 bandına çekildi
            required_score = max(3.5, float(_rp.get("min_score", 4.0)))
            if not is_crypto:
                required_score = max(3.0, required_score - 0.5)  # Hisselerde baraj ~3.5
                logger.debug(f"[KONSEY AKIŞ MODU] {sym} Hisse Senedi. Eşik Değeri: {required_score}")
            
            # Dinamik Volatilite Barajı (Volatility Adaptive Threshold)
            if is_crypto:
                if atr_pct > 3.5:
                    required_score += 1.5
                    logger.debug(f"[VIX/ATR KORUMASI] {sym} Volatilite çok yüksek (ATR: %{atr_pct:.2f}). Fiyatın oturması bekleniyor. Baraj zorlaştırıldı: {required_score}")
                elif atr_pct < 1.5:
                    required_score -= 1.0
                    logger.debug(f"[VIX/ATR FIRSATI] {sym} Piyasa sakin (ATR: %{atr_pct:.2f}). Kırılımlar daha temiz. Baraj esnetildi: {required_score}")

            min_vol           = max(0.1, _rp["min_vol"] * 0.5) * dyn_vol_adj
            global_max_pos    = int(settings.quota_total)
            max_pos_for_market_regime = _rp["max_market_pos"] + 1
            
            # Temporal sl_tighten_pct ile stop-loss mesafesini dinamik olarak daralt
            # Kâr-Al Hedefi (Dinamik İz Sürücü ve ML'e bırakıldı)
            base_tp = _rp["tp_pct"]
            try:
                base_sl = _rp["sl_pct"] * temp_mods.get("sl_tighten_pct", 1.0)
            except:
                base_sl = _rp["sl_pct"]

            # =========================================================
            # 🥷 SESSİZLİK PATLAMASI (MUAZZAM VCP - Squeeze) TESPİTİ
            # =========================================================
            is_vcp = False
            # MUAZZAM VCP ŞARTLARI (Ölü tahta spamını kesen nizam):
            # 1. Hacim kurumuş olmalı (vol_ratio < 0.60)
            # 2. Volatilite daralması olmalı (abs(chg_pct) <= 0.8 ve adx < 22)
            # 3. Trend desteği: Düşüş trendi olamaz (rsi >= 48.0)
            # 4. Alıcı derinliği: Tahta bomboş değil, alıcılar pusuda bekliyor (xray_ratio >= 1.15 veya bid_ask >= 0.52)
            xray_check_val = float(data.get("xray_ratio") or 1.0)
            is_real_vcp_setup = (
                vol_ratio < 0.60 
                and abs(chg_pct) <= 0.8 
                and adx < 22.0 
                and rsi >= 48.0 
                and (xray_check_val >= 1.15 or bid_ask_ratio >= 0.52)
            )
            if is_real_vcp_setup:
                is_vcp = True
                score += 18.0  # VCP Avcı Bonusu
                logger.info(f"🥷 [MUAZZAM VCP] {sym} Gerçek Sessizlik Patlaması algılandı! Alıcılar pusuda (XR: {xray_check_val:.2f}).")
                bot_thought_stream.add_throttled(
                    "🥷 MUAZZAM VCP PUSUSU", sym, 
                    f"Admin, {sym} tahtasında gerçek bir VCP (Volatilite Daralması) yakaladım. Hacim {vol_ratio:.2f}x seviyesine kurudu, fiyat dalgası daraldı ve derinlikte alıcılar (XR: {xray_check_val:.2f}) pusuda bekliyor. Sessizlik patlaması bekleniyor.", 
                    "SUCCESS", 
                    cooldown_sec=1800,          # Aynı coin için 30 dakika!
                    category_cooldown_sec=900   # Tüm piyasada 15 dakikada en fazla 1 kez!
                )

            # =========================================================
            # 🚀 MUAZZAM FIRSAT (GERÇEK FÜZE ADAYI) TESPİTİ
            # =========================================================
            # KURAL: Taze momentum, boğa ivmesi (RSI >= 52), kırmızı mum ve aşırı primlenme kesinlikle elendi!
            c_open = float(data.get("candle_open") or price)
            c_high = float(data.get("candle_high") or price)
            is_green_c = (price >= c_open) if c_open > 0 else True
            pk_dd = ((c_high - price) / c_high * 100.0) if c_high > 0 else 0.0
            bb_w = float(data.get("bb_width") or 0.0)
            cmf_val = float(data.get("cmf") or 0.0)

            # 💎 SIKIŞMA PATLAMASI (YAY GERİLDİ - EN YÜKSEK ÖNCELİKLİ DİP CEVHERİ)
            # KULLANICI DİREKTİFİ: Yükselmiş olanlar değil, yükselmeye en yakın sıkışmış adaylar yarışmalı!
            # bb_width artık gerçek değer taşıyor (eskiden kripto/hisse satırlarında hep 0'dı ve bu kural hiç tetiklenmedi).
            # Mutlak %4 eşiği oynak altcoinde 'geniş', durgun majörde 'dar' demektir: +25 bonus YALNIZ varlığın KENDİ geçmişinde
            # ölçülmüş sıkışma varsa verilir (router'ın [F9] kanıtıyla aynı kaynak; geçmiş birikmeden bonus yok, uydurma yok).
            try:
                from services.engine.early_signal import squeeze_tracker as _sqt
                _sq_own_ok = (_sqt.evidence(sym, bb_w) or {}).get("ok") is True
            except Exception:
                _sq_own_ok = False
            is_coiled_spring_candidate = (
                -0.8 <= chg_pct <= 1.8
                and _sq_own_ok
                and 0.001 < bb_w <= 0.040
                and (cmf_val > 0.01 or xray_check_val >= 1.05)
                and 40.0 <= rsi <= 58.0
                and vol_ratio >= 1.05
                and is_green_c
                and pk_dd <= 2.0
            )
            if is_coiled_spring_candidate:
                score += 25.0  # 🏆 1. SIRA ÖNCELİK: Henüz gitmemiş, yayı sonuna kadar gerilmiş aday!
                logger.info(f"💎 [SIKIŞMA PATLAMASI] {sym} Yay Gerildi! BB Daralması: {bb_w:.3f}, CMF: {cmf_val:.2f}, Değişim: %{chg_pct:+.2f}")
                bot_thought_stream.add_throttled(
                    "💎 SIKIŞMA PATLAMASI", sym,
                    f"Komutanım, {sym} tahtasında yay sonuna kadar gerildi! Henüz yükselmedi (Chg: %{chg_pct:+.1f}), Bollinger daraldı ({bb_w:.3f}), CMF ({cmf_val:.2f}) para girişini onaylıyor. Patlamaya en yakın 1. aday!",
                    "SUCCESS",
                    cooldown_sec=600,
                    category_cooldown_sec=120
                )

            # 🚀 TAZE ERKEN FÜZE (Sadece ve sadece erken kalkışta geçerli, primlenmişler elenir)
            is_missile_candidate = (
                vol_ratio >= 1.5 
                and (xray_check_val >= 1.10 or cmf_val > 0.04) 
                and 48.0 <= rsi <= 62.0 
                and 0.0 <= chg_pct <= 2.2
                and is_green_c
                and pk_dd <= 2.2
                and not is_coiled_spring_candidate
            )
            if is_missile_candidate:
                score += 16.0
                logger.info(f"🚀 [TAZE KIRILIM] {sym} Taze füze adayı saptandı! Hacim: {vol_ratio:.1f}x, XR: {xray_check_val:.2f}, RSI: {rsi:.1f}")
                bot_thought_stream.add_throttled(
                    "🚀 TAZE KIRILIM", sym,
                    f"Komutanım, {sym} taze momentumla kalkışta! Hacim {vol_ratio:.1f}x ile patladı, Alıcı Baskısı (XR: {xray_check_val:.2f}) teyitli. RSI {rsi:.1f} ile önü açık!",
                    "SUCCESS",
                    cooldown_sec=600,
                    category_cooldown_sec=120
                )

            # 🩸 DUMP, TEPE SATIŞI VE TREN KAÇTI KORUMASI (MUBARAK/RSR/FOMO Kalkanı)
            if not is_green_c and vol_ratio >= 1.5:
                score -= 15.0
                logger.warning(f"[DUMP KORUMASI] {sym} Kırmızı mumda {vol_ratio:.1f}x satış hacmi saptandı! İptal -> -15 Ceza")
            elif pk_dd > 3.0:
                score -= 12.0
                logger.warning(f"[TEPE İĞNE KORUMASI] {sym} Zirveden %{pk_dd:.1f} satış yedi! İğne yeme riski -> -12 Ceza")
            elif chg_pct > 3.8 or rsi > 66.0:
                score -= 18.0
                logger.warning(f"[TREN KAÇTI KORUMASI] {sym} Zaten +%{chg_pct:.1f} primlendi (RSI={rsi:.1f})! Tepeden maliyetlenmemek için İPTAL -> -18 Ceza")

            # =========================================================
            # 🚀 FLASH IMPULSE (ANİ FIRLAMA / ROKET İLK VAGON KAPISI - STX REFORMU)
            # =========================================================
            # STX vb. varlıklar aniden fırladığında bu bir "FOMO/Tepe" değil, gerçek kurumsal kalkıştır.
            # Şartlar: Yeşil mum, Hacim >= 1.8x, Üst fitil küçük (pk_dd <= 2.5%), Kurumsal onay (CMF > 0.04 veya XR >= 1.10)
            is_flash_impulse = (
                is_green_c 
                and vol_ratio >= 1.8 
                and (cmf_val >= 0.04 or xray_check_val >= 1.10) 
                and rsi <= 72.0 
                and pk_dd <= 2.5
            )
            if is_flash_impulse:
                score += 14.0  # Anlık patlama ivmesi ödülü
                logger.info(f"🚀 [FLASH IMPULSE] {sym} Kurumsal İmpuls Dalgası Onaylandı (Vol: {vol_ratio:.1f}x, CMF: {cmf_val:.2f})! İmpuls Kapısı Açıldı (+14 Puan).")
                bot_thought_stream.add_throttled(
                    "🚀 FLASH IMPULSE", sym,
                    f"{sym}: yeşil mumda hacimli yükseliş (hacim {vol_ratio:.1f}x, CMF {cmf_val:+.2f}, iğne %{max(0.0, pk_dd):.1f}) — skora +14. "
                    f"Alıcının kurumsal olup olmadığı ölçülemez; giriş kararı diğer kapılara bağlı.",
                    "SUCCESS", cooldown_sec=300, blink=True
                )

            # =========================================================
            # 🔮 ÖNGÖRÜ (FORESIGHT) & GİZLİ BALİNA TESPİTİ (Erken Atlayış)
            # =========================================================
            is_foresight_early_jump = False
            # [KONSEY REVİZYONU]: Hacim şişmesi (vol_ratio) tek başına yeterli değil, bu bir satış hacmi olabilir (Dump).
            # Güvenlik Kontrolleri:
            # 1. 0 <= chg_pct < 1.5 -> Fiyat eksiye düşmemiş, yatay veya hafif yeşil.
            # 2. bid_ask_ratio >= 0.55 -> Giren devasa hacim, ALICI (Buy Wall) baskısı. Satış değil!
            # 3. 55 <= rsi <= 68 -> Trend momentumu boğa tarafında tırmanışa geçmiş.
            # [R16] bid_ask_ratio GERÇEK emir defteri değildi (hacimden türetilmiş vekil; artık None -> 0.5): 'derinlikte balina' ölçülemiyor.
            # Gerçek derinlik verisi bağlanana kadar bu dal KAPALI (sahte kanıtla +15 verilmez).
            if data.get("bid_ask_ratio") is not None and 0.0 <= chg_pct < 1.5 and vol_ratio >= 1.5 and 55.0 <= rsi <= 68.0 and bid_ask_ratio >= 0.55:
                is_foresight_early_jump = True
                score += 15.0  # +15 çok güçlü bir itici güçtür ama ML veya Direnç bloklarını (Trap) tamamen körü körüne delmez.
                logger.info(f"🔮 [FORESIGHT PRE-BREAKOUT] {sym} Piyasadan önce balina ALIMI saptandı (Bid/Ask: %{bid_ask_ratio*100:.1f})! Erkenden atlanıyor (+15 Puan).")
                bot_thought_stream.add_throttled(
                    "🔮 Öngörü & Gizli Balina", sym, 
                    f"Admin, {sym} tahtasında fiyat henüz hareket etmemiş (Chg: %{chg_pct:.2f}) ancak derinlikte balina alımları seziyorum (Bid:%{bid_ask_ratio*100:.0f}). Gerçek kırılım gelmeden önce ön saflarda yerimi alıyorum.", 
                    "SUCCESS", cooldown_sec=300
                )

            # =========================================================
            # 🌑 KARANLIK HAVUZ (DARK POOL) AKÜMÜLASYON DEDEKTÖRÜ
            # =========================================================
            is_dark_pool = False
            # Fiyat adeta donmuş (-0.5 ile +0.5 arası) ancak hacim son 20 mumun 5 KATINDAN FAZLA!
            # Bu durum perakende (küçük) yatırımcı olamaz, devasa OTC (tezgah altı) kurumsal balina alımıdır.
            # [R16] 'Karanlık havuz' borsa verisinden ÖLÇÜLEMEZ (OTC/dark pool akışı bağlı değil). Fiyat yatay + hacim >=5x yalnız bir
            # ANOMALİDİR, yön bilgisi taşımaz. 75 günlük Binance geri testinde 'yüksek hacim + yatay fiyat' örneklerinde +%4 net isabeti
            # ~%0-1 çıktı (tools/early_catch_backtest.py): eski +30 'kesin onay' puanı kanıtsızdı -> puan 0, yalnız gözlem notu.
            if abs(chg_pct) <= 0.5 and vol_ratio >= 5.0 and rsi < 65.0:
                is_dark_pool = True
                logger.info(f"[HACİM ANOMALİSİ] {sym}: fiyat yatay (%{chg_pct:.2f}) ama hacim {vol_ratio:.1f}x — yön teyitsiz, puan verilmedi.")
                bot_thought_stream.add_throttled(
                    "🌑 Hacim Anomalisi", sym,
                    f"{sym}: fiyat yatay (%{chg_pct:+.2f}) ama hacim normalin {vol_ratio:.1f} katı. Alıcı mı satıcı mı belli değil; "
                    f"geri testte bu kalıbın isabeti çok düşük — puan verilmedi, yön teyidi bekleniyor.",
                    "INFO", cooldown_sec=1800
                )

            # =========================================================
            # 🛡️ DÜŞEN BIÇAK KALKANI (FALLING KNIFE & CRASH TRAP SHIELD)
            # =========================================================
            is_flash_crash = False
            # SOTA Reformu: %10 çöken koinlerde bıçak tutulmaz! Tasfiye şelalesi taban yapana kadar alım kesinlikle kilitlenir.
            if is_crypto and (chg_pct <= -5.0 or (chg_pct <= -3.0 and rsi < 30.0)):
                score -= 30.0
                logger.warning(f"🛡️ [FALLING KNIFE SHIELD] {sym} Sert düşüş dalgasında (-%{abs(chg_pct):.1f}, RSI: {rsi:.1f}). Bıçak tutulmaz, alım engellendi (-30 Ceza)!")
                bot_thought_stream.add_throttled(
                    "🛡️ Düşen Bıçak Kalkanı", sym, 
                    f"{sym} sert düşüş trendinde (-%{abs(chg_pct):.1f}). Şelaleye atlamıyoruz, sermaye korundu.", 
                    "WARNING", cooldown_sec=600
                )

            # =========================================================
            # 🌊 AKILLI PARA AKIŞI (SMART MONEY CMF) & HACİM SWEET-SPOT
            # =========================================================
            # FLOW, BOME, EIGEN gözlemleri: CMF > 0.10 ve Hacim 1.8x - 6.0x bandı tertemiz trend getiriyor.
            if cmf >= 0.10:
                score += 10.0
                logger.info(f"🌊 [SMART MONEY CMF] {sym} Kurumsal Net Para Girişi (CMF: {cmf:.2f} >= 0.10). +10 Puan!")
            elif cmf < -0.08 and not is_vcp and not is_flash_crash:
                # Fiyat yukarı gitse bile içeriden para çıkıyor (Sinsi Dağıtım / Distribution)
                score -= 12.0
                logger.warning(f"⚠️ [CMF LEAK] {sym} Fiyat yukarıda görünse de para çıkışı var (CMF: {cmf:.2f} < -0.08). -12 Puan!")

            # Hacim Tatlı Noktası (Sweet Spot: 1.8x - 6.0x)
            if 1.8 <= vol_ratio <= 6.0:
                score += 8.0
                logger.info(f"🎯 [VOLUME SWEET SPOT] {sym} Hacim tam tatlı aralıkta ({vol_ratio:.1f}x). Sürdürülebilir trend onayı (+8 Puan).")
            elif vol_ratio > 10.0 and chg_pct > 3.0:
                # Aşırı şişkin pump mumu — İğne (Wick) şüphesi
                score -= 5.0
                logger.warning(f"⚠️ [EXTREME VOLUME CAUTION] {sym} Hacim çok agresif ({vol_ratio:.1f}x). FOMO fitili riski (-5 Puan).")

            # DEEP ANALYSIS: Trap Guard artık sadece uyarı (-1 skor cezası)
            if score >= (required_score - 5):  # Deep analysis'i çok daha erken çalıştır
                try:
                    from services.broker.market_data_fetcher import data_fetcher
                    from services.engine.pattern_recognition_engine import pattern_engine
                    from services.indicators_engine.quantitative_indicator_matrix import quantitative_matrix
                    from services.engine.support_resistance_mapper import sr_mapper

                    df = data_fetcher.get_ohlcv(sym, _mtype_local, "15m", 100)
                    if df is not None and not df.empty:
                        p_res = pattern_engine.analyze_patterns(df, sym)
                        score += p_res["pattern_score"]
                        q_res = quantitative_matrix.evaluate_matrix(df, sym)
                        score += q_res["quant_score"]
                        sr_res = sr_mapper.map_levels(df, sym)
                        score += sr_res["sr_score"]
                        if sr_res.get("trap_risk"):
                            logger.warning(f"🚫 [TRAP STRICT] {sym} Bull Trap ihtimali çok yüksek! Tuzaktan kaçılıyor.")
                            # Eskiden sessizdi: matrisin 1. sırasındaki varlık (ör. POL) neden alınmıyor panelde görünmüyordu.
                            _res_px, _sup_px = float(sr_res.get("nearest_resistance") or 0), float(sr_res.get("nearest_support") or 0)
                            _gap = ((_res_px / price - 1.0) * 100.0) if (_res_px > 0 and price > 0) else None
                            _narr.narrate(bot_thought_stream, "🚫 Direnç Tuzağı", sym, "GİRMİYORUM", _mtype_local, "WARNING", 900,
                                          facts={"score": score, "required": required_score, "vol": vol_ratio, "rsi": rsi, "chg": chg_pct},
                                          gate="Destek/direnç haritası (15 dk)",
                                          reason=(f"fiyat dirence çok yakın (%{_gap:.2f} kaldı, direnç {_res_px:.6g})" if _gap is not None else "fiyat dirence çok yakın")
                                                 + "; dirençten dönüş riski yüksek",
                                          need=(f"direnç {_res_px:.6g} hacimle (≥1.0x) kırılıp üstünde kalırsa" if _res_px > 0 else "direnç hacimle kırılırsa")
                                               + (f" veya fiyat desteğe ({_sup_px:.6g}) çekilip oradan dönerse" if _sup_px > 0 else ""),
                                          now="yakın takipteyim; her taramada yeniden bakıyorum")
                            continue
                        logger.debug(f"[DEEP] {sym} Skor:{score:.1f}")
                except Exception as da_err:
                    logger.debug(f"[DEEP SKIP] {sym}: {da_err}")

            # =========================================================
            # TAM OTONOM ML KARAR MOTORU (ML OVERRIDE - CÜRETKAR MOD)
            # =========================================================
            ml_prob = 0.5
            ml_action = "NEUTRAL"
            ml_lot_mult = 1.0
            try:
                ml_prob, ml_action, ml_lot_mult = ml_predictor.predict(
                    symbol=sym, indicators=data,
                    context={"fear_greed_score": fg_assessment.score}
                )
                
                # ==== TIER-1 YZ ORANSAL GÜVEN ENTEGRASYONU (FreqAI Mantığı) ====
                # Win probability'ye (Kazanma olasılığına) göre skoru oransal artır/azalt.
                # %50 nötr kabul edilir. 0.50'den sapan her %10'luk dilim için skora +/- 1 puan etki eder.
                ml_score_impact = (ml_prob - 0.50) * 10.0
                score += ml_score_impact
                
                # ANALİZ FELCİ VE KORKU ZİNCİRİ KIRILDI:
                # Geçmiş veriler nedeniyle ML modelinin her şeye %24 kazanma ihtimali verip tüm piyasayı kilitlemesi engellendi.
                # Hard block (continue) kaldırıldı. Oransal skor etkisi (ml_score_impact) risk yönetimini zaten sağlamaktadır.
                if ml_prob < 0.20:
                    logger.info(f"ℹ️ [ML COLD FLOW] {sym} ML kazanma ihtimali zayıf (%{ml_prob*100:.1f}). Skor {ml_score_impact:+.1f} düşürüldü, akış kesilmedi.")
                elif ml_prob >= 0.70: 
                    bot_thought_stream.add_throttled("🧠 Otonom Onay (Tier-1)", sym, f"Admin, temel filtreleri geçtik. Makine Öğrenimi (ML) motorum bu setup'ı inceledi ve kazanma ihtimalimizi %{ml_prob*100:.0f} olarak onayladı. Kasa yönetimine (Router) aktarıyorum.", "SUCCESS", cooldown_sec=180)
            except Exception as ml_err:
                pass

            # =========================================================
            # TIER-1 ANALİST MOTORU (QUANT ALPHA EXTRACTION)
            # =========================================================
            # Alpha skoru -1.0 (Kesin Tuzak) ile +1.0 (Güçlü Kurumsal Trend) arasıdır.
            # Skor oransal olarak (x5 katsayısıyla) güven skoruna etki eder.
            try:
                alpha_val = quant_alpha.evaluate_alpha(sym, data)
                alpha_impact = alpha_val * 5.0
                score += alpha_impact
                
                if alpha_impact != 0:
                    logger.info(f"🔬 [TIER-1 ALPHA ANALYST] {sym} Alpha Skoru: {alpha_val:+.2f} -> Güven Skoruna Etkisi: {alpha_impact:+.1f} Puan")
                
                if alpha_val <= -0.80 and not is_vcp:
                    msg = f"🚫 [ALPHA REJECT] {sym} Kurumsal Analist motoru bu harekette 'Fakeout/Spoofing' tespit etti (Alpha: {alpha_val:.2f}). İşlem engellendi."
                    logger.warning(msg)
                    try:
                        experience_memory_engine.add_live_log(_mtype_local, "BLOCK", msg)
                    except: pass
                    continue
                elif alpha_val <= -0.60 and not is_vcp:
                    # Orta risk: skoru düşür ama engelleme
                    score += (alpha_val * 3.0)  # -0.6*3 = -1.8 ceza, işlem devam eder
                    logger.info(f"⚠️ [ALPHA SOFT WARN] {sym} Alpha zayıf ({alpha_val:.2f}). Skor düşürüldü, işlem devam ediyor.")
            except Exception as alpha_err:
                pass

            # =========================================================
            # DİNAMİK KUANT SENTEZLEYİCİ (VEKTÖREL HACİM & X-RAY MOMENTUMU)
            # =========================================================
            # Sabit eşikleri kaldırıp, Hacim (Büyüklük) ile X-Ray'i (Yön) vektörel olarak çarpıyoruz.
            # Böylece her iki metrik birbirini dinamik ve oransal olarak etkiler.
            try:
                xray_val = data.get("xray_ratio")
                if xray_val is not None:
                    # YÖN: 1.0 nötrdür. XR 1.5 ise +0.5 Alıcı gücü. XR 0.5 ise -0.5 Satıcı gücü.
                    xr_direction = xray_val - 1.0
                    
                    # BÜYÜKLÜK: Hacim ne kadar büyükse, yönün etkisi o kadar şiddetlenir.
                    magnitude = vol_ratio
                    
                    # VEKTÖREL ETKİ: (XR Yönü) * Hacim * 15.0 (Katsayı)
                    vector_impact = xr_direction * magnitude * 15.0
                        
                    # DÜŞEN BIÇAK (FALLING KNIFE) KORUMASI: +2 Çapraz Kontrol Düzeltmesi!
                    # Eğer fiyat -%2.0'den fazla çökmüşse, yüksek XR ve Hacim "Akümülasyon" değil,
                    # patlayan long pozisyonlarının (likidasyon şelalesi) yarattığı sahte bir alevdir!
                    if chg_pct <= -2.0 and vector_impact > 0:
                        logger.warning(f"🗡️ [FALLING KNIFE] {sym} %{chg_pct} düşüşte. Sahte Hacim (Likidasyon) engellendi!")
                        bot_thought_stream.add_throttled("🗡️ Düşen Bıçak Engellendi", sym, f"Fiyat {chg_pct}% düşerken oluşan hacim patlaması bir alım değil, likidasyon şelalesidir. +2 Çapraz Kontrol kalkanı sahte vektör bonusunu sıfırladı!", "WARNING", cooldown_sec=300)
                        vector_impact = 0.0

                    # 📌 FİTİL / PINBAR TUZAĞI KORUMASI (FLOW Tuzağı Önleyici):
                    # Eğer mum gövdesi neredeyse yoksa (üst fitil > %55 veya gövde oranı < %20)
                    # bu organik bir alım değil, anlık market alışının fitil bırakıp söndüğü sahte spikelardır!
                    c_high = float(data.get("candle_high") or 0.0)
                    c_low = float(data.get("candle_low") or 0.0)
                    c_open = float(data.get("candle_open") or 0.0)
                    c_close = float(data.get("price") or 0.0)
                    c_range = c_high - c_low
                    if c_range > 0 and c_close > 0:
                        upper_wick = c_high - max(c_open, c_close)
                        body = abs(c_close - c_open)
                        if (upper_wick / c_range > 0.55) or (body / c_range < 0.20):
                            if vector_impact > 0:
                                logger.warning(f"📌 [WICK TRAP] {sym} Fitil ağırlıklı mumda sahte XR sıçraması engellendi! (Vektör sıfırlandı)")
                                vector_impact = 0.0

                    # 🔒 VEKTÖR TAVAN SINIRI (Clamping):
                    # Düşük likiditeli tahtalarda tek bir emrin XR'yi 6.72 yapıp +110 puan basması engellendi.
                    # Hiçbir indikatör tek başına +12 puandan fazla bonus üretemez!
                    # [ADİL YARIŞ] Yükselmiş varlık taker alımıyla ödüllendirilmez ("yükselmemiş, yükselmeye en yakın" ilkesi):
                    # değişim %3'ü aşınca pozitif vektör doğrusal sönümlenir, %8'de sıfırlanır.
                    if vector_impact > 0 and chg_pct > 3.0:
                        vector_impact *= max(0.0, 1.0 - (chg_pct - 3.0) / 5.0)
                    # Alıcı ve satıcı tarafı SİMETRİK sınır (eskiden -15/+12). Tek sinyal tek kez sayılır (aşağıdaki
                    # ayrıca +15 'süpürme' bonusu kaldırıldı: aynı XR'den +27'ye kadar çifte sayım oluyordu).
                    vector_impact = max(-15.0, min(15.0, vector_impact))

                    # Skora Dinamik Etkiyi Ekle
                    score += vector_impact
                    
                    if vector_impact <= -12.0:
                        logger.warning(f"🚨 [VECTOR DEATH TRAP] {sym} Hacimli SATIŞ! (XR: {xray_val}, Vol: {vol_ratio}x). Vektör Penaltısı: {vector_impact:.1f} Puan!")
                        bot_thought_stream.add_throttled("🚨 Ölümcül Hacimli Satış", sym, f"Vektörel analiz devrede: Fiyat yeşil olsa da hacmin ezici çoğunluğu satıcılarda (XR: {xray_val}). {vector_impact:.1f} Puan ceza ile tuzak imha edildi!", "WARNING", cooldown_sec=120)
                    elif vector_impact >= 10.0:
                        logger.info(f"💎 [VECTOR COMPOUND] {sym} MUAZZAM ALIM! (XR: {xray_val}, Vol: {vol_ratio}x). Vektör Bonusu: +{vector_impact:.1f} Puan!")
                        bot_thought_stream.add_throttled("💎 Vektörel Hacim Patlaması", sym, f"Gerçek zamanlı Dinamik Kuant Analizi devrede! Hacim ({vol_ratio:.1f}x) ile Kusursuz Alıcı Baskısı (XR: {xray_val}) çarpıldı. Sisteme +{vector_impact:.1f} puan basılarak varlık yarışına roketlendi!", "SUCCESS", cooldown_sec=300)
                    elif 8.0 <= vector_impact < 15.0 and chg_pct <= 0.5:
                        logger.info(f"🛡️ [VECTOR DECOUPLING] {sym} Gizli akümülasyon (XR: {xray_val}, Vol: {vol_ratio}x). +{vector_impact:.1f} Puan!")
                        bot_thought_stream.add_throttled("🛡️ Dinamik Akümülasyon", sym, f"Fiyat baskılı ({chg_pct}%) ancak Vektörel Alıcı Yönü çok güçlü (XR: {xray_val}). Sessizce toplanan mal tespit edildi (+{vector_impact:.1f} Puan).", "SUCCESS", cooldown_sec=300)

                    # 🧬 DARWİNİZM DERSİ 2: TAKER BASKISI (XR > 1.25) OLANLAR AFFETMİYOR!
                    # FLOW, BOME, EIGEN, CYBER zaferlerinin ortak genomiği: Tahtada gerçek taker süpürmesi vardı.
                    if is_crypto and xray_val >= 1.25:
                        # Puan YOK: etki zaten vektörde sayıldı (çifte sayım kaldırıldı). Yalnız bilgi/akış mesajı.
                        logger.info(f"🚀 [TAKER ALIM BASKISI] {sym} Taker alıcı payı yüksek (XR: {xray_val:.2f} >= 1.25); vektör puanı {vector_impact:+.1f}.")
                        bot_thought_stream.add_throttled(
                            "ℹ️ Akış bilgisi (karar değil)", sym,
                            f"{sym}: taker (piyasa emri) alış hacmi satışın {xray_val:.2f} katı. Bu yalnız akış gözlemidir: alım kararı, podyum ve kapı DEĞİLDİR (DYL'ye bakın). Kimin (iri/küçük) aldığını göstermez.",
                            "SUCCESS", cooldown_sec=300
                        )
                    elif is_crypto and xray_val < 0.70 and not is_flash_crash:
                        # Gerçek kurumsal boşaltma (XR < 0.70)
                        logger.warning(f"🚫 [TAKER SÜZGEÇ] {sym} Taker alıcı oranı aşırı zayıf (XR: {xray_val:.2f} < 0.70). Satıcı baskılı sahte hacim. İşlem engellendi.")
                        continue
                    elif is_crypto and xray_val < 1.05:
                        # Hafif zayıf taker: Hard block KALDIRILDI! Sadece hafif skor düzeltmesi (-1.5)
                        score -= 1.5
                        logger.debug(f"ℹ️ [TAKER SOFT] {sym} XR={xray_val:.2f} hafif satıcılı, -1.5 ceza verildi.")
            except Exception as dyn_err:
                pass

            if not is_crypto:
                logger.info(f"📊 [NASDAQ RADARI] {sym} | Skor: {score} | İstenen Baraj: {required_score} | Fiyat: {price}")


            # KOMİTE GÜVENLİK REVİZYONU: ML ve Alpha Bypass artık RSI+Pump güvencesiyle çalışır!
            # HATA TESPİTİ: ml_prob >= 0.70 tüm RSI cezaları ve pump korumalarını bypass ediyordu.
            # Örnek: RSI=80, chg=%8 bir varlık ML=%72 olursa ALIM yapılıyordu = iğne yeme garantisi.
            # YENİ: ml_prob bypass sadece RSI < 68 VE chg < pump_threshold olan varlıklarda çalışır.
            alpha_bypass = ('alpha_val' in locals() and alpha_val >= 0.75)
            # Standart tavan: Kripto %6.0, Hisse %3.0. Ancak Flash Impulse varsa tavan esnetilir!
            base_pump_thr = 6.0 if is_crypto else 3.0
            has_impulse = ('is_flash_impulse' in locals() and is_flash_impulse)
            _pump_thr_check = (9.5 if is_crypto else 5.5) if has_impulse else base_pump_thr
            _max_rsi_thr = 74.0 if has_impulse else 68.0
            _ml_bypass_safe = (rsi < _max_rsi_thr) and (chg_pct < _pump_thr_check)  # RSI ve pump güvencesi
            is_buy_signal = (score >= required_score) or (ml_prob >= 0.70 and _ml_bypass_safe) or alpha_bypass or (has_impulse and score >= (required_score - 2.0))
            # 🧪 KÂĞIT ŞERİDİ: ölçülmüş muazzam tetik yeşil ışık yaktıysa ve skor tabanı (baraj-2) aşıldıysa alım say.
            # Güvenlik blokları (gece kilidi, sahte duvar, kırmızı bayrak, hafta sonu) aşağıda yine uygulanır.
            if _paper_lane and score >= required_score - 2.0:
                is_buy_signal = True
            
            if is_buy_signal:
                # EKLENTİ 1: CUMA SENDROMU (Weekend Macro-Liquidation) Muhafızı
                from datetime import datetime
                import pytz
                now_tr = datetime.now(pytz.timezone('Europe/Istanbul'))
                # Eğer Gün Cuma ise (weekday() == 4) ve saat 21:00'den sonraysa
                is_friday_night = (now_tr.weekday() == 4) and (now_tr.hour >= 21)
                
                # Sadece Kripto için Pazar gecesi kapanış sendromu (Asya açılışı şoku)
                is_sunday_night = (now_tr.weekday() == 6) and (now_tr.hour >= 23)
                
                if (is_friday_night and not is_crypto) or (is_sunday_night and is_crypto):
                    logger.warning(f"🛡️ [CASH IS KING] {sym} için fırsat muazzam ancak 'Hafta Sonu Risk Sendromu' devrede. İşlem REDDEDİLDİ. Nakit korunuyor.")
                    is_buy_signal = False
                    try:
                        bot_thought_stream.add_throttled("🛡️ HAFTA SONU KORUMASI", sym, "Fırsat var ancak Cuma Kapanış / Pazar Gece likidasyon riski nedeniyle işlem iptal edildi. Nakit kraldır.", "WARNING", cooldown_sec=300)
                        experience_memory_engine.add_live_log(_mtype_local, "BLOCK", "Cuma Kapanış Sendromu")
                    except: pass
                    continue

                # 🌙 EKLENTİ 1.5: ASYA GECE KİLİDİ (NOCTURNAL FLASH CRASH GUARD - TSİ 02:00 - 05:00)
                # Otopsi Raporu: Asya likidasyon şelalesi TSİ 02:30 - 04:30 arasında gerçekleşir.
                # TEK KAYNAK (order_router ile aynı kural; eskiden burada yalnız altcoin, orada + düşük hacimli majör vardı)
                from services.risk_engine.session_guards import nocturnal_block, warn_throttled
                _nb = nocturnal_block(sym, is_crypto, vol_ratio, now_tr.hour)
                if _nb:
                    warn_throttled(logger, "NIGHT LOCK", sym, f"🌙 [NIGHT LOCK] {sym} Gece seansında (TSİ {now_tr.strftime('%H:%M')}): {_nb[1]}. YENİ ALIM KİLİTLİ. Nakit korundu!")
                    is_buy_signal = False
                    try:
                        bot_thought_stream.add_throttled("🌙 GECE KİLİDİ", sym, f"TSİ {now_tr.strftime('%H:%M')} Asya likidasyon şoku penceresi. Altcoinlerde flash crash tuzakları nedeniyle yeni alım kilitli, nakit korundu.", "WARNING", cooldown_sec=600)
                    except: pass
                    continue
                
                # EKLENTİ 2: L2 SPOOFING (Sahte Duvar) KALKANI
                # Hacim devasa (vol_ratio >= 3.0) ama fiyat eksiye veya sıfıra çakılmışsa, tahtadaki alım duvarları sahtedir (Spoofing). Balina mal boşaltıyordur.
                is_spoofed = (vol_ratio >= 3.0) and (chg_pct <= 0.2)
                if is_spoofed:
                    logger.warning(f"🚫 [SPOOF KALKANI] {sym} tahtasında Sahte Alım Duvarı (Spoofing) tespit edildi! Hacim {vol_ratio}x ama fiyat baskılanıyor. İşlem REDDEDİLDİ.")
                    is_buy_signal = False
                    try:
                        bot_thought_stream.add_throttled("🚫 SPOOF TESPİTİ", sym, f"Balinalar devasa sahte emirler girdi (Hacim: {vol_ratio}x). Tuzak fark edildi, işlem iptal edildi.", "WARNING", cooldown_sec=300)
                        experience_memory_engine.add_live_log(_mtype_local, "BLOCK", "Sahte Emir (Spoofing) Tuzağı")
                    except: pass
                    continue

                # EKLENTİ 3: Kırmızı Bayrak (Red Flag - Haber/Scam/Hack) Kilidi
                from services.risk_engine.red_flag_guardian import red_flag_guardian
                # Gerçek veri akışı bağlandığında data["latest_news"] üzerinden beslenecek.
                mock_recent_news = data.get("latest_news_headline", "")
                rf_res = red_flag_guardian.check_red_flags(sym, mock_recent_news)
                if not rf_res["is_safe"]:
                    logger.warning(rf_res["reason"])
                    is_buy_signal = False
                    try:
                        bot_thought_stream.add_throttled("🚨 KIRMIZI BAYRAK", sym, rf_res["reason"], "ERROR", cooldown_sec=300)
                        experience_memory_engine.add_live_log(_mtype_local, "BLOCK", rf_res["reason"])
                    except: pass
                    continue # Teknik körlük tuzağından kaçıldı, sinyal iptal edildi.

                # =========================================================
                # 🎯 ÇİFT ŞERİTLİ KULUÇKA & PUSU PROTOKOLÜ (INCUBATION MATRIX)
                # Anlık sanal av (flash spoof / fakeout) olmaktan %100 kurtulma kalkanı
                # =========================================================
                if is_crypto:
                    now_ts = time.time()
                    # 30 dakikadan eski pasif kuluçkaları periyodik temizle
                    for s_old, d_old in list(self.incubation_pool.items()):
                        if now_ts - d_old.get("last_seen", 0) > 1800:
                            del self.incubation_pool[s_old]

                    # 1. ŞERİT: SÜPER FÜZE (0 Gecikme - Fast Lane)
                    # FLOW, BOME, EIGEN, CYBER kalibresi: XR >= 1.30 VE CMF >= 0.15 VE RSI <= 66.0
                    is_super_missile = (
                        xray_val is not None and xray_val >= 1.30
                        and cmf >= 0.15
                        and vol_ratio >= 1.8
                        and 48.0 <= rsi <= 66.0
                    )
                    
                    if is_super_missile:
                        logger.info(f"🚀 [SÜPER FÜZE - 0 GECİKME] {sym} Saf kurumsal süpürme (XR: {xray_val:.2f}, CMF: {cmf:.2f}). Hızlı Şeritten ateşlendi!")
                        bot_thought_stream.add_throttled(
                            "🚀 Süper Füze (Hızlı Şerit)", sym,
                            f"Admin, {sym} tahtasında FLOW/BOME kalibresinde devasa kurumsal alıcı süpürmesi var (XR: {xray_val:.2f}, CMF: {cmf:.2f}). Pusu odasına sokulmadan, kârın ilk kaymağını almak için Hızlı Şeritten ateşlendi!",
                            "SUCCESS", cooldown_sec=180
                        )
                    else:
                        # 2. ŞERİT: PUSU / KULUÇKA ODASI (Incubation Watchlist)
                        if sym not in self.incubation_pool:
                            # İlk kez pusuya alındı
                            self.incubation_pool[sym] = {
                                "first_seen": now_ts,
                                "last_seen": now_ts,
                                "ticks": 1,
                                "initial_price": price,
                                "initial_cmf": cmf,
                                "initial_xr": xray_val or 1.0,
                                "initial_chg": chg_pct
                            }
                            logger.info(f"⏳ [PUSU ODASI BAŞLATILDI] {sym} Sinyal üretti ancak anlık fakeout kontrolü için kuluçkaya alındı. (İzleme Modu)")
                            bot_thought_stream.add_throttled(
                                "⏳ Pusu / Kuluçka Odası", sym,
                                f"Komutanım, {sym} için alım sinyali oluştu. Ancak anlık sahte iğne (fakeout) yememek için 15-30d pusu protokolü devrede! CMF ve Taker alıcıları tahtada tutunursa işleme gireceğim.",
                                "INFO", cooldown_sec=300
                            )
                            continue
                        else:
                            inc_data = self.incubation_pool[sym]
                            inc_data["last_seen"] = now_ts
                            inc_data["ticks"] += 1
                            time_in_pool = now_ts - inc_data["first_seen"]
                            
                            # Piyasa rejimine göre gereken kuluçka süresi (Analiz felci kırıldı: 60-90sn akıcı pusu):
                            # BULL: 60sn (1 dk), SIDEWAYS/CHOP: 90sn (1.5 dk / 2+ tick), BEAR: 150sn (2.5 dk)
                            cur_reg = regime_engine.current_regimes.get("CRYPTO", "SIDEWAYS")
                            req_inc_sec = 60.0 if cur_reg == "BULL" else (150.0 if cur_reg in ["BEAR", "CRASH"] else 90.0)
                            
                            # Tuzak / Sönme Kontrolü (Fakeout Buster):
                            # CMF negatife düştüyse veya XR çöktüyse veya fiyat %1'den fazla düştüyse:
                            xr_now = xray_val or 1.0
                            is_decayed = (cmf < -0.05) or (xr_now < 0.95) or (price < inc_data["initial_price"] * 0.99)
                            if is_decayed:
                                logger.warning(f"🚫 [PUSU İPTAL - SAHTE İĞNE SÖNDÜ] {sym} Alıcılar kaçtı, fakeout tespit edildi (CMF: {cmf:.2f}, XR: {xr_now:.2f}). Pusu havuzundan silindi!")
                                bot_thought_stream.add_throttled(
                                    "🚫 Sahte İğne Söndü", sym,
                                    f"{sym} kuluçka süresinde gücünü koruyamadı; alıcılar geri çekildi (CMF: {cmf:.2f}). Pusu havuzundan atıldı. Tek kuruş kaybetmeden tuzaktan kurtulduk!",
                                    "WARNING", cooldown_sec=300
                                )
                                del self.incubation_pool[sym]
                                continue
                                
                            # Süre ve tick tamamlandı mı?
                            if time_in_pool >= req_inc_sec and inc_data["ticks"] >= 2:
                                logger.info(f"💎 [KULUÇKA MEZUNU - TEYİTLİ BALİNA] {sym} {time_in_pool:.0f}sn boyunca gücünü korudu! Sahte iğne değil, teyitli trend. (+25 Puan)")
                                bot_thought_stream.add_throttled(
                                    "💎 Teyitli Balina Kırılımı", sym,
                                    f"Komutanım, {sym} {int(time_in_pool/60)} dakikalık pusu testinden geçti: CMF ve alıcılar (XR) tahtayı terk etmedi, sahte iğne riski elendi. "
                                    f"+25 puanla son kapılara (senaryo, Yüce Divan, Darwin, bütçe) gönderiyorum; sonucu ayrıca bildireceğim.",
                                    "SUCCESS", cooldown_sec=300
                                )
                                score += 25.0
                                del self.incubation_pool[sym]
                            else:
                                rem_sec = int(req_inc_sec - time_in_pool)
                                logger.debug(f"[PUSU DEVAM] {sym} Kuluçkada bekleniyor (Kalan: {rem_sec}sn, Ticks: {inc_data['ticks']})")
                                continue
            
            if alpha_bypass and not (score >= required_score):
                logger.info(f"💎 [VIP BYPASS] {sym} Kurumsal Alpha çok yüksek ({alpha_val:.2f}). Teknik baraj (Skor: {score:.1f}) aşıldı!")
            if ml_prob >= 0.70 and not _ml_bypass_safe:
                logger.warning(f"[ML BYPASS BLOKLANDI] {sym} ML=%{ml_prob*100:.0f} yüksek ancak RSI={rsi:.1f} veya chg=%{chg_pct:.1f} güvensiz. Bypass reddedildi. (Tepeden alma koruması)")

            # Hacim filtresi (Korku Zinciri Kırıldı)
            vol_penalty = 1.0
            if vol_ratio < min_vol and not is_vcp:
                if is_buy_signal:
                    vol_penalty = 0.8
                    bot_thought_stream.add_throttled(
                        "⚠️ Düşük Hacim", sym,
                        f"[{sym}] Hacim oranı {vol_ratio:.2f}x (standart altı): skor {score:.1f}, hacim cezası x{vol_penalty:g} uygulandı. Giriş kararı diğer kapılara bağlı.",
                        "INFO", cooldown_sec=120
                    )
                else:
                    # Yetersiz hacim mesajı analiz felci yaratmasın, sessizce geç
                    continue

            # En iyi varlığı (yarış liderini) takip et (Çöpleri ve Tuzakları Kazıdan Ele)
            cand_xr = float(data.get("xray_ratio") or 1.0)
            if score >= 5.0:
                # 🧬 DARWİNİZM DERSİ 2: TAKER BASKISI (XR >= 1.25) OLANLAR YARIŞTA EN TEPEDE!
                # FLOW, BOME, EIGEN, CYBER tecrübesi: Kurumsal süpürmesi olanlar öncelikli liderdir.
                weighted_score = score + (20.0 if (is_crypto and cand_xr >= 1.25) else 0.0)
                if not hasattr(self, "_current_best_candidate") or weighted_score > self._current_best_candidate.get("weighted_score", self._current_best_candidate["score"]):
                    self._current_best_candidate = {
                        "sym": sym, "score": score, "weighted_score": weighted_score,
                        "rsi": rsi, "vol": vol_ratio, "cmf": cmf, "price": price, "xr": cand_xr
                    }

            if not is_buy_signal:
                # 🧬 DARWİNİZM DERSİ 3: KAÇIRILAN ADAYLARI İZLE (Missed Opportunity Tracking)
                # Eğer varlıkta güçlü bir ivme veya hacim patlaması varsa ama barajın biraz altında kaldıysa Darwin'e bildir
                if (vol_ratio >= 1.6 and score >= (required_score - 3.5)) or ('is_flash_impulse' in locals() and is_flash_impulse):
                    try:
                        from services.engine.darwin_evolution_engine import darwin_evolution_engine
                        darwin_evolution_engine.record_missed_candidate(
                            symbol=sym,
                            score=score,
                            price=price,
                            reason=f"Baraj Altı ({score:.1f} < {required_score:.1f})",
                            indicators={"vol_ratio": vol_ratio, "rsi": rsi, "cmf": cmf_val, "is_crypto": is_crypto}
                        )
                    except Exception:
                        pass
                continue

            # O2 DÜZELTİLDİ: Piyasa başı açık pozisyon limiti kontrolü (Agresif Limit Aşımı)
            open_pos_in_market = sum(
                1 for p in live_trade_manager.positions.values()
                if p.status == "OPEN" and p.market == _mtype_local and settings.in_ledger(p)
            )
            # 🇹🇷 TR GERÇEK ADAYI: kâğıt defterin kotası/bütçesi/senaryo payı dolu olsa da TR'nin AYRI kotası (tr_live_max_positions) ve
            # bütçesi var. Böyle bir aday kâğıt limitlerinde elenmez; yalnız 'kâğıt dolu' işaretlenir ve TR kapısı reddederse gölgeye yazılır.
            _tr_candidate, _paper_full = False, ""
            if _paper_lane and settings.tr_live_entries:
                try:
                    from services.engine import tr_live_gate as _trg0
                    from services.engine.scenario_playbook import scenario_playbook as _spb0
                    _tr_candidate = (_spb0.tr_mode("CRYPTO")[0] != "KAPALI"
                                     and len(_trg0.live_positions(live_trade_manager.positions.values())) < int(settings.tr_live_max_positions)
                                     and _trg0.is_listed_on_tr(sym))
                except Exception:
                    _tr_candidate = False
            # Piyasa bazında maksimum pozisyon limiti: Kripto için 4 (Konsey kararı: Az ama öz), NASDAQ için 12
            # Kota TEK kaynaktan: settings.max_positions_for (order_router aynı değeri uygular; farklı sabitler
            # burada 'geçen' sinyalin router'da reddedilmesine yol açıyordu).
            max_pos_for_market = settings.max_positions_for(_mtype_local)
            
            # YEDEK İNİSİYATİF (4+2 Kripto Kuralı): Kullanıcı onayıyla, eğer fırsat kusursuzsa (score >= 23 veya ai_confidence > 0.74) +2 kapasite tanınır.
            # NOT: Puan sınırı 33'ten 23'e düşürüldü çünkü yeni 'Sniper/Erken Giriş' mantığı FOMO şişkinliğini sildiği için skorlar deflasyona uğradı.
            is_perfect_opportunity = score >= 23.0 or ml_prob > 0.74
            # (Eski +2 'yedek inisiyatif' kaldırıldı: order_router kotası bunu zaten reddediyordu.)
                
            if open_pos_in_market >= max_pos_for_market:
                slot_cleared = False
                
                # TIER-1 ÇÖZÜM: ACIMASIZ ZAMAN AŞIMI VE ROTASYON (TIME-DECAY LIQUIDATION)
                # Dışarıdaki fırsat devasa ise (score >= 22 veya ml_prob > 0.76) ve içerideki tahta 4 saattir ölü taklidi yapıyorsa ACIMASIZCA KES.
                if score >= 22.0 or ml_prob > 0.76:
                    current_time_ms = int(time.time() * 1000)
                    for pos_id, pos in list(live_trade_manager.positions.items()):
                        if pos.status == "OPEN" and pos.market == _mtype_local:
                            pos_age_hours = (current_time_ms - pos.entry_timestamp_ms) / (1000 * 60 * 60)
                            pnl_pct = getattr(pos, 'unrealized_pnl_pct', 0.0)
                            
                            # DOKTRİN REFORMU: Gerçek para güvenliği gereği içerideki açık işlemi dışarıdaki yeni aday için
                            # feda etmek / zorla kapatmak (CLOSED_FOR_ROTATION) YASAKLANDI.
                            # Pozisyon kendi TP ve Trailing Stop planına göre yaşar; kota dolduysa yeni aday gölgede izlenir.
                            pass

                if not slot_cleared and _tr_candidate:
                    _paper_full = f"kâğıt kota {open_pos_in_market}/{max_pos_for_market}"
                elif not slot_cleared:
                    msg = f"[MARKET LIMIT BLOCK] {sym} reddedildi. {_mtype_local} için maksimum ({open_pos_in_market}/{max_pos_for_market}) açık pozisyon limitine ulaşıldı."
                    logger.info(msg)
                    bot_thought_stream.add_throttled(
                        "🛡️ Kalkanlar Devrede", sym,
                        f"- Admin]: <span style='color:#f59e0b; font-weight:bold;'>{sym}</span> için {_mtype_local} kotamız dolu ({open_pos_in_market}/{max_pos_for_market}). İçeride feda edilecek (rotasyonluk) zayıf tahta da yok. Bekliyoruz.",
                        "INFO", cooldown_sec=300
                    )
                    try:
                        live_trade_manager.open_shadow_position(sym, "BUY", base_tp, base_sl, price, "Market Limit")
                    except Exception:
                        pass
                    continue

            # SİSTEM GENELİ MAKSİMUM POZİSYON LİMİTİ (GLOBAL LIMIT BLOCK)
            # DÜZELTME: total_open_pos tüm pazarları birlikte sayıyordu.
            # Bu yüzden 12 NASDAQ pozisyonu açıkken CRYPTO sinyalleri de "12/10 dolu" diye reddediliyordu.
            # Şimdi her pazar kendi limitiyle karşılaştırılıyor.
            if _mtype_local == "CRYPTO":
                market_open_pos = sum(1 for p in live_trade_manager.positions.values() if p.status == "OPEN" and p.market == "CRYPTO" and settings.in_ledger(p))
                current_max = settings.max_positions_for("CRYPTO")
            else:
                market_open_pos = sum(1 for p in live_trade_manager.positions.values() if p.status == "OPEN" and p.market == _mtype_local)
                current_max = settings.max_positions_for(_mtype_local)

            total_open_pos = market_open_pos  # Loglarda pazar bazlı göster

            if market_open_pos >= current_max and _tr_candidate:
                _paper_full = _paper_full or f"kâğıt kota {market_open_pos}/{current_max}"
            elif market_open_pos >= current_max:
                msg = f"[GLOBAL LIMIT BLOCK] {sym} reddedildi. {_mtype_local} için maksimum ({market_open_pos}/{current_max}) açık pozisyon limitine ulaşıldı."
                logger.info(msg)
                bot_thought_stream.add_throttled(
                    "🚧 Global Limit", sym,
                    f"- Admin]: <span style='color:#10b981; font-weight:bold;'>{sym}</span> radarımda ama <b>{_mtype_local}</b> portföy limiti dolu ({market_open_pos}/{current_max}). Nakit koruması aktif, izlemekle yetiniyorum.",
                    "WARNING", cooldown_sec=300
                )
                try:
                    experience_memory_engine.add_live_log(_mtype_local, "BLOCK", msg)
                    live_trade_manager.open_shadow_position(sym, "BUY", base_tp, base_sl, price, "Global Limit")
                except Exception:
                    pass
                continue


            # BÜTÇE LİMİT KONTROLÜ (Yalıtılmış Bütçe Mimarisi)
            is_crypto = _mtype_local == "CRYPTO"
            if is_crypto:
                total_invested = sum(
                    p.nominal_value for p in live_trade_manager.positions.values()
                    if (p.status == "OPEN" or (p.status == "PENDING_BROKER" and p.broker_order_id)) and p.market == "CRYPTO" and settings.in_ledger(p)
                )
                active_budget_limit = float(settings.crypto_paper_budget)
            else:
                total_invested = sum(
                    p.nominal_value for p in live_trade_manager.positions.values()
                    if (p.status == "OPEN" or (p.status == "PENDING_BROKER" and p.broker_order_id)) and p.market == _mtype_local
                )
                active_budget_limit = float(settings.stock_budget_usd)  # Alpaca (Hisse) bütçesi

            if total_invested >= active_budget_limit:
                if score >= required_score + 3.0:
                    logger.info(f"💎 [BUDGET OVERRIDE] {sym} Bütçe sınırında ancak efsanevi fırsat (Skor {score}). Minimal lot (x0.3) ile dahil olunuyor.")
                    bot_thought_stream.add_throttled(
                        "💎 Bütçe Kısıtlı Ama Fırsat Büyük", sym, 
                        f"Admin, {active_budget_limit}$ yalıtılmış bütçe tavanına ulaştık ama sistem nadir görülen {score:.1f} puanlık bir volatilite yakaladı. Güvenlik kurallarını esnetip riski x0.3'e düşürerek bu fırsatı portföye sızdırıyorum.", 
                        "SUCCESS", cooldown_sec=300
                    )
                    vol_penalty *= 0.3
                elif _tr_candidate:
                    _paper_full = _paper_full or f"kâğıt bütçe {total_invested:.0f}/{active_budget_limit:.0f}$"
                else:
                    msg = f"[BUDGET LIMIT BLOCK] {sym} reddedildi. {active_budget_limit}$ bütçe limitine ulaşıldı."
                    logger.info(msg)
                    try:
                        experience_memory_engine.add_live_log(_mtype_local, "BLOCK", msg)
                        live_trade_manager.open_shadow_position(sym, "BUY", base_tp, base_sl, price, "Budget Limit")
                    except Exception:
                        pass
                    continue

            # Mevcut açık pozisyon kontrolü
            open_pos = next((p for p in live_trade_manager.positions.values() if p.symbol.upper() == sym.upper() and p.status == "OPEN"), None)
            if open_pos:
                # 🧠 ML DESTEKLİ DİNAMİK KÂR KİLİTLEME (Alakasız Satış Önleme Doktrini)
                if open_pos.unrealized_pnl_pct >= 1.0:
                    # Kârdayken ML trend soğuması sezerse aceleyle piyasadan satmak yerine
                    # Trailing Stop'u sıkılaştırarak kârı kilitler
                    if open_pos.unrealized_pnl_pct >= 2.5 and ml_prob < 0.50:
                        lock_sl = round(open_pos.entry_price * 1.015, 8)
                        if lock_sl > open_pos.stop_loss_price:
                            open_pos.stop_loss_price = lock_sl
                            open_pos.trailing_stop_activated = True
                            live_trade_manager.save_state()
                            logger.info(f"🧠 [ML PROFIT LOCK] {sym} %{open_pos.unrealized_pnl_pct:.2f} kârda. Erken satış yerine SL kâra taşındı (${lock_sl}).")
                    elif (ml_prob < 0.25 and (rsi < 40.0 and cmf < -0.15)) and open_pos.unrealized_pnl_pct >= 1.0:
                        logger.info(f"🧠 [ML SMART EXIT] {sym} %{open_pos.unrealized_pnl_pct:.2f} kârda. Sert makro trend göçmesi (RSI:{rsi}, CMF:{cmf}). Kâr alındı.")
                        live_trade_manager.close_position(open_pos.id, "CLOSED_EARLY_ML")
                continue

            # ==========================================
            # 🎭 SENARYO OYUN KİTABI KAPISI (kâğıt + gerçek): kota oranı, nakit tabanı, elit skor
            # ==========================================
            try:
                from services.engine.scenario_playbook import scenario_playbook as _spb, entry_check as _spb_check
                _pb = _spb.get(_mtype_local)
                _pb_ok, _pb_why = _spb_check(_pb["scenario"], open_count=market_open_pos, quota=current_max,
                                             invested=total_invested, budget=active_budget_limit,
                                             score=float(score), required_score=float(required_score))
            except Exception as _pb_err:
                _pb, _pb_ok, _pb_why = {"scenario": "?", "tr_live": "ACIK", "tr_quality_bonus": 0.0}, True, f"HATA:{_pb_err}"
            if not _pb_ok and _tr_candidate:
                _paper_full = _paper_full or _pb_why        # senaryo kâğıt payını kısıtlıyor; TR'nin kendi senaryo modu (ELİT/AÇIK) ayrıca uygulanır
            elif not _pb_ok:
                msg = f"🎭 [SENARYO KAPISI] {sym} reddedildi: {_pb_why}"
                logger.info(msg)
                _narr.narrate(bot_thought_stream, "🎭 Senaryo: Nakit Korunuyor", sym, "BEKLİYORUM", _mtype_local, "INFO", 300,
                              facts={"score": score, "required": required_score, "vol": vol_ratio, "rsi": rsi, "chg": chg_pct},
                              gate="Senaryo oyun kitabı", reason=_pb_why,
                              need="bir pozisyon kapanıp yuva açılırsa veya piyasa senaryosu yükselirse",
                              now="gölge arenada izliyorum, rejim değişince yeniden değerlendireceğim")
                try:
                    experience_memory_engine.add_live_log(_mtype_local, "BLOCK", msg)
                    live_trade_manager.open_shadow_position(sym, "BUY", base_tp, base_sl, price, "Scenario Playbook")
                except Exception:
                    pass
                continue

            # ==========================================
            # MARKET REGIME NO-TRADE KALKANI (Tier-1 Skill)
            # ==========================================
            current_regime = regime_engine.current_regimes.get(_mtype_local, "SIDEWAYS")
            if _mtype_local == "CRYPTO" and current_regime in ["SIDEWAYS", "BEAR", "CRASH"] and not _paper_lane:
                if score < (required_score + 0.5):
                    msg = f"🛡️ [REGIME GUARD] Kripto {current_regime} rejiminde. Skor ({score}) yetersiz olduğu için ALIM REDDEDİLDİ."
                    logger.info(msg)
                    try:
                        experience_memory_engine.add_live_log(_mtype_local, "BLOCK", msg)
                    except Exception:
                        pass
                    continue
            
            # ==========================================
            # MEAN REVERSION (ORTALAMAYA DÖNÜŞ) MOTORU
            # ==========================================
            mean_rev_enabled = RISK_PARAMS.get("mean_reversion_enabled", False)
            mean_rev_rsi = RISK_PARAMS.get("mean_reversion_rsi_threshold", 28.0)
            
            is_mean_reversion_buy = False
            if mean_rev_enabled and not open_pos:
                if rsi < mean_rev_rsi and chg_pct <= -2.5 and vol_ratio < 1.0:
                    logger.info(f"[MEAN REVERSION] {sym} aşırı satım bölgesinde (RSI: {rsi:.1f}, Chg: %{chg_pct}). Tepki alımı tetikleniyor.")
                    is_mean_reversion_buy = True

            # ==========================================
            # İSTATİSTİKSEL ARBİTRAJ (PAIRS TRADING) MOTORU
            # ==========================================
            arb_enabled = RISK_PARAMS.get("arbitrage_enabled", False)
            arb_gap = RISK_PARAMS.get("arbitrage_gap_threshold_pct", 2.0)
            pairs = RISK_PARAMS.get("correlation_pairs", {})
            
            is_arbitrage_buy = False
            if arb_enabled and not open_pos and sym in pairs:
                peer_sym = pairs[sym]
                if peer_sym in market_data:
                    peer_chg = market_data[peer_sym].get("change_pct", 0.0)
                    if peer_chg - chg_pct >= arb_gap:
                        logger.info(f"[ARBITRAGE] {peer_sym} (+%{peer_chg}) yükseldi ancak {sym} (+%{chg_pct}) geride kaldı. Arbitraj alımı tetikleniyor.")
                        is_arbitrage_buy = True

            # ==========================================
            # ALIM TETİKLEMESİ & DİNAMİK SERMAYE TAHSİSİ
            # ==========================================
            if (is_buy_signal or is_mean_reversion_buy or is_arbitrage_buy) and not open_pos:
                
                # ==========================================
                # ŞARJÖR SOĞUTMA (COOLDOWN) KALKANI
                # ==========================================
                current_time = time.time()
                if not hasattr(self, "_last_trade_time"):
                    self._last_trade_time = 0

                # DİNAMİK ŞARJÖR SOĞUTMA (SNIPER COOLDOWN) — KOMİTE +2 ÖNERİSİ
                if _mtype_local == "CRYPTO":
                    _cooldown_seconds = 10
                elif _mtype_local == "NASDAQ":
                    _cooldown_seconds = 15
                else:
                    _cooldown_seconds = 10

                if (current_time - self._last_trade_time) < _cooldown_seconds:
                    remaining = int(_cooldown_seconds - (current_time - self._last_trade_time))
                    msg = f"⏳ [COOLDOWN] {sym} sinyal üretti ancak şarjör soğuma süresinde (Kalan: {remaining}sn / {_mtype_local} için {_cooldown_seconds}sn)."
                    logger.info(msg)
                    bot_thought_stream.add_throttled("⏳ Şarjör Soğutuluyor", "SYSTEM", f"Piyasanın son işlemime tepkisini ölçüyorum. {sym} fırsatı var ancak {remaining} saniye bekleyeceğim.", "WARNING", cooldown_sec=180)
                    continue

                dyn_cap = live_trade_manager.get_dynamic_position_capital(sym)
                qty_mult = mem_check.get("qty_multiplier", 1.0)

                # Tüm lot çarpanları
                qty_mult *= regime_lot_multiplier
                qty_mult *= corr_lot_mult       # Korelasyon cezası
                qty_mult *= fg_lot_penalty      # F&G cezası
                qty_mult *= ml_lot_mult         # Erken hesaplanan ML cezası/ödülü

                if ml_action == "EXECUTE_REWARD":
                    logger.info(f"[ML REWARD] {sym} Win:%{ml_prob*100:.1f} — Lot x{ml_lot_mult}")

                if is_strong_obv_rs and current_mode in ["NORMAL", "TIGHT"]:
                    qty_mult *= 1.20
                elif cmf < -0.05:
                    qty_mult *= 0.80

                if trend_conflict:
                    # KONSEY KARARI: Hisselerde çakışma (conflict) daha tolere edilebilir
                    qty_mult *= (0.70 if is_crypto else 0.90)

                qty_mult = max(0.2, min(qty_mult, 3.0))  # Güvenli sınır

                if qty_mult != 1.0:
                    dyn_cap = round(dyn_cap * qty_mult, 2)
                    logger.info(f"[LOT ÇARPANI] {sym} {qty_mult:.2f}x → Bütçe:${dyn_cap}")

                # Özel Strateji Tag'leri ve İnce Ayar
                strategy_tag = "NORMAL_TREND"
                # Strateji TP/SL ince ayari (Ortalamaya donus / Arbitraj ovride)
                if is_mean_reversion_buy:
                    strategy_tag = "MEAN_REVERSION"
                    # Ortalamaya donus icin daha dar TP (kisa sure icin)
                    base_tp = min(base_tp, 2.5)
                    base_sl = min(base_sl, 1.2)
                elif is_arbitrage_buy:
                    strategy_tag = "STATISTICAL_ARBITRAGE"
                    base_tp = min(base_tp, 1.5)
                    base_sl = min(base_sl, 0.8)
                
                if _paper_lane:
                    strategy_tag = "PAPER_MUAZZAM"

                # Yapay Zeka (LLM) Bonusuna Gore TP Esnetme (max %50 orijinal TP uzatmasi)
                if llm_sentiment_bonus > 0:
                    stretch = min(base_tp * 0.5, 1.5)  # Mevcut TP'nin %50si veya en fazla %1.5
                    base_tp += stretch
                    logger.info(f"[DYNAMIC TP STRETCH] {sym} icin LLM Duygusu guclu. TP hedefi %{base_tp:.1f} seviyesine esnetildi.")

                # Rejim Sermaye Carpani uygula (Mega Boga -> x1.5, Bear -> x0.5)
                _regime_cap_mult = _rp.get("capital_mult", 1.0)

                # Cüretkar (Audacious) AI Sentiment Çarpanı
                audacious_mult = data.get("audacious_multiplier", 1.0)
                
                # Kelly Criterion Çarpanı (Kasa Yönetimi)
                kelly_mult = kelly_engine.calculate_multiplier(live_trade_manager.trade_history)
                
                dyn_cap = dyn_cap * _regime_cap_mult * audacious_mult * kelly_mult
                # 🏛️ KONSEY DİNAMİK LOT ÇARPANI — Spike/CMF/Gece/Temiz Setup
                dyn_cap = dyn_cap * _council_lot_mult
                if _paper_lane:
                    dyn_cap = round(dyn_cap * 0.5, 2)  # kâğıt şeridi: deneysel boyut yarıya
                if _council_lot_mult != 1.0:
                    logger.info(f"🏛️ [KONSEY-CAP] {sym} dyn_cap x{_council_lot_mult:.2f} → {dyn_cap:.1f} USDT ({_council_note})")

                # ═══════════════════════════════════════════════════════════
                # 7'Lİ YÜCE DİVAN (ORACLE) ONAY KATMANI
                # ═══════════════════════════════════════════════════════════
                divan_result = await yuce_divan.get_council_decision(sym, score, rsi, vol_ratio)
                if not divan_result["approved"]:
                    bot_thought_stream.add_throttled("YÜCE DİVAN", sym, divan_result["admin_msg"], level="WARNING", cooldown_sec=60)
                    logger.warning(f"[YUCE DIVAN BLOCKED] {sym} -> {divan_result['admin_msg']}")
                    continue # İnfazı iptal et ve sıradaki fırsata geç
                
                # ═══════════════════════════════════════════════════════════
                # 8. DARWİNCİ OTONOM EVRİM & DURUŞ (DEFANS / NAKİT KORUMA vs ATAK)
                # ═══════════════════════════════════════════════════════════
                from services.engine.darwin_evolution_engine import darwin_evolution_engine
                darwin_xr = float(data.get("xray_ratio", 1.0) or data.get("xray", 1.0) or 1.0)
                darwin_chg = float(data.get("change_pct", 0.0) or data.get("change_24h", 0.0) or 0.0)
                if _paper_lane:
                    darwin_ok, darwin_reason, darwin_adj = True, "PAPER_MUAZZAM şeridi: Darwin duruşu atlandı (gölge kayıt)", {}
                else:
                    darwin_ok, darwin_reason, darwin_adj = darwin_evolution_engine.evaluate_opportunity_safeguard(
                        symbol=sym,
                        score=float(score),
                        volume_ratio=float(vol_ratio),
                        xray_ratio=darwin_xr,
                        change_24h=darwin_chg
                    )
                if not darwin_ok:
                    _narr.narrate(bot_thought_stream, "🧬 DARWIN DEFANS", sym, "YAKIN TAKİP", _mtype_local, "WARNING", 120,
                                  facts={"score": score, "required": required_score, "vol": vol_ratio, "xr": darwin_xr, "rsi": rsi, "chg": darwin_chg},
                                  gate=f"Darwin duruşu ({darwin_evolution_engine.get_active_stance()})", reason=darwin_reason,
                                  need=str((darwin_adj or {}).get("need") or ""), momentum_view=True,
                                  now="girmedim; tahtayı yakın takipte tutuyorum, eksik şart tamamlanırsa bir sonraki taramada yeniden değerlendireceğim")
                    logger.warning(f"[DARWIN STANCE BLOCKED] {sym} -> {darwin_reason}")
                    continue

                if darwin_adj.get("capital_mult"):
                    dyn_cap = round(dyn_cap * darwin_adj["capital_mult"], 2)
                    logger.info(f"[DARWIN LOT ADJ] {sym} sermaye katsayısı: {darwin_adj['capital_mult']}x -> ${dyn_cap}")

                # YÜCE DİVAN VE DARWIN ONAYLADI! Ancak henüz mesaj atmıyoruz, işlemin borsada açılmasını (process_order) bekleyeceğiz.
                llm_lot_mult = 1.0
                logger.debug(f"[AUTO-RUNNER] {sym} kantitatif filtreleri, Yüce Divan ve Darwin onayını geçti. İnfaz başlatılıyor.")

                logger.info(f"⚡ [EXECUTION] {sym} Final Bütçe: ${dyn_cap:.2f} (Rejim x{_regime_cap_mult}, Cüretkar x{audacious_mult}, Astra/Gemini x{llm_lot_mult})")

                # Mutlak Fiyat Hedefleri (Absolute Prices) - Dinamik ATR & Volatilite Bazlı
                # 📐 Dinamik bant: varlığın günlük oynaklığı (vol_d) + router'ın ölçtüğü piyasa yönü -> varlığa özel TP/SL
                try:
                    from services.engine.rank_bridge import get_row as _gr_band
                    _band_tape = ((_gr_band(sym, max_age=300.0) or {}).get("band") or {}).get("tape")
                except Exception:
                    _band_tape = None
                dyn_tp_pct, dyn_sl_pct = calculate_atr_based_tp_sl(
                    entry_price=price,
                    atr_value=atr_absolute,
                    atr_pct=atr_pct,
                    side="BUY",
                    is_crypto=is_crypto,
                    risk_mode=settings.current_risk_mode,
                    regime=_regime_profile.get("regime", "SIDEWAYS"),
                    symbol=sym,
                    vol_d=data.get("vol_d"),
                    tape=_band_tape,
                )
                target_tp_price = round(price * (1 + (dyn_tp_pct / 100.0)), 4)
                target_sl_price = round(price * (1 - (dyn_sl_pct / 100.0)), 4)
                logger.info(f"🎯 [TARGETS] {sym} Giriş: ${price:.2f} -> TP: ${target_tp_price:.2f} (+%{dyn_tp_pct}) | SL: ${target_sl_price:.2f} (-%{dyn_sl_pct})")

                # ⚖️ VOLATİLİTE PARİTESİ (Kripto Tavanı: Maks $100-$135, Majör $250)
                if is_crypto:
                    is_major_crypto = sym in ["BTCUSDT", "ETHUSDT", "BTC", "ETH", "SOLUSDT", "SOL"]
                    c_cap = 250.0 if is_major_crypto else (100.0 if atr_pct >= 3.5 else 135.0)
                    if dyn_cap > c_cap:
                        logger.info(f"⚖️ [VOLATİLİTE PARİTESİ] {sym} Bütçe ${dyn_cap:.2f} -> ${c_cap:.2f} tavanına çekildi.")
                        dyn_cap = c_cap

                final_qty = round(dyn_cap / price, 4)
                if final_qty <= 0.0:
                    logger.warning(f"🚨 [BUDGET SHIELD] {sym} Final Bütçe $0. Miktar 0 olduğu için pas geçiliyor.")
                    bot_thought_stream.add_throttled("CEPHANE YETERSİZ", sym, f"Komutanım, {sym} için Konsey onay verdi ancak kasada yeterli bakiye (Cephane) olmadığı için işlem AÇILAMADI!", level="ERROR", cooldown_sec=60)
                    continue

                signal = WebhookSignal(
                    passphrase=settings.passphrase,
                    action="BUY",
                    symbol=sym,
                    price=price,
                    quantity=final_qty,
                    take_profit=target_tp_price,
                    stop_loss=target_sl_price,
                    account_equity=dyn_cap,
                    market_position="long",
                    timestamp_ms=int(time.time() * 1000),
                    indicators={
                        "rsi": rsi,
                        "volatility": atr_pct,
                        "atr_pct": atr_pct,
                        "atr_value": atr_absolute,
                        "volume_ratio": vol_ratio,
                        "xray": xray_check_val,
                        "xray_ratio": xray_check_val,
                        "is_missile": is_missile_candidate,
                        "cmf": cmf,
                        "rs_score": rs_score,
                        "supertrend_bullish": supertrend_bullish,
                        "trend_conflict": trend_conflict,
                        "adx": adx,
                        "stoch_k": stoch_k
                    },
                    macro_tags=[f"STRATEGY_{strategy_tag}", f"SCORE_{score}_OF_8", f"MODE_{current_mode}"] + (["MISSILE_CANDIDATE", "🚀 FÜZE ADAYI"] if is_missile_candidate else [])
                )
                if self.is_running:
                    res = {}
                    if not ha_manager.is_leader:
                        logger.warning(f"💤 [HA STANDBY] {sym} fırsatı yakalandı (Puan: {score}/8) ancak bu Node LİDER olmadığı için işleme girilmiyor.")
                        res = {"status": "skipped", "reason": "HA_STANDBY"}
                    else:
                        # 🇹🇷 BİNANCE TR GERÇEK GİRİŞ (kullanıcı politikası, tr_live_gate): şerit tetiği + varlık Binance TR'de listeli + NET hedef >= %4 +
                        # TAM kapılar (hafıza karantinası, Darwin duruşu, rejim, şeridin -2 gevşetmesi OLMADAN tam skor baraji) + kota/bütçe.
                        # Geçmezse eskisi gibi gölge defterine (kâğıt) yazılır; router bütçe/kota/listeyi ayrıca yeniden doğrular.
                        _tr_go, _tr_why = False, ""
                        if _paper_lane and settings.tr_live_entries:
                            try:
                                from services.engine import tr_live_gate as _trg
                                _d_ok, _d_why, _ = darwin_evolution_engine.evaluate_opportunity_safeguard(
                                    symbol=sym, score=float(score), volume_ratio=float(vol_ratio), xray_ratio=darwin_xr, change_24h=darwin_chg)
                                # Bütçeyi bot yönetir: gerçek serbest TRY bakiyesi + kalan tavan; bölüşüm fırsat kalitesine göre dinamik.
                                _q = _trg.quality_from_score(float(score), float(required_score))
                                _tr_mode = str(_pb.get("tr_live", "ACIK"))
                                _q_eff = min(1.0, _q + float(_pb.get("tr_quality_bonus", 0.0)))   # MEGA BOĞA: tavanlar içinde daha büyük pay
                                _caps = _trg.live_capacity(live_trade_manager.positions.values(), _q_eff)
                                _tr_go, _tr_why = _trg.decide(
                                    enabled=True, listed=_trg.is_listed_on_tr(sym), mem_safe=bool(mem_check.get("is_safe", True)),
                                    darwin_ok=bool(_d_ok), regime=str(current_regime), score=float(score), required_score=float(required_score),
                                    tp_pct=float(dyn_tp_pct), cost_pct=float(settings.crypto_round_trip_cost_pct),
                                    caps=_caps, usdtry=_caps["usdtry"],
                                    min_net_tp=float(settings.tr_live_min_net_tp_pct), darwin_regime=str(getattr(_dw, "_last_known_regime", "") or ""),
                                    tr_mode=_tr_mode, quality=_q)
                                _q = _q_eff
                                if not _tr_go:
                                    logger.info(f"[TR LIVE] {sym}: gerçek giriş kapısı kapalı ({_tr_why}) -> kâğıt şeridi.")
                            except Exception as _tr_err:
                                _tr_go, _tr_why = False, f"HATA:{_tr_err}"
                                logger.error(f"[TR LIVE] {sym}: kapı değerlendirilemedi ({_tr_err}); GÜVENLİ taraf: kâğıt şeridi.")
                        if _tr_go:
                            signal.indicators["tr_live"] = True
                            signal.indicators["tr_live_quality"] = round(_q, 3)
                            logger.warning(f"🇹🇷 [TR LIVE ADAY] {sym}: tüm gerçek-para kapıları geçti (skor {score}/{required_score}, kalite {_q:.2f}, "
                                           f"net hedef %{float(dyn_tp_pct) - float(settings.crypto_round_trip_cost_pct):.2f}, ayrılacak ~{_caps['alloc_try']:.0f} TL, "
                                           f"kalan bütçe {_caps['remaining_try']:.0f} TL). Router'a gönderiliyor.")
                            res = await asyncio.to_thread(process_order, signal)
                        elif _paper_lane and _paper_full:
                            # TR adayıydı ama gerçek kapı reddetti ve kâğıt defter dolu: kâğıt pozisyon AÇILMAZ, öğrenme için gölgeye yazılır.
                            logger.info(f"[KÂĞIT ŞERİT] {sym}: TR kapısı kapalı ({_tr_why}) ve {_paper_full} -> gölge deftere yazılıyor.")
                            _sh = await asyncio.to_thread(live_trade_manager.open_shadow_position, sym, "BUY", dyn_tp_pct, dyn_sl_pct, price, "PAPER_FULL_TR_REJECTED", "CRYPTO")
                            res = {"status": "shadow_success", "reason": "PAPER_FULL_TR_REJECTED"} if _sh else {"status": "rejected", "reason": f"PAPER_FULL:{_paper_full}"}
                        elif _paper_lane:
                            # Kâğıt şeridi (kullanıcı kararı: kâğıt modda TAM OTONOM al-sat): Binance TR'de gerçek girişe uymayan muazzam fırsat
                            # (TR'de listeli değil / kapı kapalı / bütçe yok) KÂĞIT pozisyon olarak alınır ve dinamik çıkışla yönetilir.
                            # Router PAPER'da broker'a HİÇ emir göndermez (tr_live bayrağı yok). Reddedilirse (kâğıt defter dolu vb.)
                            # öğrenme verisi kaybolmasın diye eskisi gibi gölge deftere yazılır.
                            res = await asyncio.to_thread(process_order, signal)
                            if res.get("status") != "success":
                                _why_paper = res.get("reason") or res.get("message") or res.get("status")
                                logger.info(f"[KÂĞIT ŞERİT] {sym}: kâğıt pozisyon açılamadı ({_why_paper}) -> gölge deftere yazılıyor.")
                                _sh = await asyncio.to_thread(live_trade_manager.open_shadow_position, sym, "BUY", dyn_tp_pct, dyn_sl_pct, price, "PAPER_MUAZZAM_LANE", "CRYPTO")
                                res = {"status": "shadow_success", "reason": "PAPER_MUAZZAM_LANE"} if _sh else {"status": "rejected", "reason": f"PAPER_LANE_REJECTED:{_why_paper}"}
                        else:
                            res = await asyncio.to_thread(process_order, signal)
                        # BÜYÜK BUG FİXİ: Global Cooldown SADECE işlem başarıyla AÇILDIYSA tetiklenir!
                        if res.get("status") in ["success", "paper_success", "shadow_success", "ok", "executed"]:
                            self._last_trade_time = current_time
                            bot_thought_stream.add_throttled("YÜCE DİVAN", sym, divan_result["admin_msg"], level="SUCCESS", cooldown_sec=60)
                            _where = ("GERÇEK Binance TR" if _tr_go else ("gölge arena (öğrenme)" if res.get("status") == "shadow_success"
                                                                          else ("kâğıt defter" if _paper_lane or settings.is_paper else "canlı hesap")))
                            _narr.narrate(bot_thought_stream, "✅ Giriş Yapıldı", sym, f"GİRDİM ({_where})", _mtype_local, "SUCCESS", 60,
                                          facts={"score": score, "required": required_score, "vol": vol_ratio, "xr": xray_check_val, "rsi": rsi, "chg": chg_pct},
                                          gate="tüm kapılar geçti", reason=f"hedef +%{dyn_tp_pct:.2f}, stop -%{dyn_sl_pct:.2f}, bütçe ${dyn_cap:.0f}",
                                          momentum_view=True,
                                          now="pozisyonu iz sürücü ve dinamik çıkışla yönetiyorum; stop'u kâra taşıdığımda haber vereceğim")
                            
                            # YENİ ÖZELLİK: Komutanın istediği detaylı SAVAŞ EMRİ / HAREKAT RAPORU
                            asyncio.create_task(active_trade_reporter.generate_and_store_report(
                                symbol=sym,
                                price=price,
                                tp1=target_tp_price,
                                tp2=price * (1 + ((dyn_tp_pct * 1.5) / 100.0)), # Örnek 2. TP Hedefi
                                sl=target_sl_price,
                                action="BUY"
                            ))
                        else:
                            reason = res.get('reason', 'UNKNOWN_REASON')
                            msg_detail = res.get('message', '')
                            err_str = f"{reason}" + (f" - {msg_detail}" if msg_detail else "")
                            bot_thought_stream.add_throttled("BORSA REDDETTİ", sym, f"Konsey füzeyi ateşledi ancak borsa/broker işlemi reddetti (Hata veya limit): {err_str}", level="ERROR", cooldown_sec=60)
                            
                            # YENİ ÖZELLİK: Reddedilen işlemler de Admin paneline "Operasyon İptal Edildi" olarak düşsün
                            asyncio.create_task(active_trade_reporter.generate_and_store_report(
                                symbol=sym,
                                price=price,
                                tp1=0, tp2=0, sl=0,
                                action="BUY",
                                status="REJECTED",
                                error_msg=err_str
                            ))
                    # Y1 AUTO-RUNNER için journal kaydı (process_order içinde de yapılıyor, burada ek log)
                    logger.info(f"[AUTO-RUNNER EXECUTED] {sym} BUY @ ${price:.2f} | Score: {score}/8 | Result: {res.get('status')}")
                    executed_triggers.append({
                        "symbol": sym,
                        "action": "BUY",
                        "price": price,
                        "score": f"{score}/8",
                        "result": res
                    })
                else:
                    logger.info(f"[AUTO-RUNNER VIRTUAL] {sym} BUY sinyali üretildi (Skor: {score}/8), ancak Otonom Al-Sat KAPALI olduğu için işleme girilmedi.")
                    # Virtual execution for UI/Analytics purposes
                    executed_triggers.append({
                        "symbol": sym,
                        "action": "BUY_VIRTUAL",
                        "price": price,
                        "score": f"{score}/8",
                        "result": {"status": "VIRTUAL_SKIPPED"}
                    })
                    
                # === FIX-2: Timestamp kaydet (string değil) — Cooldown için ===
                self.last_evaluated_signals[sym] = time.time()
                # === PROFIT ADVISOR OTOMATIK TETIKLEYiCi ===
                self._closed_trades_since_last_advisor += 1
                if self._closed_trades_since_last_advisor >= self._profit_advisor_interval:
                    self._closed_trades_since_last_advisor = 0
                    try:
                        from services.agents.profit_advisor_agent import profit_advisor_agent
                        report = await asyncio.to_thread(profit_advisor_agent.generate_full_report)
                        sizing = report.get("position_sizing", {})
                        rotation = report.get("strategy_rotation", {})
                        logger.info(
                            f"[PROFIT ADVISOR AUTO] {self._profit_advisor_interval} islem sonrasi analiz:\n"
                            f"  Pozisyon Boyutu: {sizing.get('action','?')} ({sizing.get('recommendation','?')})\n"
                            f"  Strateji: {rotation.get('recommended_strategy','?')} "
                            f"(Win={rotation.get('win_rate_by_strategy',{}).get(rotation.get('recommended_strategy',''),0):.0%})"
                        )
                    except Exception as pa_err:
                        logger.warning(f"[PROFIT ADVISOR AUTO ERROR] {pa_err}")
                        
        # KULLANICI İSTEĞİ: Bot Düşünce Akışı (Thought Stream) Admin ile konuşan, öngörülerini aktaran akıcı bir yapıda olmalı.
        if hasattr(self, "_current_best_candidate") and self._current_best_candidate["sym"]:
            best = self._current_best_candidate
            sym = best["sym"]
            sc = best["score"]
            rsi = best["rsi"]
            vol = best["vol"]
            
            # [R16] Eskiden rastgele kalıp cümleler + ölçülmeyen iddialar yazılıyordu (hacim>1.2 için 'kurumsal balina girişi' iddiası
            # için, "fiyatı dibi gördü" RSI<=35 için, "ML motorundan son teyit bekliyorum", skor 35'lik ölçekte iken "x/8"). Artık yalnız
            # ölçülen değerler ve GERÇEK engel cümleye girer; aynı girdiye her seferinde aynı cümle (deterministik).
            block_r = best.get("block_reason", "")
            rsi_note = ("aşırı satım bölgesi (dönüş teyidi yok)" if rsi <= 35 else
                        ("aşırı alım bölgesi (tepeden alım riski)" if rsi > 70 else "nötr RSI bölgesi"))
            status = (f"henüz girilmedi: {block_r}" if block_r else
                      ("giriş kapıları değerlendiriliyor (kota, kayıp koruması, son kural kontrolü)" if sc >= 2.0 else "skor giriş eşiğinin altında, izlemede"))
            styled_sym = f"<b>{sym}</b>"
            thought = (f"{styled_sym} izleme listesinin başında: otonom skor {sc:.1f}, RSI {rsi:.1f} ({rsi_note}), hacim {vol:.2f}x. "
                       f"Durum: {status}.")
            
            if sc >= 2.0:
                if sym not in self.virtual_paper_trades and sym not in live_trade_manager.positions:
                    # YZ Skorunu (0 - 35) Yüzdelik Güven Skoruna (0 - 100) Normalize Et (Orantısal Sorun Çözümü)
                    # Score 12 = ~%34, Score 20 = ~%57, Score 30+ = ~%85+
                    normalized_conf = min(99.9, max(5.0, (sc / 35.0) * 100.0))
                    
                    # Eğer çok nadir olan Kusursuz Fırtına (Score > 25) varsa %85-99 arası göster
                    if sc >= 25.0:
                        normalized_conf = min(99.9, 85.0 + ((sc - 25.0) * 1.5))
                        
                    self.virtual_paper_trades[sym] = {
                        "entry_price": best.get("price", 0.0),
                        "timestamp": now_ts,
                        "score": sc,
                        "confidence_score": round(normalized_conf, 1),
                        "block_reason": block_r or "teyit beklemesi",
                        "indicators": {"rsi": rsi, "volume_ratio": vol}
                    }
                    self._save_virtual_trades()
            
            # Sadece sembol değiştiğinde veya 120 sn geçtiğinde logla (Tekrarı önlemek için)
            if getattr(self, "_last_thought_symbol", "") != sym:
                cooldown = 15 # Sembol değiştiyse hızlı bildir
                self._last_thought_symbol = sym
            else:
                cooldown = 120 # Aynı sembolse spam yapma
            
            logger.info(f"[THOUGHT STREAM] Adding thought for {sym} to bot_thought_stream. Score: {sc}")
            bot_thought_stream.add_throttled("🧠 Zeka Motoru", sym, f"[{sym}] {thought}", "INFO", cooldown_sec=cooldown)
        else:
            # En iyi aday bulunamadı (Tüm varlıklar kalkanlara takıldı veya fırsat yok)
            open_pos_count = len([p for p in live_trade_manager.positions.values() if p.status == "OPEN"])
            if open_pos_count >= int(settings.quota_total):
                bot_thought_stream.add_throttled("🤖 YÜCE DİVAN YZ (Portföy Dolu)", "SİSTEM", f"Portföy kapasitesi tam dolu ({open_pos_count}). Yeni sinyal aramıyorum, mevcut kârları maksimize etmeye ve yönetmeye odaklandım.", "INFO", cooldown_sec=60)
            else:
                # Hedefler panelin dinamik listesinden (rank_bridge, tek kaynak) gelir; iç 'sniper' sıralaması karantinalı/endeks
                # satırları (ör. VIX hacim 0x) gösterip listeyle çelişiyordu. Bu turda karantinaya takılanlar dışarıda.
                from services.engine import rank_bridge as _rb

                def _desc(r):
                    s_ = r["symbol"]
                    d_ = market_data_raw.get(s_) or {}
                    parts_ = [f"#{r.get('rank_index')} {r.get('market')}"]
                    if d_.get("rsi") is not None:
                        parts_.append(f"RSI:{float(d_['rsi']):.1f}")
                    if d_.get("volume_ratio") is not None:
                        parts_.append(f"Vol:{float(d_['volume_ratio']):.2f}x")
                    return f"{s_} ({', '.join(parts_)})"

                _pod = _rb.top(3, eligible_only=True, exclude=_blocked_now)
                _head = [] if _pod else _rb.top(3, eligible_only=False, exclude=_blocked_now)
                if _pod:
                    msg = (f"Dinamik listedeki podyum adayları (giriş kapısı açık): {', '.join(_desc(r) for r in _pod)}. "
                           f"Son kontroller (kota, kayıp koruması, makro onay) geçerse tetiğe basacağım.")
                    bot_thought_stream.add_throttled("🎯 YÜCE DİVAN YZ (Dinamik Hedef Takibi)", "SİSTEM", msg, "INFO", cooldown_sec=120)
                elif _head:
                    msg = (f"Podyum şu an boş. Dinamik listenin ilk sıraları {', '.join(_desc(r) for r in _head)} giriş kapısından geçmiyor "
                           f"(geç kalınmış/bloklu). Uygun aday oluşana kadar bekliyorum.")
                    bot_thought_stream.add_throttled("🎯 YÜCE DİVAN YZ (Dinamik Hedef Takibi)", "SİSTEM", msg, "INFO", cooldown_sec=120)
                else:
                    bot_thought_stream.add_throttled("🤖 YÜCE DİVAN YZ (Pusu Modu)", "SİSTEM", "Piyasayı tarıyorum. Katı filtrelerimden geçen kusursuz bir kurulum oluşmasını bekliyorum.", "INFO", cooldown_sec=120)

        return executed_triggers

tv_auto_runner = TradingViewAutoStrategyRunner()
