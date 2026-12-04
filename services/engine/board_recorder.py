"""
TAHTA KAYDEDİCİ — yarış listesinin (canlı matris) kripto anlık görüntüsünü diske yazar (jsonl, 5 dk'da bir)
===========================================================================================================
Neden: 'hangi faz / sıra / kanıt kombinasyonu gerçekten net +%4'e gidiyor?' sorusu ancak tahta ANINDAKİ özelliklerle, sonrasında
oluşan fiyat yolu birlikte tutulursa cevaplanır. Bellek-içi döngü bağlamı (arena cycle_ctx) yeniden başlatmada kaybolur ve yol-bağımlı
(TP mi SL mi) etiket içermez. Etiketleme tools/board_outcome_report.py ile Binance mumlarından (çevrimdışı) yapılır.
Yalnız KRİPTO (etiket kaynağı Binance). Her satır: ts, sembol, faz, rütbe, sıra, skor, fiyat ve karar özellikleri. Boyut sınırlı (döner).
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

INTERVAL_S = 300.0
TOP_N = 30
MAX_BYTES = 40 * 1024 * 1024


def _pf_enf(it):
    try:
        from services.engine.behavior_atlas import enforced
        return bool(enforced(it.get("pfield")))
    except Exception:
        return None


def row_of(it: Dict[str, Any], now: float) -> Dict[str, Any]:
    raw = it.get("mtf_raw") or {}
    return {"ts": round(now, 1), "symbol": str(it.get("symbol", "")).upper(),
            "phase": it.get("momentum_phase"), "tier": it.get("tier"), "rank": it.get("rank_index"), "rank_key": it.get("rank_key"),
            "price": it.get("price"), "chg": it.get("change_pct"), "rsi": it.get("rsi"), "vol": it.get("volume_ratio"),
            "xr": it.get("xray_ratio"), "cmf": it.get("cmf"), "atr_pct": it.get("atr_pct"), "runway": it.get("runway_pct"),
            "runway_real": it.get("runway_real"), "wall": it.get("runway_wall"), "wall_swing": it.get("runway_wall_swing"), "peak_dd": it.get("peak_drawdown_pct"),
            "accel": it.get("accel") or [], "tape": it.get("tape"), "rs_4h": it.get("rs_4h"), "squeeze_pct": it.get("squeeze_pct"),
            "catalyst": it.get("catalyst"), "persist_s": it.get("persist_s"), "cell_pts": it.get("cell_pts"), "entry_ready": it.get("entry_ready"),
            "rank_delta": it.get("rank_delta"), "podium": bool(it.get("podium_eligible")), "late": bool(it.get("is_late_fomo")),
            "classic_podium": it.get("classic_podium"), "is_flash": bool(it.get("is_flash")), "flash_override": bool(it.get("flash_override")),
            "was_late": it.get("was_late"), "late_runway": bool(it.get("late_runway")), "late_override": bool(it.get("late_override")),
            "chg_1h": raw.get("chg_1h"), "chg_4h": raw.get("chg_4h"),
            "social": it.get("social_pulse"), "news_pulse": it.get("news_pulse"),   # sosyal/haber nabzı: puana etkisiz gözlem (etki ölçülecek)
            # dinamik bant (dynamic_bands): ölçek + kaynağı + statik kuralın hükmü -> rapor bandın etkisini ayırır
            "vol_d": it.get("vol_d"), "band_scale": (it.get("band") or {}).get("scale"), "band_k": (it.get("band") or {}).get("k_vol"),
            "band_src": (it.get("band") or {}).get("src"), "band_tape": (it.get("band") or {}).get("tape"),
            "accel_static": it.get("accel_static") or [],
            "surge": _surge(it),
            "chase": bool(it.get("chase_block")),
            "rchase": bool(it.get("regime_chase")), "rchase_enf": bool(it.get("regime_chase_enf")),   # rejim kovalama kapısı (ölçüm + huni)
            "thin": _thin(it),   # likidite katmanı: 24 sa hacmi $2M-$5M (liquidity_tier denetiminden geçmiş) mi
            # olasılık alanı (behavior_atlas): canlı sınama için varlığın rejimdeki P(TP önce), başabaş ve 'yapmıyor' hükmü
            "pf_p": (it.get("pfield") or {}).get("p_tp_first"), "pf_be": (it.get("pfield") or {}).get("breakeven"),
            "pf_veto": (it.get("pfield") or {}).get("veto"), "pf_enf": _pf_enf(it), "pf_n": (it.get("pfield") or {}).get("n")}   # kovalama filtresi (chase_filter): podyumdan çıkarıldı mı


def _thin(it: Dict[str, Any]) -> bool:
    try:
        from services.data_ingestion.asset_universe_manager import asset_universe_manager
        return ("BINANCE:" + str(it.get("symbol", "")).upper()) in asset_universe_manager.thin_members
    except Exception:
        return False


def _surge(it: Dict[str, Any]) -> bool:
    try:
        from services.engine.surge_radar import is_surge
        return bool(is_surge(it)[0])
    except Exception:
        return False


class BoardRecorder:
    def __init__(self, path: Optional[str] = None, interval_s: float = INTERVAL_S, top_n: int = TOP_N, max_bytes: int = MAX_BYTES):
        self.path = path or os.path.join(os.getcwd(), "data", "board_snapshots.jsonl")
        self.interval_s, self.top_n, self.max_bytes = interval_s, top_n, max_bytes
        self._last = 0.0
        self._lock = threading.Lock()

    def select(self, rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for it in rows:
            if str(it.get("market")).upper() != "CRYPTO" or it.get("is_reversal") or not it.get("symbol"):
                continue
            if not (it.get("price") or 0) > 0:
                continue
            # İlk-N dışından / kapısı kapalı (geç kilidi) hacimle sıçrayan (METIS tipi) satır da yazılır: karşı-olgusal ölçüm
            # ('ilk tetikte binilseydi?') yoksa canlıda hiç yapılamaz. Rapor bunu 'hareketli' diliminde ayrı gösterir.
            if _surge(it):
                out.append(it)
                continue
            if it.get("is_flash"):
                out.append(it)             # flash adayı ilk-N dışında / kapı kapalı da yazılır: flash yakalama ölçümü tahtayla sınırlı kalmasın
                continue
            if it.get("decision_gate") != "ALLOW_ENTRY":
                continue
            if it.get("podium_eligible") or (it.get("rank_index") or 9999) <= self.top_n:
                out.append(it)
        return out

    def maybe_record(self, rows: Iterable[Dict[str, Any]], now: Optional[float] = None) -> int:
        """Aralık dolmadıysa 0. Hata sessiz (ticaret hattını etkilemez). Dönen: yazılan satır sayısı."""
        now = now if now is not None else time.time()
        with self._lock:
            if now - self._last < self.interval_s:
                return 0
            self._last = now
        try:
            sel = [row_of(it, now) for it in self.select(rows)]
            if not sel:
                return 0
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path) > self.max_bytes:
                os.replace(self.path, self.path + ".1")
            with open(self.path, "a", encoding="utf-8") as fh:
                for r in sel:
                    fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
            return len(sel)
        except Exception:
            return 0


board_recorder = BoardRecorder()
