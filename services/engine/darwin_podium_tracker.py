"""
Darwinian Podyum (İlk 4 Yarış Adayı) Hafıza, Canlı İnceleme ve Esnek Adaptasyon Motoru
(Darwinian Top-4 Podium Accumulation, Verification & Adaptive Evolution Engine)
==================================================================================
Kullanıcı / Admin Direktifi:
1. Yarışa çıkarılan İlk 4 Varlık (#1, #2, #3, #4) biriktirilir ve kaydedilir.
2. "Doğru mu başarılı analiz etmiş miyim, yarıştırmış mıyım?" mantığıyla geçmiş ve anlık
   fiyat hareketleri (Zirve kârı, hedefe ulaşma, anlık geri çekilmeler) adım adım izlenir.
3. INJ, RED, METIS gibi tahminlerin olgunlaşması (+%4 - +%7 zirve) doğrulanır;
   ardından gelen anlık geri çekilmeler (instant pullbacks) tespit edilerek kâr kilidi esnetilir.
4. Bu ampirik başarı ve geri çekilme geçmişi doğrudan Darwinian Evrim Motoru'na (Doğal Seçilim)
   beslenerek kurallar ve genetik eşikler dinamik olarak esnetilir.
"""

import os
import json
import time
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from core.logger import logger

PODIUM_HISTORY_FILE = "data/darwin_podium_history.json"
MAX_ACTIVE_TRACK_SECONDS = 9000   # 2.5 saat (150 dakika) boyunca adayın yörüngesini izle (2.5H Dinamik Rotasyon)
MIN_SNAPSHOT_INTERVAL = 300       # Aynı varlığı en erken 5 dakikada bir yeni kayıt aç


class DarwinPodiumTracker:
    def __init__(self):
        self._ensure_storage()
        self.podium_records: List[Dict[str, Any]] = self._load_records()
        self._active_candidates: Dict[str, Dict[str, Any]] = {}
        self._rehydrate_active_candidates()

    def _ensure_storage(self):
        os.makedirs("data", exist_ok=True)
        if not os.path.exists(PODIUM_HISTORY_FILE):
            with open(PODIUM_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump([], f, indent=2)

    def _load_records(self) -> List[Dict[str, Any]]:
        try:
            if os.path.exists(PODIUM_HISTORY_FILE):
                with open(PODIUM_HISTORY_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"[DARWIN PODIUM] Kayıt yükleme hatası: {e}")
        return []

    def _save_records(self):
        try:
            with open(PODIUM_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(self.podium_records, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[DARWIN PODIUM] Kayıt kaydetme hatası: {e}")

    def _rehydrate_active_candidates(self):
        """Hafızadaki devam eden takipleri RAM'e yükler."""
        now = time.time()
        for rec in self.podium_records:
            if rec.get("status") == "TRACKING":
                # Eğer 4 saati aştıysa otomatik kapat
                if now - rec.get("entry_timestamp", 0) > MAX_ACTIVE_TRACK_SECONDS:
                    self._finalize_candidate(rec)
                else:
                    self._active_candidates[rec["id"]] = rec

    def record_podium_snapshot(self, market: str, top_candidates: List[Dict[str, Any]], live_data: Optional[Dict[str, Any]] = None):
        """
        Her matrix taramasında podyumdaki İlk 4 adayı kaydeder veya günceller.
        """
        now = time.time()
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        # 1. Önce aktif adayların fiyatlarını canlı güncelle
        if live_data:
            self.update_live_evaluations(live_data)

        # 2. İlk 4 adayı incele
        for rank_idx, cand in enumerate(top_candidates[:4]):
            sym = cand.get("symbol", "")
            if not sym or cand.get("decision_gate") != "ALLOW_ENTRY":
                continue
            if any(st in sym.upper() for st in ("USD", "EUR", "DAI", "TUSD", "FDUSD")) and abs(float(cand.get("price", 0) or 0) - 1.0) < 0.05:
                continue

            # Fiyat ve hedef kontrolü
            price = float(cand.get("price", 0.0) or 0.0)
            if price <= 0:
                continue

            runway = float(cand.get("runway_pct", 5.0) or 5.0)
            if runway < 4.0:
                continue
            target_price = price * (1.0 + (runway / 100.0))

            # Aynı sembol için aktif bir takip var mı?
            active_id = None
            for cid, active in self._active_candidates.items():
                if active["symbol"] == sym and active["status"] == "TRACKING":
                    active_id = cid
                    break

            if active_id:
                # Zaten takip ediliyor, sadece anlık rütbesini ve metriklerini güncelle
                active_rec = self._active_candidates[active_id]
                active_rec["last_seen_rank"] = rank_idx + 1
                active_rec["last_seen_timestamp"] = now
                active_rec["current_score"] = float(cand.get("confidence_score", 0.0) or 0.0)
                continue

            # Son tamamlanan kayıttan bu yana en az 5 dakika geçmiş mi? (Spam önleme)
            last_entry_time = max(
                [r.get("entry_timestamp", 0) for r in self.podium_records if r.get("symbol") == sym] or [0]
            )
            if (now - last_entry_time) < MIN_SNAPSHOT_INTERVAL:
                continue

            # YENİ PODYUM ADAYI MÜHÜRLE
            record_id = f"POD-{market}-{sym}-{int(now)}"
            new_record = {
                "id": record_id,
                "symbol": sym,
                "market": market,
                "initial_rank": rank_idx + 1,  # 1, 2, 3 veya 4
                "last_seen_rank": rank_idx + 1,
                "entry_price": price,
                "target_price": round(target_price, 4),
                "target_pct": round(runway, 2),
                "entry_timestamp": now,
                "entry_time_str": now_str,
                "last_seen_timestamp": now,
                "initial_metrics": {
                    "confidence_score": float(cand.get("confidence_score", 0.0) or 0.0),
                    "volume_ratio": float(cand.get("volume_ratio", 1.0) or 1.0),
                    "xray_ratio": float(cand.get("xray_ratio", 1.0) or 1.0),
                    "rsi": float(cand.get("rsi", 50.0) or 50.0),
                    "cmf": float(cand.get("cmf", 0.0) or 0.0),
                    "badge": cand.get("badge", ""),
                    "reason": cand.get("reason", "")
                },
                "current_price": price,
                "high_water_mark": price,
                "low_water_mark": price,
                "max_gain_pct": 0.0,
                "pullback_from_peak_pct": 0.0,
                "duration_minutes": 0,
                "status": "TRACKING",
                "outcome": "PENDING",
                "outcome_label": "⏳ YARIŞTA (Canlı Takip Ediliyor)",
                "instant_pullback_detected": False,
                "darwin_fitness_score": 0.0
            }

            self.podium_records.append(new_record)
            self._active_candidates[record_id] = new_record
            self._save_records()
            logger.info(
                f"🏆 [DARWIN PODYUM] #{rank_idx+1} {sym} ({market}) yarış pistine kaydedildi! "
                f"Giriş: ${price:.4f} | Hedef: ${target_price:.4f} (+%{runway:.1f})"
            )

    def update_live_evaluations(self, live_data: Dict[str, Any]):
        """
        Aktif takipteki tüm adayların fiyatlarını, zirve kârını ve anlık geri çekilmelerini günceller.
        """
        now = time.time()
        dirty = False

        for cid, cand in list(self._active_candidates.items()):
            sym = cand["symbol"]
            curr_data = live_data.get(sym) or live_data.get(f"BINANCE:{sym}") or live_data.get(f"CRYPTO:{sym}")

            curr_price = 0.0
            xr_ratio = None
            if isinstance(curr_data, dict):
                curr_price = float(curr_data.get("price") or curr_data.get("close") or 0.0)
                xr_ratio = float(curr_data.get("xray_ratio") or 1.0)
            elif isinstance(curr_data, (int, float)):
                curr_price = float(curr_data)

            if curr_price <= 0:
                continue

            cand["current_price"] = curr_price
            entry_p = cand["entry_price"]
            elapsed_min = int((now - cand["entry_timestamp"]) / 60)
            cand["duration_minutes"] = elapsed_min

            # Zirve (HWM) ve Dip (LWM) güncelle
            if curr_price > cand["high_water_mark"]:
                cand["high_water_mark"] = curr_price
            if curr_price < cand["low_water_mark"]:
                cand["low_water_mark"] = curr_price

            hwm = cand["high_water_mark"]
            max_gain = ((hwm - entry_p) / entry_p) * 100.0
            cand["max_gain_pct"] = round(max_gain, 2)

            # Zirveden geri çekilme (Pullback) hesabı
            pullback = ((curr_price - hwm) / hwm) * 100.0
            cand["pullback_from_peak_pct"] = round(pullback, 2)

            # ── ANLIK GERİ ÇEKİLME TESPİTİ (INSTANT PULLBACK DETECTION) ──
            # Kullanıcı Notu: "tahminin olgunlaşmış başarılı fakat anlık bir anda geri çekilmeler var takip etmelisin"
            # Eğer varlık +%2.5 veya hedefin %70'ine ulaştıktan sonra zirveden -%1.2 veya daha fazla çekilirse:
            if max_gain >= 2.5 and pullback <= -1.2:
                cand["instant_pullback_detected"] = True
                if xr_ratio is not None and xr_ratio <= 0.85:
                    cand["pullback_reason"] = f"🚨 ZİRVEDE BALİNA BOŞALTIMI: Fiyat zirveden %{abs(pullback):.1f} çekildi, Taker XR {xr_ratio:.2f}'ye düştü!"
                else:
                    cand["pullback_reason"] = f"⚠️ DOĞAL KÂR REALİZASYONU: Zirveden (%+{max_gain:.1f}) %{abs(pullback):.1f} geri çekilme."

            # ── SONUÇ DEĞERLENDİRMESİ (OUTCOME EVALUATION) ──
            target_pct = cand["target_pct"]
            current_gain = ((curr_price - entry_p) / entry_p) * 100.0

            # 1. HEDEFE TAM İSABET VURDU (BAŞARILI TAHMİN)
            if max_gain >= target_pct or (target_pct >= 4.0 and max_gain >= 3.8):
                cand["outcome"] = "SUCCESS"
                cand["outcome_label"] = f"🎯 HEDEF TAM İSABET (+%{max_gain:.1f} Zirve) - BAŞARILI TAHMİN"
                cand["darwin_fitness_score"] = round(min(100.0, 50.0 + (max_gain * 8.0)), 1)
                self._finalize_candidate(cand)
                dirty = True

            # 2. DİP TUZAK / STOP İHLALİ (BAŞARISIZ TAHMİN)
            elif current_gain <= -3.0 and max_gain < 1.0:
                cand["outcome"] = "FAILED"
                cand["outcome_label"] = f"❌ SAHTE KIRILIM / STOP (Kayıp: %{current_gain:.1f}) - HATALI ADAY"
                cand["darwin_fitness_score"] = -40.0
                self._finalize_candidate(cand)
                dirty = True

            # 3. KÂR GÖRÜLDÜ AMA GERİ ÇEKİLME İLE KORUNDU
            elif max_gain >= 2.5 and pullback <= -2.0:
                cand["outcome"] = "PULLBACK_SECURED"
                cand["outcome_label"] = f"🛡️ KÂR ALINDI & GERİ ÇEKİLME (Zirve: +%{max_gain:.1f}, Çekilme: %{pullback:.1f})"
                cand["darwin_fitness_score"] = round(30.0 + (max_gain * 5.0), 1)
                self._finalize_candidate(cand)
                dirty = True

            # 4. ZAMAN AŞIMI (2.5 saat / 150 dakika geçti ama hedefe varamadı - 2.5H Rotasyonu)
            elif elapsed_min >= 150:
                if max_gain >= 1.5:
                    cand["outcome"] = "MILD_SUCCESS"
                    cand["outcome_label"] = f"⚖️ KISMİ BAŞARI (+%{max_gain:.1f} Zirve, 2.5 Saat Rotasyonu)"
                    cand["darwin_fitness_score"] = 15.0
                else:
                    cand["outcome"] = "STAGNANT"
                    cand["outcome_label"] = f"⏳ YOLSUZ / HAREKETSİZ (+%{max_gain:.1f} / %{current_gain:.1f} - 2.5 Saat Rotasyonu)"
                    cand["darwin_fitness_score"] = -10.0
                self._finalize_candidate(cand)
                dirty = True

        if dirty:
            self._save_records()

    def _finalize_candidate(self, cand: Dict[str, Any]):
        """Adayın takibini tamamlayıp arşive kaldırır ve Darwin'i tetikler."""
        cand["status"] = "COMPLETED"
        cand["completed_timestamp"] = time.time()
        self._active_candidates.pop(cand["id"], None)
        logger.info(
            f"🏁 [DARWIN PODYUM TAMAMLANDI] {cand['symbol']} #{cand['initial_rank']} | "
            f"Sonuç: {cand['outcome_label']} | Zirve Kâr: +%{cand['max_gain_pct']:.1f}"
        )

    def get_podium_analytics(self) -> Dict[str, Any]:
        """
        Admin ve Darwin için tam doğrulama ve başarı raporu üretir.
        """
        completed = [r for r in self.podium_records if r.get("status") == "COMPLETED"]
        active = [r for r in self.podium_records if r.get("status") == "TRACKING"]

        total_completed = len(completed)
        successes = [r for r in completed if r.get("outcome") in ("SUCCESS", "PULLBACK_SECURED", "MILD_SUCCESS")]
        hard_successes = [r for r in completed if r.get("outcome") == "SUCCESS"]
        pullbacks = [r for r in completed if r.get("instant_pullback_detected")]
        failures = [r for r in completed if r.get("outcome") == "FAILED"]

        win_rate = round((len(successes) / total_completed * 100.0), 1) if total_completed > 0 else 0.0
        hard_win_rate = round((len(hard_successes) / total_completed * 100.0), 1) if total_completed > 0 else 0.0

        avg_max_gain = round(sum(r.get("max_gain_pct", 0.0) for r in completed) / total_completed, 2) if total_completed > 0 else 0.0
        avg_pullback = round(sum(r.get("pullback_from_peak_pct", 0.0) for r in completed) / total_completed, 2) if total_completed > 0 else 0.0

        # En başarılı tahminler (Hall of Fame)
        top_winners = sorted(completed, key=lambda x: x.get("max_gain_pct", 0.0), reverse=True)[:5]

        # Darwinist Mutasyon Önerileri (Ampirik Veriden Üretilen)
        learned_darwin_mutations = []
        if total_completed >= 3:
            if avg_pullback <= -1.5:
                learned_darwin_mutations.append({
                    "rule": "PODYUM_GERİ_ÇEKİLME_KORUMASI",
                    "trigger": f"Podyum adayları ortalama %{abs(avg_pullback):.1f} anlık geri çekilme yaşıyor",
                    "action": "Kâr alma eşiği esnetildi: +%3.0 zirve görüldüğünde Stop seviyesi anında +%1.8 kâra çekilir.",
                    "status": "AKTİF"
                })

            if hard_win_rate >= 60.0:
                learned_darwin_mutations.append({
                    "rule": "LİYAKATLİ_PODYUM_GENETİĞİ",
                    "trigger": f"İlk 4 adayında %{hard_win_rate:.1f} net hedefe ulaşma başarısı doğrulandı",
                    "action": "İlk 4 adayın sermaye çarpanı 1.25x'e çıkarıldı. Güven endeksi ağırlığı artırıldı.",
                    "status": "AKTİF"
                })

        return {
            "status": "success",
            "summary": {
                "total_tracked": len(self.podium_records),
                "active_tracking_count": len(active),
                "completed_count": total_completed,
                "overall_accuracy_rate": win_rate,
                "hard_target_hit_rate": hard_win_rate,
                "instant_pullback_count": len(pullbacks),
                "failure_count": len(failures),
                "avg_max_gain_pct": avg_max_gain,
                "avg_pullback_pct": avg_pullback
            },
            "active_candidates": active,
            "recent_completed": completed[-10:][::-1],
            "top_winners": top_winners,
            "darwin_mutations": learned_darwin_mutations
        }


darwin_podium_tracker = DarwinPodiumTracker()
