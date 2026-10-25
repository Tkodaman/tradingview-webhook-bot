"""NASDAQ hisseleri için TAHMİNİ taker oranı (XR~) — yalnız GÖSTERİM, karar kurallarına BAĞLI DEĞİL.

Kripto XR'dan farkı (dürüstlük):
  * Binance her işlemde agresif tarafı (taker) KENDİSİ işaretler -> kripto XR ölçümdür.
  * Alpaca'nın ücretsiz IEX akışı tarafı vermez. Taraf, işlem fiyatının o anki kotasyon ortasına göre konumundan ÇIKARILIR
    (Lee-Ready kotasyon kuralı: ortanın üstü alıcı, altı satıcı; tam ortada fiyat değişim yönü / tick kuralı).
  * IEX, ABD hacminin yalnız ~%2-3'ü: örneklemdir, toplam piyasa değildir.
Bu yüzden ayrı alanlarda (xray_est_*) taşınır, panelde 'XR~' diye işaretlenir; xray_ratio (karar girdisi) hisse için boş kalır.
Kanıt (walk-forward) olmadan puana/kapıya bağlanmaz.

XR~ = alıcı tarafı hacim / satıcı tarafı hacim (kripto XR ile aynı ölçek: >1 alıcı baskın), son WINDOW_MIN dakika.
Örnek yetersizse (MIN_TRADES'ten az sınıflanmış işlem) None döner: uydurma değer üretilmez.
"""
import time
from collections import deque
from typing import Any, Dict, Optional

WINDOW_MIN = 30
MIN_TRADES = 30
MAX_SYMBOLS = 60          # bellek tavanı
QUOTE_MAX_AGE_S = 5.0     # bundan eski kotasyonla sınıflama yapılmaz (tick kuralına düşülür)


class _Sym:
    __slots__ = ("bid", "ask", "q_ts", "last_px", "last_dir", "last_ts", "buckets")

    def __init__(self):
        self.bid = self.ask = 0.0
        self.q_ts = 0.0
        self.last_px = 0.0
        self.last_dir = 0
        self.last_ts = 0.0
        self.buckets: deque = deque()   # [dakika, alış_hacim, satış_hacim, adet]


class StockFlow:
    def __init__(self):
        self.s: Dict[str, _Sym] = {}

    def _get(self, sym: str) -> Optional[_Sym]:
        st = self.s.get(sym)
        if st is None:
            if len(self.s) >= MAX_SYMBOLS:
                return None
            st = self.s[sym] = _Sym()
        return st

    def on_quote(self, sym: str, bid: float, ask: float, ts: Optional[float] = None) -> None:
        st = self._get(sym)
        if st is None or bid <= 0 or ask <= 0 or ask < bid:
            return
        st.bid, st.ask, st.q_ts = bid, ask, (ts or time.time())

    def classify(self, st: _Sym, px: float, ts: float) -> int:
        """+1 alıcı, -1 satıcı, 0 belirsiz. Önce kotasyon kuralı (taze kotasyon varsa), olmazsa tick kuralı."""
        d = 0
        if st.bid > 0 and st.ask > 0 and ts - st.q_ts <= QUOTE_MAX_AGE_S:
            mid = (st.bid + st.ask) / 2.0
            if px > mid:
                d = 1
            elif px < mid:
                d = -1
        if d == 0 and st.last_px > 0:
            d = 1 if px > st.last_px else (-1 if px < st.last_px else st.last_dir)
        return d

    def on_trade(self, sym: str, px: float, size: float, ts: Optional[float] = None) -> int:
        st = self._get(sym)
        if st is None or px <= 0 or size <= 0:
            return 0
        ts = ts or time.time()
        d = self.classify(st, px, ts)
        st.last_px = px
        if d != 0:
            st.last_ts = ts
            st.last_dir = d
            minute = int(ts // 60)
            if not st.buckets or st.buckets[-1][0] != minute:
                st.buckets.append([minute, 0.0, 0.0, 0])
            b = st.buckets[-1]
            b[1 if d > 0 else 2] += px * size
            b[3] += 1
        self._trim(st, ts)
        return d

    @staticmethod
    def _trim(st: _Sym, now: float) -> None:
        cut = int(now // 60) - WINDOW_MIN
        while st.buckets and st.buckets[0][0] <= cut:
            st.buckets.popleft()

    def snapshot(self, sym: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        st = self.s.get(sym)
        if st is None:
            return None
        now = now or time.time()
        self._trim(st, now)
        buy = sum(b[1] for b in st.buckets)
        sell = sum(b[2] for b in st.buckets)
        n = sum(b[3] for b in st.buckets)
        if n < MIN_TRADES or sell <= 0 or buy <= 0:
            return {"ratio": None, "n_trades": n, "reason": f"örnek yetersiz ({n}<{MIN_TRADES} işlem)" if n < MIN_TRADES else "tek yönlü örnek"}
        return {"ratio": round(buy / sell, 2), "n_trades": n, "window_min": WINDOW_MIN,
                "age_s": round(max(0.0, now - st.last_ts), 0),
                "method": "LEE_READY_IEX", "reason": None}


stock_flow = StockFlow()
