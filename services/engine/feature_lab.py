"""
ÖZELLİK LABORATUVARI — hangi gösterge, hangi zaman diliminde, ŞU AN gerçekten öngörücü? (canlı, rejime uyarlanan pay oranları)
==============================================================================================================================
Geri test gösterdi ki göstergelerin işareti/gücü REJİME göre değişiyor (ör. CMF(4h) aylık IC: Mayıs +0.11, Ekim -0.08; kısa örnekte
ters, uzun örnekte düz). Sabit ağırlık bu yüzden adil değildir. Burada her saat evrenin kesit özellikleri + fiyatı kaydedilir;
+4 saat sonra gerçekleşen getiriyle her özelliğin kesit sıra korelasyonu (IC) ölçülür ve ağırlık şöyle güncellenir (geri testteki
'adapt' stratejisinin aynısı, sızıntısız: yalnız hedefi çözülmüş gözlemler):

    w_f = (1-s) * (ön_işaret * ön_ağırlık)  +  s * clip(t_stat/3, -1, 1) * |ön_ağırlık|,    s = n / (n + N0)

n<MIN_N ise ön bilgi aynen kalır (uydurma öğrenme yok). Ağırlık büyüklüğü en çok |ön ağırlık|; işaret ancak güçlü kanıtla (|t| yüksek) ters
dönebilir. Piyasa grubu (CRYPTO/NASDAQ/BIST) başına ayrı öğrenilir.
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
from services.engine import mtf_evidence as ev

SNAP_EVERY_S = 3300            # ~saatlik
KEEP_S = 8 * 86400
HORIZON_S = 4 * 3600
TOL_S = 1500                   # ileri fiyat için +-25 dk tolerans
WINDOW = 160                   # son kaç çözülmüş SAATLİK anın IC'si (4 saatte bir örneklenince ~40 bağımsız gözlem)
STRIDE = 4                     # +4sa ufuk: saatlik IC'ler ~4 kat örtüşür; bağımsızlık için her 4. an alınır (geri testteki step=4 ile aynı)
N0 = 30.0
MIN_N = 8                      # örtüşmesiz gözlem sayısı (~32 saat)
FLIP_MIN_N, FLIP_MIN_T = 24, 3.0   # işaret çevirme yalnız güçlü kanıtla: >=24 örtüşmesiz gözlem (~4 gün) ve |t|>=3
MIN_CROSS = 20                 # bir anda IC için asgari kesit boyutu


def _spearman(x: List[float], y: List[float]) -> Optional[float]:
    n = len(x)
    if n < MIN_CROSS:
        return None

    def rk(v):
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2.0
            i = j + 1
        return r
    rx, ry = rk(x), rk(y)
    mx, my = sum(rx) / n, sum(ry) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy)


class FeatureLab:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.path = os.path.join(self.data_dir, "feature_panel.json")
        self.snaps: List[Dict[str, Any]] = []              # {"ts": t, "rows": {sym: {"m": market, "px": price, "f": {feat: val}}}}
        self._cache: Dict[tuple, Any] = {}
        self._last_save = 0.0
        self._saving = False
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh).get("snaps", [])
            # Şema doğrulaması: geçerli JSON ama bozuk içerik (eksik ts/rows, yanlış tip) sessizce MTF'i öldürmesin
            self.snaps = [s for s in raw if isinstance(s, dict) and isinstance(s.get("ts"), (int, float)) and isinstance(s.get("rows"), dict)]
        except Exception:
            self.snaps = []

    def _save(self, sync: bool = True) -> None:
        """Atomik yazım. sync=False: arka plan iş parçacığında (matris isteğinin olay döngüsünü ~0.5 sn bloklamaması için)."""
        if not sync:
            if self._saving:
                return
            self._saving = True
            data = list(self.snaps)
            threading.Thread(target=self._write, args=(data,), daemon=True).start()
            return
        self._write(list(self.snaps))

    def _write(self, snaps) -> None:
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.data_dir, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"snaps": snaps}, fh, separators=(",", ":"), allow_nan=False)
            os.replace(tmp, self.path)
            self._last_save = time.time()
        except Exception as e:
            logger.warning(f"[FEATURE LAB] yazılamadı: {e}")
        finally:
            self._saving = False

    # ------------------------------------------------------------------ kayıt
    def record(self, rows: Dict[str, Dict[str, Any]], now: Optional[float] = None) -> bool:
        """Saatte bir kesit özelliklerini + fiyatı kaydet. rows: sembol -> matris satırı (market, price, mtf, rsi, ...)."""
        now = now or time.time()
        with self._lock:
            if self.snaps and now - self.snaps[-1]["ts"] < SNAP_EVERY_S:
                return False
            snap: Dict[str, Any] = {}
            for sym, r in rows.items():
                px = ev._num(r.get("price"))
                if not px or px <= 0 or r.get("decision_gate") == "DATA_BLOCKED":
                    continue
                f = ev.extract(r)
                snap[sym] = {"m": r.get("market"), "px": px, "f": {k: (None if v is None else round(v, 5)) for k, v in f.items()}}
            if len(snap) < MIN_CROSS:
                return False
            self.snaps.append({"ts": now, "rows": snap})
            cut = now - KEEP_S
            self.snaps = [s for s in self.snaps if s["ts"] >= cut]
            if now - self._last_save > 1800 or len(self.snaps) <= 2:
                self._save(sync=False)
            return True

    # ------------------------------------------------------------------ ölçüm
    def _fwd_snapshot(self, ts: float) -> Optional[Dict[str, Any]]:
        best = None
        for s in self.snaps:
            d = abs(s["ts"] - (ts + HORIZON_S))
            if d <= TOL_S and (best is None or d < abs(best["ts"] - (ts + HORIZON_S))):
                best = s
        return best

    def _pairs(self, now: float):
        """(an, +4sa sonraki an) çiftleri; hedefi çözülmüş olanlar."""
        out = []
        for s in self.snaps:
            if s["ts"] + HORIZON_S > now:
                continue
            fw = self._fwd_snapshot(s["ts"])
            if fw:
                out.append((s, fw))
        return out

    def ic_series(self, market: str, feature: str, now: Optional[float] = None, pairs=None) -> List[float]:
        """Hedefi (+4sa) çözülmüş anlar için özelliğin kesit sıra korelasyonları (zaman sırasıyla, son WINDOW)."""
        now = now or time.time()
        out: List[float] = []
        for s, fw in (pairs if pairs is not None else self._pairs(now)):
            xs, ys = [], []
            for sym, r in s["rows"].items():
                if r["m"] != market:
                    continue
                v = (r.get("f") or {}).get(feature)
                p1 = (fw.get("rows") or {}).get(sym, {}).get("px")
                if v is None or not p1 or not isinstance(v, (int, float)):
                    continue
                xs.append(v)
                ys.append((p1 / r["px"] - 1.0) * 100.0)
            ic = _spearman(xs, ys)
            if ic is not None:
                out.append(ic)
        return out[-WINDOW:][::-1][::STRIDE][::-1]          # en yeni ankora sabitlenmiş, her 4. an (örtüşmesiz)

    def stats(self, market: str, now: Optional[float] = None) -> Dict[str, Any]:
        key = ("stats", market, len(self.snaps), int((now or time.time()) // 600))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        res = self._stats(market, now)
        with self._lock:
            self._cache[key] = res
        return res

    def _stats(self, market: str, now: Optional[float] = None) -> Dict[str, Any]:
        res = {}
        pairs = self._pairs(now or time.time())
        for f, layer, sign, w in ev.PRIOR:
            ser = self.ic_series(market, f, now, pairs)
            n = len(ser)
            if n >= 2:
                m = sum(ser) / n
                sd = math.sqrt(sum((x - m) ** 2 for x in ser) / (n - 1))
                t = m / (sd / math.sqrt(n)) if sd > 0 else 0.0
            else:
                m, t = 0.0, 0.0
            res[f] = {"n": n, "ic": round(m, 4), "t": round(t, 2), "layer": layer, "prior": round(sign * w, 3)}
        return res

    def weights(self, market: str, now: Optional[float] = None) -> Optional[Dict[str, float]]:
        """Uyarlanmış işaretli ağırlıklar (yeterli kanıt yoksa None -> ön bilgi). 10 dk önbellekli."""
        now = now or time.time()
        key = (market, len(self.snaps), int(now // 1800))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            if len(self._cache) > 32:
                self._cache.clear()
            st = self.stats(market, now)
            usable = [v for v in st.values() if v["n"] >= MIN_N]
            if not usable:
                self._cache[key] = None
                return None
            out: Dict[str, float] = {}
            for f, v in st.items():
                prior = v["prior"]
                if v["n"] >= MIN_N:
                    s = v["n"] / (v["n"] + N0)
                    learned = max(-1.0, min(1.0, v["t"] / 3.0)) * abs(prior)
                    flips = learned * prior < 0
                    if flips and not (v["n"] >= FLIP_MIN_N and abs(v["t"]) >= FLIP_MIN_T):
                        learned = 0.0                       # zayıf kanıt işareti ÇEVİREMEZ, yalnız ön ağırlığı küçültebilir
                    out[f] = (1 - s) * prior + s * learned
                else:
                    out[f] = prior
            self._cache[key] = out
            return out

    def status(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        resolved = sum(1 for s in self.snaps if s["ts"] + HORIZON_S <= now and self._fwd_snapshot(s["ts"]))
        return {"snapshots": len(self.snaps), "resolved_4h": resolved, "min_for_adaptation": MIN_N,
                "adaptive": {m: bool(self.weights(m, now)) for m in ("CRYPTO", "NASDAQ", "BIST")}}


feature_lab = FeatureLab()
