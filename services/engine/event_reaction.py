"""
OLAY-TEPKİ DEFTERİ — "olay olduğunda piyasa ne yaptı?" (olay çalışması / event study), GERÇEK fiyat akışından
================================================================================================================
Kaydedilen olaylar:
  SESSION_OPEN_<seans>   : Tokyo / Hong Kong / Londra / BIST / NYSE açılışı (periyodik döngü)
  THREAT_<kategori>      : tehdit radarı yeni bir kategoriyi seviye>=1 yaptığında (savaş, salgın, terör...)
  MACRO_<tür>            : takvimdeki yüksek önemli makro olay yayımlandığında (FOMC, CPI, NFP...)
Her olay için olay anındaki endeks (kripto / NASDAQ / BIST eşit ağırlıklı zincir; market_clock) saklanır; +15 dk, +1 sa, +4 sa
sonraki GERÇEK ileri getiriler ölçülüp profile eklenir. Veri aralığı seriyi kapsamıyorsa ölçüm YAPILMAZ (uydurma yok).
Profil: tür başına n, ort getiri, std, yükselen oranı. Bu, "ABD açılışından sonra kripto genelde ne yapıyor?" sorusunun ölçülmüş cevabıdır.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

from core.logger import logger

HORIZONS = {"15m": 900, "1h": 3600, "4h": 14400}
DEDUPE_S = 1800
KEEP = 600
GROUPS = ("CRYPTO", "NASDAQ", "BIST")


class EventReactionLedger:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.path = os.path.join(self.data_dir, "event_reactions.json")
        self.events: List[Dict[str, Any]] = []
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                self.events = json.load(fh).get("events", [])
        except Exception:
            self.events = []

    def _save(self) -> None:
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.data_dir, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"events": self.events[-KEEP:]}, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception as e:
            logger.warning(f"[EVENT REACTION] yazılamadı: {e}")

    def record(self, etype: str, ts: float, meta: Optional[Dict[str, Any]] = None, clock: Any = None) -> bool:
        """Olayı kaydet (aynı tür 30 dk içinde tekrar kaydedilmez). Olay anı endeksi yoksa kaydedilmez (ölçülemez)."""
        with self._lock:
            if any(e["type"] == etype and abs(e["ts"] - ts) < DEDUPE_S for e in self.events):
                return False
            base = clock.index_at(ts) if clock else None
            if not base:
                return False
            self.events.append({"type": etype, "ts": ts, "base": base, "meta": meta or {}, "reaction": {}})
            self._save()
            return True

    def update(self, clock: Any, now: Optional[float] = None) -> int:
        """Süresi dolan ufuklar için ileri getirileri ölç. Dönen: yeni ölçüm sayısı."""
        now = now or time.time()
        n = 0
        with self._lock:
            for e in self.events:
                for hz, sec in HORIZONS.items():
                    if hz in e["reaction"] or now < e["ts"] + sec + 450:
                        continue
                    r = {g: clock.fwd_return(g, e["ts"], sec) for g in GROUPS}
                    e["reaction"][hz] = r if any(v is not None for v in r.values()) else {"unmeasured": True}
                    n += 1
            if n:
                self._save()
        return n

    def profile(self, etype_prefix: str = "") -> Dict[str, Any]:
        """Olay türü bazında (ön ek filtreli) ortalama tepki: {tür: {ufuk: {grup: {n, mean, std, up_pct}}}}."""
        acc: Dict[str, Dict[str, Dict[str, List[float]]]] = {}
        with self._lock:
            for e in self.events:
                if etype_prefix and not e["type"].startswith(etype_prefix):
                    continue
                for hz, r in e["reaction"].items():
                    for g in GROUPS:
                        v = r.get(g) if isinstance(r, dict) else None
                        if v is None:
                            continue
                        acc.setdefault(e["type"], {}).setdefault(hz, {}).setdefault(g, []).append(float(v))
        out: Dict[str, Any] = {}
        for t, hzs in acc.items():
            out[t] = {}
            for hz, gs in hzs.items():
                out[t][hz] = {}
                for g, vals in gs.items():
                    m = sum(vals) / len(vals)
                    sd = math.sqrt(max(0.0, sum(x * x for x in vals) / len(vals) - m * m))
                    out[t][hz][g] = {"n": len(vals), "mean_pct": round(m, 4), "std_pct": round(sd, 4),
                                     "up_pct": round(100.0 * sum(1 for x in vals if x > 0) / len(vals), 1)}
        return out

    def recent(self, k: int = 8) -> List[Dict[str, Any]]:
        with self._lock:
            return [{"type": e["type"], "ts": e["ts"], "meta": e.get("meta", {}), "reaction": e.get("reaction", {})} for e in self.events[-k:]]


event_ledger = EventReactionLedger()
