"""
PİYASA SAATİ — seans döngüleri + ölçülmüş saatlik davranış (Asya / Avrupa / ABD / BIST)
=====================================================================================
Gölge arenanın amacı (admin): piyasayı KOKLAMAK — saatlik/dönemsel döngüleri (Asya, Avrupa, ABD açılış-kapanış öncesi/sonrası
tepkiler) ÖLÇMEK. Eski `temporal_cyclical_engine` ölçüm yapmadan folklor kuralı ("Kanlı Pazartesi", "Salı trend günü") ile
skora puan ekliyordu. Bu modül gerçek canlı fiyat akışından örnekler:

  * Seanslar GERÇEK borsa saatleriyle (yaz saati dahil, zoneinfo): Tokyo, Hong Kong, Londra, BIST, NYSE.
  * Her ~5 dk'da evrenin eşit ağırlıklı getirisi, yükselen oranı (breadth) ve mutlak getiri (oynaklık vekili) örneklenir;
    haftanın günü+saat dilimi ve seans bazında toplanır (n, ort, std, yükselen %, oynaklık) -> data/market_clock.json.
  * Endeks zinciri (kripto/NASDAQ/BIST) tutulur: olay-tepki ölçümü (event_reaction) ileri getiriyi buradan okur.
Uydurma yok: örnek yoksa istatistik yoktur (None); folklor kuralı yok.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from core.logger import logger

# ad -> (zaman dilimi, açılış (sa, dk), kapanış (sa, dk)); hafta içi. Resmi tatiller dikkate ALINMAZ (bilinen sınır).
SESSIONS: Dict[str, Tuple[str, Tuple[int, int], Tuple[int, int]]] = {
    "ASIA_TOKYO": ("Asia/Tokyo", (9, 0), (15, 30)),
    "ASIA_HK": ("Asia/Hong_Kong", (9, 30), (16, 0)),
    "EUROPE_LONDON": ("Europe/London", (8, 0), (16, 30)),
    "BIST": ("Europe/Istanbul", (10, 0), (18, 0)),
    "US_NYSE": ("America/New_York", (9, 30), (16, 0)),
}
PRIMARY_ORDER = ["EU_US_OVERLAP", "US", "EUROPE", "ASIA", "OFF_HOURS"]
SAMPLE_EVERY_S = 300
MIN_INTERVAL_S, MAX_INTERVAL_S = 240, 900
SERIES_MAX = 4200                      # ~14 gün @5 dk
PERSIST_EVERY_S = 900
GROUPS = ("CRYPTO", "NASDAQ", "BIST")


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def session_open_ts(name: str, ts: float) -> Optional[float]:
    """Verilen anın yerel gününde bu seansın açılış zamanı (UTC ts); hafta sonu None."""
    tz_name, (oh, om), _ = SESSIONS[name]
    loc = _utc(ts).astimezone(ZoneInfo(tz_name))
    if loc.weekday() >= 5:
        return None
    return loc.replace(hour=oh, minute=om, second=0, microsecond=0).timestamp()


def session_close_ts(name: str, ts: float) -> Optional[float]:
    tz_name, _, (ch, cm) = SESSIONS[name]
    loc = _utc(ts).astimezone(ZoneInfo(tz_name))
    if loc.weekday() >= 5:
        return None
    return loc.replace(hour=ch, minute=cm, second=0, microsecond=0).timestamp()


def is_session_open(name: str, ts: float) -> bool:
    o, c = session_open_ts(name, ts), session_close_ts(name, ts)
    return o is not None and o <= ts < c


def open_sessions(ts: float) -> List[str]:
    return [n for n in SESSIONS if is_session_open(n, ts)]


def primary_session(ts: float) -> str:
    """Kripto/bağlam için tek etiket: EU_US_OVERLAP > US > EUROPE (Londra/BIST) > ASIA (Tokyo/HK) > OFF_HOURS."""
    op = set(open_sessions(ts))
    eu = bool(op & {"EUROPE_LONDON", "BIST"})
    us = "US_NYSE" in op
    asia = bool(op & {"ASIA_TOKYO", "ASIA_HK"})
    if eu and us:
        return "EU_US_OVERLAP"
    if us:
        return "US"
    if eu:
        return "EUROPE"
    if asia:
        return "ASIA"
    return "OFF_HOURS"


def session_phase(ts: float) -> str:
    """ABD seansı içinde faz (açılış/öğle/kapanış) — açılış ve kapanış saati ayrı davranır; seans dışıysa 'NONE'."""
    if not is_session_open("US_NYSE", ts):
        return "NONE"
    o, c = session_open_ts("US_NYSE", ts), session_close_ts("US_NYSE", ts)
    if ts - o < 3600:
        return "US_OPEN_60M"
    if c - ts <= 3600:
        return "US_CLOSE_60M"
    return "US_MIDDAY"


def next_event(ts: float) -> Dict[str, Any]:
    """Önümüzdeki 48 saatteki en yakın seans açılışı: {'session', 'in_min'}."""
    best = None
    for name, (tz_name, (oh, om), _) in SESSIONS.items():
        base = _utc(ts).astimezone(ZoneInfo(tz_name))
        for d in range(0, 4):
            cand = (base + timedelta(days=d)).replace(hour=oh, minute=om, second=0, microsecond=0)
            if cand.weekday() >= 5 or cand.timestamp() <= ts:
                continue
            if best is None or cand.timestamp() < best[1]:
                best = (name, cand.timestamp())
            break
    return {"session": best[0], "in_min": round((best[1] - ts) / 60.0)} if best else {}


def _group_of(t: Dict[str, Any]) -> Optional[str]:
    try:
        from services.engine.darwin_arena_rotation import group_of
        return group_of(t)
    except Exception:
        m = str(t.get("market", "")).upper()
        return m if m in GROUPS else None


class _Agg:
    __slots__ = ("n", "s", "ss", "up", "ab")

    def __init__(self, n=0, s=0.0, ss=0.0, up=0, ab=0.0):
        self.n, self.s, self.ss, self.up, self.ab = n, s, ss, up, ab

    def add(self, r: float, breadth: float, absr: float) -> None:
        self.n += 1
        self.s += r
        self.ss += r * r
        self.up += 1 if r > 0 else 0
        self.ab += absr

    def stats(self) -> Dict[str, Any]:
        if self.n == 0:
            return {"n": 0, "mean_pct": None, "std_pct": None, "up_pct": None, "vol_pct": None}
        m = self.s / self.n
        var = max(0.0, self.ss / self.n - m * m)
        return {"n": self.n, "mean_pct": round(m, 4), "std_pct": round(math.sqrt(var), 4),
                "up_pct": round(100.0 * self.up / self.n, 1), "vol_pct": round(self.ab / self.n, 4)}

    def to_list(self):
        return [self.n, self.s, self.ss, self.up, self.ab]


class MarketClock:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.path = os.path.join(self.data_dir, "market_clock.json")
        self.series: Deque[Tuple[float, float, float, float]] = deque(maxlen=SERIES_MAX)    # (ts, idx_crypto, idx_nasdaq, idx_bist)
        self.idx: Dict[str, float] = {g: 100.0 for g in GROUPS}
        self.by_slot: Dict[str, Dict[str, _Agg]] = {g: {} for g in GROUPS}       # "dow-hour" (UTC)
        self.by_session: Dict[str, Dict[str, _Agg]] = {g: {} for g in GROUPS}    # primary_session etiketi
        self._prev: Dict[str, Dict[str, float]] = {g: {} for g in GROUPS}
        self._prev_ts: Dict[str, float] = {g: 0.0 for g in GROUPS}
        self._last_persist = 0.0
        self.last_sample: Dict[str, Any] = {}
        self._load()

    # ------------------------------------------------------------------ kalıcılık
    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            for g in GROUPS:
                for k, v in (d.get("by_slot", {}).get(g, {}) or {}).items():
                    self.by_slot[g][k] = _Agg(*v)
                for k, v in (d.get("by_session", {}).get(g, {}) or {}).items():
                    self.by_session[g][k] = _Agg(*v)
            self.idx.update(d.get("idx", {}))
            for row in d.get("series", []):
                self.series.append(tuple(row))
        except Exception:
            pass

    def persist(self, now: Optional[float] = None) -> None:
        now = now or time.time()
        doc = {"idx": self.idx, "series": list(self.series)[-SERIES_MAX:],
               "by_slot": {g: {k: a.to_list() for k, a in self.by_slot[g].items()} for g in GROUPS},
               "by_session": {g: {k: a.to_list() for k, a in self.by_session[g].items()} for g in GROUPS}}
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.data_dir, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
            os.replace(tmp, self.path)
            self._last_persist = now
        except Exception as e:
            logger.warning(f"[MARKET CLOCK] yazılamadı: {e}")

    # ------------------------------------------------------------------ örnekleme
    def sample(self, ticks: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        """Canlı tick'lerden her grup için aralık getirisi/yaygınlık/oynaklık örnekler. Dönen: grup -> özet (veya boş)."""
        now = now or time.time()
        out: Dict[str, Any] = {}
        cur: Dict[str, Dict[str, float]] = {g: {} for g in GROUPS}
        pre_idx, base_ts = dict(self.idx), 0.0
        for key, t in ticks.items():
            if not isinstance(t, dict):
                continue
            g = _group_of(t)
            if g not in cur:
                continue
            try:
                px = float(t.get("price") or 0.0)
            except (TypeError, ValueError):
                continue
            ts = float(t.get("last_updated_ts") or 0.0)
            if px <= 0 or (ts and now - ts > 180) or t.get("is_open") is False:
                continue
            cur[g][str(t.get("symbol") or key).upper()] = px
        for g in GROUPS:
            prev, pts = self._prev[g], self._prev_ts[g]
            age = now - pts if pts else None
            if prev and age is not None and MIN_INTERVAL_S <= age <= MAX_INTERVAL_S:
                rets = [(cur[g][s] / p - 1.0) * 100.0 for s, p in prev.items() if s in cur[g] and p > 0]
                rets = [r for r in rets if abs(r) < 25.0]                      # bozuk tick (bölünme/hatalı veri) dışarıda
                if len(rets) >= 8:
                    mean = sum(rets) / len(rets)
                    breadth = sum(1 for r in rets if r > 0) / len(rets)
                    absr = sum(abs(r) for r in rets) / len(rets)
                    self.idx[g] *= (1.0 + mean / 100.0)
                    base_ts = max(base_ts, pts)
                    dt = _utc(now)
                    slot = f"{dt.weekday()}-{dt.hour:02d}"
                    sess = primary_session(now)
                    with self._lock:
                        self.by_slot[g].setdefault(slot, _Agg()).add(mean, breadth, absr)
                        self.by_session[g].setdefault(sess, _Agg()).add(mean, breadth, absr)
                    out[g] = {"n": len(rets), "mean_pct": round(mean, 4), "breadth": round(breadth, 3), "abs_pct": round(absr, 4)}
            if cur[g] and (not prev or age is None or age >= MIN_INTERVAL_S):
                self._prev[g], self._prev_ts[g] = cur[g], now
        if out:
            with self._lock:
                if base_ts and (not self.series or self.series[-1][0] < base_ts - 60):      # aralığın BAŞLANGIÇ noktası (önceki endeks)
                    self.series.append((base_ts, pre_idx["CRYPTO"], pre_idx["NASDAQ"], pre_idx["BIST"]))
                self.series.append((now, self.idx["CRYPTO"], self.idx["NASDAQ"], self.idx["BIST"]))
            self.last_sample = {"ts": now, "groups": out}
        if now - self._last_persist >= PERSIST_EVERY_S:
            self.persist(now)
        return out

    # ------------------------------------------------------------------ okuma
    def profile(self, group: str, ts: Optional[float] = None) -> Dict[str, Any]:
        ts = ts or time.time()
        dt = _utc(ts)
        with self._lock:
            slot = self.by_slot.get(group, {}).get(f"{dt.weekday()}-{dt.hour:02d}")
            sess = self.by_session.get(group, {}).get(primary_session(ts))
        return {"group": group, "session": primary_session(ts), "hour_utc": dt.hour,
                "slot": slot.stats() if slot else _Agg().stats(), "session_stats": sess.stats() if sess else _Agg().stats()}

    def session_table(self, group: str) -> Dict[str, Any]:
        with self._lock:
            return {k: a.stats() for k, a in sorted(self.by_session.get(group, {}).items())}

    def hour_table(self, group: str) -> Dict[int, Dict[str, Any]]:
        """UTC saat bazında (haftanın günleri birleşik) ortalama getiri/oynaklık."""
        agg: Dict[int, _Agg] = {}
        with self._lock:
            for k, a in self.by_slot.get(group, {}).items():
                h = int(k.split("-")[1])
                c = agg.setdefault(h, _Agg())
                c.n += a.n; c.s += a.s; c.ss += a.ss; c.up += a.up; c.ab += a.ab
        return {h: a.stats() for h, a in sorted(agg.items())}

    def fwd_return(self, group: str, t0: float, dt_s: float) -> Optional[float]:
        """t0'dan dt_s sonraki endeks getirisi (%). Seri o aralığı kapsamıyorsa None (uydurma yok)."""
        col = {"CRYPTO": 1, "NASDAQ": 2, "BIST": 3}[group]
        with self._lock:
            pts = list(self.series)
        if len(pts) < 2:
            return None
        def at(t):
            best = None
            for row in pts:
                if abs(row[0] - t) <= 450:               # ±7.5 dk içinde bir örnek
                    if best is None or abs(row[0] - t) < abs(best[0] - t):
                        best = row
            return best
        a, b = at(t0), at(t0 + dt_s)
        if not a or not b or a[col] <= 0:
            return None
        return round((b[col] / a[col] - 1.0) * 100.0, 4)

    def index_at(self, ts: float) -> Optional[Dict[str, float]]:
        with self._lock:
            pts = [r for r in self.series if abs(r[0] - ts) <= 450]
        if not pts:
            return None
        r = min(pts, key=lambda x: abs(x[0] - ts))
        return {"CRYPTO": r[1], "NASDAQ": r[2], "BIST": r[3]}


market_clock = MarketClock()
