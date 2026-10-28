"""MARUZİYET YÖNETİMİ — GÖLGE ÖLÇÜM (yalnız kâğıt; gerçek emir YOK; hiçbir karara bağlı DEĞİL).

Kaynak kural: scratch/bt/bt_h2.py  S1_f0_VT_R24 (uzun geçmiş 2020–2026 WF'de her yıl seçilen, 8 bağımsız altcoinde 7/8 düşüş
azaltma ile tekrarlanan; Sharpe üstünlüğü KANITLANMADI). Kural:
  sinyal  = (MA20g, MA50g, MA120g) üç trendin kapanış > SMA üstü oy oranı  (%2 histerezis bandı; saatlik: 480/1200/2880 bar)
  oynaklık hedefi = min(1, 0,5 / 30g yıllık oynaklık)
  maruziyet = oy_oranı × hedef, 24 saatte bir yeniden dengelenir.
Gölge defter: 1.000 birimlik hayali portföy, BTC ve ETH eşit ağırlık; maruziyet değişimi %0,25 taker ile maliyetlenir.
Karşılaştırma: aynı portföyün al-tut eğrisi. Kayıt: data/exposure_shadow.jsonl (saatlik). Amaç: canlı piyasada kuralın
TUTARLILIĞINI ölçmek (backtest'in dışında). Bu defter kararları değiştirmez.
"""
import json
import math
import os
import subprocess
import time
from typing import Any, Dict, List, Optional

from core.logger import logger

H = 3_600_000
SYMS = ("BTCUSDT", "ETHUSDT")
WINDOWS = {"MA20": 480, "MA50": 1200, "MA120": 2880}   # saatlik bar sayısı (20/50/120 gün)
VOL_N = 720                                              # 30 gün saatlik
TARGET_VOL = 0.5
BAND = 0.02
COST = 0.0025
REBAL_H = 24
FETCH_BARS = 4000          # 120 gün MA (2880) + 30 gün oynaklık (720) ısınması için en az 3600 bar
OUT = os.path.join("data", "exposure_shadow.jsonl")
MAX_FILE_BYTES = 50 * 1024 * 1024


def sma(px: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(px)
    s = 0.0
    for i, v in enumerate(px):
        s += v
        if i >= n:
            s -= px[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ma_state(px: List[float], n: int) -> List[Optional[float]]:
    m = sma(px, n)
    st, out = 0.0, []
    for i, v in enumerate(px):
        if m[i] is None:
            out.append(None)
            continue
        if v > m[i] * (1 + BAND):
            st = 1.0
        elif v < m[i] * (1 - BAND):
            st = 0.0
        out.append(st)
    return out


def ann_vol(r: List[float], n: int = VOL_N) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(r)
    s = s2 = 0.0
    for i, v in enumerate(r):
        s += v
        s2 += v * v
        if i >= n:
            s -= r[i - n]
            s2 -= r[i - n] ** 2
        if i >= n - 1:
            m = s / n
            out[i] = math.sqrt(max(0.0, s2 / n - m * m)) * math.sqrt(24 * 365)
    return out


def exposure_series(px: List[float]) -> List[Optional[float]]:
    """Her bar için maruziyet (bar kapanışında bilinir). Dengeleme 24 saatte bir; ileriye bakma yok."""
    r = [0.0] + [px[i] / px[i - 1] - 1 for i in range(1, len(px))]
    vol = ann_vol(r)
    states = [ma_state(px, n) for n in WINDOWS.values()]
    raw: List[Optional[float]] = []
    for i in range(len(px)):
        votes = [s[i] for s in states]
        if any(v is None for v in votes) or vol[i] is None or vol[i] <= 0:
            raw.append(None)
            continue
        raw.append((sum(votes) / len(votes)) * min(1.0, TARGET_VOL / vol[i]))
    held: List[Optional[float]] = [None] * len(px)
    cur: Optional[float] = None
    for i in range(len(px)):
        if i % REBAL_H == 0 and raw[i] is not None:
            cur = raw[i]
        held[i] = cur
    return held


def fetch_hourly(sym: str, bars: int = FETCH_BARS) -> List[List[float]]:
    """Binance data-api saatlik kapanışlar (son `bars` bar, kapanmış olanlar). curl ile (yerel ağ kısıtına karşı)."""
    end = int(time.time() * 1000) - 2 * H
    start = end - bars * H
    rows: List[List[float]] = []
    cur = start
    while cur < end:
        url = (f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=1h"
               f"&startTime={cur}&endTime={end}&limit=1000")
        raw = subprocess.run(["curl", "-s", "-m", "20", url], capture_output=True).stdout
        part = json.loads(raw)
        if not isinstance(part, list) or not part:
            break
        rows += [[int(k[0]), float(k[4])] for k in part]
        cur = int(part[-1][0]) + H
    seen, out = set(), []
    for t, c in rows:
        if t not in seen:
            seen.add(t)
            out.append([t, c])
    return sorted(out)


def snapshot(prices: Dict[str, List[List[float]]]) -> Dict[str, Any]:
    """SAF: iki varlık için son durum + gölge defter değeri (hayali 1.000 birim, eşit ağırlık)."""
    per: Dict[str, Any] = {}
    for sym, rows in prices.items():
        px = [c for _, c in rows]
        ex = exposure_series(px)
        per[sym] = {"t": rows[-1][0], "close": px[-1], "exposure": ex[-1], "n": len(px)}
    return {"ts": int(time.time()), "assets": per}


def shadow_curve(prices: Dict[str, List[List[float]]], start: float = 1000.0) -> Dict[str, float]:
    """Gölge defter ve al-tut eğrisinin son değeri. Eşit ağırlıkla başlar; her dengelemede hedef maruziyet × yarısı kadar varlık,
    kalan kısım nakit (değerde kalır). Maliyet: yapılan işlem tutarı × COST. Al-tut: başlangıçta eşit ağırlık, hiç dengelenmez."""
    syms = list(prices)
    px = {s: [c for _, c in prices[s]] for s in syms}
    ex = {s: exposure_series(px[s]) for s in syms}
    L = min(len(px[s]) for s in syms)
    bh_units = {s: (start / len(syms)) / px[s][0] for s in syms}   # al-tut: başlangıçta eşit ağırlık, dengelenmez
    # işlem 'nakit' hesabı: ilk dengelemede maruziyet kadar varlık alınır, geri kalan nakit kalır
    # başlangıç nakit: tüm sermaye nakit, ilk dengelemede alım yapılır
    cash = start
    hold = {s: 0.0 for s in syms}
    for i in range(1, L):
        if i % REBAL_H == 0:
            val_now = cash + sum(hold[t] * px[t][i] for t in syms)
            for s in syms:
                e = ex[s][i - 1]
                if e is None:
                    continue
                tgt = e * val_now / len(syms) / px[s][i]
                trade_val = (tgt - hold[s]) * px[s][i]
                cash -= trade_val + abs(trade_val) * COST
                hold[s] = tgt
    val_sh = cash + sum(hold[t] * px[t][L - 1] for t in syms)
    val_bh = sum(bh_units[t] * px[t][L - 1] for t in syms)
    return {"shadow": round(val_sh, 2), "buy_hold": round(val_bh, 2), "bars": L}


def append_log(row: Dict[str, Any], path: str = OUT) -> None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > MAX_FILE_BYTES:
            return
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    except Exception as e:
        logger.error(f"[MARUZİYET GÖLGE] yazma hatası: {e}")


def run_once() -> Dict[str, Any]:
    prices = {s: fetch_hourly(s) for s in SYMS}
    if any(len(v) < WINDOWS["MA120"] + VOL_N for v in prices.values()):
        return {"error": "yetersiz veri"}
    snap = snapshot(prices)
    curve = shadow_curve(prices)
    row = {**snap, **curve}
    append_log(row)
    return row


class ExposureShadow:
    def __init__(self):
        self.last: Optional[Dict[str, Any]] = None
        self.last_ts = 0.0

    def state(self) -> Dict[str, Any]:
        if self.last is None or time.time() - self.last_ts > 3600:
            try:
                self.last = run_once()
                self.last_ts = time.time()
            except Exception as e:
                logger.warning(f"[MARUZİYET GÖLGE] hesaplanamadı: {e}")
                if self.last is None:
                    return {"error": str(e)}
        return dict(self.last or {}, decision_wired=False, note="gölge ölçüm; gerçek emir ve kararlara bağlı değil")


exposure_shadow = ExposureShadow()
