"""
Gölge Arena Kalıcı İşlem Arşivi, Piyasa Rejimleri ve Darwinist Evrim Bellek Motoru
(Shadow Arena Permanent Ledger, Regime Conditions & Darwinian Learning Engine)
================================================================================
Kullanıcı Direktifi:
"gölge otonom açılan alınan ve satılan kapatılan işlemler geçmişte kayıtlı kalsın
piyasa koşulları rejimi varlık türleri grupları ve bireysel varlıkların davranışları,
senaryolar ve evrim yapılandırma darwinzm için dikkat"

Bu motor:
 1. Açılan tüm gölge işlemleri `data/shadow_positions_active.json` içine kaydeder (Restart koruması).
 2. Kapanan tüm işlemleri `data/shadow_history_archive.json` içine kalıcı olarak mühürler.
 3. Her işleme anlık piyasa rejimini, balina iğnesi/absorbe davranışını ve icra senaryosunu ekler.
 4. Darwinian Kümülatif Bilgi Tabanı (`data/darwin_cumulative_knowledge.json`) ve
    Deneyim Hafızası (`experience_memory.json`) ile 1:1 senkronize eder.
"""

import os
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

from core.logger import logger

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
ACTIVE_SHADOWS_FILE = DATA_DIR / "shadow_positions_active.json"
ARCHIVE_SHADOWS_FILE = DATA_DIR / "shadow_history_archive.json"
DARWIN_KNOWLEDGE_FILE = DATA_DIR / "darwin_cumulative_knowledge.json"
EXPERIENCE_MEMORY_FILE = BASE_DIR / "experience_memory.json"


class ShadowArchiveEngine:
    def __init__(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        self.active_positions_cache: Dict[str, Any] = {}
        self.archive_history: List[Dict[str, Any]] = []
        self._load_archive()

    def _load_archive(self):
        """Kalıcı arşivi diskten yükler."""
        if ARCHIVE_SHADOWS_FILE.exists():
            try:
                with open(ARCHIVE_SHADOWS_FILE, "r", encoding="utf-8") as f:
                    self.archive_history = json.load(f) or []
            except Exception as e:
                logger.error(f"[SHADOW ARCHIVE] Yükleme hatası: {e}")
                self.archive_history = []
        else:
            self.archive_history = []

    def _save_archive(self):
        """Kalıcı arşivi diske yazar."""
        try:
            with open(ARCHIVE_SHADOWS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.archive_history, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[SHADOW ARCHIVE] Kaydetme hatası: {e}")

    def save_active_positions(self, positions_dict: Dict[str, Any]):
        """Açık pozisyonları diske yedekler (Sunucu yeniden başlasa bile kaybolmaz)."""
        try:
            serialized = {}
            for pid, p in positions_dict.items():
                if hasattr(p, "model_dump"):
                    serialized[pid] = p.model_dump()
                elif hasattr(p, "to_dict"):
                    serialized[pid] = p.to_dict()
                elif isinstance(p, dict):
                    serialized[pid] = p
            with open(ACTIVE_SHADOWS_FILE, "w", encoding="utf-8") as f:
                json.dump(serialized, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[SHADOW ARCHIVE] Aktif pozisyonları kaydetme hatası: {e}")

    def load_persisted_active_positions(self) -> Dict[str, Any]:
        """Diskte kayıtlı açık pozisyonları okur."""
        if ACTIVE_SHADOWS_FILE.exists():
            try:
                with open(ACTIVE_SHADOWS_FILE, "r", encoding="utf-8") as f:
                    return json.load(f) or {}
            except Exception as e:
                logger.error(f"[SHADOW ARCHIVE] Aktif pozisyonları yükleme hatası: {e}")
        return {}

    def record_shadow_closed(
        self,
        pos: Any,
        exit_price: float,
        exit_reason: str,
        is_success: bool,
        duration_mins: int = 0
    ) -> Dict[str, Any]:
        """
        Kapanan her gölge pozisyonu tüm zengin piyasa koşulları, varlık davranışı,
        senaryosu ve Darwinian evrim metrikleriyle kalıcı olarak arşivler.
        """
        now = time.time()
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        sym = getattr(pos, "symbol", "UNKNOWN")
        market = getattr(pos, "market", "CRYPTO")
        side = getattr(pos, "side", "BUY")
        entry_price = float(getattr(pos, "entry_price", exit_price) or exit_price)
        qty = float(getattr(pos, "quantity", 1.0) or 1.0)

        # PnL hesaplama
        if entry_price > 0:
            if side == "BUY":
                pnl_pct = round(((exit_price - entry_price) / entry_price) * 100.0, 2)
            else:
                pnl_pct = round(((entry_price - exit_price) / entry_price) * 100.0, 2)
        else:
            pnl_pct = 0.0

        pnl_amount = round((exit_price - entry_price) * qty if side == "BUY" else (entry_price - exit_price) * qty, 2)

        # 1. Anlık Piyasa Rejimi ve Kokusu
        current_regime = "SIDEWAYS_TESTERE"
        panic_score = 0.0
        bleeding_ratio = 50.0
        active_stance = "WAIT_OR_AMBUSH"
        try:
            from services.engine.autonomous_council import autonomous_council
            c_state = autonomous_council.current_state
            current_regime = c_state.get("active_regime", "SIDEWAYS_TESTERE")
            active_stance = c_state.get("active_stance", "WAIT_OR_AMBUSH")
        except Exception:
            pass

        # 2. Bireysel Varlık Davranışları (Balina İğnesi, Absorbe, Hacim)
        needle_depth = 0.0
        rebound_pct = 0.0
        wai_score = 50.0
        try:
            from services.engine.whale_wick_detector import whale_wick_detector
            last_stats = whale_wick_detector.last_universe_stats or {}
            panic_score = last_stats.get("panic_score", 0.0)
            bleeding_ratio = last_stats.get("bleeding_ratio", 50.0)
            for a in last_stats.get("all_assets", []):
                if a.get("symbol") == sym:
                    needle_depth = a.get("daily_needle_depth_pct", 0.0)
                    rebound_pct = a.get("rebound_from_low_pct", 0.0)
                    wai_score = a.get("wai_score", 50.0)
                    break
        except Exception:
            pass

        # 3. İcra Senaryosu Belirleme
        if "TP" in exit_reason or "PROFIT" in exit_reason or is_success:
            scenario = "TP_REALIZATION"
            action_desc = f"Hedef seviyede kâr realize edildi (%{pnl_pct:+0.2f})"
        elif "MOONBAG" in exit_reason:
            scenario = "MOONBAG_EXPANSION"
            action_desc = "İlk hedefte %50 kâr alındı, kalan stop başabaşa çekilerek trende bırakıldı"
        elif "SL" in exit_reason or "STOP" in exit_reason:
            scenario = "STRUCTURAL_SL_DEFENSE"
            action_desc = f"Yapısal stop-loss ile sermaye korundu (%{pnl_pct:+0.2f})"
        else:
            scenario = "DISCIPLINED_EXIT"
            action_desc = f"{exit_reason} gerekçesiyle çıkış yapıldı (%{pnl_pct:+0.2f})"

        # 4. Darwinian Ders & Fitness
        fitness_score = round(max(0.0, min(100.0, 50.0 + (pnl_pct * 10.0))), 1)
        if is_success:
            darwin_lesson = f"{sym} ({market}) {current_regime} rejiminde beklenen ivmeyi koruyarak +%{pnl_pct} kâra ulaştı. Giriş kurgusu genetik olarak ödüllendirildi."
        else:
            darwin_lesson = f"{sym} ({market}) {current_regime} rejiminde momentumunu kaybederek %{pnl_pct} ile durduruldu. Stop disiplini sermayeyi daha büyük çöküşten korudu."

        record = {
            "archive_id": f"ARCHIVE-{market}-{sym}-{int(now)}",
            "symbol": sym,
            "market_group": market,
            "side": side,
            "entry_price": entry_price,
            "exit_price": exit_price,
            "pnl_pct": pnl_pct,
            "pnl_amount": pnl_amount,
            "is_win": bool(is_success),
            "duration_minutes": duration_mins,
            "opened_at": getattr(pos, "opened_at", now_str),
            "closed_at": now_str,
            "context": (getattr(pos, "entry_indicators", None) or {}).get("ctx") or {},
            "market_conditions": {
                "regime": current_regime,
                "stance": active_stance,
                "panic_score": panic_score,
                "bleeding_ratio": bleeding_ratio
            },
            "asset_behavior": {
                "needle_depth_pct": needle_depth,
                "rebound_from_low_pct": rebound_pct,
                "wai_score": wai_score,
                "highest_price_seen": getattr(pos, "highest_price_seen", exit_price),
                # [R10] GERÇEK tepe/dip (MFE/MAE, %): eskiden 'unrealized_peak_pct' son getiriydi (yanıltıcı)
                "mfe_pct": (round((float(getattr(pos, "highest_price_seen", 0) or 0) / entry_price - 1.0) * 100.0, 3)
                            if entry_price > 0 and float(getattr(pos, "highest_price_seen", 0) or 0) > 0 else None),
                "mae_pct": (round((float(getattr(pos, "lowest_price_seen", 0) or 0) / entry_price - 1.0) * 100.0, 3)
                            if entry_price > 0 and float(getattr(pos, "lowest_price_seen", 0) or 0) > 0 else None),
                "unrealized_peak_pct": getattr(pos, "unrealized_pnl_pct", pnl_pct)
            },
            "execution_scenario": {
                "scenario": scenario,
                "exit_reason": exit_reason,
                "action_description": action_desc,
                # 25 Eki: çıkış anındaki seviyeler. Gölge kontrolü gecikmeli fiyatla çalıştığından dolum seviyenin altına yazılabiliyor
                # (kilit çıkışlarının %85'i); kayma = exit_price / seviye - 1 artık doğrudan ölçülür.
                "sl_at_exit": float(getattr(pos, "stop_loss_price", 0) or 0) or None,
                "tp_at_exit": float(getattr(pos, "target_profit_price", 0) or 0) or None,
            },
            "darwinism": {
                "fitness_score": fitness_score,
                "lesson": darwin_lesson
            }
        }

        
        # [DARWIN FIX-3] SQLite trade_history tablosuna da kayit at (ML beslenmesi icin)
        try:
            import sqlite3, time as _time
            db_path = "bot_database.db"
            conn = sqlite3.connect(db_path)
            conn.execute("""
                INSERT OR IGNORE INTO trade_history
                (pos_id, symbol, side, entry_price, exit_price, quantity, net_pnl, reason, opened_at, closed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record.get("archive_id", f"ARC-{int(_time.time())}"),
                record["symbol"],
                record["side"],
                record["entry_price"],
                record["exit_price"],
                1.0,
                record["pnl_pct"],
                record["execution_scenario"]["exit_reason"],
                record.get("opened_at", ""),
                record["closed_at"],
            ))
            conn.commit()
            conn.close()
        except Exception as _db_err:
            pass  # DB hatasi kritik degil, devam et

# 1. Ana arşive ekle
        self.archive_history.append(record)
        self._save_archive()

        # 2. experience_memory.json ile senkronize et
        self._sync_with_experience_memory(record)

        # 3. Darwin Kümülatif Bilgi Havuzuna (`data/darwin_cumulative_knowledge.json`) mühürle
        self._sync_with_darwin_knowledge(record)

        logger.info(f"🏛️ [GÖLGE ARŞİV MÜHÜRLENDİ] {sym} ({market}) | Rejim: {current_regime} | PnL: %{pnl_pct:+0.2f} | Senaryo: {scenario}")
        return record

    def _sync_with_experience_memory(self, record: Dict[str, Any]):
        """experience_memory.json dosyasına 1:1 formatta işler."""
        try:
            mem_data = {"trade_history": []}
            if EXPERIENCE_MEMORY_FILE.exists():
                with open(EXPERIENCE_MEMORY_FILE, "r", encoding="utf-8") as f:
                    mem_data = json.load(f) or {"trade_history": []}

            trade_item = {
                "symbol": record["symbol"],
                "action": record["side"],
                "entry_price": record["entry_price"],
                "exit_price": record["exit_price"],
                "pnl_pct": record["pnl_pct"],
                "pnl_amount": record["pnl_amount"],
                "is_win": record["is_win"],
                "market_regime": record["market_conditions"]["regime"],
                "duration_minutes": record["duration_minutes"],
                "exit_reason": record["execution_scenario"]["exit_reason"],
                "strategy_type": f"SHADOW_{record['market_group']}",
                "timestamp": record["closed_at"],
                "recorded_at_epoch": time.time(),
                "indicators": {
                    "market_group": record["market_group"],
                    "wai_score": record["asset_behavior"]["wai_score"],
                    "needle_depth": record["asset_behavior"]["needle_depth_pct"]
                }
            }

            mem_data.setdefault("trade_history", []).append(trade_item)
            with open(EXPERIENCE_MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump(mem_data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[SHADOW ARCHIVE -> EXPERIENCE MEMORY] Senkronizasyon hatası: {e}")

    def _sync_with_darwin_knowledge(self, record: Dict[str, Any]):
        """data/darwin_cumulative_knowledge.json dosyasına mühürler."""
        try:
            knowledge = []
            if DARWIN_KNOWLEDGE_FILE.exists():
                with open(DARWIN_KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
                    knowledge = json.load(f) or []

            darwin_item = {
                "case_id": f"SHADOW-CASE-{record['symbol']}-{int(time.time())}",
                "symbol": record["symbol"],
                "market_group": record["market_group"],
                "action": record["side"],
                "entry_price": record["entry_price"],
                "exit_price": record["exit_price"],
                "pnl_pct": record["pnl_pct"],
                "pnl_amount": record["pnl_amount"],
                "is_win": record["is_win"],
                "market_regime": record["market_conditions"]["regime"],
                "scenario": record["execution_scenario"]["scenario"],
                "asset_behavior": record["asset_behavior"],
                "darwin_lesson": record["darwinism"]["lesson"],
                "timestamp": record["closed_at"],
                "recorded_at_epoch": time.time()
            }

            knowledge.append(darwin_item)
            with open(DARWIN_KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
                json.dump(knowledge, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[SHADOW ARCHIVE -> DARWIN KNOWLEDGE] Senkronizasyon hatası: {e}")

    def get_archive_analytics(self) -> Dict[str, Any]:
        """Tüm geçmiş gölge işlemlerin rejimlere, gruplara ve senaryolara göre analitiğini sunar."""
        total = len(self.archive_history)
        if total == 0:
            return {"total_recorded": 0, "summary": "Henüz kapanan gölge işlem arşivi bulunmuyor."}

        wins = [r for r in self.archive_history if r.get("is_win")]
        losses = [r for r in self.archive_history if not r.get("is_win")]
        win_rate = round(len(wins) / total * 100.0, 1)
        total_pnl = round(sum(float(r.get("pnl_amount", 0) or 0) for r in self.archive_history), 2)

        # Gruplara göre performans
        by_group: Dict[str, Any] = {}
        for r in self.archive_history:
            grp = r.get("market_group", "UNKNOWN")
            if grp not in by_group:
                by_group[grp] = {"total": 0, "wins": 0, "total_pnl": 0.0}
            by_group[grp]["total"] += 1
            if r.get("is_win"):
                by_group[grp]["wins"] += 1
            by_group[grp]["total_pnl"] = round(by_group[grp]["total_pnl"] + float(r.get("pnl_amount", 0) or 0), 2)

        for grp, d in by_group.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100.0, 1) if d["total"] > 0 else 0

        # Rejimlere göre performans
        by_regime: Dict[str, Any] = {}
        for r in self.archive_history:
            reg = r.get("market_conditions", {}).get("regime", "UNKNOWN")
            if reg not in by_regime:
                by_regime[reg] = {"total": 0, "wins": 0}
            by_regime[reg]["total"] += 1
            if r.get("is_win"):
                by_regime[reg]["wins"] += 1

        for reg, d in by_regime.items():
            d["win_rate"] = round(d["wins"] / d["total"] * 100.0, 1) if d["total"] > 0 else 0

        return {
            "total_archived_trades": total,
            "overall_win_rate": win_rate,
            "total_pnl_usd": total_pnl,
            "performance_by_market_group": by_group,
            "performance_by_market_regime": by_regime,
            "recent_archived_trades": self.archive_history[-10:]
        }


shadow_archive_engine = ShadowArchiveEngine()
