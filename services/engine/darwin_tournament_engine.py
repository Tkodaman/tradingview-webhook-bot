import os
import json
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any, Optional
from core.logger import logger

TRT = timezone(timedelta(hours=3))

class DarwinTournamentEngine:
    """
    DARWIN GLADYATÖR ARENASI (Self-Benchmarking Tournament & Evolution Engine)
    
    Her saat başı Dinamik Hedef Listesindeki ve Muazzam Fırsat bandındaki
    her grubun (KRİPTO, NASDAQ, BIST) İLK 4 LİDERİNİ ringe çıkarır (Snapshot).
    1 saat sonra canlı piyasa hakemliğinde bu varlıkların hedeflerine ulaşıp ulaşmadığını,
    PnL kârlılığını ve sıralama tutarlılığını retrospektif denetler.
    
    Elde edilen kazanma/kaybetme paternlerini Darwin genetiğine işleyerek
    sıralama algoritmasının (asset_universe_manager) ağırlıklarını dinamik olarak evrimleştirir.
    """
    
    def __init__(self):
        self.data_dir = os.path.join(os.getcwd(), "data")
        os.makedirs(self.data_dir, exist_ok=True)
        
        self.snapshots_file = os.path.join(self.data_dir, "darwin_arena_snapshots.json")
        self.history_file = os.path.join(self.data_dir, "darwin_arena_history.json")
        self.genetics_file = os.path.join(self.data_dir, "darwin_genetics.json")
        
        self.last_snapshot_hour = -1
        # Tek evrimci kuralı: genleri DarwinArenaRotation (kanıta dayalı) evriltir; bu motor yalnızca hakemlik/arşiv yapar.
        self.mutation_enabled = False
        self.last_evaluation_time = 0
        
        # Varsayılan Genetik Sıralama Çarpanları
        self.default_ranking_genes = {
            "xr_weight_mult": 1.0,               # X-Ray emir defteri katsayısı
            "cmf_weight_mult": 1.0,              # CMF para akışı katsayısı
            "vol_weight_mult": 1.0,              # Hacim patlaması katsayısı
            "vcp_weight_mult": 1.15,             # Volatilite sıkışması katsayısı
            "fomo_penalty_mult": 1.0,            # Aşırı alım / tepe tuzağı cezası
            "bearish_defier_weight_mult": 1.25,  # 🛡️ Ayıda Yeşillenenler (Göreceli Güç Alfası) katsayısı
            "total_arena_rounds": 0,
            "arena_win_rate_pct": 65.0,
            "last_mutation_time": time.time(),
            "last_champion": "ZROUSDT"
        }
        self._ensure_genetics_initialized()

    def _ensure_genetics_initialized(self):
        """Genetik dosyada sıralama çarpanlarının olmasını garanti eder."""
        try:
            from services.engine.json_store import update_json

            def _fill(genes):
                modified = False
                for k, v in self.default_ranking_genes.items():
                    if k not in genes:
                        genes[k] = v
                        modified = True
                return modified

            update_json(self.genetics_file, _fill)
        except Exception as e:
            logger.error(f"❌ [ARENA GENETICS INIT ERROR]: {e}")

    def get_ranking_genes(self) -> Dict[str, float]:
        """Sıralama motorunun kullandığı canlı genetik çarpanları döner."""
        try:
            if os.path.exists(self.genetics_file):
                with open(self.genetics_file, "r", encoding="utf-8") as f:
                    genes = json.load(f)
                    return {
                        "xr_weight_mult": float(genes.get("xr_weight_mult", 1.0)),
                        "cmf_weight_mult": float(genes.get("cmf_weight_mult", 1.0)),
                        "vol_weight_mult": float(genes.get("vol_weight_mult", 1.0)),
                        "vcp_weight_mult": float(genes.get("vcp_weight_mult", 1.15)),
                        "fomo_penalty_mult": float(genes.get("fomo_penalty_mult", 1.0)),
                        "bearish_defier_weight_mult": float(genes.get("bearish_defier_weight_mult", 1.25)),
                    }
        except Exception:
            pass
        return {k: self.default_ranking_genes[k] for k in ["xr_weight_mult", "cmf_weight_mult", "vol_weight_mult", "vcp_weight_mult", "fomo_penalty_mult", "bearish_defier_weight_mult"]}

    def take_hourly_snapshot(self, market_ticks: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Her saat başı (veya ilk çalıştırmada) her gruptan İLK 4 varlığı mühürler.
        """
        now = datetime.now(TRT)
        current_hour = now.hour
        
        # Aynı saat içinde birden fazla snapshot almayı önle (saat başı disiplini)
        if current_hour == self.last_snapshot_hour:
            return None

        crypto_list = []
        bist_list = []
        nasdaq_list = []

        for item in market_ticks.values():
            mkt = item.get("market")
            if mkt == "CRYPTO": crypto_list.append(item)
            elif mkt == "BIST": bist_list.append(item)
            elif mkt == "NASDAQ": nasdaq_list.append(item)

        # Muazzam Fırsat Adayları (Hacim > 2.5x ve XR >= 1.0 olanlar)
        massive_candidates = [
            i for i in market_ticks.values() 
            if float(i.get("volume_ratio", 0) or 0) >= 2.5 and float(i.get("xray_ratio", 1.0) or 1.0) >= 1.0
        ]
        massive_candidates.sort(key=lambda x: float(x.get("volume_ratio", 0) or 0), reverse=True)

        # Sıralama: ham sözlük sırası yerine ortak (gen + rejim + dış sinyal) skoru ve 4/4/2 kotası
        try:
            from services.engine.darwin_arena_rotation import darwin_arena_rotation
            ranked = darwin_arena_rotation.rank_assets(market_ticks)
            crypto_list = [r["tick"] for r in ranked["CRYPTO"]]
            nasdaq_list = [r["tick"] for r in ranked["NASDAQ"]]
            bist_list = [r["tick"] for r in ranked["BIST"]]
        except Exception as e:
            logger.warning(f"[DARWIN ARENA] ortak sıralama kullanılamadı, ham liste: {e}")

        def extract_top4(lst: list, limit: int = 4) -> list:
            top4 = []
            for rank, it in enumerate(lst[:limit], 1):
                p = float(it.get("price", 0) or 0)
                h = float(it.get("hedef_price", 0) or p * 1.05)
                h_pct = float(it.get("hedef_pct", 5.0) or 5.0)
                c_pct = float(it.get("confidence", 50.0) or 50.0)
                
                top4.append({
                    "rank": rank,
                    "symbol": it.get("symbol"),
                    "market": it.get("market"),
                    "entry_price": p,
                    "target_price": h,
                    "target_pct": h_pct,
                    "confidence": c_pct,
                    "xray_ratio": float(it.get("xray_ratio", 1.0) or 1.0),
                    "volume_ratio": float(it.get("volume_ratio", 1.0) or 1.0),
                    "cmf": float(it.get("cmf", 0.0) or 0.0),
                    "rsi": float(it.get("rsi_mtf", 50.0) or 50.0),
                    "badge": it.get("badge", "")
                })
            return top4

        crypto_gladiators = extract_top4(crypto_list)
        nasdaq_gladiators = extract_top4(nasdaq_list, 4)
        bist_gladiators = extract_top4(bist_list, 2)
        massive_gladiators = extract_top4(massive_candidates)

        if not crypto_gladiators and not nasdaq_gladiators:
            return None

        round_id = f"ARENA-ROUND-{now.strftime('%Y%m%d-%H%M')}"
        snapshot_data = {
            "round_id": round_id,
            "timestamp": now.strftime("%Y-%m-%d %H:%M:%S TRT"),
            "timestamp_epoch": time.time(),
            "hour": current_hour,
            "evaluated": False,
            "groups": {
                "CRYPTO": crypto_gladiators,
                "NASDAQ": nasdaq_gladiators,
                "BIST": bist_gladiators,
                "MUAZZAM_FIRSAT": massive_gladiators
            }
        }

        # Snapshot kütüğüne ekle
        snapshots = self._load_json(self.snapshots_file, default=[])
        snapshots.append(snapshot_data)
        
        # Son 48 saatlik snapshotları tut
        if len(snapshots) > 48:
            snapshots = snapshots[-48:]
            
        self._save_json(self.snapshots_file, snapshots)
        self.last_snapshot_hour = current_hour
        
        logger.info(f"🏛️ [DARWIN ARENA] Yeni Saatlik Gladyatör Tescili Alındı: {round_id} (Kripto: {len(crypto_gladiators)}, Nasdaq: {len(nasdaq_gladiators)}, Muazzam: {len(massive_gladiators)})")
        return snapshot_data

    def evaluate_pending_rounds(self, current_market_ticks: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        En az 45 dakika önce alınmış ve henüz değerlendirilmemiş snapshotları
        canlı piyasa fiyatlarıyla hakem denetiminden geçirir.
        """
        snapshots = self._load_json(self.snapshots_file, default=[])
        if not snapshots:
            return []

        now_epoch = time.time()
        evaluated_rounds = []
        updated = False

        for snap in snapshots:
            if snap.get("evaluated", False):
                continue

            age_seconds = now_epoch - snap.get("timestamp_epoch", now_epoch)
            # En az 45 dakika geçmiş olmalı (veya test modunda 30+ dk)
            if age_seconds < 2700:
                continue

            # Hakemlik Analizi
            evaluation = self._score_round(snap, current_market_ticks)
            snap["evaluated"] = True
            snap["evaluation_result"] = evaluation
            updated = True
            evaluated_rounds.append(evaluation)

            # Geçmiş maç kütüğüne arşivle
            self._archive_round_result(evaluation)

            # Darwinist Evrim Mutasyonu
            self._apply_darwinian_mutation(evaluation)

        if updated:
            self._save_json(self.snapshots_file, snapshots)

        return evaluated_rounds

    def _score_round(self, snapshot: Dict[str, Any], current_ticks: Dict[str, Any]) -> Dict[str, Any]:
        """
        Bir turun tüm gladyatörlerini skorlar ve kazananı belirler.
        """
        round_id = snapshot.get("round_id")
        groups = snapshot.get("groups", {})
        
        group_results = {}
        all_gladiators_flat = []

        total_wins = 0
        total_battles = 0

        for grp_name, gladiators in groups.items():
            if not gladiators:
                continue
            
            scored_glads = []
            for g in gladiators:
                sym = g.get("symbol")
                entry_p = g.get("entry_price", 0)
                target_p = g.get("target_price", 0)
                target_pct = g.get("target_pct", 5.0)

                # Anlık canlı fiyatı bul
                curr_item = current_ticks.get(sym) or current_ticks.get(f"BINANCE:{sym}") or current_ticks.get(f"NASDAQ:{sym}") or current_ticks.get(f"BIST:{sym}")
                curr_p = float(curr_item.get("price", entry_p) or entry_p) if curr_item else entry_p

                # PnL & Hedef Başarısı
                pnl_pct = ((curr_p - entry_p) / entry_p * 100) if entry_p > 0 else 0.0
                target_diff = (target_p - entry_p) if entry_p > 0 else 1.0
                realized_diff = (curr_p - entry_p)
                
                # Hedef verimliliği (Target Efficiency): Hedefe ne kadar yaklaştı?
                target_efficiency = (realized_diff / target_diff) if target_diff != 0 else 0.0
                target_hit = curr_p >= target_p if target_pct > 0 else curr_p <= target_p
                is_win = pnl_pct > 0.2 or target_hit

                # Kompozit Gladyatör Puanı: PnL + Hedef Verimliliği + (Sıralama primi)
                gladiator_score = (pnl_pct * 2.0) + (min(2.0, target_efficiency) * 15.0) + (10.0 if target_hit else 0.0)

                # 🛡️ Ayıda Yeşillenen (Bearish Defier) Primi:
                # Piyasa düşerken (BTC < -0.5% veya piyasa çöküşünde) pozitif PnL yapan gladyatörlere +5 dövüş puanı
                bearish_defier_mult = float(self.get_ranking_genes().get("bearish_defier_weight_mult", 1.25))
                btc_tick = current_ticks.get("BTCUSDT") or current_ticks.get("BINANCE:BTCUSDT") or {}
                btc_chg = float(btc_tick.get("change_pct", 0.0) or 0.0)
                if btc_chg < -0.5 and pnl_pct > 0.0:
                    gladiator_score += (5.0 * bearish_defier_mult)
                elif pnl_pct > 0.2:
                    gladiator_score += 5.0

                scored = dict(g)
                scored.update({
                    "current_price": curr_p,
                    "pnl_pct": round(pnl_pct, 2),
                    "target_hit": target_hit,
                    "target_efficiency_pct": round(target_efficiency * 100, 1),
                    "gladiator_score": round(gladiator_score, 2),
                    "is_win": is_win
                })
                scored_glads.append(scored)

                total_battles += 1
                if is_win: total_wins += 1
                all_gladiators_flat.append(scored)

            # Grup içi en başarılı gladyatör
            scored_glads.sort(key=lambda x: x["gladiator_score"], reverse=True)
            group_results[grp_name] = {
                "gladiators": scored_glads,
                "group_avg_pnl": round(sum(x["pnl_pct"] for x in scored_glads) / len(scored_glads), 2) if scored_glads else 0.0,
                "group_win_count": sum(1 for x in scored_glads if x["is_win"]),
                "group_total": len(scored_glads)
            }

        # Tüm turun mutlak şampiyonu
        all_gladiators_flat.sort(key=lambda x: x["gladiator_score"], reverse=True)
        champion = all_gladiators_flat[0] if all_gladiators_flat else None
        underdog = None
        # Sürpriz At: Listede 4. sırada olup da en yüksek PnL yapan
        for g in all_gladiators_flat:
            if g.get("rank") == 4 and g.get("pnl_pct", 0) > 1.5:
                underdog = g
                break

        overall_win_rate = (total_wins / total_battles * 100) if total_battles > 0 else 50.0

        return {
            "round_id": round_id,
            "evaluated_at": datetime.now(TRT).strftime("%Y-%m-%d %H:%M:%S TRT"),
            "snapshot_timestamp": snapshot.get("timestamp"),
            "overall_win_rate_pct": round(overall_win_rate, 1),
            "total_battles": total_battles,
            "total_wins": total_wins,
            "champion": champion,
            "underdog_surprise": underdog,
            "groups": group_results
        }

    def _apply_darwinian_mutation(self, evaluation: Dict[str, Any]):
        """
        Maç sonuçlarındaki başarı faktörlerini analiz edip dinamik sıralama ağırlıklarını mutasyona uğratır.
        (Varsayılan KAPALI: tek şampiyon gürültülüdür; evrimi DarwinArenaRotation yürütür.)
        """
        if not getattr(self, "mutation_enabled", False):
            return
        try:
            genes = self._load_json(self.genetics_file, default=dict(self.default_ranking_genes))
            
            champ = evaluation.get("champion")
            win_rate = evaluation.get("overall_win_rate_pct", 50.0)

            # Mutasyon Adımları
            xr_mult = float(genes.get("xr_weight_mult", 1.0))
            cmf_mult = float(genes.get("cmf_weight_mult", 1.0))
            vol_mult = float(genes.get("vol_weight_mult", 1.0))
            fomo_mult = float(genes.get("fomo_penalty_mult", 1.0))
            defier_mult = float(genes.get("bearish_defier_weight_mult", 1.25))

            if champ:
                c_xr = float(champ.get("xray_ratio", 1.0))
                c_cmf = float(champ.get("cmf", 0.0))
                c_vol = float(champ.get("volume_ratio", 1.0))
                c_rsi = float(champ.get("rsi", 50.0))
                c_pnl = float(champ.get("pnl_pct", 0.0))

                # Kazananın özellikleri ödüllendirilir
                if c_xr >= 1.2:
                    xr_mult = min(2.0, xr_mult + 0.05)
                if c_cmf > 0.05:
                    cmf_mult = min(2.0, cmf_mult + 0.05)
                if c_vol >= 2.0:
                    vol_mult = min(2.0, vol_mult + 0.05)
                if c_pnl > 0.5:
                    defier_mult = min(2.5, defier_mult + 0.05)

                # Kaybedenlerin tepeye oturması (FOMO) durumunda ceza artırılır
                if win_rate < 50.0 and c_rsi > 65.0:
                    fomo_mult = min(2.5, fomo_mult + 0.10)
                elif win_rate >= 70.0:
                    # Başarılı periyotta disiplin korunur
                    pass

            genes["xr_weight_mult"] = round(xr_mult, 2)
            genes["cmf_weight_mult"] = round(cmf_mult, 2)
            genes["vol_weight_mult"] = round(vol_mult, 2)
            genes["fomo_penalty_mult"] = round(fomo_mult, 2)
            genes["bearish_defier_weight_mult"] = round(defier_mult, 2)
            genes["total_arena_rounds"] = int(genes.get("total_arena_rounds", 0)) + 1
            genes["arena_win_rate_pct"] = round(win_rate, 1)
            genes["last_champion"] = champ.get("symbol") if champ else "N/A"
            genes["last_mutation_time"] = time.time()
            genes["last_mutation_str"] = datetime.now(TRT).strftime("%Y-%m-%d %H:%M:%S TRT")

            self._save_json(self.genetics_file, genes)
            logger.info(f"🧬 [DARWIN MUTASYONU] Sıralama genleri güncellendi: XR_x={xr_mult:.2f}, CMF_x={cmf_mult:.2f}, VOL_x={vol_mult:.2f}, FOMO_Pen_x={fomo_mult:.2f}, Defier_x={defier_mult:.2f} (Şampiyon: {genes['last_champion']})")
        except Exception as e:
            logger.error(f"❌ [APPLY MUTATION ERROR]: {e}")

    def _archive_round_result(self, evaluation: Dict[str, Any]):
        """Tamamlanan turu kalıcı geçmişe ekler."""
        history = self._load_json(self.history_file, default=[])
        history.append(evaluation)
        if len(history) > 100:
            history = history[-100:]
        self._save_json(self.history_file, history)

    def get_arena_telemetry(self, current_ticks: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Dashboard ve API için canlı Gladyatör Ligi telemetrisini döner.
        """
        snapshots = self._load_json(self.snapshots_file, default=[])
        history = self._load_json(self.history_file, default=[])
        genes = self._load_json(self.genetics_file, default=dict(self.default_ranking_genes))

        # En son aktif (veya son alınan) snapshot
        active_round = snapshots[-1] if snapshots else None
        active_gladiators_live = {}

        if active_round and current_ticks:
            for grp, glads in active_round.get("groups", {}).items():
                live_list = []
                for g in glads:
                    sym = g.get("symbol")
                    ep = g.get("entry_price", 0)
                    t_item = current_ticks.get(sym) or current_ticks.get(f"BINANCE:{sym}") or current_ticks.get(f"NASDAQ:{sym}") or current_ticks.get(f"BIST:{sym}")
                    cp = float(t_item.get("price", ep) or ep) if t_item else ep
                    pnl = round(((cp - ep) / ep * 100), 2) if ep > 0 else 0.0
                    
                    item_dict = dict(g)
                    item_dict["current_price"] = cp
                    item_dict["live_pnl_pct"] = pnl
                    item_dict["is_ahead"] = pnl > 0.0
                    live_list.append(item_dict)
                active_gladiators_live[grp] = live_list

        last_eval = history[-1] if history else None

        # Toplam İstatistikler
        total_eval_rounds = len(history)
        avg_historical_wr = round(sum(h.get("overall_win_rate_pct", 50.0) for h in history) / total_eval_rounds, 1) if total_eval_rounds > 0 else genes.get("arena_win_rate_pct", 65.0)

        return {
            "status": "ACTIVE_RUNNING",
            "active_round_id": active_round.get("round_id") if active_round else "BEKLEMEDE",
            "active_round_time": active_round.get("timestamp") if active_round else None,
            "active_gladiators": active_gladiators_live if active_gladiators_live else (active_round.get("groups", {}) if active_round else {}),
            "last_completed_round": last_eval,
            "all_time_stats": {
                "total_rounds": total_eval_rounds,
                "average_win_rate_pct": avg_historical_wr,
                "current_champion": genes.get("last_champion", "ZROUSDT"),
                "evolution_cycles": genes.get("total_arena_rounds", 0)
            },
            "genetic_ranking_multipliers": {
                "xr_weight_mult": genes.get("xr_weight_mult", 1.0),
                "cmf_weight_mult": genes.get("cmf_weight_mult", 1.0),
                "vol_weight_mult": genes.get("vol_weight_mult", 1.0),
                "vcp_weight_mult": genes.get("vcp_weight_mult", 1.15),
                "fomo_penalty_mult": genes.get("fomo_penalty_mult", 1.0),
                "bearish_defier_weight_mult": genes.get("bearish_defier_weight_mult", 1.25)
            }
        }

    def _load_json(self, filepath: str, default: Any) -> Any:
        try:
            if os.path.exists(filepath):
                with open(filepath, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return default

    def _save_json(self, filepath: str, data: Any):
        try:
            from services.engine.json_store import atomic_write_json, update_json
            if filepath == self.genetics_file and isinstance(data, dict):
                # Ortak genetik dosya: başka motorun eklediği anahtarlar silinmesin (birleştir), atomik yaz.
                update_json(filepath, lambda g: g.update(data))
            else:
                atomic_write_json(filepath, data)
        except Exception as e:
            logger.error(f"❌ [SAVE JSON ERROR] {filepath}: {e}")

darwin_tournament_engine = DarwinTournamentEngine()
