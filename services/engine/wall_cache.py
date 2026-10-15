"""
SALINIM DUVARI ÖNBELLEĞİ — son 48 saatin pivot tepeleri (kriptoda gerçek 'önündeki direnç' ölçüsü)
===============================================================================================
Router yalnız 60 dk mum tepesini ve EMA200 mesafelerini biliyordu; 'yükselmiş ama bitmemiş' (DEVAM) adayın önünde yakın bir 24-48 saatlik
tepe varsa yolu kısadır. Bu önbellek Binance 1s mumlarından (data-api.binance.vision) arka planda alınır:
  * ağ router yolunda ASLA beklenmez: get() yalnızca önbelleğe bakar (yoksa None = ölçülemedi, ceza yok), request() sıraya koyar.
  * sembol başına 10 dk TTL, istekler arası 0.25 sn, hata olunca 5 dk geri çekilme; kuyruk sınırlı.
Saf yardımcılar (pivot_highs / nearest_wall_pct) ağ/IO'suzdur ve tek başına test edilir.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence

BASE = "https://data-api.binance.vision/api/v3"
TTL_S = 600.0
BACKOFF_S = 300.0
SPACING_S = 0.25
QUEUE_MAX = 200
MIN_GAP_PCT, MAX_GAP_PCT = 0.3, 12.0


def pivot_highs(highs: Sequence[float], left: int = 2, right: int = 2) -> List[float]:
    """Yerel tepeler (solunda/sağında `left/right` muma göre kesin büyük ya da eşit en az bir tarafta kesin büyük)."""
    out = []
    n = len(highs)
    for i in range(left, n - right):
        h = highs[i]
        if all(h >= highs[j] for j in range(i - left, i + right + 1)) and any(h > highs[j] for j in range(i - left, i + right + 1) if j != i):
            out.append(h)
    return out


def nearest_wall_pct(price: float, highs: Sequence[float]) -> Optional[float]:
    """Fiyatın üstündeki en yakın pivot tepesine (ya da hiç pivot yoksa 48 sa zirvesine) % uzaklık; %0.3-12 dışı = None."""
    if not price or price <= 0 or not highs:
        return None
    levels = [h for h in pivot_highs(highs) if h > price * (1 + MIN_GAP_PCT / 100.0)]
    if not levels:
        top = max(highs)
        if top > price * (1 + MIN_GAP_PCT / 100.0):
            levels = [top]
    if not levels:
        return None
    pct = (min(levels) / price - 1.0) * 100.0
    return round(pct, 3) if MIN_GAP_PCT <= pct <= MAX_GAP_PCT else None


def _binance_highs(symbol: str) -> List[float]:
    import requests
    r = requests.get(f"{BASE}/klines", params={"symbol": symbol, "interval": "1h", "limit": 48}, timeout=15)
    r.raise_for_status()
    return [float(k[2]) for k in r.json()]


class WallCache:
    def __init__(self, fetch_fn: Optional[Callable[[str], List[float]]] = None, ttl_s: float = TTL_S, autostart: bool = True,
                 path: Optional[str] = None):
        self.path, self._last_save = path, time.time()
        self._fetch = fetch_fn or _binance_highs
        self.ttl_s, self.autostart = ttl_s, autostart
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Any]] = {}
        self._q: Deque[str] = deque()
        self._queued: set = set()
        self._thread: Optional[threading.Thread] = None
        self._load()

    def _load(self) -> None:
        """Restart sonrası 48 sa tepeleri diskten gelir (yeniden indirme beklenmez); TTL dolunca arka planda tazelenir."""
        try:
            if self.path and os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as fh:
                    for sym, d in (json.load(fh) or {}).items():
                        if d.get("highs"):
                            self._data[sym] = {"ts": float(d["ts"]), "next_ts": float(d.get("next_ts", 0.0)), "highs": [float(x) for x in d["highs"]]}
        except Exception:
            self._data = {}

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            snap = {k: v for k, v in self._data.items() if v.get("highs")}
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(snap, fh)
            os.replace(tmp, self.path)
            self._last_save = time.time()
        except Exception:
            pass

    def request(self, symbol: str, now: Optional[float] = None) -> bool:
        """Sembol için (TTL dolduysa) arka plan alımı iste. Dönen: kuyruğa alındı mı."""
        now = now if now is not None else time.time()
        sym = symbol.upper()
        with self._lock:
            d = self._data.get(sym)
            if sym in self._queued or len(self._q) >= QUEUE_MAX:
                return False
            if d and now < d["next_ts"]:
                return False
            self._q.append(sym)
            self._queued.add(sym)
        if self.autostart:
            self._ensure_thread()
        return True

    def get(self, symbol: str, price: float, now: Optional[float] = None) -> Optional[float]:
        """Önbellekteki 48 sa tepelerinden güncel fiyata göre duvar %'si. Yok/bayat(2xTTL)/ölçülemedi -> None."""
        now = now if now is not None else time.time()
        with self._lock:
            d = self._data.get(symbol.upper())
        if not d or not d.get("highs") or now - d["ts"] > 2 * self.ttl_s:
            return None
        return nearest_wall_pct(price, d["highs"])

    def process_one(self, now: Optional[float] = None) -> Optional[str]:
        """Kuyruktan bir sembolü alır (test/iş parçacığı). Dönen: işlenen sembol ya da None."""
        with self._lock:
            if not self._q:
                return None
            sym = self._q.popleft()
            self._queued.discard(sym)
        now = now if now is not None else time.time()
        try:
            highs = self._fetch(sym)
            rec = {"ts": now, "next_ts": now + self.ttl_s, "highs": list(highs)}
        except Exception:
            prev = self._data.get(sym) or {}
            rec = {"ts": prev.get("ts", 0.0), "next_ts": now + BACKOFF_S, "highs": prev.get("highs") or []}
        with self._lock:
            self._data[sym] = rec
        if self.path and now - self._last_save >= 120.0:
            self.save()
        return sym

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="wall-cache", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        idle = 0
        while idle < 120:                      # kuyruk 30 sn boş kalırsa iş parçacığı biter (request yeniden başlatır)
            if self.process_one() is None:
                idle += 1
                time.sleep(0.25)
            else:
                idle = 0
                time.sleep(SPACING_S)

    def coverage(self) -> Dict[str, int]:
        with self._lock:
            return {"symbols": len(self._data), "with_data": sum(1 for d in self._data.values() if d.get("highs")), "queued": len(self._q)}


wall_cache = WallCache(path=os.path.join(os.getcwd(), "data", "wall_cache.json"))
