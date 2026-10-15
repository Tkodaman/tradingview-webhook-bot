"""
FİYAT GEÇMİŞİ / N-DAKİKA DEĞİŞİM İZLEYİCİSİ — dürüst 1s/2s/4s değişim, yeniden başlatmada KAYBOLMAZ
===================================================================================================
Sorun: TradingView `change|240` sütunu `change|60` ile birebir aynı değeri döndürüyordu; '4 saatlik değişim' fiyat verisi değildi
(piyasa yönü, rölatif güç ve ivme kapıları yanlış besleniyordu). Bu izleyici gerçek fiyat serisinden hesaplar:
  * observe(): her sembol için en fazla 60 sn'de bir (ts, fiyat) örneği, 6 saat tutulur.
  * Kalıcı: data/price_history.json (atomik, düzenli) -> deploy/restart 'ısınma' beklemez.
  * Soğuk başlangıç / yeni sembol: kriptoda Binance 5 dk mumlarından arka planda geri doldurma (ağ router yolunda ASLA beklenmez).
  * change(): kapsama yetersizse None (veri uydurulmaz; eksik ufuk kapılarca atlanır).
Saf mantık (change/merge) ağ/IO'suzdur; ağ yalnız fetch_fn üzerinden (testte sahte).
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

BASE = "https://data-api.binance.vision/api/v3"
SAMPLE_S = 60.0
KEEP_S = 6 * 3600.0
SAVE_EVERY_S = 120.0
FRESH_S = 600.0                # son örnek bundan eskiyse 'şimdiki fiyat' güvenilmez (fiyat verilmediyse)
BACKFILL_RETRY_S = 1800.0
SPACING_S = 0.2
QUEUE_MAX = 300


def _binance_5m_closes(symbol: str) -> List[Tuple[float, float]]:
    import requests
    r = requests.get(f"{BASE}/klines", params={"symbol": symbol, "interval": "5m", "limit": 72}, timeout=15)
    r.raise_for_status()
    return [(float(k[6]) / 1000.0, float(k[4])) for k in r.json()]      # (kapanış zamanı sn, kapanış fiyatı)


class RiseTracker:
    def __init__(self, path: Optional[str] = None, fetch_fn: Optional[Callable[[str], List[Tuple[float, float]]]] = None,
                 autostart: bool = True):
        self.path, self._fetch, self.autostart = path, fetch_fn or _binance_5m_closes, autostart
        self._lock = threading.Lock()
        self._h: Dict[str, Deque[Tuple[float, float]]] = {}
        self._tried: Dict[str, float] = {}
        self._q: Deque[str] = deque()
        self._queued: set = set()
        self._thread: Optional[threading.Thread] = None
        self._last_save = time.time()
        self._load()

    # ── kalıcılık ────────────────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            if self.path and os.path.exists(self.path):
                now = time.time()
                with open(self.path, "r", encoding="utf-8") as fh:
                    for sym, pts in (json.load(fh) or {}).items():
                        keep = [(float(t), float(p)) for t, p in pts if now - float(t) <= KEEP_S]
                        if keep:
                            self._h[sym] = deque(keep)
        except Exception:
            self._h = {}

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            snap = {s: [[round(t, 1), p] for t, p in d] for s, d in self._h.items()}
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
        if (now if now is not None else time.time()) - self._last_save >= SAVE_EVERY_S:
            self.save()

    # ── kayıt / sorgu ─────────────────────────────────────────────────────────────
    def observe(self, sym: str, price: Any, now: Optional[float] = None) -> None:
        try:
            px = float(price)
        except (TypeError, ValueError):
            return
        if not px > 0:
            return
        now = now if now is not None else time.time()
        with self._lock:
            d = self._h.setdefault(sym.upper(), deque())
            if not d or now - d[-1][0] >= SAMPLE_S:
                d.append((now, px))
            while d and now - d[0][0] > KEEP_S:
                d.popleft()
        self.maybe_save(now)

    def coverage_s(self, sym: str, now: Optional[float] = None) -> float:
        now = now if now is not None else time.time()
        with self._lock:
            d = self._h.get(sym.upper())
            return 0.0 if not d else max(0.0, now - d[0][0])

    def change(self, sym: str, minutes: float, price: Any = None, now: Optional[float] = None) -> Optional[float]:
        """Son `minutes` dakikadaki % değişim. Kapsama (en eski örnek) hedefe yetmiyorsa ya da güncel fiyat yoksa None."""
        now = now if now is not None else time.time()
        target = now - minutes * 60.0
        tol = max(300.0, 0.15 * minutes * 60.0)
        with self._lock:
            d = self._h.get(sym.upper())
            pts = list(d) if d else []
        if len(pts) < 2:
            return None
        try:
            cur = float(price) if price is not None else None
        except (TypeError, ValueError):
            cur = None
        if cur is None or not cur > 0:
            if now - pts[-1][0] > FRESH_S:
                return None
            cur = pts[-1][1]
        base = min(pts, key=lambda tp: abs(tp[0] - target))          # hedef ana en yakın örnek
        if abs(base[0] - target) > tol:
            return None
        return round((cur / base[1] - 1.0) * 100.0, 3)

    def top_risers(self, minutes: float, prices: Dict[str, float], min_pct: float = 1.5, n: int = 8,
                   now: Optional[float] = None) -> List[Dict[str, Any]]:
        """prices: {sembol: güncel fiyat}. En çok yükselenler (azalan)."""
        out = []
        for sym, px in prices.items():
            c = self.change(sym, minutes, px, now)
            if c is not None and c >= min_pct:
                out.append({"symbol": sym, "pct": c})
        out.sort(key=lambda r: -r["pct"])
        return out[:n]

    # ── geri doldurma (arka plan) ────────────────────────────────────────────────
    def request_backfill(self, sym: str, now: Optional[float] = None) -> bool:
        """Kapsama 4 saate yetmiyorsa (soğuk başlangıç/yeni sembol) arka planda Binance 5 dk mumlarıyla doldurulur."""
        now = now if now is not None else time.time()
        s = sym.upper()
        if not s.endswith("USDT"):
            return False
        if self.coverage_s(s, now) >= 0.9 * 4 * 3600.0:
            return False
        with self._lock:
            if s in self._queued or len(self._q) >= QUEUE_MAX or now - self._tried.get(s, 0.0) < BACKFILL_RETRY_S:
                return False
            self._q.append(s)
            self._queued.add(s)
        if self.autostart:
            self._ensure_thread()
        return True

    def process_one(self, now: Optional[float] = None) -> Optional[str]:
        with self._lock:
            if not self._q:
                return None
            s = self._q.popleft()
            self._queued.discard(s)
        now = now if now is not None else time.time()
        self._tried[s] = now
        try:
            pts = self._fetch(s)
        except Exception:
            return s
        self.merge(s, pts, now)
        return s

    def merge(self, sym: str, pts: List[Tuple[float, float]], now: Optional[float] = None) -> None:
        """Geçmiş noktaları, mevcut serinin İLK örneğinden ESKİ olanlar kadarıyla birleştirir (canlı örnek ezilmez)."""
        now = now if now is not None else time.time()
        with self._lock:
            d = self._h.setdefault(sym.upper(), deque())
            first = d[0][0] if d else now + 1.0
            old = sorted((float(t), float(p)) for t, p in pts if float(p) > 0 and now - float(t) <= KEEP_S and float(t) < first - 1.0)
            if old:
                self._h[sym.upper()] = deque(old + list(d))

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="rise-backfill", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        idle = 0
        while idle < 120:
            if self.process_one() is None:
                idle += 1
                time.sleep(0.25)
            else:
                idle = 0
                time.sleep(SPACING_S)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"symbols": len(self._h), "queued": len(self._q),
                    "cov_4h": sum(1 for d in self._h.values() if d and time.time() - d[0][0] >= 0.9 * 4 * 3600.0)}


rise_tracker = RiseTracker(os.path.join(os.getcwd(), "data", "price_history.json"))
