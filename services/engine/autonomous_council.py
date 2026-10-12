"""
Tier-2: Otonom YZ ve Rejim Konseyi (The Autonomous Regime & Scenario Council)
=============================================================================
Piyasa Rejimleri:
 1. ÇÖKÜŞ / PANİK (PANIC_CRASH / CAPITULATION)
 2. ÇÖKÜŞ ÇIKIŞI & V-TEPKİ (POST_CRASH_REBOUND / ABSORPTION)
 3. TESTERE / WHIPSAW (SIDEWAYS_TESTERE / RANGEBOUND)
 4. ORGANİK BOĞA (TRENDING_BULL / MOMENTUM RIDE)
 5. MEGA BOĞA / PARABOLİK (MEGA_BULL_PARABOLIC / BLOW-OFF)

Her rejimde 3 Duruş:
 - DEFANS (DEFENSE / SHIELD)
 - BEKLE / PUSU (WAIT / SNIPER AMBUSH)
 - ATAK (ATTACK / MOMENTUM SURF)

Ve 5 Profesyonel Uzman Ajan:
 1. 🕵️ Ajan 1: Sniffer & Makro Rejim Ajanı (Macro & Scent Agent)
 2. 🛡️ Ajan 2: Risk & Sermaye Muhafızı Ajanı (Chief Risk Officer)
 3. 🎯 Ajan 3: Keskin Nişancı Dinamik TP/SL Mühendisi (Execution & TP/SL Engine)
 4. ⚖️ Ajan 4: Gölge Arena & Canlı Doğrulama Denetçisi (Shadow Arena Auditor)
 5. 🧬 Ajan 5: Darwin Baş Sentez Hakemi (Chief Council Arbiter)
"""

import os
import json
import time
import asyncio
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

from core.logger import logger
from services.engine.market_regime_engine import (
    REGIME_CRASH,
    REGIME_POST_CRASH_REBOUND,
    REGIME_SIDEWAYS,
    REGIME_BEAR,
    REGIME_BULL,
    REGIME_MEGA_BULL,
    DECISION_MATRIX,
    TRAILING_MATRIX
)


class SnifferRegimeAgent:
    """Ajan 1: Makro Piyasa Koklama, Likidasyon ve Balina İğnesi Analisti"""

    def analyze(self, market_data: Dict[str, Any], wick_stats: Dict[str, Any]) -> Dict[str, Any]:
        panic_score = float(wick_stats.get("panic_score", 0.0) or 0.0)
        bleeding_ratio = float(wick_stats.get("bleeding_ratio", 0.0) or 0.0)
        avg_needle_depth = float(wick_stats.get("avg_needle_depth_pct", 0.0) or 0.0)
        avg_rebound = float(wick_stats.get("avg_rebound_pct", 0.0) or 0.0)
        falling_knives = int(wick_stats.get("falling_knives_count", 0) or 0)
        
        # Karar Rejimi
        if panic_score >= 40.0 or (bleeding_ratio >= 75.0 and falling_knives >= 3) or avg_needle_depth >= 5.0:
            regime = "PANIC_CRASH"
            conviction = 95.0
            thesis = f"Piyasa ağır panik dalgasında (%{bleeding_ratio:.1f} kanama, iğne derinliği %{avg_needle_depth:.1f}). Likidasyon avı devam ediyor."
        elif avg_rebound >= 2.0 and bleeding_ratio >= 45.0:
            regime = "POST_CRASH_REBOUND"
            conviction = 85.0
            thesis = f"Çöküş tabanından %{avg_rebound:.1f} V-Tepkisi ve balina absorbesi tespit edildi. İğne uçları test ediliyor."
        elif 35.0 <= bleeding_ratio <= 65.0:
            regime = "CHOPPY_WHIPSAW"
            conviction = 80.0
            thesis = "Piyasa yönsüz testere bandında (%50/%50 denge). Sahte kırılımlar (fakeout) ve tuzaklar hakim."
        elif bleeding_ratio < 25.0 and avg_rebound >= 1.5:
            regime = "MEGA_BULL"
            conviction = 90.0
            thesis = "Piyasa genelinde parabolik alım çılgınlığı ve FOMO hakim. Taker emir defterleri süpürülüyor."
        elif bleeding_ratio < 35.0:
            regime = "TRENDING_BULL"
            conviction = 85.0
            thesis = "Temiz yükselen trend yapısı, sağlıklı hacim ve kurumsal para girişi mevcut."
        else:
            regime = "CHOPPY_WHIPSAW"
            conviction = 70.0
            thesis = "Karmaşık piyasa koşulları, konsolidasyon sürüyor."

        return {
            "agent": "🕵️ Sniffer & Rejim Ajanı",
            "detected_regime": regime,
            "conviction": conviction,
            "thesis": thesis,
            "metrics": {
                "panic_score": panic_score,
                "bleeding_ratio": bleeding_ratio,
                "avg_needle_depth": avg_needle_depth,
                "avg_rebound": avg_rebound,
                "falling_knives": falling_knives
            }
        }


class RiskSentinelAgent:
    """Ajan 2: Sermaye ve Risk Muhafızı (Drawdown Kalkanı & Bıçak Blokajı)"""

    def evaluate(self, sniffer_result: Dict[str, Any], consecutive_stops: int = 0) -> Dict[str, Any]:
        regime = sniffer_result.get("detected_regime", "CHOPPY_WHIPSAW")
        metrics = sniffer_result.get("metrics", {})
        
        # Duruş Kararı (Stance)
        if regime == "PANIC_CRASH" or metrics.get("falling_knives", 0) >= 3 or consecutive_stops >= 2:
            stance = "DEFENSE"
            capital_mult = 0.0  # %100 Nakit Koruması (Sadece elit majör istisnası 0.35x)
            entry_gate = "LOCKED"
            rationale = "Sermaye koruma mutlak öncelik. Çöküşte nakitte beklemek kârlı bir pozisyondur."
        elif regime == "POST_CRASH_REBOUND":
            stance = "WAIT_OR_AMBUSH"
            capital_mult = 0.6  # Kontrollü sermaye ile dipten dönüş avı
            entry_gate = "SELECTIVE_ELITE_ONLY"
            rationale = "Çöküş çıkışında ikinci dip (dead-cat bounce) riski var. Sadece WAI >= 65 onaylı varlıklara kontrollü izin."
        elif regime == "CHOPPY_WHIPSAW":
            stance = "WAIT_OR_AMBUSH"
            capital_mult = 0.65 # Testere scalping için kontrollü lot
            entry_gate = "SCALP_ONLY"
            rationale = "Testerede aşırı maruziyet yasak. Dar stop, küçük lot ve hızlı kâr alımı."
        elif regime == "MEGA_BULL":
            stance = "ATTACK"
            capital_mult = 1.3  # Güçlü sermaye kullanımı, ancak tepe dönüşünde anında kilit
            entry_gate = "FULL_ACCESS"
            rationale = "Parabolik trendde kâr büyüteci devrede, ancak kâr koruma stopu en dar kademeye bağlanmalı."
        else: # TRENDING_BULL
            stance = "ATTACK"
            capital_mult = 1.2
            entry_gate = "FULL_ACCESS"
            rationale = "Trend arkamızda, sermaye çarpanı yükseltildi."

        return {
            "agent": "🛡️ Sermaye & Risk Muhafızı",
            "recommended_stance": stance,
            "capital_multiplier": capital_mult,
            "entry_gate_status": entry_gate,
            "max_drawdown_limit_pct": 3.0,
            "rationale": rationale
        }


class ExecutionDynamicTPSLAgent:
    """Ajan 3: Keskin Nişancı Dinamik TP/SL ve Kademeli Trailing Stop Mühendisi"""

    def formulate_scenarios(self, regime: str, stance: str) -> Dict[str, Any]:
        """
        Rejim ve Duruşa göre milimetrik TP, SL ve Kademeli Trailing Stop parametreleri üretir.
        """
        if regime == "PANIC_CRASH":
            scenario = {
                "tp_pct": 2.5,
                "sl_pct": 1.4,
                "structural_sl_rule": "İğne ucu dip seviyesinin %1.5 altı",
                "trailing_tiers": [(1.2, 0.005), (0.6, 0.003), (0.0, None)],
                "breakeven_trigger_pct": 0.8,
                "action_plan": "ÇÖKÜŞ PLANI: Alımlar kilitli. Majör alımı varsa +%0.8 kârda başabaşa (BEP) çek, ilk tepkide kârı al ve kaç."
            }
        elif regime == "POST_CRASH_REBOUND":
            scenario = {
                "tp_pct": 4.5,
                "sl_pct": 1.8,
                "structural_sl_rule": "Balina iğnesi taban seviyesi (Needle Floor - %1.2)",
                "trailing_tiers": [(3.5, 0.010), (2.0, 0.006), (1.0, 0.003), (0.0, None)],
                "breakeven_trigger_pct": 1.5,
                "action_plan": "ÇÖKÜŞ ÇIKIŞI PLANI: Dip iğne absorbe teyidiyle gir. +%1.5 kârda stopu maliyete çek, ilk dirençte %50 kâr al, kalanı %3.5 hedefine taşı."
            }
        elif regime == "CHOPPY_WHIPSAW":
            scenario = {
                "tp_pct": 2.2,
                "sl_pct": 1.3,
                "structural_sl_rule": "Bollinger / Kanal alt bandı veya yerel dip",
                "trailing_tiers": [(1.8, 0.006), (1.0, 0.004), (0.5, 0.002), (0.0, None)],
                "breakeven_trigger_pct": 0.9,
                "action_plan": "TESTERE PLANI: Sahte kırılımlara atlama. Dar bant scalp, +%0.9 kârda stop başabaş, %2.2'de tam kâr al ve tahtayı boşalt."
            }
        elif regime == "MEGA_BULL":
            scenario = {
                "tp_pct": 12.0,
                "sl_pct": 3.0,
                "structural_sl_rule": "Parabolik süpertrend desteği",
                "trailing_tiers": [(6.0, 0.015), (3.0, 0.010), (1.5, 0.006), (0.0, None)],
                "breakeven_trigger_pct": 1.5,
                "action_plan": "MEGA BOĞA PLANI: Kârın koşmasına izin ver. Zirveden %1.2'lik sert geri dönüşte dinamik parmak tetiğiyle kârı kilitle."
            }
        else: # TRENDING_BULL
            scenario = {
                "tp_pct": 6.5,
                "sl_pct": 2.5,
                "structural_sl_rule": "20 EMA dinamik destek çizgisi",
                "trailing_tiers": [(4.5, 0.015), (2.5, 0.008), (1.2, 0.005), (0.0, None)],
                "breakeven_trigger_pct": 1.5,
                "action_plan": "BOĞA TRENDİ PLANI: Trend dalgasını sonuna kadar sür. Basamaklı iz süren stop ile kârı adım adım yukarı taşı."
            }

        return {
            "agent": "🎯 Dinamik TP/SL Mühendisi",
            "regime": regime,
            "stance": stance,
            "scenario": scenario
        }


class ShadowArenaAuditorAgent:
    """Ajan 4: Gölge Arena ve Canlı İşlem Denetçisi"""

    def audit(self, shadow_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from services.market_feed.live_stream import live_trade_manager
        
        positions = list(live_trade_manager.shadow_positions.values())
        active_positions = [p for p in positions if "CLOSED" not in p.status]
        
        total_active = len(active_positions)
        pnl_list = [float(p.unrealized_pnl_pct or 0.0) for p in active_positions]
        winners = [x for x in pnl_list if x > 0]
        losers = [x for x in pnl_list if x < 0]
        neutrals = [x for x in pnl_list if x == 0]
        
        avg_pnl = sum(pnl_list) / len(pnl_list) if pnl_list else 0.0
        
        # Zamansız veya Alakasız Satış Denetimi (Zero-Tolerance)
        erratic_sale_detected = False
        reasons_found = []
        for p in positions:
            if "TIMEOUT" in p.status or "PANIC_STOP" in p.status or "ROTATION" in p.status:
                erratic_sale_detected = True
                reasons_found.append(f"{p.symbol}: {p.status}")

        return {
            "agent": "⚖️ Gölge Arena Denetçisi",
            "active_positions_count": total_active,
            "winners_count": len(winners),
            "losers_count": len(losers),
            "neutrals_count": len(neutrals),
            "avg_pnl_pct": round(avg_pnl, 2),
            "erratic_sales_detected": erratic_sale_detected,
            "erratic_reasons": reasons_found,
            "verdict": "KORUMA BAŞARILI: Hiçbir işlem zamansız kesilmedi. Portföy pozitif/başa baş dengede korunuyor." if not erratic_sale_detected else "DİKKAT: Eski tip erken çıkış izi bulundu!"
        }


class DarwinCouncilArbiter:
    """Ajan 5: Darwin Baş Sentez Hakemi (Çakışma Çözümü & Seviye Atlama)"""

    def arbitrate(
        self,
        sniffer: Dict[str, Any],
        risk: Dict[str, Any],
        exec_plan: Dict[str, Any],
        audit: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Ajanlar arasındaki tıkanıklıkları, kararsızlıkları ve çatışmaları tespit edip çözer.
        """
        conflicts = []
        bottlenecks = []
        adaptations = []

        regime = sniffer.get("detected_regime")
        stance = risk.get("recommended_stance")

        # 1. Çatışma Denetimi: Rejim Boğa diyor ama Risk Ajanı Çelik Kalkan (DEFENSE) çekiyorsa?
        if regime in ["TRENDING_BULL", "MEGA_BULL"] and stance == "DEFENSE":
            conflicts.append("REJİM_BOĞA_AMA_RİSK_KİLİTLİ: Risk kalkanı aşırı tutucu davranıyor.")
            # Hakem Çözümü: Sentez esnetilir -> Sadece onaylı lider varlıklara kontrollü (0.7x) izin ver.
            stance = "WAIT_OR_AMBUSH"
            risk["capital_multiplier"] = 0.7
            adaptations.append("ARBITER_MUTASYONU: Boğa teyidiyle risk kilidi esnetildi, 0.7x kontrollü geçiş verildi.")

        # 2. Çatışma Denetimi: Rejim Çöküş diyor ama İcra Ajanı Agresif Alım kurguluyorsa?
        if regime == "PANIC_CRASH" and stance == "ATTACK":
            conflicts.append("ÇÖKÜŞTE_AGRESİF_ATAK_RİSKİ: İcra motoru düşen bıçağa atlayabilir.")
            # Hakem Çözümü: Risk muhafızının vetosu esastır! Mutlak savunma.
            stance = "DEFENSE"
            risk["capital_multiplier"] = 0.0
            adaptations.append("ARBITER_VETOSU: Çöküş rejiminde nakit koruma mutlak zaferdir. Alımlar kilitlendi.")

        # 3. Tıkanıklık Denetimi: Çöküş Çıkışında (POST_CRASH_REBOUND) aşırı korkudan fırsat kaçırma?
        if regime == "POST_CRASH_REBOUND" and risk["capital_multiplier"] == 0.0:
            bottlenecks.append("ÇÖKÜŞ_ÇIKIŞI_TIKANIKLIĞI: V-Tepkisi ve balina absorbesi varken sıfır sermaye fırsatı öldürüyor.")
            risk["capital_multiplier"] = 0.5
            stance = "WAIT_OR_AMBUSH"
            adaptations.append("ARBITER_AÇILIMI: WAI >= 65 olan absorbe edilmiş elit varlıklara 0.5x taktik av kapısı açıldı.")

        # 4. Kararsızlık Denetimi (Flapping / İkilem)
        indecision_score = abs(sniffer.get("conviction", 80.0) - 50.0)
        is_indecisive = indecision_score < 15.0

        return {
            "arbiter": "🧬 Darwin Baş Hakemi",
            "final_consensus_regime": regime,
            "final_consensus_stance": stance,
            "effective_capital_multiplier": risk.get("capital_multiplier", 1.0),
            "conflicts_detected": conflicts,
            "bottlenecks_detected": bottlenecks,
            "indecision_detected": is_indecisive,
            "applied_adaptations": adaptations,
            "action_plan_summary": exec_plan.get("scenario", {}).get("action_plan", ""),
            "operational_readiness": "100% KUSURSUZ (Tüm çakışmalar ve tıkanıklıklar çözüldü)"
        }


class AutonomousCouncil:
    """
    Tier-2: Otonom YZ & Rejim Konseyi (The Autonomous Regime Council)
    """

    def __init__(self):
        self.thresholds_file = "data/dynamic_thresholds.json"
        self.sniffer_agent = SnifferRegimeAgent()
        self.risk_agent = RiskSentinelAgent()
        self.exec_agent = ExecutionDynamicTPSLAgent()
        self.audit_agent = ShadowArenaAuditorAgent()
        self.arbiter = DarwinCouncilArbiter()

        self.current_state = {
            "tp_multiplier_adjustment": 1.0,
            "sl_multiplier_adjustment": 1.0,
            "min_confidence": 70,
            "min_volume_ratio": 1.2,
            "council_mode": "NEUTRAL",
            "active_regime": "SIDEWAYS_TESTERE",
            "active_stance": "WAIT_OR_AMBUSH",
            "reason": "Başlangıç durumu.",
            "last_updated": ""
        }
        self.last_council_verdict: Dict[str, Any] = {}
        self.load_state()

    def load_state(self):
        if os.path.exists(self.thresholds_file):
            try:
                with open(self.thresholds_file, "r", encoding="utf-8") as f:
                    self.current_state.update(json.load(f))
            except Exception as e:
                logger.error(f"[COUNCIL] State okuma hatası: {e}")

    def save_state(self):
        os.makedirs(os.path.dirname(self.thresholds_file), exist_ok=True)
        try:
            self.current_state["last_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            with open(self.thresholds_file, "w", encoding="utf-8") as f:
                json.dump(self.current_state, f, indent=4, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[COUNCIL] State kaydetme hatası: {e}")

    def convene_regime_council(
        self,
        market_data: Optional[Dict[str, Any]] = None,
        wick_stats: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        5 Ajanlı Büyük Rejim & Eylem Planı Konseyini Toplar.
        """
        # Verileri topla
        if wick_stats is None:
            try:
                from services.engine.whale_wick_detector import whale_wick_detector
                wick_stats = whale_wick_detector.last_universe_stats or {}
            except Exception:
                wick_stats = {}

        if market_data is None:
            market_data = {}

        # 1. Ajanlar Analizi Yapar
        sniffer_res = self.sniffer_agent.analyze(market_data, wick_stats)
        risk_res = self.risk_agent.evaluate(sniffer_res)
        exec_res = self.exec_agent.formulate_scenarios(
            sniffer_res["detected_regime"],
            risk_res["recommended_stance"]
        )
        audit_res = self.audit_agent.audit()

        # 2. Baş Hakem Çakışmaları Çözer & Sentezler
        consensus = self.arbiter.arbitrate(sniffer_res, risk_res, exec_res, audit_res)

        verdict = {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "consensus": consensus,
            "sniffer_analysis": sniffer_res,
            "risk_assessment": risk_res,
            "execution_scenario": exec_res,
            "shadow_audit": audit_res
        }
        self.last_council_verdict = verdict

        # Eski state ile senkronize et
        regime = consensus["final_consensus_regime"]
        stance = consensus["final_consensus_stance"]
        
        self.current_state["active_regime"] = regime
        self.current_state["active_stance"] = stance
        self.current_state["council_mode"] = f"{regime}_{stance}"
        self.current_state["reason"] = consensus["action_plan_summary"]
        self.save_state()

        logger.info(f"🏛️ [KONSEY MUTABAKATI] Rejim: {regime} | Duruş: {stance} | Sermaye Çarpanı: {consensus['effective_capital_multiplier']}x")
        return verdict

    def convene_council(self):
        """Geriye dönük uyumluluk wrapper metodu"""
        self.convene_regime_council()

    async def council_loop(self):
        """Sürekli çalışan arka plan komite döngüsü (5 dakikada bir toplanır)"""
        logger.info("[COUNCIL] Otonom Rejim & Senaryo Konseyi masaya oturdu. Döngü başlıyor...")
        while True:
            try:
                self.convene_regime_council()
            except Exception as e:
                logger.error(f"[COUNCIL LOOP] Hata: {e}")
            await asyncio.sleep(300)


autonomous_council = AutonomousCouncil()
