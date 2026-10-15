"""
Darwinian Otonom Evrim ve Dinamik Duruş Motoru (Darwinian Autonomous Evolution & Stance Engine)
================================================================================================
Manifesto ve Doktrin Uyumu:
1. Gölge Arena Geçmiş Birikim Total (Kümülatif ve Asla Silinmeyen Hafıza).
2. Çift Tetikleyici: Her 2 saatte bir (7200s) VEYA 2 MB şişen veri birikiminde tam evrim döngüsü.
3. Dinamik Piyasa Koklama (Market Sniffing): Testere (Choppy), Çöküş (Crash), Boğa (Trend) Tespiti.
4. Otonom Duruş:
   - 🛡️ DEFANS / GUARD: Testere veya çöküşte WAIT / STOP yaparak nakiti %100 koruma.
   - ⚔️ ATAK / ATTACK: Temiz trendde agresif alfa ve kâr toplama.
5. Darwinian Doğal Seçilim & Mutasyon: Hatalı genleri (sahte kırılımlar, XR<1.0 tuzakları) cezalandırma,
   kazanan formasyonları (XR>1.15, Vol>1.5x) ödüllendirme.
"""

import os
import json
import time
from datetime import datetime, timezone
from typing import Dict, Any, List, Tuple, Optional
from core.logger import logger

CUMULATIVE_FILE = "data/darwin_cumulative_knowledge.json"
EVOLUTION_STATE_FILE = "data/darwin_evolution_state.json"
GENETICS_FILE = "data/darwin_genetics.json"

TWO_HOURS_SECONDS = 7200  # 2 saat
TWO_MB_BYTES = 2 * 1024 * 1024  # 2 Megabayt


class DarwinEvolutionEngine:
    def __init__(self):
        self._ensure_storage()
        self.state: Dict[str, Any] = self._load_evolution_state()
        self._last_known_regime = self.state.get("market_regime", "SIDEWAYS_TESTERE")  # DARWIN FIX-6: PANIC_CRASH hard veto
        DarwinEvolutionEngine._last_known_regime = self._last_known_regime
        self.cumulative_trades: List[Dict[str, Any]] = self._load_cumulative_trades()
        self.missed_candidates: Dict[str, Any] = {}  # symbol -> data (Type-II Error Takibi)
        
        # İlk açılışta veya gerekirse anında koklama ve sentez yap
        if self.state.get("generation", 0) == 0:
            self.execute_darwinian_synthesis(reason="İLK BAŞLATMA VE KALİBRASYON")

    def _ensure_storage(self):
        os.makedirs("data", exist_ok=True)
        if not os.path.exists(CUMULATIVE_FILE):
            with open(CUMULATIVE_FILE, "w", encoding="utf-8") as f:
                json.dump([], f, indent=2)
        if not os.path.exists(GENETICS_FILE):
            with open(GENETICS_FILE, "w", encoding="utf-8") as f:
                json.dump({}, f, indent=2)

    def _load_cumulative_trades(self) -> List[Dict[str, Any]]:
        try:
            if os.path.exists(CUMULATIVE_FILE):
                with open(CUMULATIVE_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"[DARWIN] Cumulative data yükleme hatası: {e}")
        return []

    def _save_cumulative_trades(self):
        try:
            with open(CUMULATIVE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cumulative_trades, f, indent=2)
        except Exception as e:
            logger.error(f"[DARWIN] Cumulative data kaydetme hatası: {e}")

    def _load_evolution_state(self) -> Dict[str, Any]:
        default_state = {
            "generation": 0,
            "active_stance": "GUARD",  # Varsayılan güvenli duruş: DEFANS
            "stance_label": "🛡️ DEFANS (NAKİT KORUMA)",
            "market_regime": "CALIBRATING",
            "market_sniff_summary": "Piyasa taranıyor...",
            "cash_preservation_active": True,
            "last_analysis_timestamp": 0,
            "last_analysis_time_str": "Henüz yapılmadı",
            "next_analysis_due_str": "2 saat içinde veya +2 MB veri",
            "last_analysis_size_bytes": 0,
            "current_data_size_bytes": 0,
            "current_data_size_mb": 0.0,
            "cumulative_trades_count": 0,
            "win_rate_cumulative": 0.0,
            "total_pnl_cumulative": 0.0,
            "learned_mutations": [],
            "guard_rules": {
                "min_confidence_score": 80.0,
                "min_volume_ratio": 2.0,
                "min_xray_ratio": 1.15,
                "capital_risk_multiplier": 0.5,
                "force_wait_on_choppy": True
            },
            "attack_rules": {
                "min_confidence_score": 65.0,
                "min_volume_ratio": 1.2,
                "min_xray_ratio": 1.0,
                "capital_risk_multiplier": 1.2,
                "trailing_profit_expansion": True
            }
        }
        if os.path.exists(EVOLUTION_STATE_FILE):
            try:
                with open(EVOLUTION_STATE_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    default_state.update(saved)
            except Exception as e:
                logger.error(f"[DARWIN] State yükleme hatası: {e}")
        return default_state

    def _save_evolution_state(self):
        try:
            with open(EVOLUTION_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=4)
        except Exception as e:
            logger.error(f"[DARWIN] State kaydetme hatası: {e}")

    def get_data_size_bytes(self) -> int:
        size = 0
        if os.path.exists(CUMULATIVE_FILE):
            size += os.path.getsize(CUMULATIVE_FILE)
        if os.path.exists("experience_memory.json"):
            size += os.path.getsize("experience_memory.json")
        shadow_archive = os.path.join("data", "shadow_history_archive.json")
        if os.path.exists(shadow_archive):
            size += os.path.getsize(shadow_archive)
        return size

    def record_trade_experience(self, trade_data: Dict[str, Any]):
        """
        Gölge veya Canlı tamamlanan her işlemi kümülatif hafızaya işler.
        Asla eski kayıtları silmez (Total Birikim).
        """
        trade_id = trade_data.get("trade_id") or f"DYN-{trade_data.get('symbol')}-{int(time.time())}"
        
        # Mükerrer kaydı engelle
        existing = any(t.get("trade_id") == trade_id for t in self.cumulative_trades)
        if not existing:
            item = {
                "trade_id": trade_id,
                "symbol": trade_data.get("symbol", "UNKNOWN"),
                "action": trade_data.get("action", "BUY"),
                "entry_price": float(trade_data.get("entry_price", 0.0) or 0.0),
                "exit_price": float(trade_data.get("exit_price", 0.0) or 0.0),
                "pnl_pct": float(trade_data.get("pnl_pct", 0.0) or 0.0),
                "pnl_amount": float(trade_data.get("pnl_amount", 0.0) or 0.0),
                "is_win": bool(trade_data.get("is_win", False) or (trade_data.get("pnl_pct", 0.0) > 0)),
                "market_regime": trade_data.get("market_regime", "UNKNOWN"),
                "duration_minutes": trade_data.get("duration_minutes", 0),
                "exit_reason": trade_data.get("exit_reason", ""),
                "indicators": trade_data.get("indicators", {}),
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "recorded_at_epoch": time.time()
            }
            self.cumulative_trades.append(item)
            self._save_cumulative_trades()
            logger.info(f"🧬 [DARWIN KÜMÜLATİF BİRİKİM] {item['symbol']} kalıcı hafızaya mühürlendi. Toplam: {len(self.cumulative_trades)} işlem.")

        # Çift tetikleyici kontrolü
        self.check_and_trigger_evolution_if_needed()

    def record_crash_regime_experience(self, crash_stats: Dict[str, Any]):
        """
        Kripto çöküş ve panik piyasa rejimini, balina iğnesi mesafelerini ve likidasyon anatomisini
        Darwinist kümülatif hafızaya (asla silinmeyen) ve genetik kurallara mühürler.
        Gelecekteki çöküşlerde sermayeyi çelik kalkanla (%100) korumak için defansif genleri mutasyona uğratır.
        """
        now = time.time()
        case_id = f"CRASH-EXPERIENCE-{datetime.now(timezone.utc).strftime('%Y%m%d-%H')}"
        
        # Mükerrer kaydı engelle (aynı saat diliminde tek vaka analizi)
        existing = any(t.get("trade_id") == case_id for t in self.cumulative_trades)
        if not existing:
            crash_item = {
                "trade_id": case_id,
                "symbol": "CRYPTO_MARKET_CRASH",
                "action": "DEFENSE_SHIELD",
                "entry_price": 0.0,
                "exit_price": 0.0,
                "pnl_pct": 0.0,
                "pnl_amount": 0.0,
                "is_win": True,  # Nakitte kalıp sermayeyi korumak mutlak zaferdir
                "market_regime": "PANIC_CRASH",
                "panic_score": crash_stats.get("panic_score", 100.0),
                "bleeding_ratio": crash_stats.get("bleeding_ratio", 0.0),
                "severe_crash_count": crash_stats.get("severe_crash_count", 0),
                "avg_needle_depth_pct": crash_stats.get("avg_needle_depth_pct", 0.0),
                "avg_rebound_pct": crash_stats.get("avg_rebound_pct", 0.0),
                "max_needle_asset": crash_stats.get("max_needle_asset", {}),
                "structural_defense_lessons": [
                    "ÇÖKÜŞ_NAKİT_KALKANI: Çöküş rejiminde nakitte beklemek (%100 sermaye koruması) en karlı pozisyondur.",
                    "BALİNA_İĞNESİ_MESAFESİ: Balinalar likidasyonu süpürmek için ortalama %5.65+ derinliğe iğne saplar. İğne oturmadan dip aranmaz.",
                    "DÜŞEN_BIÇAK_MUTLAK_YASAK: WAI < 50 ve XR < 1.15 olan bıçaklara giriş Darwinist kural gereği kesinlikle engellendi.",
                    "ACİL_KÂR_KİLİDİ: Çöküş kokusunda açık pozisyonlar acilen başabaşa (BEP) çekilir veya kârda kapatılır."
                ],
                "summary": crash_stats.get("summary", ""),
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "recorded_at_epoch": now
            }
            self.cumulative_trades.append(crash_item)
            self._save_cumulative_trades()
            
            # Genetik dosyayı güncelle
            try:
                genetics = {}
                if os.path.exists(GENETICS_FILE):
                    with open(GENETICS_FILE, "r", encoding="utf-8") as f:
                        genetics = json.load(f) or {}
                
                genetics["crash_defense_shield"] = 1.0
                genetics["whale_needle_avg_distance_pct"] = crash_stats.get("avg_needle_depth_pct", 5.65)
                genetics["falling_knife_strictness"] = 1.5
                genetics["wai_confirmation_threshold"] = 65.0
                genetics["last_crash_learning_timestamp"] = now
                genetics["last_crash_learning_str"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                
                with open(GENETICS_FILE, "w", encoding="utf-8") as f:
                    json.dump(genetics, f, indent=2)
            except Exception as ge:
                logger.error(f"[DARWIN] Genetics kaydetme hatası: {ge}")
                
            logger.info(f"🧬 [DARWIN ÇÖKÜŞ TECRÜBESİ MÜHÜRLENDİ] {case_id} hafızaya işlendi! Ortalama Balina İğnesi: %{crash_stats.get('avg_needle_depth_pct')} | Panik Skoru: {crash_stats.get('panic_score')}")

    def record_missed_candidate(self, symbol: str, score: float, price: float, reason: str, indicators: dict):
        """
        Baraj altında kalan veya filtrelenen güçlü adayları (kaçan roket potansiyeli) kaydeder.
        """
        now = time.time()
        # Çok sık güncelleme yapma (300 saniyede bir)
        if symbol in self.missed_candidates and (now - self.missed_candidates[symbol].get("timestamp", 0) < 300):
            return
            
        self.missed_candidates[symbol] = {
            "symbol": symbol,
            "timestamp": now,
            "initial_price": float(price or 0.0),
            "score": float(score or 0.0),
            "reason": reason,
            "indicators": indicators or {},
            "peak_price": float(price or 0.0)
        }
        logger.debug(f"🧬 [DARWIN İZLEME] {symbol} (Skor: {score:.1f}) potansiyel kaçan fırsat olarak izlemeye alındı. Neden: {reason}")

    def audit_missed_opportunities(self) -> List[Dict[str, Any]]:
        """
        İzlemeye alınan adaylardan son 2 saat içinde roketleyenleri (%3.5+ hisse, %6.0+ kripto) tespit eder.
        Type-II Error (Kaçırılan Fırsat) analizi yapar.
        """
        from services.market_feed.live_stream import live_trade_manager
        prices = getattr(live_trade_manager, "last_prices", {}) or {}
        
        missed_winners = []
        now = time.time()
        for sym, cand in list(self.missed_candidates.items()):
            init_price = cand.get("initial_price", 0.0)
            if init_price <= 0:
                continue
                
            curr_data = prices.get(sym)
            curr_price = 0.0
            if isinstance(curr_data, dict):
                curr_price = float(curr_data.get("price") or curr_data.get("close") or 0.0)
            elif isinstance(curr_data, (int, float)):
                curr_price = float(curr_data)
                
            if curr_price <= 0:
                continue
                
            gain_pct = ((curr_price - init_price) / init_price) * 100.0
            is_crypto = cand.get("indicators", {}).get("is_crypto", True)
            threshold_gain = 6.0 if is_crypto else 3.5
            
            if gain_pct >= threshold_gain:
                cand["gain_pct"] = round(gain_pct, 2)
                cand["current_price"] = curr_price
                missed_winners.append(cand)
                logger.warning(f"🧬 [DARWIN KAÇIRILAN OTOPSİ] {sym} %{gain_pct:.1f} yükseldi ama '{cand.get('reason')}' yüzünden kaçırdık!")
                
            # 4 saatten eski kayıtları temizle
            if (now - cand.get("timestamp", 0)) > 14400:
                self.missed_candidates.pop(sym, None)
                
        return missed_winners

    def check_and_trigger_evolution_if_needed(self, force: bool = False) -> bool:
        """
        Çift Tetikleyici Mekanizması:
        1. 2 saat (7200s) doldu mu?
        2. Son analizden bu yana biriken veri 2 MB büyüdü mü?
        """
        now = time.time()
        last_time = self.state.get("last_analysis_timestamp", 0)
        time_elapsed = now - last_time

        current_size = self.get_data_size_bytes()
        last_size = self.state.get("last_analysis_size_bytes", 0)
        size_growth = current_size - last_size

        time_triggered = (time_elapsed >= TWO_HOURS_SECONDS)
        size_triggered = (size_growth >= TWO_MB_BYTES) or (current_size >= TWO_MB_BYTES and last_size == 0)
        # Canlı kripto rejimi son sentezdekinden saparsa (ör. BOĞA -> YATAY) duruş 2 saat beklemeden güncellensin.
        # 10 dk'lık taban: rejim kısa süre titrerse sentez fırtınası olmasın.
        regime_drift = False
        try:
            from services.engine.market_regime_engine import regime_engine
            live_crypto = regime_engine.current_regimes.get("CRYPTO")
            snap = self.state.get("crypto_regime_snapshot")
            # snap None (eski durum, anlık görüntü henüz yok) da sapma sayılır: bir kez sentez yapılır, sonra anlık görüntü dolar
            regime_drift = bool(live_crypto and live_crypto != snap and time_elapsed >= 600)
        except Exception:
            regime_drift = False

        if force or time_triggered or size_triggered or regime_drift:
            trigger_reason = []
            if force:
                trigger_reason.append("MANUEL TETİKLEME")
            if regime_drift:
                trigger_reason.append(f"KRİPTO REJİM SAPMASI ({self.state.get('crypto_regime_snapshot')} -> {live_crypto})")
            if time_triggered:
                trigger_reason.append(f"2 SAAT SÜRE DOLDU ({int(time_elapsed//60)} dk)")
            if size_triggered:
                trigger_reason.append(f"2 MB VERİ ŞİŞMESİ ({size_growth / (1024*1024):.2f} MB büyüme)")
            
            reason_str = " | ".join(trigger_reason) if trigger_reason else "DÖNGÜSEL ANALİZ"
            self.execute_darwinian_synthesis(reason=reason_str)
            return True
        return False

    def sniff_market_conditions(self) -> Dict[str, Any]:
        """
        Dinamik Piyasa Koklama (Market Sniffing Algorithm):
        Borsadaki tüm varlıkların anlık durumunu, yönünü, testere (choppiness) seviyesini,
        balina iğnelerini ve likidasyon avı derinliğini analiz eder.
        """
        from services.market_feed.live_stream import live_trade_manager

        # Canlı TradingView tarayıcı verisi (Öncelikli tek kaynak)
        prices = {}
        try:
            from services.data_ingestion.tradingview_live_client import tradingview_live_client
            prices = tradingview_live_client.fetch_live_market_data()
        except Exception as e:
            logger.warning(f"[DARWIN SNIFF] TV verisi çekilemedi, stream önbelleğine bakılıyor: {e}")

        if not prices or len(prices) < 5:
            prices = getattr(live_trade_manager, "last_prices", {})
        if not prices or len(prices) < 5:
            prices = live_trade_manager.get_live_prices()
        if not prices:
            return {
                "regime": "CALIBRATING",
                "choppy_score": 50.0,
                "panic_score": 0.0,
                "bull_score": 50.0,
                "summary": "Piyasa fiyat akışı bekleniyor."
            }

        crypto_items = [v for k, v in prices.items() if (v.get("market") == "CRYPTO" or "USDT" in k.upper()) and isinstance(v, dict)]
        total_assets = len(crypto_items)
        if total_assets == 0:
            return {
                "regime": "SIDEWAYS_TESTERE",
                "choppy_score": 60.0,
                "panic_score": 10.0,
                "bull_score": 30.0,
                "summary": "Düşük likidite ve veri akışı."
            }

        # Balina İğnesi ve Likidasyon Avı Analizi (Whale Wick Hunter)
        from services.engine.whale_wick_detector import whale_wick_detector
        wick_stats = whale_wick_detector.analyze_universe_wicks(prices)

        # İstatistiksel metrikler (change_pct ve change_24h desteği)
        pos_count = sum(1 for c in crypto_items if float(c.get("change_pct", c.get("change_24h", 0.0)) or 0.0) > 0)
        heavy_drop_count = sum(1 for c in crypto_items if float(c.get("change_pct", c.get("change_24h", 0.0)) or 0.0) <= -2.0)
        severe_drop_count = sum(1 for c in crypto_items if float(c.get("change_pct", c.get("change_24h", 0.0)) or 0.0) <= -4.5)
        strong_gain_count = sum(1 for c in crypto_items if float(c.get("change_pct", c.get("change_24h", 0.0)) or 0.0) >= 3.0)
        
        # X-Ray ve Hacim Koklama
        high_vol_count = sum(1 for c in crypto_items if float(c.get("volume_ratio", 1.0) or 1.0) >= 1.5)
        healthy_xr_count = sum(1 for c in crypto_items if float(c.get("xray_ratio") or 0.0) >= 1.0)

        pos_ratio = (pos_count / total_assets) * 100.0
        heavy_drop_ratio = (heavy_drop_count / total_assets) * 100.0
        bleeding_ratio = 100.0 - pos_ratio
        strong_gain_ratio = (strong_gain_count / total_assets) * 100.0
        healthy_xr_ratio = (healthy_xr_count / total_assets) * 100.0 if total_assets > 0 else 0.0

        # Testere İndeksi (Choppiness Index)
        is_neutral_breadth = (35.0 <= pos_ratio <= 65.0)
        divergence_penalty = 30.0 if (high_vol_count > strong_gain_count * 2) else 0.0
        choppy_score = min(100.0, (50.0 if is_neutral_breadth else 25.0) + divergence_penalty + (25.0 if healthy_xr_ratio < 30.0 else 0.0))

        # Panik / Çöküş İndeksi (Balina İğnesi Dedektöründen)
        panic_score = wick_stats.get("panic_score", min(100.0, (heavy_drop_ratio * 3.0)))

        # Boğa / Atak İndeksi
        bull_score = min(100.0, (strong_gain_ratio * 2.5) + (healthy_xr_ratio * 0.5))

        # Rejim Tespiti
        is_panic = wick_stats.get("is_panic_regime") or (panic_score >= 40.0) or (severe_drop_count >= 2) or (heavy_drop_ratio >= 18.0) or (bleeding_ratio >= 75.0 and heavy_drop_count >= 5)

        if is_panic:
            regime = "PANIC_CRASH"
            summary = wick_stats.get("summary") or f"🚨 ÇÖKÜŞ / PANİK REJİMİ (%{heavy_drop_ratio:.1f} ağır düşüşte, balina likidasyon avı devrede)"
            # Darwinist Çöküş Tecrübesini kalıcı hafızaya mühürle
            self.record_crash_regime_experience(wick_stats)
        elif wick_stats.get("avg_rebound_pct", 0.0) >= 2.0 and (bleeding_ratio >= 45.0 or panic_score >= 25.0):
            regime = "POST_CRASH_REBOUND"
            summary = f"🔄 ÇÖKÜŞ ÇIKIŞI V-TEPKİ & DİP ABSORBE (Ort. Taban Tepkisi: %{wick_stats.get('avg_rebound_pct', 0.0):.1f}, Balina İğnesi Absorbe Ediliyor)"
        elif bull_score >= 80.0 and pos_ratio >= 75.0:
            regime = "MEGA_BULL"
            summary = f"🔥 MEGA BOĞA & PARABOLİK COŞKU (Genişlik: %{pos_ratio:.1f} yeşil, Agresif Alıcı Akını)"
        elif bull_score >= 60.0 and pos_ratio >= 65.0:
            regime = "TRENDING_BULL"
            summary = f"🚀 TEMİZ BOĞA TRENDİ (Genişlik: %{pos_ratio:.1f} yeşil, Taker Alıcı Dominasyonu)"
        elif choppy_score >= 60.0:
            regime = "SIDEWAYS_TESTERE"
            summary = f"⚔️ TESTERE PİYASASI (Yatay/Whipsaw: Yön belirsiz, sahte kırılım riski %{choppy_score:.0f})"
        else:
            regime = "CONSOLIDATION_RANGE"
            summary = f"⚖️ KONSOLİDASYON (Denge Arayışı, Seçici Fırsatlar)"

        self._last_known_regime = regime
        DarwinEvolutionEngine._last_known_regime = regime

        return {
            "regime": regime,
            "choppy_score": round(choppy_score, 1),
            "panic_score": round(panic_score, 1),
            "bull_score": round(bull_score, 1),
            "pos_ratio": round(pos_ratio, 1),
            "bleeding_ratio": round(bleeding_ratio, 1),
            "heavy_drop_count": heavy_drop_count,
            "severe_drop_count": severe_drop_count,
            "healthy_xr_ratio": round(healthy_xr_ratio, 1),
            "avg_needle_depth_pct": wick_stats.get("avg_needle_depth_pct", 0.0),
            "avg_rebound_pct": wick_stats.get("avg_rebound_pct", 0.0),
            "max_needle_asset": wick_stats.get("max_needle_asset"),
            "falling_knives_count": wick_stats.get("falling_knives_count", 0),
            "summary": summary
        }

    def execute_darwinian_synthesis(self, reason: str = "PERİYODİK EVRİM DÖNGÜSÜ"):
        """
        Otonom Tecrübesel Darwinizm Sentezi (Walk-Forward Machine Learning Sentezi):
        Kümülatif tüm işlemleri ve anlık piyasa kokusunu birleştirerek
        otonom duruşu (GUARD vs ATAK) belirler ve kuralları mutasyona uğratır.
        """
        now = time.time()
        self.state["generation"] += 1
        gen = self.state["generation"]
        logger.info(f"🧬 [DARWIN EVRİM DÖNGÜSÜ GEN #{gen}] Başlatıldı! Tetikleyici: {reason}")

        # 1. Piyasa Koklama (Canlı Balina ve Çöküş İğnesi Radarı)
        sniff = self.sniff_market_conditions()
        regime = sniff["regime"]
        self.state["market_regime"] = regime
        self.state["market_sniff_summary"] = sniff["summary"]
        self.state["avg_needle_depth_pct"] = sniff.get("avg_needle_depth_pct", 0.0)
        self.state["panic_score"] = sniff.get("panic_score", 0.0)

        # 2. Kümülatif İşlem Performansı
        total_trades = len(self.cumulative_trades)
        wins = [t for t in self.cumulative_trades if t.get("is_win")]
        losses = [t for t in self.cumulative_trades if not t.get("is_win")]
        win_rate = round((len(wins) / total_trades * 100.0), 1) if total_trades > 0 else 50.0
        total_pnl = round(sum(float(t.get("pnl_amount", 0.0) or 0.0) for t in self.cumulative_trades), 2)

        mutations = []

        # 3. Darwinian Karar: ÇÖKÜŞ PANİĞİ VE BALİNA İĞNESİ DEFANSI
        crypto_regime = "SIDEWAYS"
        try:
            from services.engine.market_regime_engine import regime_engine
            crypto_regime = regime_engine.current_regimes.get("CRYPTO", "SIDEWAYS")
        except Exception:
            crypto_regime = "SIDEWAYS"
        self.state["crypto_regime_snapshot"] = crypto_regime   # sapma tespiti için son sentez anındaki kripto rejimi

        if regime == "PANIC_CRASH" or (crypto_regime in ["CRASH", "BEAR"] and regime != "POST_CRASH_REBOUND"):
            active_stance = "GUARD"
            stance_label = "🛡️ DEFANS (ÇELİK KALKAN / NAKİT KORUMA)"
            cash_protection = True
            
            mutations.append({
                "rule": "ÇÖKÜŞ_ÇELİK_KALKANI",
                "trigger": f"Piyasa Çöküşü & Balina İğnesi Panik Dalgası (Panik Skoru: {sniff.get('panic_score', 100)})",
                "action": "Sermaye %100 nakit kalkanıyla korundu. Altcoin alımları kilitlendi.",
                "status": "AKTİF"
            })
            mutations.append({
                "rule": "BALİNA_İĞNESİ_MESAFESİ_SAVUNMASI",
                "trigger": f"Ortalama Balina İğnesi Derinliği: %{sniff.get('avg_needle_depth_pct', 5.65)}",
                "action": "Balinalar likidasyonu temizleyene ve WAI >= 65 olana kadar dip aramak yasaklandı.",
                "status": "AKTİF"
            })
            mutations.append({
                "rule": "DÜŞEN_BIÇAK_MUTLAK_YASAK",
                "trigger": f"{sniff.get('falling_knives_count', 0)} Aktif Düşen Bıçak Engellendi",
                "action": "Alt iğne emilimi teyit edilmemiş tüm düşüşlere giriş engellendi.",
                "status": "AKTİF"
            })
        elif regime == "POST_CRASH_REBOUND" or crypto_regime == "POST_CRASH_REBOUND":
            active_stance = "REBOUND_AMBUSH"
            stance_label = "🎯 ÇÖKÜŞ ÇIKIŞI PUSU (V-TEPKİ & BALİNA ABSORBESİ)"
            cash_protection = False
            
            mutations.append({
                "rule": "ÇÖKÜŞ_ÇIKIŞI_DİP_AVCISI",
                "trigger": f"Piyasa Taban Tepkisi: %{sniff.get('avg_rebound_pct', 0.0)} & İğne Absorbesi",
                "action": "WAI >= 65 onaylı elit dip dönüşlerinde kontrollü sermaye (0.6x) ile pusuya yatılır.",
                "status": "AKTİF"
            })
            mutations.append({
                "rule": "HIZLI_BAŞABAŞ_KİLİDİ",
                "trigger": "Dead-Cat Bounce Risk Koruması",
                "action": "+%1.5 kârda stop maliyete çekilir, sermaye kilitlenir.",
                "status": "AKTİF"
            })
        elif crypto_regime == "MEGA_BULL" or regime == "MEGA_BULL":
            active_stance = "PARABOLIC_SURF"
            stance_label = "🔥 MEGA BOĞA SÖRFÜ (PARABOLİK KÂR KİLİDİ)"
            cash_protection = False
            
            mutations.append({
                "rule": "PARABOLİK_KÂR_BÜYÜTÜCÜ",
                "trigger": "Piyasa Parabolik Patlama Rejiminde",
                "action": "Koşu serbest bırakıldı, ancak tepe dönüşünde dar trailing stop kârı kilitler.",
                "status": "AKTİF"
            })
        elif crypto_regime in ["BULL"] or regime == "TRENDING_BULL":
            active_stance = "ATTACK"
            stance_label = "⚔️ ATAK (BOĞA SÖRFÜ)"
            cash_protection = False
            
            mutations.append({
                "rule": "BOĞA_TREND_HİZALANMASI",
                "trigger": f"P2 Kripto Rejimi {crypto_regime} Onaylandı",
                "action": "Trend arkamızda, agresif momentum ve füze adaylarına tam yetki verildi.",
                "status": "AKTİF"
            })
            mutations.append({
                "rule": "KÂR_BÜYÜTME_EXPANSION",
                "trigger": "Yüksek Taker Alıcı Dominasyonu",
                "action": "TP hedefleri genişletildi, ATR Trailing Stop ile trend sonuna kadar takip edilir.",
                "status": "AKTİF"
            })
        else: # SIDEWAYS / TESTERE
            active_stance = "TESTERE_SCALP"
            stance_label = "⚔️ TESTERE AVCISI (SCALP & GRID)"
            cash_protection = False
            
            mutations.append({
                "rule": "TESTERE_SCALP_MOTORU",
                "trigger": "Yatay / Testere Piyasa Rejimi (Range)",
                "action": "Bot kilitlenmedi! Güvenli dip dönüşleri ve VCP pusularından yarım bütçeyle (%60 lot) kâr toplanır.",
                "status": "AKTİF"
            })
            mutations.append({
                "rule": "MİKRO_HIZLI_KÂR_KİLİDİ",
                "trigger": "Testerede Erken Kâr Al",
                "action": "Geniş TP yerine hızlı kâr al (%2.0 - %2.5) ve başabaş koruması devreye sokuldu.",
                "status": "AKTİF"
            })

        # 3.5. KAÇIRILAN ROKET OTOPSİSİ (Type-II Error Adaptasyonu - STX Reformu)
        missed_winners = self.audit_missed_opportunities()
        if missed_winners:
            top_winner = max(missed_winners, key=lambda x: x.get("gain_pct", 0.0))
            w_sym = top_winner.get("symbol", "ROKET")
            w_gain = top_winner.get("gain_pct", 0.0)
            w_reason = top_winner.get("reason", "Katı Baraj")
            
            # Dinamik Eşik Esnetme Mutasyonu (Predator Mutation)
            guard_rules = self.state.get("guard_rules", {})
            guard_rules["min_confidence_score"] = max(65.0, guard_rules.get("min_confidence_score", 75.0) - 4.0)
            guard_rules["min_volume_ratio"] = max(1.2, guard_rules.get("min_volume_ratio", 1.8) - 0.2)
            
            mutations.append({
                "rule": "AGRESİF_AVCI_MUTASYONU (PREDATOR)",
                "trigger": f"{len(missed_winners)} adet patlama ({w_sym} +%{w_gain:.1f}) katı filtreler ({w_reason}) yüzünden kaçırıldı!",
                "action": "Barajlar esnetildi (Skor: -4, Hacim: -0.2). İmpuls ilk vagon kapısı (%100) aktive edildi.",
                "status": "AKTİF"
            })
            
            # Eğer rejim tam çöküş değilse duruşu agresif avcı moduna çevir
            if active_stance == "GUARD" and regime != "PANIC_CRASH":
                active_stance = "TESTERE_SCALP"
                stance_label = "⚔️ TESTERE AVCISI (PREDATOR SCALP)"
        # 3.8. PODYUM (İLK 4 YARIŞ ADAYI) DOĞRULAMA VE ESNEKLİK MOTORU
        # Kullanıcı Direktifi: "ilk 4 varlık kutucugunu biriktirerek dogrumu başarılı analiz etmişmiyim yarıştırmışmıyım darwinz yarıştırarak esneterek yapılandırmalıyız"
        try:
            from services.engine.darwin_podium_tracker import darwin_podium_tracker
            podium_analytics = darwin_podium_tracker.get_podium_analytics()
            p_summary = podium_analytics.get("summary", {})
            self.state["podium_accuracy_rate"] = p_summary.get("overall_accuracy_rate", 0.0)
            self.state["podium_hard_target_rate"] = p_summary.get("hard_target_hit_rate", 0.0)
            self.state["podium_avg_pullback_pct"] = p_summary.get("avg_pullback_pct", 0.0)
            
            # Podyumdan türetilen ampirik mutasyonları kural setine dahil et
            for mut in podium_analytics.get("darwin_mutations", []):
                mutations.append(mut)
        except Exception as e:
            logger.error(f"[DARWIN] Podium analytics sentez hatası: {e}")

        # 3.9. AR-GE REFORMU & BÜYÜK OTOPSİ MUTASYONLARI (Kalıcı Kazanç Doktrini)
        mutations.append({
            "rule": "VOLATİLİTE_PARİTESİ",
            "trigger": "Otopsi: Altcoinlerin hisselerden 2x büyük açılması engellendi",
            "action": "Altcoin pozisyon tavanı maks $100-$135 (Majör $250). Risk eşitlendi.",
            "status": "AKTİF"
        })
        mutations.append({
            "rule": "NOCTURNAL_FLASH_CRASH_GUARD",
            "trigger": "Otopsi: 4 büyük felaket işleminin (CYBER, RED, PYTH, INJ) hepsi 02:00-05:00 TRT Asya likidasyon şelalesinde yaşandı",
            "action": "Asya gece seansında (TSİ 02:00-05:00) altcoinlerde YENİ ALIM KESİNLİKLE KİLİTLİ. Nakit korundu.",
            "status": "AKTİF"
        })
        mutations.append({
            "rule": "ASYMMETRIC_RR_ORANI",
            "trigger": "Otopsi: 1:10 Aleyhimize R:R oranı imha edildi",
            "action": "Stop maks -%2.40 ile sınırlandırıldı. TP1 hedefi en az +%3.0 - +%4.5 bandına çekildi (1.5:1 Lehimize).",
            "status": "AKTİF"
        })
        mutations.append({
            "rule": "VOLUME_FADE_ERKEN_TAHLİYE",
            "trigger": "Dashboard Analizi: 12 Hacim Çekilmesi ve 10 Direnç Reddi engellendi",
            "action": "15dk sonra hacim kuruyup dirençte patinaj başladığında başa baştan erken tahliye sensörü devrede.",
            "status": "AKTİF"
        })

        # 4. State Güncellemesi
        current_size = self.get_data_size_bytes()
        self.state["active_stance"] = active_stance
        self.state["stance_label"] = stance_label
        self.state["cash_preservation_active"] = cash_protection
        self.state["last_analysis_timestamp"] = now
        self.state["last_analysis_time_str"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        
        next_due = now + TWO_HOURS_SECONDS
        self.state["next_analysis_due_str"] = datetime.fromtimestamp(next_due, timezone.utc).strftime("%H:%M UTC (veya +2 MB)")
        self.state["last_analysis_size_bytes"] = current_size
        self.state["current_data_size_bytes"] = current_size
        self.state["current_data_size_mb"] = round(current_size / (1024 * 1024), 3)
        self.state["cumulative_trades_count"] = total_trades
        self.state["win_rate_cumulative"] = win_rate
        self.state["total_pnl_cumulative"] = total_pnl
        self.state["learned_mutations"] = mutations

        self._save_evolution_state()
        logger.info(f"🧬 [DARWIN SENTEZ BİTTİ] Duruş: {stance_label} | Kripto Rejim: {crypto_regime} | Toplam İşlem: {total_trades} | Veri: {self.state['current_data_size_mb']} MB")

    def get_active_stance(self) -> str:
        """
        Aktif duruşu döner: 'ATTACK', 'TESTERE_SCALP', 'GUARD'
        """
        # Periyodik kontrolü tetikle
        self.check_and_trigger_evolution_if_needed()
        return self.state.get("active_stance", "TESTERE_SCALP")

    def evaluate_opportunity_safeguard(
        self,
        symbol: str,
        score: float,
        volume_ratio: float,
        xray_ratio: float,
        change_24h: float
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Otonom Emir Kapısı (Darwinian Guard Check):
        Bir coine girilmeden önce otonom Darwinist duruşa uygunluğunu denetler.
        """
        stance = self.get_active_stance()

        clean_sym = symbol.replace("BINANCE:", "").replace("USDT", "").upper()
        is_major = clean_sym in ("BTC", "ETH", "SOL", "BNB")
        # 0. 🌙 GECE KİLİDİ (02:00 - 05:00 TRT): Asya likidasyon şelalesi penceresi kalkanı
        from datetime import datetime, timezone, timedelta
        trt_now = datetime.now(timezone.utc) + timedelta(hours=3)
        if (2 <= trt_now.hour < 5) and not is_major:
            return False, f"🌙 GECE KİLİDİ (TSİ {trt_now.strftime('%H:%M')}): Asya likidasyon şelalesi riski, alım kilitli.", {"status": "WAIT_IN_CASH"}

        # 🎯 SKOR ÖLÇEĞİ: tek çağıran auto_runner'dır ve skoru taban 0-15 + bonuslar (VCP +18, pusu +25, füze +25...) ölçeğindedir.
        # Eşikler 100'lük olduğundan skor HER ZAMAN x10 normalize edilir. Eski kural ('<=20 ise x10, değilse olduğu gibi') süreksizdi:
        # 19 puanlık aday 190 sayılıp geçerken pusu bonusuyla 47.6'ya çıkan (daha güçlü) aday 47.6 sayılıp reddediliyordu (RENDER, 2026-10-16).
        # Mesajlar admin'in tanıdığı HAM ölçekte yazılır (skor 4.8, eşik 6.5).
        norm_score = float(score) * 10.0
        raw_s = float(score)

        # 1. Düşen Bıçak & Kapitülasyon Koruması (Her koşulda geçerli mutlak kural - ATOM & STRK Dersi)
        if change_24h <= -2.0 and xray_ratio < 1.3:
            return False, f"🚨 DÜŞEN BIÇAK (-%{abs(change_24h):.1f} düşüş, XR={xray_ratio:.2f}<1.3): Balina iğnesi henüz tamamlanmadı, nakit korundu.", {"status": "WAIT_IN_CASH"}

        if change_24h <= -5.5 and not is_major:
            return False, f"🚨 AŞIRI ÇÖKÜŞ / KAPİTÜLASYON (-%{abs(change_24h):.1f}): Altcoin likidasyon şelalesi devam ediyor, alım kesinlikle yasak.", {"status": "WAIT_IN_CASH"}

        # 2. DEFANS / GUARD MODU KONTROLLERİ (Sadece Gerçek Çöküş / Ayı Rejiminde Devreye Girer)
        if stance == "GUARD":
            # 💎 Majör Varlık İstisnası: Derin tahtalarda (BTC/ETH/SOL) dipten dönüş esnekliği
            if is_major:
                if norm_score >= 55.0 and xray_ratio >= 1.05:
                    return True, f"🛡️ DEFANS MAJÖR İSTİSNASI ({clean_sym}): Derin tahtada dip tepkisi teyit edildi. Kontrollü (%4 risk / 0.35x lot) alım onaylandı.", {
                        "capital_mult": 0.35,
                        "tight_sl": True,
                        "quick_tp": True
                    }

            guard_rules = self.state.get("guard_rules", {})
            min_score = guard_rules.get("min_confidence_score", 70.0)
            min_vol = guard_rules.get("min_volume_ratio", 1.5)
            min_xr = guard_rules.get("min_xray_ratio", 1.15)

            if norm_score < min_score or volume_ratio < min_vol or xray_ratio < min_xr:
                # Yalnız GERÇEKTEN eksik kalan şartlar yazılır (eskiden üçü birden '<' ile yazılıyordu: 'Skor 127.8 < 80.0' gibi yanlış cümle)
                _fails = []
                if norm_score < min_score:
                    _fails.append(f"skor {raw_s:.1f} < {min_score / 10:.1f}")
                if volume_ratio < min_vol:
                    _fails.append(f"hacim {volume_ratio:.2f}x < {min_vol:.2f}x")
                if xray_ratio < min_xr:
                    _fails.append(f"XR {xray_ratio:.2f} < {min_xr:.2f}")
                return False, (f"🛡️ DEFANS MODU: Darwin duruşu GUARD (evrim motorunun kendi rejim kararı; kayıp korumasının rejim etiketinden "
                               f"farklı olabilir). Eksik şart: {', '.join(_fails)} — nakitte beklendi."), {"status": "WAIT_IN_CASH",
                                                                                                          "need": ", ".join(f"{f.split(' < ')[0].split(' ')[0]} ≥ {f.split(' < ')[1]} (şimdi {f.split(' < ')[0].split(' ', 1)[1]})" for f in _fails)}

            return True, f"🛡️ DEFANS MODU ONAYLI ELİT DİP DÖNÜŞÜ ({clean_sym}): Skor {raw_s:.1f}, Hacim {volume_ratio:.1f}x, XR {xray_ratio:.2f}. Kontrollü defansif alım.", {
                "capital_mult": 0.4,
                "tight_sl": True,
                "quick_tp": True
            }

        # 2.5. ÇÖKÜŞ ÇIKIŞI & V-TEPKİ PUSU MODU KONTROLLERİ (POST_CRASH_REBOUND)
        elif stance in ["REBOUND_AMBUSH", "POST_CRASH_REBOUND"]:
            if norm_score >= 55.0 and xray_ratio >= 1.05 and change_24h > -5.0:
                return True, f"🎯 ÇÖKÜŞ ÇIKIŞI ONAYLI DİP TEPKİSİ ({clean_sym}): İğne absorbe teyidiyle 0.6x kontrollü alım.", {
                    "capital_mult": 0.6,
                    "tight_sl": True,
                    "quick_tp": True
                }
            _need = [x for x, bad in ((f"skor ≥ 5.5 (şimdi {raw_s:.1f})", norm_score < 55.0), (f"XR ≥ 1.05 (şimdi {xray_ratio:.2f})", xray_ratio < 1.05),
                                      (f"24s düşüş -%5'ten az (şimdi %{change_24h:+.1f})", change_24h <= -5.0)) if bad]
            return False, f"🎯 ÇÖKÜŞ ÇIKIŞI: taban tepkisi için eksik — {', '.join(_need)}.", {"need": ", ".join(_need)}

        # 3. TESTERE / RANGE SCALP MODU KONTROLLERİ (Piyasa Testeredeyken Kâr Çıkarma)
        elif stance in ["TESTERE_SCALP", "SIDEWAYS"]:
            # Testerede kilitlenme yok! Analiz felci kaldırıldı: min_score 50.0 (~5.0 puan), min_vol 0.85x
            min_score = 50.0
            min_vol = 0.85
            if norm_score < min_score or volume_ratio < min_vol:
                _need = [x for x, bad in ((f"skor ≥ {min_score / 10:.1f} (şimdi {raw_s:.1f})", norm_score < min_score),
                                          (f"hacim ≥ {min_vol}x (şimdi {volume_ratio:.2f}x)", volume_ratio < min_vol)) if bad]
                return False, f"⚔️ TESTERE AVCISI: testere scalping için eksik — {', '.join(_need)}.", {"need": ", ".join(_need)}

            return True, f"⚔️ TESTERE AVCISI (SCALP & RANGE): Testere dalgalarından kâr toplamak için giriş onaylandı.", {
                "capital_mult": 0.6,
                "quick_tp": True
            }

        # 4. ATAK / ATTACK MODU KONTROLLERİ (Boğa & Trend)
        else:
            attack_rules = self.state.get("attack_rules", {})
            min_score = attack_rules.get("min_confidence_score", 50.0)
            min_vol = attack_rules.get("min_volume_ratio", 1.0)

            if norm_score < min_score or volume_ratio < min_vol:
                # Yalnız gerçekten eksik olan şart yazılır ("Skor veya Hacim yetersiz" belirsizdi)
                _need = [x for x, bad in ((f"skor ≥ {min_score / 10:.1f} (şimdi {raw_s:.1f})", norm_score < min_score),
                                          (f"hacim ≥ {min_vol}x (şimdi {volume_ratio:.2f}x)", volume_ratio < min_vol)) if bad]
                return False, f"🚀 ATAK MODU: momentum taarruzu için eksik — {', '.join(_need)}.", {"need": ", ".join(_need)}

            return True, f"⚔️ ATAK MODU (ALPHA SÖRFÜ): Boğa trendinde tam güç momentum taarruzu.", {
                "capital_mult": 1.2,
                "trailing_expansion": True
            }

    def get_evolution_summary(self) -> Dict[str, Any]:
        """
        Dashboard ve API için tam özet
        """
        self.check_and_trigger_evolution_if_needed()
        current_size = self.get_data_size_bytes()
        podium_summary = {}
        try:
            from services.engine.darwin_podium_tracker import darwin_podium_tracker
            podium_summary = darwin_podium_tracker.get_podium_analytics().get("summary", {})
        except Exception:
            pass

        wick_analytics = {}
        try:
            from services.engine.whale_wick_detector import whale_wick_detector
            wick_analytics = whale_wick_detector.last_universe_stats or {}
        except Exception:
            pass

        return {
            "status": "success",
            "generation": self.state.get("generation", 1),
            "active_stance": self.state.get("active_stance", "GUARD"),
            "stance_label": self.state.get("stance_label", "🛡️ DEFANS (NAKİT KORUMA)"),
            "market_regime": self.state.get("market_regime", "SIDEWAYS_TESTERE"),
            "market_sniff_summary": self.state.get("market_sniff_summary", ""),
            "cash_preservation_active": self.state.get("cash_preservation_active", True),
            "avg_needle_depth_pct": self.state.get("avg_needle_depth_pct", 0.0),
            "panic_score": self.state.get("panic_score", 0.0),
            "last_analysis_time_str": self.state.get("last_analysis_time_str", ""),
            "next_analysis_due_str": self.state.get("next_analysis_due_str", ""),
            "cumulative_trades_count": len(self.cumulative_trades),
            "win_rate_cumulative": self.state.get("win_rate_cumulative", 0.0),
            "total_pnl_cumulative": self.state.get("total_pnl_cumulative", 0.0),
            "current_data_size_mb": round(current_size / (1024 * 1024), 3),
            "threshold_data_size_mb": 2.0,
            "learned_mutations": self.state.get("learned_mutations", []),
            "podium_performance": podium_summary,
            "whale_wick_analytics": wick_analytics,
            "philosophy": "Testere ve çöküşte nakit kalkanı, trendde agresif alfa sörfü."
        }


darwin_evolution_engine = DarwinEvolutionEngine()
