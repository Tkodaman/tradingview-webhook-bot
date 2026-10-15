"""
KALICILIK İZLEYİCİ — 'tek tur spike' ile 'kalıcı aday' ayrımı (giriş-hazır kapısı)
==================================================================================
Router her turda (saniyeler içinde) yeniden sıralar; skor-geçmişi temelli eski 'tutarlılık bonusu' 2 TUR (~saniyeler) bakıyordu ve
gerçek zamanda anlam taşımıyordu. Bu izleyici DUVAR SAATİYLE ölçer: varlık ne zamandır kesintisiz podyum-uygun ve sıralaması düşüyor mu?

  eligible=True olduğu sürece seri sürer; eligible=False VEYA GAP_S'den uzun görünmeme seriyi sıfırlar.
  entry_ready = seri yaşı >= MIN_AGE_S  ve  sıralama seri başlangıcından KÖTÜLEŞMEMİŞ (rank_delta >= 0)

Saf (ağ/IO'suz), iş parçacığı güvenli.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from typing import Any, Dict, Optional

MIN_AGE_S = 120.0       # asgari kesintisiz podyum-uygunluk süresi (giriş-hazır)
STRONG_AGE_S = 300.0    # güçlü kalıcılık
GAP_S = 180.0           # bu kadar görünmeyen varlığın serisi biter
BONUS_READY, BONUS_STRONG = 2.0, 3.0
RESTART_GRACE_S = 900.0   # yeniden başlatma/deploy kesintisi bu süreyi aşmadıysa seri KORUNUR (eskiden her deploy tüm serileri sıfırlıyordu)
SAVE_EVERY_S = 20.0


class PersistenceTracker:
    def __init__(self, path: Optional[str] = None) -> None:
        self._lock = threading.Lock()
        self._s: Dict[str, Dict[str, Any]] = {}
        self.path = path
        self._last_save = time.time()
        self._load()

    def _load(self, now: Optional[float] = None) -> None:
        """Kesinti RESTART_GRACE_S içindeyse seri sürer (son görülme = şimdi); daha eskisi düşer."""
        now = now if now is not None else time.time()
        try:
            if self.path and os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as fh:
                    for sym, st in (json.load(fh) or {}).items():
                        if now - float(st["last"]) <= RESTART_GRACE_S:
                            self._s[sym] = {"start": float(st["start"]), "last": now, "rank0": st.get("rank0"), "rank": st.get("rank")}
        except Exception:
            self._s = {}

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            snap = {k: dict(v) for k, v in self._s.items()}
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(snap, fh)
            os.replace(tmp, self.path)
            self._last_save = time.time()
        except Exception:
            pass

    def maybe_save(self, now: Optional[float] = None) -> None:
        if self.path and (now if now is not None else time.time()) - self._last_save >= SAVE_EVERY_S:
            self.save()

    def touch(self, sym: str, eligible: bool, now: Optional[float] = None) -> Dict[str, Any]:
        """Turda bir kez çağrılır. Dönen: {age_s, ready, bonus}. (sıralama bilgisi note_rank ile sonradan gelir)"""
        now = now if now is not None else time.time()
        sym = sym.upper()
        with self._lock:
            st = self._s.get(sym)
            if not eligible or st is None or now - st["last"] > GAP_S:
                if not eligible:
                    self._s.pop(sym, None)
                    return {"age_s": 0.0, "ready": False, "bonus": 0.0}
                st = {"start": now, "last": now, "rank0": None, "rank": None}
                self._s[sym] = st
            st["last"] = now
            age = now - st["start"]
        self.maybe_save(now)
        return {"age_s": round(age, 1), "ready": age >= MIN_AGE_S, "bonus": self.bonus(age)}

    @staticmethod
    def bonus(age_s: float) -> float:
        return BONUS_STRONG if age_s >= STRONG_AGE_S else (BONUS_READY if age_s >= MIN_AGE_S else 0.0)

    def note_rank(self, sym: str, rank: int) -> Optional[int]:
        """Sıralama bilindikten sonra çağrılır. Dönen: rank_delta (pozitif = seri başından beri yükseliyor). Seri yoksa None."""
        with self._lock:
            st = self._s.get(sym.upper())
            if st is None:
                return None
            if st["rank0"] is None:
                st["rank0"] = rank
            st["rank"] = rank
            return st["rank0"] - rank

    def state(self, sym: str, now: Optional[float] = None) -> Dict[str, Any]:
        now = now if now is not None else time.time()
        with self._lock:
            st = self._s.get(sym.upper())
            if st is None:
                return {"age_s": 0.0, "rank_delta": None, "entry_ready": False}
            age = now - st["start"]
            delta = None if st["rank0"] is None or st["rank"] is None else st["rank0"] - st["rank"]
        return {"age_s": round(age, 1), "rank_delta": delta, "entry_ready": bool(age >= MIN_AGE_S and (delta is None or delta >= 0))}

    def clear(self) -> None:
        with self._lock:
            self._s.clear()


persistence = PersistenceTracker(os.path.join(os.getcwd(), "data", "persistence_state.json"))
