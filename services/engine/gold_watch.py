"""ALTIN İZLEME MASASI — ons altın, gram altın (teorik) ve dolar/TL. Kullanıcı isteği 29 Eki 2026.

Amaç: ekran başında beklemeden ANLAMLI hareketi yakalamak; küçük fiyat oynamalarında Telegram'a mesaj ATMAMAK.

Veri:
  * Ons (XAU/USD): Binance PAXGUSDT (7/24, spot vekili). Çapraz kontrol: gold-api.com anlık spot; COMEX vadeli GC=F
    yalnız referans (GC=F − PAXG farkı çoğunlukla vadeli taşıma maliyetidir, PAXG hatası değil).
  * Dolar/TL: Yahoo TRY=X (forex); yoksa Binance USDTTRY (stabil koin primi içerebilir, etiketlenir).
  * Gram altın = ons × USD/TRY ÷ 31,1035 (TEORİK; kuyumcu/banka makası dahil değil). Piyasa has altın: Truncgil (yalnız gösterim).
  * Makro: DXY, ABD 10Y. Haber: Google News RSS başlıkları (puana BAĞLANMAZ — öngörüsü ölçülmedi).

İşlem günü (seans) New York 17:00'de başlar (TR 00:00 yaz / 01:00 kış; ABD yaz saati otomatik); 4s/günlük mumlar seansa göre kurulur ve spot kapalı saatler (hafta sonu) bu mumlara
GİRMEZ (PAXG hafta sonu ince likidite ATR'yi ve "20 gün"ü bozuyordu — konsey 29 Eki).

Olaylar (yalnız KAPANMIŞ 1s mumda; canlı ve backtest AYNI `detect_at`):
  KADEME 1 (Telegram):
    * 20 işlem günlük tepe/dip (ham değer) ATR tamponuyla 2 ardışık 1s kapanışla aşıldı (gerçek kesişim şartıyla)
    * GÜNLÜK SuperTrend(10,3) dönüşü · günlük EMA50/200 kesişimi · ŞOK (1s getiri z≥4 ve varlık asgari %)
  KADEME 2 (yalnız panel): ara seviye kırılımları, 4s SuperTrend dönüşü.
Gürültü kalkanları: tampon + kapanış teyidi, (varlık, tür, kademe) bekleme, bölge histerezisi, gram kopya bastırma,
24 saatte en fazla DAILY_CAP mesaj, hafta sonu yalnız şok (trend/kesişim seans kapanışında değerlendirilir),
USD/TRY'de kırılım kapalı + şok kalıcılık ve ikinci kaynak teyidi, TR gecesi (00–08) şok dışı mesajlar sessiz bildirim.
Mesajlar BİLGİDİR, al/sat önerisi değildir (backtest: yön öngörüsü kanıtı yok).
"""
import asyncio
import html
import math
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from core.logger import logger

GRAM_PER_OZ = 31.1034768
H1, H4, D1 = 3600, 14400, 86400
SESSION_SHIFT = 7 * H1   # seans New York 17:00'de başlar: NY saatinde anahtar = floor((et+7sa)/P)*P − 7sa
TR_OFF = 3 * H1          # Türkiye saati (UTC+3, yaz saati yok)

# --------------------------------------------------------------------------- parametreler (backtest: scratch/gold_bt)
PIVOT_K = 3              # fraktal pivot: k mum sol + k mum sağ
LEVEL_TOL_ATR = 0.35     # seviye kümeleme toleransı (günlük ATR katı); küme genişliği de bununla sınırlı
BUF_ATR = 0.25           # kırılım tamponu (günlük ATR katı) — backtest: 0.15 -> sahte kırılım %36, 0.25 -> %25
CONFIRM_BARS = 2         # tampon ötesinde ardışık 1s kapanış
RECROSS_BARS = 24        # kesişim: son 24 1s mumda seviyenin öbür tarafında kapanış olmalı
MIN_TOUCHES = 2
USE_PREV_DAY = False     # önceki gün tepe/dip her gün kırıldığından gürültü (backtest) -> kapalı
SHOCK_Z = 4.0
SHOCK_LOOKBACK = 720     # 30 gün 1s
BREAK_COOLDOWN_H = 24
COOLDOWN = {"BREAK": 24 * H1, "TREND": 24 * H1, "CROSS": 72 * H1, "SHOCK": 3 * H1}
RANGE_DAYS = 20          # kademe 1 kırılım: son 20 İŞLEM GÜNÜNÜN ham tepe/dibi (Donchian)
ZONE_HYST_ATR = 1.0      # aynı yönde kırılımdan sonra 24 saat bu mesafedeki seviyeler yeniden bildirilmez
ZONE_HYST_S = 24 * H1
LINK_DRIVERS = ("XAU", "USDTRY")                  # gram olayı bu sürücülerin kopyasıysa bastırılır
LINK_S = {"BREAK": 48 * H1, "TREND": 24 * H1, "CROSS": 72 * H1, "SHOCK": 6 * H1}
DAILY_CAP = 3            # kayan 24 saatte en fazla bu kadar Telegram mesajı (EMA50/200 kesişimi muaf). Backtest: 4 -> en kötü hafta 12, 3 -> 10
NIGHT_TR = (0, 8)        # TR saati: bu aralıkta şok dışı mesajlar sessiz bildirimle gider

ASSETS: Dict[str, Dict[str, Any]] = {
    "XAU": {"name": "ONS ALTIN", "short": "ONS", "unit": "$", "dec": 2, "shock_min_pct": 0.8, "weekend_gate": True, "breaks": True},
    "GRAM": {"name": "GRAM ALTIN (teorik)", "short": "GRAM", "unit": "₺", "dec": 2, "shock_min_pct": 0.9, "weekend_gate": True, "breaks": True},
    # Kontrollü kur: backtest'te kırılımların %44–49'u 12 saatte geri döndü -> yalnız şok/trend/kesişim.
    # Gece ince likiditede Yahoo tek mumluk sıçrama basıyor -> şokta 1 saat kalıcılık (+ canlıda Binance USDTTRY teyidi).
    "USDTRY": {"name": "DOLAR / TL", "short": "USD/TRY", "unit": "₺", "dec": 4, "shock_min_pct": 0.6, "weekend_gate": True,
               "breaks": False, "shock_confirm": True, "crawl": True},
}

KIND_TR = {"BREAK_UP": "YUKARI KIRILIM", "BREAK_DOWN": "AŞAĞI BOZULMA", "TREND_UP": "TREND DÖNÜŞÜ ↑",
           "TREND_DOWN": "TREND DÖNÜŞÜ ↓", "GOLDEN": "ALTIN KESİŞİM (günlük EMA50 > EMA200)",
           "DEATH": "ÖLÜM KESİŞİMİ (günlük EMA50 < EMA200)", "SHOCK_UP": "ŞOK YÜKSELİŞ", "SHOCK_DOWN": "ŞOK DÜŞÜŞ"}
KIND_EMOJI = {"BREAK_UP": "🚀", "BREAK_DOWN": "🔻", "TREND_UP": "📈", "TREND_DOWN": "📉", "GOLDEN": "🌟", "DEATH": "☠️",
              "SHOCK_UP": "⚡", "SHOCK_DOWN": "⚡"}
KIND_FAMILY = {"BREAK_UP": "BREAK", "BREAK_DOWN": "BREAK", "TREND_UP": "TREND", "TREND_DOWN": "TREND",
               "GOLDEN": "CROSS", "DEATH": "CROSS", "SHOCK_UP": "SHOCK", "SHOCK_DOWN": "SHOCK"}
KIND_DIR = {"BREAK_UP": 1, "TREND_UP": 1, "GOLDEN": 1, "SHOCK_UP": 1, "BREAK_DOWN": -1, "TREND_DOWN": -1, "DEATH": -1, "SHOCK_DOWN": -1}


def is_major(lv: Dict[str, Any]) -> bool:
    return bool(lv.get("major")) or any(str(x).startswith(f"{RANGE_DAYS}G") for x in lv.get("src", []))


# =========================================================================== göstergeler (numpy, bağımlılıksız)
def ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    a = 2.0 / (n + 1)
    out[n - 1] = np.mean(x[:n])
    for i in range(n, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def _wilder(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    out[n - 1] = np.nanmean(x[:n])
    for i in range(n, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def true_range(h, l, c) -> np.ndarray:
    pc = np.concatenate([[c[0]], c[:-1]])
    return np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))


def atr(h, l, c, n: int = 14) -> np.ndarray:
    return _wilder(true_range(h, l, c), n)


def rsi(c: np.ndarray, n: int = 14) -> np.ndarray:
    d = np.diff(c, prepend=c[0])
    up, dn = _wilder(np.where(d > 0, d, 0.0), n), _wilder(np.where(d < 0, -d, 0.0), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = 100 - 100 / (1 + up / dn)
    out[(dn == 0) & (up > 0)] = 100.0
    return out


def macd(c: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    m = ema(c, 12) - ema(c, 26)
    sig = np.full(len(c), np.nan)
    ok = ~np.isnan(m)
    if ok.sum() >= 9:
        sig[ok] = ema(m[ok], 9)
    return m, sig, m - sig


def adx(h, l, c, n: int = 14) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    up = np.diff(h, prepend=h[0])
    dn = -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = _wilder(true_range(h, l, c), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * _wilder(pdm, n) / tr
        ndi = 100 * _wilder(ndm, n) / tr
        dx = 100 * np.abs(pdi - ndi) / (pdi + ndi)
    ok = ~np.isnan(dx)
    a = np.full(len(c), np.nan)
    if ok.sum() >= n:
        a[ok] = _wilder(dx[ok], n)
    return a, pdi, ndi


def bollinger(c: np.ndarray, n: int = 20, k: float = 2.0) -> Tuple[np.ndarray, np.ndarray]:
    """%B ve bant genişliği (%), vektörel."""
    pb, bw = np.full(len(c), np.nan), np.full(len(c), np.nan)
    if len(c) < n:
        return pb, bw
    w = sliding_window_view(c, n)
    m, s = w.mean(axis=1), w.std(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        pb[n - 1:] = np.where(s > 0, (c[n - 1:] - (m - k * s)) / (2 * k * s), np.nan)
        bw[n - 1:] = np.where(s > 0, 100 * 2 * k * s / m, np.nan)
    return pb, bw


def stochastic(h, l, c, n: int = 14, d: int = 3) -> Tuple[np.ndarray, np.ndarray]:
    k = np.full(len(c), np.nan)
    if len(c) < n + d:
        return k, np.full(len(c), np.nan)
    hh, ll = sliding_window_view(h, n).max(axis=1), sliding_window_view(l, n).min(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        k[n - 1:] = np.where(hh > ll, 100 * (c[n - 1:] - ll) / (hh - ll), 50.0)
    dd = np.full(len(c), np.nan)
    dd[n + d - 2:] = sliding_window_view(k[n - 1:], d).mean(axis=1)
    return k, dd


def supertrend(h, l, c, n: int = 10, mult: float = 3.0) -> np.ndarray:
    """Yön dizisi: +1 yukarı, -1 aşağı, 0 tanımsız."""
    a = atr(h, l, c, n)
    hl2 = (h + l) / 2
    d = np.zeros(len(c), dtype=int)
    fu, fl = np.nan, np.nan
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        bu, bl = hl2[i] + mult * a[i], hl2[i] - mult * a[i]
        if np.isnan(fu):
            fu, fl, d[i] = bu, bl, 1
            continue
        fu = bu if (bu < fu or c[i - 1] > fu) else fu
        fl = bl if (bl > fl or c[i - 1] < fl) else fl
        prev = d[i - 1] or 1
        if prev == 1 and c[i] < fl:
            d[i] = -1
        elif prev == -1 and c[i] > fu:
            d[i] = 1
        else:
            d[i] = prev
    return d


# =========================================================================== seans / mum yardımcıları
def _us_dst_bounds(year: int) -> Tuple[int, int]:
    """ABD yaz saati: Mart'ın 2. Pazarı 02:00 EST (07:00 UTC) – Kasım'ın 1. Pazarı 02:00 EDT (06:00 UTC)."""
    import calendar
    mar1 = calendar.timegm((year, 3, 1, 0, 0, 0))
    nov1 = calendar.timegm((year, 11, 1, 0, 0, 0))
    first_sun = lambda t: t + ((6 - time.gmtime(t).tm_wday) % 7) * D1
    return first_sun(mar1) + 7 * D1 + 7 * H1, first_sun(nov1) + 6 * H1


def et_offset(ts: np.ndarray) -> np.ndarray:
    """New York saat farkı (sn): yazın −4 sa, kışın −5 sa. Altın/forex seansı New York 17:00'de kapanır."""
    ts = np.asarray(ts, dtype=np.int64)
    out = np.full(len(ts), -5 * H1, dtype=np.int64)
    if len(ts) == 0:
        return out
    years = np.array([time.gmtime(int(t)).tm_year for t in (ts.min(), ts.max())])
    for y in range(int(years.min()), int(years.max()) + 1):
        a, b = _us_dst_bounds(y)
        out[(ts >= a) & (ts < b)] = -4 * H1
    return out


def closed_mask(ts: np.ndarray) -> np.ndarray:
    """1s mum AÇILIŞ zamanı spot altın/forex kapalı saatlere mi düşüyor: Cuma 17:00 – Pazar 18:00 New York saati
    (yazın Cuma 21:00 – Pazar 22:00 UTC, kışın 1 saat sonra)."""
    ts = np.asarray(ts, dtype=np.int64)
    et = ts + et_offset(ts)
    wd = ((et // D1) + 3) % 7          # 1970-01-01 Perşembe; Pzt=0
    hr = (et % D1) // H1
    return ((wd == 4) & (hr >= 17)) | (wd == 5) | ((wd == 6) & (hr < 18))


def is_spot_closed(ts: float) -> bool:
    return bool(closed_mask(np.array([int(ts)]))[0])


def resample(bars: Dict[str, np.ndarray], period: int, drop: Optional[np.ndarray] = None, session: bool = True) -> Dict[str, np.ndarray]:
    """1s mumları period'a toplar. session=True: işlem günü New York 17:00'de başlar (4s dilimler 17/21/01/05/09/13 ET);
    yaz/kış saati geçişi otomatik. Mum zamanı = dilimin UTC açılışı. drop=True olan 1s mumlar dahil edilmez."""
    if drop is not None and len(drop):
        bars = {k: bars[k][~drop] for k in ("ts", "o", "h", "l", "c")}
    ts = bars["ts"]
    if len(ts) == 0:
        return {"ts": np.array([], dtype=np.int64), **{k: np.array([]) for k in ("o", "h", "l", "c")}}
    off = et_offset(ts) if session else np.zeros(len(ts), dtype=np.int64)
    shift = SESSION_SHIFT if session else 0
    et = ts + off
    key = ((et + shift) // period) * period - shift
    idx = np.flatnonzero(np.diff(key, prepend=key[0] - 1))
    ends = np.append(idx[1:], len(ts))
    return {"ts": (key[idx] - off[idx]).astype(np.int64), "o": bars["o"][idx], "h": np.maximum.reduceat(bars["h"], idx),
            "l": np.minimum.reduceat(bars["l"], idx), "c": bars["c"][ends - 1]}


def slice_closed(bars: Dict[str, np.ndarray], period: int, t_close: float) -> int:
    """t_close anında KAPANMIŞ mum sayısı (mum açılış+period ≤ t_close)."""
    return int(np.searchsorted(bars["ts"] + period, t_close, side="right"))


def fmt_tr(t: float) -> str:
    return time.strftime("%d.%m %H:%M", time.gmtime(t + TR_OFF))


def num_tr(x: float, dec: int = 2, sign: bool = False) -> str:
    """Türkçe sayı biçimi: 6.492,86 (binlik nokta, ondalık virgül)."""
    s = f"{x:+,.{dec}f}" if sign else f"{x:,.{dec}f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


# =========================================================================== destek / direnç
def pivots(h: np.ndarray, l: np.ndarray, k: int = PIVOT_K) -> Tuple[np.ndarray, np.ndarray]:
    """Fraktal pivot bayrakları. j'deki pivot j+k mumu kapanınca BİLİNİR (çağıran teyitsizleri keser)."""
    n = len(h)
    ph, pl = np.zeros(n, bool), np.zeros(n, bool)
    if n < 2 * k + 1:
        return ph, pl
    wh, wl = sliding_window_view(h, 2 * k + 1), sliding_window_view(l, 2 * k + 1)
    ph[k:n - k] = np.argmax(wh, axis=1) == k
    pl[k:n - k] = np.argmin(wl, axis=1) == k
    return ph, pl


def cluster_levels(points: List[Tuple[float, float, str]], tol: float) -> List[Dict[str, Any]]:
    """points: (fiyat, zaman, kaynak). Küme genişliği ≤ tol (ilk noktaya göre — zincirleme kayma yok)."""
    if not points:
        return []
    pts = sorted(points, key=lambda p: p[0])
    groups: List[List[Tuple[float, float, str]]] = [[pts[0]]]
    for p in pts[1:]:
        if p[0] - groups[-1][0][0] <= tol:
            groups[-1].append(p)
        else:
            groups.append([p])
    out = []
    for g in groups:
        srcs = sorted({q[2] for q in g})
        out.append({"price": float(np.mean([q[0] for q in g])), "touches": len(g), "last_ts": float(max(q[1] for q in g)),
                    "src": srcs, "key": any(s.startswith("ÖNCEKİ") for s in srcs), "major": False})
    return out


def build_levels(b4: Dict[str, np.ndarray], bd: Dict[str, np.ndarray], n4: int, nd: int, atr_d: float,
                 ph4, pl4, phd, pld, look4: int = 180, lookd: int = 250) -> List[Dict[str, Any]]:
    """n4/nd: o an kapanmış 4s/günlük (seans) mum sayısı. Yalnız teyitli pivotlar (j+PIVOT_K ≤ n−1)."""
    pts: List[Tuple[float, float, str]] = []
    for (b, n, ph, pl, look, tag) in ((b4, n4, ph4, pl4, look4, "4s"), (bd, nd, phd, pld, lookd, "1g")):
        lo, hi = max(0, n - look), n - PIVOT_K
        for j in range(lo, max(lo, hi)):
            if ph[j]:
                pts.append((float(b["h"][j]), float(b["ts"][j]), f"{tag} tepe"))
            if pl[j]:
                pts.append((float(b["l"][j]), float(b["ts"][j]), f"{tag} dip"))
    if nd >= 1 and USE_PREV_DAY:
        pts.append((float(bd["h"][nd - 1]), float(bd["ts"][nd - 1]), "ÖNCEKİ GÜN tepe"))
        pts.append((float(bd["l"][nd - 1]), float(bd["ts"][nd - 1]), "ÖNCEKİ GÜN dip"))
    if nd >= 5:   # önceki 5 işlem günü (seans) tepe/dip
        pts.append((float(bd["h"][nd - 5:nd].max()), float(bd["ts"][nd - 1]), "ÖNCEKİ HAFTA tepe"))
        pts.append((float(bd["l"][nd - 5:nd].min()), float(bd["ts"][nd - 1]), "ÖNCEKİ HAFTA dip"))
    tol = LEVEL_TOL_ATR * atr_d if atr_d > 0 else 0.0
    lv = [x for x in cluster_levels(pts, tol) if x["touches"] >= MIN_TOUCHES or x["key"]]
    # 20G tepe/dip KÜMELENMEZ: Telegram eşiği ham uç değerdir; panel ve tespit AYNI sayıyı kullanır (konsey K1).
    if nd >= RANGE_DAYS:
        hi20, lo20 = float(bd["h"][nd - RANGE_DAYS:nd].max()), float(bd["l"][nd - RANGE_DAYS:nd].min())
        # 20G'ye tolerans içinde kalan küme ayrı seviye olarak listelenmez (kopya — konsey 2. tur K1); temasları 20G'ye sayılır
        lv = [x for x in lv if min(abs(x["price"] - hi20), abs(x["price"] - lo20)) > tol]
        for price, tag in ((hi20, "tepe"), (lo20, "dip")):
            near = sum(1 for p in pts if abs(p[0] - price) <= tol)
            lv.append({"price": price, "touches": max(1, near), "last_ts": float(bd["ts"][nd - 1]),
                       "src": [f"{RANGE_DAYS}G {tag}"], "key": True, "major": True,
                       "hist_extreme": bool(price >= bd["h"][:nd].max()) if tag == "tepe" else bool(price <= bd["l"][:nd].min())})
    return lv


def nearest_levels(levels: List[Dict[str, Any]], price: float, k: int = 4) -> Dict[str, List[Dict[str, Any]]]:
    res = sorted([x for x in levels if x["price"] > price], key=lambda x: x["price"])[:k]
    sup = sorted([x for x in levels if x["price"] <= price], key=lambda x: -x["price"])[:k]
    return {"resistance": res, "support": sup}


def major_range(levels: List[Dict[str, Any]]) -> Optional[List[float]]:
    hi = [x["price"] for x in levels if is_major(x) and "tepe" in x["src"][0]]
    lo = [x["price"] for x in levels if is_major(x) and "dip" in x["src"][0]]
    return [hi[0], lo[0]] if hi and lo else None


# =========================================================================== seri hazırlığı (canlı + backtest ortak)
class Series:
    """Bir varlığın 1s serisi + seans bazlı 4s/günlük mumlar ve göstergeler. detect_at kesitler (ileriye bakma yok)."""

    def __init__(self, asset: str, bars1h: Dict[str, np.ndarray]):
        self.asset = asset
        self.b1 = bars1h
        cfg = ASSETS.get(asset, {})
        drop = closed_mask(bars1h["ts"]) if (cfg.get("weekend_gate") and len(bars1h["ts"])) else None
        self.b4 = resample(bars1h, H4, drop)
        self.bd = resample(bars1h, D1, drop)
        b1, b4, bd = self.b1, self.b4, self.bd
        has1, has4, hasd = len(b1["c"]) > 0, len(b4["c"]) > 0, len(bd["c"]) > 0
        self.ret1 = np.concatenate([[0.0], np.diff(np.log(b1["c"]))]) if has1 else np.array([])
        self.atr_d = atr(bd["h"], bd["l"], bd["c"], 14) if hasd else np.array([])
        self.st4 = supertrend(b4["h"], b4["l"], b4["c"], 10, 3.0) if has4 else np.array([], int)
        self.std = supertrend(bd["h"], bd["l"], bd["c"], 10, 3.0) if hasd else np.array([], int)
        self.ema50d = ema(bd["c"], 50) if hasd else np.array([])
        self.ema200d = ema(bd["c"], 200) if hasd else np.array([])
        self.ph4, self.pl4 = pivots(b4["h"], b4["l"]) if has4 else (np.array([], bool), np.array([], bool))
        self.phd, self.pld = pivots(bd["h"], bd["l"]) if hasd else (np.array([], bool), np.array([], bool))
        self._lv_cache: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}

    def counts_at(self, t_close: float) -> Tuple[int, int]:
        return slice_closed(self.b4, H4, t_close), slice_closed(self.bd, D1, t_close)

    def context_at(self, i: int) -> Optional[Dict[str, Any]]:
        """1s mum i KAPANDIĞI anda bilinen bağlam."""
        t_close = float(self.b1["ts"][i]) + H1
        n4, nd = self.counts_at(t_close)
        if nd < 20 or n4 < 30 or np.isnan(self.atr_d[nd - 1]):
            return None
        atr_d = float(self.atr_d[nd - 1])
        key = (n4, nd)
        lv = self._lv_cache.get(key)
        if lv is None:
            lv = build_levels(self.b4, self.bd, n4, nd, atr_d, self.ph4, self.pl4, self.phd, self.pld)
            self._lv_cache = {key: lv}      # tek girdilik önbellek
        return {"t_close": t_close, "nd": nd, "n4": n4, "atr_d": atr_d, "levels": lv}


# =========================================================================== gürültü kapısı (canlı + backtest AYNI)
class AlertGate:
    """Bekleme + histerezis + gram kopya + günlük tavan. Saat = olay zamanı (mum kapanışı) -> backtest ile aynı."""

    def __init__(self):
        self.last: Dict[str, float] = {}
        self.zones: List[Tuple[Tuple[str, int], int, float, float]] = []   # ((varlık, kademe), yön, seviye, zaman)
        self.msg_hours: List[float] = []                                   # kademe 1 mesaj saatleri (aynı saat = tek mesaj)
        self.suppressed_reason = ""

    def allow(self, ev: Dict[str, Any]) -> bool:
        fam = KIND_FAMILY[ev["kind"]]
        tier = ev.get("tier", 1)
        key = f"{ev['asset']}|{ev['kind']}|{tier}"
        t = ev["t"]
        self.suppressed_reason = ""
        cd = BREAK_COOLDOWN_H * H1 if fam == "BREAK" else COOLDOWN[fam]
        if t - self.last.get(key, -1e18) < cd:
            self.suppressed_reason = "bekleme süresi"
            return False
        if ev["asset"] == "GRAM":   # gram = ons × kur: sürücü aynı olayı bildirdiyse kopya gönderilmez
            for drv in LINK_DRIVERS:
                dt = t - self.last.get(f"{drv}|{ev['kind']}|{tier}", -1e18)
                if -H1 <= dt < LINK_S[fam]:
                    self.suppressed_reason = f"{drv} aynı olayı bildirdi"
                    return False
        if fam == "BREAK":
            d = KIND_DIR[ev["kind"]]
            self.zones = [z for z in self.zones if t - z[3] < ZONE_HYST_S]
            for (a, zd, zp, _zt) in self.zones:
                if a == (ev["asset"], tier) and zd == d and abs(ev["level"] - zp) <= ZONE_HYST_ATR * ev["atr_d"]:
                    self.suppressed_reason = "aynı bölge yakın zamanda bildirildi"
                    return False
        if tier == 1 and fam != "CROSS":
            hour = math.floor(t / H1) * H1
            self.msg_hours = [h for h in self.msg_hours if t - h < D1]
            if hour not in self.msg_hours and len(self.msg_hours) >= DAILY_CAP:
                self.suppressed_reason = f"günlük mesaj sınırı ({DAILY_CAP}/24 saat) — panelde"
                return False
            if hour not in self.msg_hours:
                self.msg_hours.append(hour)
        if fam == "BREAK":
            self.zones.append(((ev["asset"], tier), KIND_DIR[ev["kind"]], ev["level"], t))
        self.last[key] = t
        return True


# =========================================================================== olay tespiti (canlı + backtest AYNI)
def detect_at(s: Series, i: int) -> List[Dict[str, Any]]:
    """1s mum i kapandığında oluşan HAM olaylar (kapıdan önce). Yalnız i ve öncesi kullanılır."""
    if i < max(CONFIRM_BARS + 1, 30):
        return []
    ctx = s.context_at(i)
    if ctx is None:
        return []
    c = s.b1["c"]
    t = ctx["t_close"]
    atr_d = ctx["atr_d"]
    cfg = ASSETS.get(s.asset, {})
    dec = cfg.get("dec", 2)
    closed = bool(cfg.get("weekend_gate")) and is_spot_closed(t - H1)      # bu 1s mum kapalı saatte mi açıldı
    out: List[Dict[str, Any]] = []
    base = {"asset": s.asset, "t": t, "price": float(c[i]), "atr_d": atr_d}

    # --- şok. shock_confirm: şok mumu j=i-1; i kapanınca hareketin ≥ yarısı korunuyorsa bildirilir
    j = i - 1 if cfg.get("shock_confirm") else i
    lo = max(1, j - SHOCK_LOOKBACK)
    hist = s.ret1[lo:j]
    if len(hist) >= 200:
        sd = float(np.std(hist))
        r = float(s.ret1[j])
        held = True
        if j != i:
            kept = math.log(c[i] / c[j - 1])
            held = kept * r > 0 and abs(kept) >= 0.5 * abs(r)
        if sd > 0 and held and abs(r) / sd >= SHOCK_Z and abs(r) * 100 >= cfg.get("shock_min_pct", 0.8):
            out.append({**base, "kind": "SHOCK_UP" if r > 0 else "SHOCK_DOWN", "level": float(c[i]), "tier": 1, "ret": r,
                        "detail": f"1 saatte %{r * 100:+.2f} (son 30 günün {abs(r) / sd:.1f} katı oynaklık)"
                                  + (" — 1 saat sonra hâlâ korunuyor" if j != i else ""), "weekend": closed})

    # --- trend ve kesişim: DURUM bazlı — i-1 ile i arasında yeni bir 4s/seans mumu kapandıysa değerlendirilir.
    # (Hafta sonu kapısından ÖNCE: Cuma seansının kapanışı kaybolmasın — konsey 29 Eki.)
    n4, nd = ctx["n4"], ctx["nd"]
    n4p, ndp = s.counts_at(float(s.b1["ts"][i - 1]) + H1)   # ÖNCEKİ mumun kapanışı (Yahoo boşluklarında da doğru)
    if n4 > n4p and n4 >= 2 and s.st4[n4 - 1] != 0 and s.st4[n4 - 2] != 0 and s.st4[n4 - 1] != s.st4[n4 - 2]:
        out.append({**base, "kind": "TREND_UP" if s.st4[n4 - 1] > 0 else "TREND_DOWN", "level": float(c[i]), "tier": 2,
                    "tf": "4s", "detail": "4 saatlik SuperTrend(10,3) yön değiştirdi"})
    if nd > ndp and nd >= 2 and s.std[nd - 1] != 0 and s.std[nd - 2] != 0 and s.std[nd - 1] != s.std[nd - 2]:
        out.append({**base, "kind": "TREND_UP" if s.std[nd - 1] > 0 else "TREND_DOWN", "level": float(c[i]), "tier": 1,
                    "tf": "1g", "detail": "GÜNLÜK SuperTrend(10,3) yön değiştirdi (seans kapanışı)"})
    if nd > ndp and nd >= 201:
        a0, b0, a1, b1_ = s.ema50d[nd - 2], s.ema200d[nd - 2], s.ema50d[nd - 1], s.ema200d[nd - 1]
        if not np.isnan(b0):
            if a0 <= b0 and a1 > b1_:
                out.append({**base, "kind": "GOLDEN", "level": float(c[i]), "tier": 1, "detail": "Günlük EMA50, EMA200'ü yukarı kesti"})
            elif a0 >= b0 and a1 < b1_:
                out.append({**base, "kind": "DEATH", "level": float(c[i]), "tier": 1, "detail": "Günlük EMA50, EMA200'ü aşağı kesti"})

    if closed or not cfg.get("breaks", True):
        return out      # hafta sonu ince likidite / kontrollü kur: kırılım bildirimi yok

    # --- kırılım / bozulma
    buf = BUF_ATR * atr_d
    w = c[i - CONFIRM_BARS + 1:i + 1]
    prev_w = c[max(0, i - RECROSS_BARS):i - CONFIRM_BARS + 1]
    best_up, best_dn = None, None
    rank = lambda lv: (is_major(lv), lv["touches"])
    for lv in ctx["levels"]:
        L = lv["price"]
        if np.all(w > L + buf) and len(prev_w) and np.any(prev_w <= L) and c[i - CONFIRM_BARS] <= L + buf:
            if best_up is None or (rank(lv), L) > (rank(best_up), best_up["price"]):
                best_up = lv
        if np.all(w < L - buf) and len(prev_w) and np.any(prev_w >= L) and c[i - CONFIRM_BARS] >= L - buf:
            if best_dn is None or (rank(lv), -L) > (rank(best_dn), -best_dn["price"]):
                best_dn = lv
    for lv, kind in ((best_up, "BREAK_UP"), (best_dn, "BREAK_DOWN")):
        if lv is None:
            continue
        major = is_major(lv)
        what = f"{RANGE_DAYS} işlem günlük {'tepe' if kind == 'BREAK_UP' else 'dip'}" if major else \
            f"{lv['touches']} temaslı seviye ({', '.join(lv['src'][:2])})"
        extra = " — incelenen geçmişin en uç noktası aşıldı" if lv.get("hist_extreme") else ""
        out.append({**base, "kind": kind, "level": lv["price"], "touches": lv["touches"], "src": lv["src"],
                    "tier": 1 if major else 2,
                    "detail": f"{what} {num_tr(lv['price'], dec)} tampon payıyla {CONFIRM_BARS} saatlik kapanışla geçildi{extra}"})
    return out


# =========================================================================== teknik görünüm (betimleyici; öngörü iddiası yok)
def tf_snapshot(b: Dict[str, np.ndarray], crawl: bool = False) -> Optional[Dict[str, Any]]:
    c, h, l = b["c"], b["h"], b["l"]
    if len(c) < 60:
        return None
    e20, e50 = ema(c, 20), ema(c, 50)
    e200 = ema(c, 200) if len(c) >= 200 else np.full(len(c), np.nan)
    r = rsi(c)
    m, sig, hist = macd(c)
    a, pdi, ndi = adx(h, l, c)
    pb, bw = bollinger(c)
    k, d = stochastic(h, l, c)
    st = supertrend(h, l, c)
    at = atr(h, l, c)

    def f(x):
        v = float(x[-1])
        return None if math.isnan(v) else v

    price = float(c[-1])
    votes = []
    if f(e20) is not None and f(e50) is not None:
        votes.append(1 if f(e20) > f(e50) else -1)
    if f(e200) is not None:
        votes.append(1 if price > f(e200) else -1)
    if f(hist) is not None:
        votes.append(1 if f(hist) > 0 else -1)
    if f(r) is not None:
        votes.append(1 if f(r) > 55 else (-1 if f(r) < 45 else 0))
    votes.append(int(st[-1]))
    if f(pdi) is not None and f(ndi) is not None:
        votes.append(1 if f(pdi) > f(ndi) else -1)
    up, dn, n = sum(1 for v in votes if v > 0), sum(1 for v in votes if v < 0), len(votes)
    score = (up - dn) / max(1, n)
    bias = "YUKARI" if score >= 0.5 else ("AŞAĞI" if score <= -0.5 else "KARARSIZ")
    notes = []
    if crawl:
        notes.append("Kontrollü kur: sürekli yukarı kayış normaldir; RSI/Bollinger aşırılıkları burada sinyal sayılmaz")
    else:
        if f(r) is not None and f(r) >= 70:
            notes.append("RSI aşırı alım")
        elif f(r) is not None and f(r) <= 30:
            notes.append("RSI aşırı satım")
        if f(pb) is not None and f(pb) > 1:
            notes.append("Bollinger üst bandı dışında")
        elif f(pb) is not None and f(pb) < 0:
            notes.append("Bollinger alt bandı dışında")
        if f(bw) is not None and len(bw) > 120 and f(bw) <= np.nanpercentile(bw[-120:], 15):
            notes.append("Bollinger sıkışması (oynaklık düşük)")
    if f(a) is not None:
        notes.append("ADX ≥ 25: trend belirgin" if f(a) >= 25 else ("ADX < 18: trendsiz piyasa" if f(a) < 18 else "ADX orta"))
    return {"price": price, "ema20": f(e20), "ema50": f(e50), "ema200": f(e200), "rsi": f(r), "macd": f(m),
            "macd_signal": f(sig), "macd_hist": f(hist), "adx": f(a), "pdi": f(pdi), "ndi": f(ndi), "bb_pctb": f(pb),
            "bb_width": f(bw), "stoch_k": f(k), "stoch_d": f(d), "supertrend": int(st[-1]), "atr": f(at),
            "score": round(score, 2), "votes_up": up, "votes_down": dn, "votes_n": n, "bias": bias,
            "bias_text": f"{bias} ({up}/{n} trend göstergesi yukarı, {dn}/{n} aşağı)", "notes": notes}


def build_scenarios(price: float, near: Dict[str, List[Dict[str, Any]]], atr_d: float, dec: int,
                    rng: Optional[List[float]] = None, breaks: bool = True) -> Dict[str, Any]:
    """Betimleyici senaryolar + Telegram tetik eşikleri (kademe 1). Öngörü değildir: 'fiyat şuraya giderse ne olur' haritası."""
    fmt = lambda x: num_tr(x, dec)
    res, sup = near.get("resistance") or [], near.get("support") or []
    buf = BUF_ATR * atr_d
    out: Dict[str, Any] = {"items": [], "up_trigger": None, "down_trigger": None}
    if breaks and rng:
        up, dn = rng[0] + buf, rng[1] - buf
        out["up_trigger"], out["down_trigger"] = up, dn
        out["items"].append({"side": "up", "title": "YUKARI KIRILIM (Telegram)",
                             "text": f"{fmt(up)} üstünde {CONFIRM_BARS} saatlik kapanış: {RANGE_DAYS} işlem günlük tepe ({fmt(rng[0])}) "
                                     f"tampon payıyla aşılır (fiyattan %{(up / price - 1) * 100:+.2f})."})
        out["items"].append({"side": "down", "title": "AŞAĞI BOZULMA (Telegram)",
                             "text": f"{fmt(dn)} altında {CONFIRM_BARS} saatlik kapanış: {RANGE_DAYS} işlem günlük dip ({fmt(rng[1])}) "
                                     f"tampon payıyla kırılır (fiyattan %{(dn / price - 1) * 100:+.2f})."})
        out["items"].append({"side": "flat", "title": "SESSİZ BÖLGE",
                             "text": f"{fmt(dn)} – {fmt(up)} arasında Telegram'a yalnız şok (1 saatte ≥{SHOCK_Z:g}× oynaklık), günlük trend "
                                     f"dönüşü ve EMA50/200 kesişimi gider. Ara seviye kırılımları yalnız panelde görünür."})
    elif not breaks:
        out["items"].append({"side": "flat", "title": "KUR (kontrollü)",
                             "text": "Dolar/TL'de seviye kırılımı bildirilmez (backtest: kırılımların ~%45'i 12 saatte geri döndü). "
                                     "Yalnız teyitli şok, günlük trend dönüşü ve EMA50/200 kesişimi bildirilir."})
    if res:
        nxt = f" → sonraki {fmt(res[1]['price'])}" if len(res) > 1 else ""
        out["items"].append({"side": "up", "title": "Yakın direnç (panel)", "text": f"{fmt(res[0]['price'])} ({res[0]['touches']} temas){nxt}"})
    if sup:
        nxt = f" → sonraki {fmt(sup[1]['price'])}" if len(sup) > 1 else ""
        out["items"].append({"side": "down", "title": "Yakın destek (panel)", "text": f"{fmt(sup[0]['price'])} ({sup[0]['touches']} temas){nxt}"})
    return out


def clean_json(x: Any) -> Any:
    """numpy türleri -> Python; NaN/inf -> None (tarayıcıda JSON.parse kırılmasın)."""
    if isinstance(x, dict):
        return {str(k): clean_json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean_json(v) for v in x]
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, (float, np.floating)):
        v = float(x)
        return v if math.isfinite(v) else None
    if isinstance(x, np.ndarray):
        return clean_json(x.tolist())
    return x


# =========================================================================== veri çekme
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def _http_json(url: str, timeout: float = 10.0) -> Any:
    import requests
    r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _bars_from_rows(rows) -> Dict[str, np.ndarray]:
    if not rows:
        return {"ts": np.array([], dtype=np.int64), **{k: np.array([]) for k in ("o", "h", "l", "c")}}
    rows = sorted({int(r[0]): r for r in rows}.values(), key=lambda r: r[0])
    a = np.array(rows, dtype=float)
    return {"ts": a[:, 0].astype(np.int64), "o": a[:, 1], "h": a[:, 2], "l": a[:, 3], "c": a[:, 4]}


def fetch_binance_1h(symbol: str, start_ms: Optional[int] = None, limit: int = 1000, get=_http_json) -> Dict[str, np.ndarray]:
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1h&limit={limit}"
    if start_ms is not None:
        url += f"&startTime={int(start_ms)}"
    return _bars_from_rows([(r[0] / 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in get(url)])


def fetch_binance_1h_range(symbol: str, start_s: float, end_s: Optional[float] = None, get=_http_json) -> Dict[str, np.ndarray]:
    rows: List[Tuple[float, float, float, float, float]] = []
    cur, end_ms = int(start_s * 1000), int((end_s or time.time()) * 1000)
    while cur < end_ms:
        part = get(f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1h&limit=1000&startTime={cur}")
        if not part:
            break
        rows += [(r[0] / 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in part]
        nxt = int(part[-1][0]) + H1 * 1000
        if nxt <= cur:
            break
        cur = nxt
    return _bars_from_rows(rows)


def fetch_yahoo(symbol: str, interval: str = "1h", rng: str = "60d", get=_http_json) -> Tuple[Dict[str, np.ndarray], Dict[str, Any]]:
    from urllib.parse import quote
    d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?interval={interval}&range={rng}")
    res = d["chart"]["result"][0]
    meta = res.get("meta", {})
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    rows = []
    for k, t in enumerate(ts):
        o, h, l, c = q["open"][k], q["high"][k], q["low"][k], q["close"][k]
        if None in (o, h, l, c):
            continue
        if interval == "1h" and int(t) % H1 != 0:
            continue      # Yahoo'nun saat başına hizasız "anlık" mumu: kapanmış mum gibi sayılmasın (konsey)
        rows.append((float(t), float(o), float(h), float(l), float(c)))
    return _bars_from_rows(rows), meta


def align_hourly(base: Dict[str, np.ndarray], other: Dict[str, np.ndarray]) -> np.ndarray:
    """base'in her 1s mumu için other'ın o saatteki ya da en son bilinen kapanışı (ileri doldurma; ileriye bakma yok)."""
    if len(other["ts"]) == 0:
        return np.full(len(base["ts"]), np.nan)
    ots = (other["ts"] // H1) * H1
    idx = np.searchsorted(ots, base["ts"], side="right") - 1
    return np.where(idx >= 0, other["c"][np.clip(idx, 0, None)], np.nan)


def make_gram(xau: Dict[str, np.ndarray], usdtry_close: np.ndarray) -> Dict[str, np.ndarray]:
    ok = ~np.isnan(usdtry_close)
    f = usdtry_close[ok] / GRAM_PER_OZ
    return {"ts": xau["ts"][ok], "o": xau["o"][ok] * f, "h": xau["h"][ok] * f, "l": xau["l"][ok] * f, "c": xau["c"][ok] * f}


def merge_bars(old: Optional[Dict[str, np.ndarray]], new: Dict[str, np.ndarray], keep_from: float) -> Dict[str, np.ndarray]:
    """Artımlı güncelleme: aynı zaman damgasında YENİ mum kazanır (oluşmakta olan son mum güncellenir)."""
    if old is None or len(old["ts"]) == 0:
        base = new
    elif len(new["ts"]) == 0:
        base = old
    else:
        keep = old["ts"] < new["ts"][0]
        base = {k: np.concatenate([old[k][keep], new[k]]) for k in ("ts", "o", "h", "l", "c")}
    m = base["ts"] >= keep_from
    return {k: base[k][m] for k in ("ts", "o", "h", "l", "c")}


def move_confirmed_by(other: Dict[str, np.ndarray], t_close: float, ret: float, hours: int = 2) -> Optional[bool]:
    """Şok ikinci kaynakta (son `hours` saatte) aynı yönde ve en az yarısı kadar görüldü mü. Veri yoksa None."""
    if len(other.get("ts", [])) == 0:
        return None
    i1 = int(np.searchsorted(other["ts"] + H1, t_close, side="right")) - 1
    i0 = int(np.searchsorted(other["ts"] + H1, t_close - hours * H1, side="right")) - 1
    if i1 < 0 or i0 < 0 or i1 == i0:
        return None
    r2 = math.log(other["c"][i1] / other["c"][i0])
    return bool(r2 * ret > 0 and abs(r2) >= 0.5 * abs(ret))


# =========================================================================== haber (yalnız başlık; puan yok)
NEWS_FEEDS = [
    ("TR", "https://news.google.com/rss/search?q=alt%C4%B1n+fiyatlar%C4%B1+when:1d&hl=tr&gl=TR&ceid=TR:tr"),
    ("TR", "https://news.google.com/rss/search?q=dolar+TL+kur+when:1d&hl=tr&gl=TR&ceid=TR:tr"),
    ("EN", "https://news.google.com/rss/search?q=gold+price+when:1d&hl=en-US&gl=US&ceid=US:en"),
    ("EN", "https://news.google.com/rss/search?q=Fed+rate+dollar+when:1d&hl=en-US&gl=US&ceid=US:en"),
]


def fetch_news(limit: int = 24) -> List[Dict[str, Any]]:
    import requests
    from services.engine.news_pulse import parse_rss
    items: List[Dict[str, Any]] = []
    seen = set()
    for lang, url in NEWS_FEEDS:
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=8)
            r.raise_for_status()
            for e in parse_rss(r.text):
                k = (e.get("title") or "").lower()[:80]
                link = e.get("link") or ""
                if not k or k in seen:
                    continue
                seen.add(k)
                items.append({"lang": lang, "title": e.get("title"), "link": link if link.startswith(("http://", "https://")) else "",
                              "ts": e.get("ts")})
        except Exception as ex:
            logger.debug(f"[ALTIN] haber kaynağı hatası {url[:60]}: {ex}")
    items.sort(key=lambda x: x.get("ts") or 0, reverse=True)
    return items[:limit]


# =========================================================================== mesaj
def format_alert(events: List[Dict[str, Any]], snap: Dict[str, Any]) -> str:
    """Telegram HTML. Tüm dinamik metin kaçışlanır ('<' içeren metin mesajı düşürüyordu — konsey)."""
    e_ = lambda x: html.escape(str(x), quote=False)
    t0 = min(e["t"] for e in events)
    lines = [f"🟡 <b>ALTIN MASASI — ÖNEMLİ HAREKET</b> ({fmt_tr(t0)} TR)"]
    for ev in events:
        cfg = ASSETS[ev["asset"]]
        dec, unit = cfg["dec"], cfg["unit"]
        a = (snap.get("assets") or {}).get(ev["asset"]) or {}
        lines.append("")
        lines.append(f"{KIND_EMOJI[ev['kind']]} <b>{e_(cfg['name'])}: {e_(KIND_TR[ev['kind']])}</b>")
        chg = a.get("chg_24h")
        lines.append(f"Fiyat: {unit}{num_tr(ev['price'], dec)}" + (f" (24 saat %{num_tr(chg, 2, True)})" if chg is not None else ""))
        lines.append(e_(ev["detail"]))
        if KIND_FAMILY[ev["kind"]] == "BREAK" and ev.get("atr_d"):
            dist = (ev["price"] / ev["level"] - 1) * 100
            lines.append(f"Kırılan seviye {unit}{num_tr(ev['level'], dec)} — fiyat %{num_tr(dist, 2, True)} "
                         f"({num_tr((ev['price'] - ev['level']) / ev['atr_d'], 1, True)} günlük ATR) ötede")
        near = a.get("levels") or {}
        r = (near.get("resistance") or [None])[0]
        s = (near.get("support") or [None])[0]
        nx = [f"direnç {unit}{num_tr(r['price'], dec)}" if r else "", f"destek {unit}{num_tr(s['price'], dec)}" if s else ""]
        if any(nx):
            lines.append("Yakın seviyeler: " + " | ".join(x for x in nx if x))
        sc = a.get("scenarios") or {}
        if sc.get("up_trigger") and sc.get("down_trigger"):
            lines.append(f"Sonraki Telegram eşikleri: ↑ {unit}{num_tr(sc['up_trigger'], dec)} · ↓ {unit}{num_tr(sc['down_trigger'], dec)}")
        tf = a.get("tf") or {}
        view = " · ".join(f"{lbl}: {tf[k]['bias']} ({tf[k]['votes_up']}/{tf[k]['votes_n']})" for k, lbl in (("4s", "4 saat"), ("1g", "Günlük")) if tf.get(k))
        if view:
            lines.append(f"Görünüm — {e_(view)}")
        if ev.get("weekend"):
            lines.append("⚠️ Hafta sonu: spot piyasa kapalı, PAXG ince likidite — pazartesi açılışta teyit gerekir.")
        if ev["asset"] == "GRAM":
            lines.append("Not: teorik gram (ons × kur ÷ 31,1035); kuyumcu/banka makası hariç.")
    g = snap.get("decomp") or {}
    if g.get("text") and any(e["asset"] == "GRAM" for e in events):
        lines.append(f"Gram ayrıştırma (24 saat): {e_(g['text'])}")
    lines.append("")
    lines.append("Veri: ons = Binance PAXG (spot vekili) · kur = " + e_(snap.get("usdtry_source") or "Yahoo TRY=X"))
    lines.append("ℹ️ Bilgilendirmedir; al/sat önerisi değildir.")
    return "\n".join(lines)


def is_quiet_hour(t: float) -> bool:
    hr = time.gmtime(t + TR_OFF).tm_hour
    return NIGHT_TR[0] <= hr < NIGHT_TR[1]


# =========================================================================== canlı izleyici
# =========================================================================== uzun vade (haftalık / aylık) — yalnız panel analizi
W1 = 7 * D1
LONG_REFRESH_S = 6 * 3600     # Yahoo uzun geçmiş: 6 saatte bir (günlük 10 yıl + aylık 2000'den beri)


def resample_weekly(bars: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """Günlük mumlardan Pazartesi hizalı (UTC) haftalık mumlar."""
    ts = bars["ts"]
    if len(ts) == 0:
        return {"ts": np.array([], dtype=np.int64), **{k: np.array([]) for k in ("o", "h", "l", "c")}}
    key = ((ts + 3 * D1) // W1) * W1 - 3 * D1        # 1970-01-01 Perşembe -> +3 gün = Pazartesi hizası
    idx = np.flatnonzero(np.diff(key, prepend=key[0] - 1))
    ends = np.append(idx[1:], len(ts))
    return {"ts": key[idx].astype(np.int64), "o": bars["o"][idx], "h": np.maximum.reduceat(bars["h"], idx),
            "l": np.minimum.reduceat(bars["l"], idx), "c": bars["c"][ends - 1]}


def month_keys(ts: np.ndarray) -> np.ndarray:
    """Yahoo aylık mum zamanı ay başı (borsa saatiyle) -> +12 sa ile UTC ay anahtarı (yıl*12+ay)."""
    out = np.empty(len(ts), dtype=np.int64)
    for i, t in enumerate(ts):
        g = time.gmtime(int(t) + 12 * H1)
        out[i] = g.tm_year * 12 + g.tm_mon - 1
    return out


def merge_monthly(bars: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """Yahoo aylık serisinde son satır 'şu an' zamanlı ayrı bir mum olarak gelebiliyor (aynı ayın kopyası): aynı aya düşen satırlar
    tek muma birleştirilir (açılış ilk, tepe en yüksek, dip en düşük, kapanış son). Aksi halde 'geçen ay' içinde bulunulan ay olurdu."""
    ts = bars["ts"]
    if len(ts) == 0:
        return bars
    key = month_keys(ts)
    idx = np.flatnonzero(np.diff(key, prepend=key[0] - 1))
    ends = np.append(idx[1:], len(ts))
    return {"ts": ts[idx].astype(np.int64), "o": bars["o"][idx], "h": np.maximum.reduceat(bars["h"], idx),
            "l": np.minimum.reduceat(bars["l"], idx), "c": bars["c"][ends - 1]}


def align_prev(base_ts: np.ndarray, other_ts: np.ndarray, other_c: np.ndarray) -> np.ndarray:
    """base'in her zamanı için other'ın o ana kadarki son kapanışı (ileri doldurma)."""
    if len(other_ts) == 0:
        return np.full(len(base_ts), np.nan)
    idx = np.searchsorted(other_ts, base_ts, side="right") - 1
    return np.where(idx >= 0, other_c[np.clip(idx, 0, None)], np.nan)


def scale_bars(b: Dict[str, np.ndarray], f) -> Dict[str, np.ndarray]:
    return {"ts": b["ts"], "o": b["o"] * f, "h": b["h"] * f, "l": b["l"] * f, "c": b["c"] * f}


def long_levels(bw: Dict[str, np.ndarray], bm: Dict[str, np.ndarray]) -> Dict[str, Any]:
    """Uzun vade anahtar seviyeleri (TAMAMLANMIŞ mumlardan; son mum oluşmakta): zirve/dip, 52 hafta, geçen ay/hafta."""
    out: Dict[str, Any] = {}
    if len(bm["h"]) >= 2:
        j = int(np.argmax(bm["h"]))
        out["ath"] = {"price": float(bm["h"][j]), "ts": int(bm["ts"][j])}
        out["prev_month"] = {"high": float(bm["h"][-2]), "low": float(bm["l"][-2]), "close": float(bm["c"][-2]), "ts": int(bm["ts"][-2])}
    if len(bw["h"]) >= 2:
        wh, wl = bw["h"][max(0, len(bw["h"]) - 53):-1], bw["l"][max(0, len(bw["l"]) - 53):-1]
        out["w52"] = {"high": float(wh.max()), "low": float(wl.min())}
        out["prev_week"] = {"high": float(bw["h"][-2]), "low": float(bw["l"][-2]), "close": float(bw["c"][-2]), "ts": int(bw["ts"][-2])}
    return out


def _chart(b: Dict[str, np.ndarray], n: int) -> List[Dict[str, float]]:
    return [{"time": int(t0), "open": round(float(o), 4), "high": round(float(h), 4), "low": round(float(l), 4), "close": round(float(c), 4)}
            for t0, o, h, l, c in zip(b["ts"][-n:], b["o"][-n:], b["h"][-n:], b["l"][-n:], b["c"][-n:])]


ORDER = {"XAU": 0, "USDTRY": 1, "GRAM": 2}   # aynı saatte kapı sırası (gram kopya bastırma için sürücüler önce)


class GoldWatch:
    TICK_S = 30            # Binance anlık fiyat (PAXG, USDTTRY)
    YAHOO_TICK_S = 90      # Yahoo + gold-api + Truncgil anlık — seyrek (hız sınırı)
    BARS_S = 300           # mum yenileme; ayrıca saat başı +60 sn'de (mum kapanışı)
    ANALYZE_S = 900        # yeni kapanmış mum yoksa ağır analiz en geç bu aralıkla tazelenir
    NEWS_S = 900
    HISTORY_D = 400
    STALE_S = 180          # bu süreden eski anlık fiyat "canlı" sayılmaz (Binance: çekme zamanı)
    STALE_YAHOO_S = 900    # Yahoo/gold-api/Truncgil: kotasyon zamanı (hafta sonu Cuma kapanışı "canlı" görünmesin)

    def __init__(self, sender: Optional[Callable[..., Any]] = None):
        self._send = sender
        self._lock = threading.Lock()
        self.snapshot: Dict[str, Any] = {"ok": False, "status": "başlatılıyor — ilk veri ~1 dk içinde", "errors": {}}
        self.gate = AlertGate()
        self.last_processed: Dict[str, float] = {}
        self.alerts: List[Dict[str, Any]] = []
        self.series: Dict[str, Series] = {}
        self.raw: Dict[str, Dict[str, np.ndarray]] = {}
        self.analysis: Dict[str, Dict[str, Any]] = {}
        self.news: List[Dict[str, Any]] = []
        self.ticks: Dict[str, Any] = {}
        self.tick_ts: Dict[str, float] = {}
        self.errors: Dict[str, str] = {}
        self.usdtry_source = ""
        self.usdtry_fallback = False
        self._last_bars = 0.0
        self._next_bars_at = 0.0
        self._fail_n = 0
        self._last_yahoo = 0.0
        self._yahoo_backoff_until = 0.0
        self._last_news = 0.0
        self._last_analyze = 0.0
        self.long_an: Dict[str, Dict[str, Any]] = {}    # haftalık/aylık analiz (6 saatte bir)
        self._last_long = 0.0
        self.long_basis = None
        self._sig: Tuple = ()
        self.sent_count = 0
        self.failed_count = 0
        self.started = time.time()

    # ---------------------------------------------------------------- veri
    def _refresh_raw(self) -> None:
        now = time.time()
        keep_from = now - self.HISTORY_D * D1
        if "XAU" not in self.raw:
            self.raw["XAU"] = fetch_binance_1h_range("PAXGUSDT", keep_from)
        else:
            self.raw["XAU"] = merge_bars(self.raw["XAU"], fetch_binance_1h("PAXGUSDT", limit=72), keep_from)
        try:
            full = "USDTRY" not in self.raw or self.usdtry_fallback   # yedekten Yahoo'ya dönüşte seri TAMAMEN değişir
            new, _ = fetch_yahoo("TRY=X", "1h", "730d" if full else "5d")
            if len(new["ts"]) == 0:
                raise ValueError("boş yanıt")
            self.raw["USDTRY"] = merge_bars(None if full else self.raw.get("USDTRY"), new, keep_from)
            self.usdtry_source, self.usdtry_fallback = "Yahoo TRY=X", False
            self.errors.pop("usdtry_bars", None)
        except Exception as e:
            self.errors["usdtry_bars"] = f"Yahoo TRY=X mum: {e}"
            if "USDTRY" not in self.raw:
                self.raw["USDTRY"] = fetch_binance_1h_range("USDTTRY", keep_from)
                self.usdtry_source, self.usdtry_fallback = "Binance USDTTRY (yedek — stabil koin primi içerebilir)", True
            elif self.usdtry_fallback:
                self.raw["USDTRY"] = merge_bars(self.raw["USDTRY"], fetch_binance_1h("USDTTRY", limit=72), keep_from)
        try:   # ikinci kaynak (kur şoku teyidi)
            self.raw["USDTTRY"] = fetch_binance_1h("USDTTRY", limit=72)
            self.errors.pop("usdttry_bars", None)
        except Exception as e:
            self.errors["usdttry_bars"] = str(e)

    def _rebuild_series(self) -> None:
        xau, ut = self.raw["XAU"], self.raw["USDTRY"]
        gram = make_gram(xau, align_hourly(xau, ut))
        self.series = {"XAU": Series("XAU", xau), "USDTRY": Series("USDTRY", ut), "GRAM": Series("GRAM", gram)}

    def _set_tick(self, t: Dict[str, Any], key: str, val: Optional[float], quote_ts: Optional[float] = None) -> None:
        """quote_ts: kotasyonun KENDİ zamanı (Yahoo regularMarketTime). Yoksa çekme zamanı (Binance anlık)."""
        if val is not None and math.isfinite(val) and val > 0:
            t[key] = val
            self.tick_ts[key] = float(quote_ts) if quote_ts else time.time()

    def _fresh(self, key: str) -> Optional[float]:
        v = self.ticks.get(key)
        limit = self.STALE_S if key in ("paxg", "usdttry") else self.STALE_YAHOO_S
        return v if v and time.time() - self.tick_ts.get(key, 0) <= limit else None

    def _fetch_ticks(self, with_slow: bool) -> None:
        t: Dict[str, Any] = dict(self.ticks)
        for key, sym in (("paxg", "PAXGUSDT"), ("usdttry", "USDTTRY")):
            try:
                self._set_tick(t, key, float(_http_json(f"https://api.binance.com/api/v3/ticker/price?symbol={sym}")["price"]))
                self.errors.pop("tick_" + key, None)
            except Exception as e:
                self.errors["tick_" + key] = str(e)[:160]
        if with_slow:
            yahoo_fail = False
            for key, sym in (("usdtry", "TRY=X"), ("gc", "GC=F"), ("dxy", "DX-Y.NYB"), ("tnx", "^TNX")):
                try:
                    _, meta = fetch_yahoo(sym, "1d", "5d")
                    self._set_tick(t, key, float(meta.get("regularMarketPrice")), meta.get("regularMarketTime"))
                    pc = meta.get("chartPreviousClose") or meta.get("previousClose")
                    t[key + "_prev"] = float(pc) if pc else None
                    self.errors.pop("tick_" + key, None)
                except Exception as e:
                    self.errors["tick_" + key] = str(e)[:160]
                    yahoo_fail = True
            if yahoo_fail:   # 429 vb.: 5 dk geri çekil
                self._yahoo_backoff_until = time.time() + 300
            try:
                self._set_tick(t, "spot", float(_http_json("https://api.gold-api.com/price/XAU", timeout=6)["price"]))
                self.errors.pop("tick_spot", None)
            except Exception as e:
                self.errors["tick_spot"] = str(e)[:160]
            try:
                d = _http_json("https://finans.truncgil.com/v4/today.json", timeout=6)
                self._set_tick(t, "has_sell", float(d["HAS"]["Selling"]))
                self._set_tick(t, "gram_mkt_sell", float(d["GRA"]["Selling"]))
                self._set_tick(t, "gram_mkt_buy", float(d["GRA"]["Buying"]))
                self.errors.pop("tick_truncgil", None)
            except Exception as e:
                self.errors["tick_truncgil"] = str(e)[:160]
            self._last_yahoo = time.time()
        t["ts"] = time.time()
        self.ticks = t

    # ---------------------------------------------------------------- olaylar
    def _process_new_bars(self, first_run: bool) -> List[Dict[str, Any]]:
        """Yeni KAPANMIŞ 1s mumları zaman sırasıyla (backtest gibi) kapıdan geçirir. Dönen = Telegram'a gidecek olaylar."""
        now = time.time()
        pending: List[Dict[str, Any]] = []
        for asset, s in self.series.items():
            ts = s.b1["ts"]
            if len(ts) == 0:
                continue
            closed_n = int(np.searchsorted(ts + H1, now, side="right"))
            if closed_n == 0:
                continue
            last = self.last_processed.get(asset)
            self.last_processed[asset] = float(ts[closed_n - 1])
            if first_run or last is None:
                continue                                                  # açılışta geçmiş olaylar sessiz
            start = max(int(np.searchsorted(ts, last, side="right")), closed_n - 6)   # uzun kesintide eski olay yağmuru yok
            for i in range(start, closed_n):
                for ev in detect_at(s, i):
                    pending.append({**ev, "_i": i})
        fired: List[Dict[str, Any]] = []
        for ev in sorted(pending, key=lambda e: (e["t"], ORDER[e["asset"]])):
            ev.pop("_i", None)
            if ev["asset"] == "USDTRY" and KIND_FAMILY[ev["kind"]] == "SHOCK":
                ok2 = move_confirmed_by(self.raw.get("USDTTRY") or {"ts": np.array([])}, ev["t"], ev.get("ret", 0.0))
                if ok2 is False:
                    self.alerts.append({**ev, "sent": False, "route": "bastırıldı",
                                        "reason": "Binance USDTTRY aynı hareketi göstermedi (hatalı fiyat şüphesi)"})
                    continue
                if ok2 is None:
                    ev = {**ev, "detail": ev["detail"] + " (ikinci kaynakla teyit edilemedi)"}
            ok = self.gate.allow(ev)
            tier = ev.get("tier", 1)
            route = ("telegram" if tier == 1 else "panel") if ok else "bastırıldı"
            rec = {**ev, "sent": False, "route": route, "reason": "" if ok else self.gate.suppressed_reason}
            self.alerts.append(rec)
            if ok and tier == 1:
                fired.append(rec)
        self.alerts = self.alerts[-300:]
        return fired

    # ---------------------------------------------------------------- analiz
    def _analyze(self) -> None:
        """Ağır kısım: seviyeler + çoklu zaman dilimi göstergeleri. Yalnız mum yenilemede."""
        out: Dict[str, Dict[str, Any]] = {}
        for asset, s in self.series.items():
            if len(s.b1["c"]) < 60:
                continue
            cfg = ASSETS[asset]
            ctx = s.context_at(len(s.b1["c"]) - 1) or {}
            lv = ctx.get("levels") or []
            tail = lambda b, n: {k: b[k][-n:] for k in ("ts", "o", "h", "l", "c")}
            item = {
                "levels_all": lv, "atr_d": ctx.get("atr_d") or 0.0, "range20": major_range(lv),
                "tf": {k: tf_snapshot(tail(b, 600), crawl=bool(cfg.get("crawl"))) for k, b in (("1s", s.b1), ("4s", s.b4), ("1g", s.bd))},
                "st_daily": int(s.std[-1]) if len(s.std) else 0,
                "chart": {"1s": _chart(s.b1, 500), "4s": _chart(s.b4, 300), "1g": _chart(s.bd, 400)},
            }
            if cfg.get("crawl") and len(s.bd["c"]) > 32:   # kontrollü kur: kayış hızı ve bugünkü sapma
                dc = np.diff(np.log(s.bd["c"][-32:-1])) * 100
                item["crawl"] = {"avg_daily_pct": float(dc.mean()), "sd_daily_pct": float(dc.std()), "ref_close": float(s.bd["c"][-2])}
            out[asset] = item
        self.analysis = out
        self._last_analyze = time.time()

    def _refresh_long(self) -> None:
        """Haftalık/aylık analiz. Ons: COMEX GC=F (vadeli) PAXG'ye ölçeklenir (son 60 günün medyan PAXG/GC oranı; vadeli taşıma
        maliyeti ~%0,2–0,5 düşülür). Kur: TRY=X. Gram = ölçekli ons × kur ÷ 31,1035. Telegram kurallarına BAĞLI DEĞİL (yalnız panel)."""
        gc_d, _ = fetch_yahoo("GC=F", "1d", "10y")
        gc_m = merge_monthly(fetch_yahoo("GC=F", "1mo", "max")[0])
        ut_d, _ = fetch_yahoo("TRY=X", "1d", "10y")
        ut_m = merge_monthly(fetch_yahoo("TRY=X", "1mo", "max")[0])
        if min(len(gc_d["ts"]), len(gc_m["ts"]), len(ut_d["ts"]), len(ut_m["ts"])) < 50:
            raise ValueError("uzun geçmiş eksik geldi")
        ratio = 1.0
        xr = self.raw.get("XAU")
        if xr is not None and len(xr["ts"]):
            tail = {k: v[-60:] for k, v in gc_d.items()}
            px = align_prev(tail["ts"], xr["ts"], xr["c"])
            ok = ~np.isnan(px) & (tail["c"] > 0)
            if ok.sum() >= 10:
                ratio = float(np.median(px[ok] / tail["c"][ok]))
        self.long_basis = ratio
        xau_d, xau_m = scale_bars(gc_d, ratio), scale_bars(gc_m, ratio)
        usd_on_d = align_prev(xau_d["ts"], ut_d["ts"], ut_d["c"])
        okd = ~np.isnan(usd_on_d)
        gram_d = {k: v[okd] for k, v in scale_bars(xau_d, usd_on_d / GRAM_PER_OZ).items()}
        mk_x, mk_u = month_keys(xau_m["ts"]), month_keys(ut_m["ts"])
        u_by_m = dict(zip(mk_u.tolist(), ut_m["c"].tolist()))
        usd_on_m = np.array([u_by_m.get(int(k), np.nan) for k in mk_x])
        okm = ~np.isnan(usd_on_m)
        gram_m = {k: v[okm] for k, v in scale_bars(xau_m, usd_on_m / GRAM_PER_OZ).items()}
        out: Dict[str, Dict[str, Any]] = {}
        for asset, d, m in (("XAU", xau_d, xau_m), ("USDTRY", ut_d, ut_m), ("GRAM", gram_d, gram_m)):
            w = resample_weekly(d)
            crawl = bool(ASSETS[asset].get("crawl"))
            out[asset] = {"tf": {"1hf": tf_snapshot(w, crawl=crawl), "1ay": tf_snapshot(m, crawl=crawl)},
                          "chart": {"1hf": _chart(w, 520), "1ay": _chart(m, 320)},
                          "levels": long_levels(w, m), "weeks": len(w["ts"]), "months": len(m["ts"]),
                          "since_month": time.strftime("%Y-%m", time.gmtime(int(m["ts"][0]) + 12 * H1))}
        self.long_an = out
        self._last_long = time.time()
        self.errors.pop("long", None)

    def _build_snapshot(self) -> Dict[str, Any]:
        tk = self.ticks
        now = time.time()
        closed_now = is_spot_closed(now)
        # Kur: Yahoo kotasyonu taze değilse açık piyasada Binance USDTTRY; kapalı piyasada (hafta sonu) son kapanış kullanılır,
        # stabil koin primi içeren fiyat "dolar/TL" diye gösterilmez.
        usd = self._fresh("usdtry") or (None if closed_now else self._fresh("usdttry"))
        live = {"XAU": self._fresh("paxg"), "USDTRY": usd}
        ut = self.series.get("USDTRY")
        usd_for_gram = usd or (float(ut.b1["c"][-1]) if ut is not None and len(ut.b1["c"]) else None)
        if live["XAU"] and usd_for_gram:
            live["GRAM"] = live["XAU"] * usd_for_gram / GRAM_PER_OZ
        assets: Dict[str, Any] = {}
        for asset, s in self.series.items():
            an = self.analysis.get(asset)
            if not an:
                continue
            cfg = ASSETS[asset]
            c, ts = s.b1["c"], s.b1["ts"]
            price = live.get(asset) or float(c[-1])
            atr_d = an["atr_d"]
            near = nearest_levels(an["levels_all"], price)
            near = {side: [{**x, "major": is_major(x), "dist_pct": (x["price"] / price - 1) * 100,
                            "dist_atr": (x["price"] - price) / atr_d if atr_d else None} for x in near[side]]
                    for side in ("resistance", "support")}

            def chg(hours):
                # referans: (şimdi − N saat) anında KAPANMIŞ son mumun kapanışı (oluşmakta olan mum değil — konsey 2. tur Ö2)
                j = int(np.searchsorted(ts + H1, now - hours * H1, side="right")) - 1
                return (price / c[j] - 1) * 100 if 0 <= j < len(c) and c[j] > 0 else None
            item = {
                "name": cfg["name"], "unit": cfg["unit"], "dec": cfg["dec"], "price": price, "live": bool(live.get(asset)),
                "chg_1h": chg(1), "chg_24h": chg(24), "chg_7d": chg(168), "chg_30d": chg(720),
                "atr_d": atr_d, "atr_d_pct": (atr_d / price * 100) if price else None,
                "buffer": BUF_ATR * atr_d, "levels": near, "range20": an["range20"],
                "st_daily": an["st_daily"], "breaks_enabled": cfg.get("breaks", True),
                "all_levels": sorted([{"price": x["price"], "touches": x["touches"], "src": x["src"], "major": is_major(x)}
                                      for x in an["levels_all"]], key=lambda x: x["price"]),
                "tf": {**an["tf"], **((self.long_an.get(asset) or {}).get("tf") or {})},
                "scenarios": build_scenarios(price, near, atr_d, cfg["dec"], an["range20"], cfg.get("breaks", True)),
                "last_bar_ts": int(ts[-1]),
            }
            la = self.long_an.get(asset)
            if la and la.get("levels"):
                lv_ = la["levels"]
                d_ = lambda x: (x / price - 1) * 100 if price and x else None
                rows = []
                if lv_.get("ath"):
                    rows.append({"key": "ath", "label": "Tüm zamanların zirvesi (aylık)", "price": lv_["ath"]["price"], "ts": lv_["ath"]["ts"]})
                for k, lbl in (("w52", "52 hafta"), ("prev_month", "Geçen ay"), ("prev_week", "Geçen hafta")):
                    if lv_.get(k):
                        rows.append({"key": k + "_h", "label": f"{lbl} tepe", "price": lv_[k]["high"]})
                        rows.append({"key": k + "_l", "label": f"{lbl} dip", "price": lv_[k]["low"]})
                for r_ in rows:
                    r_["dist_pct"] = d_(r_["price"])
                item["long"] = {"rows": rows, "weeks": la["weeks"], "months": la["months"], "since_month": la["since_month"],
                                "basis_ratio": self.long_basis if asset != "USDTRY" else None}
            if an.get("crawl"):
                cr = an["crawl"]
                today = (price / cr["ref_close"] - 1) * 100
                item["crawl"] = {**cr, "today_pct": today,
                                 "z": (today - cr["avg_daily_pct"]) / cr["sd_daily_pct"] if cr["sd_daily_pct"] > 0 else None}
            assets[asset] = item
        snap: Dict[str, Any] = {"ok": bool(assets), "ts": time.time(), "assets": assets,
                                "ticks": {k: v for k, v in tk.items() if not k.endswith("_time")},
                                "tick_age": {k: round(time.time() - v) for k, v in self.tick_ts.items()},
                                "spot_closed": is_spot_closed(time.time()), "usdtry_source": self.usdtry_source,
                                "bars_refreshed": self._last_bars, "started": self.started}
        try:   # gram ayrıştırma: 24s değişimin ons ve kur payı (log toplamı)
            gx, gu = assets["XAU"]["chg_24h"], assets["USDTRY"]["chg_24h"]
            if gx is not None and gu is not None:
                lx, lu = math.log1p(gx / 100), math.log1p(gu / 100)
                g = math.expm1(lx + lu) * 100
                drv = "ons" if abs(lx) >= abs(lu) else "kur"
                snap["decomp"] = {"ons_pct": gx, "kur_pct": gu, "gram_pct": g, "driver": drv,
                                  "text": f"ons %{num_tr(gx, 2, True)} + kur %{num_tr(gu, 2, True)} ≈ gram %{num_tr(g, 2, True)} (sürücü: {drv})"}
        except Exception:
            pass
        paxg, spot, gc = self._fresh("paxg"), self._fresh("spot"), self._fresh("gc")
        if paxg and spot:
            dev = (paxg / spot - 1) * 100
            snap["paxg_spot_pct"] = dev
            snap["paxg_warn"] = abs(dev) > 0.3
        if paxg and gc:
            snap["basis_pct"] = (gc / paxg - 1) * 100
        if self._fresh("usdtry") and self._fresh("usdttry"):
            snap["usdt_premium_pct"] = (self._fresh("usdttry") / self._fresh("usdtry") - 1) * 100
        gm = assets.get("GRAM", {}).get("price")
        if gm and self._fresh("gram_mkt_sell"):
            snap["gram_market"] = {"sell": self._fresh("gram_mkt_sell"), "buy": self._fresh("gram_mkt_buy"), "has_sell": self._fresh("has_sell"),
                                   "vs_theory_pct": (self._fresh("gram_mkt_sell") / gm - 1) * 100}
        macro = {}
        for key, name in (("dxy", "DXY (dolar endeksi)"), ("tnx", "ABD 10Y faiz %"), ("gc", "COMEX altın vadeli (GC=F)")):
            v, p = tk.get(key), tk.get(key + "_prev")
            if v:
                macro[key] = {"name": name, "value": v, "chg_pct": ((v / p - 1) * 100) if p else None,
                              "stale": not bool(self._fresh(key))}
        snap["macro"] = macro
        snap["news"] = self.news
        snap["alerts"] = [{**{k: v for k, v in a.items() if k not in ("src", "atr_d", "ret")}, "kind_tr": KIND_TR[a["kind"]],
                           "asset_name": ASSETS[a["asset"]]["name"], "dec": ASSETS[a["asset"]]["dec"]}
                          for a in reversed(list(self.alerts)[-80:])]
        snap["params"] = {"buf_atr": BUF_ATR, "confirm_bars": CONFIRM_BARS, "range_days": RANGE_DAYS, "shock_z": SHOCK_Z,
                          "daily_cap": DAILY_CAP, "night_tr": list(NIGHT_TR),
                          "cooldown_h": {**{k: v // H1 for k, v in COOLDOWN.items()}, "BREAK": BREAK_COOLDOWN_H}}
        snap["errors"] = dict(self.errors)
        snap["sent_count"], snap["failed_count"] = self.sent_count, self.failed_count
        return clean_json(snap)

    # ---------------------------------------------------------------- döngü
    def _bars_due(self, now: float) -> bool:
        if now < self._next_bars_at:
            return False
        if not self.series or now - self._last_bars >= self.BARS_S:
            return True
        return int(now // H1) > int(self._last_bars // H1) and now % H1 >= 60   # saat başı mum kapanışı

    def run_once(self, force_bars: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        self._fetch_ticks(with_slow=(now - self._last_yahoo >= self.YAHOO_TICK_S and now >= self._yahoo_backoff_until))
        fired: List[Dict[str, Any]] = []
        if force_bars or self._bars_due(now):
            first = not self.series
            try:
                self._refresh_raw()
                self._last_bars = now
                self._fail_n = 0
                self._next_bars_at = 0.0
                self.errors.pop("bars", None)
                sig = tuple((k, int(v["ts"][-1]) if len(v["ts"]) else 0) for k, v in sorted(self.raw.items()) if k != "USDTTRY")
                if first or sig != self._sig or now - self._last_analyze >= self.ANALYZE_S:
                    self._sig = sig
                    self._rebuild_series()
                    fired = self._process_new_bars(first)
                    self._analyze()
            except Exception as e:
                self._fail_n += 1
                backoff = min(900, 60 * 2 ** (self._fail_n - 1))      # 60 -> 120 -> ... -> 900 sn
                self._next_bars_at = now + backoff
                self.errors["bars"] = f"{e} (yeniden deneme {backoff} sn sonra)"
                logger.warning(f"[ALTIN] mum verisi alınamadı: {e}")
        if now - self._last_long >= LONG_REFRESH_S and "XAU" in self.raw and now >= self._yahoo_backoff_until:
            try:
                self._refresh_long()
            except Exception as e:
                self._last_long = now - LONG_REFRESH_S + 600           # hata: 10 dk sonra yeniden dene
                self.errors["long"] = f"haftalık/aylık veri: {str(e)[:120]}"
                logger.warning(f"[ALTIN] uzun vade verisi alınamadı: {e}")
        if now - self._last_news >= self.NEWS_S:
            self._last_news = now
            try:
                self.news = fetch_news()
                self.errors.pop("news", None)
            except Exception as e:
                self.errors["news"] = str(e)[:160]
        if self.series and self.analysis:
            snap = self._build_snapshot()
        else:
            snap = {**self.snapshot, "ok": False, "errors": dict(self.errors), "ts": time.time()}
        with self._lock:
            self.snapshot = snap
        if fired:
            quiet = is_quiet_hour(max(e["t"] for e in fired)) and not any(KIND_FAMILY[e["kind"]] == "SHOCK" for e in fired)
            ok = self._dispatch(format_alert(fired, self.snapshot), quiet)
            for e in fired:
                e["sent"] = ok
                if not ok:
                    e["route"], e["reason"] = "gönderilemedi", "Telegram hatası"
            if self.series and self.analysis:     # gönderim sonucu (sent/route) panele hemen yansısın
                snap = self._build_snapshot()
                with self._lock:
                    self.snapshot = snap
        return fired

    def _dispatch(self, msg: str, quiet: bool = False) -> bool:
        lines = msg.split("\n")
        head = (lines[2] if len(lines) > 2 else msg).replace("<b>", "").replace("</b>", "")[:140]
        for attempt in range(2):
            try:
                if self._send is not None:
                    res = self._send(msg)
                else:
                    from services.engine.telegram_notifier import send_telegram_alert
                    res = send_telegram_alert(msg, disable_notification=quiet)
                if res is not False:
                    self.sent_count += 1
                    self.errors.pop("telegram", None)
                    logger.info(f"🟡 [ALTIN] Telegram bildirimi{' (sessiz)' if quiet else ''}: {head}")
                    return True
            except Exception as e:
                self.errors["telegram"] = str(e)[:160]
            if attempt == 0:
                time.sleep(3)
        self.failed_count += 1
        self.errors["telegram"] = self.errors.get("telegram") or "gönderilemedi (Telegram yanıtı başarısız)"
        logger.warning(f"[ALTIN] Telegram bildirimi GÖNDERİLEMEDİ: {head}")
        return False

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return self.snapshot

    def ticker(self) -> Dict[str, Any]:
        """Ana panel üst şeridi: yalnız fiyat, 24s değişim ve son 24 saatteki son Telegram bildirimi (hafif)."""
        s = self.get()
        if not s.get("ok"):
            return {"ok": False, "status": s.get("status") or "veri bekleniyor…"}
        last = next((a for a in reversed(list(self.alerts)) if a.get("sent") and time.time() - a["t"] < D1), None)
        return clean_json({"ok": True, "ts": s.get("ts"), "spot_closed": s.get("spot_closed"),
                           "assets": {k: {"price": v.get("price"), "chg_24h": v.get("chg_24h")} for k, v in (s.get("assets") or {}).items()},
                           "last_alert": f"{fmt_tr(last['t'])} {ASSETS[last['asset']]['short']} {KIND_TR[last['kind']]}" if last else None})

    def chart(self, asset: str, tf: str) -> Dict[str, Any]:
        """Grafik verisi ayrı uç noktada (durum yanıtı hafif kalsın). Seviyeler + tetik eşikleri ile birlikte."""
        a = (self.get().get("assets") or {}).get(asset) or {}
        if tf in ("1hf", "1ay"):                       # haftalık / aylık: uzun vade seviyeleri çizilir (kısa vade kümeleri değil)
            la = self.long_an.get(asset)
            if not la:
                return {"ok": False, "status": "haftalık/aylık veri yükleniyor"}
            lv = [{"price": r["price"], "touches": 0, "src": [r["label"]], "major": r["key"] in ("ath", "w52_h", "w52_l"), "label": r["label"]}
                  for r in ((a.get("long") or {}).get("rows") or [])]
            return clean_json({"ok": True, "asset": asset, "tf": tf, "bars": la["chart"][tf], "levels": lv, "long": True,
                               "up_trigger": None, "down_trigger": None, "markers": []})
        an = self.analysis.get(asset)
        if not an or tf not in an["chart"]:
            return {"ok": False}
        alerts = list(self.alerts)
        return clean_json({"ok": True, "asset": asset, "tf": tf, "bars": an["chart"][tf], "levels": a.get("all_levels") or [],
                           "up_trigger": (a.get("scenarios") or {}).get("up_trigger"),
                           "down_trigger": (a.get("scenarios") or {}).get("down_trigger"),
                           "markers": [{"time": int(e["t"]) - H1, "kind": e["kind"], "route": e.get("route"), "tier": e.get("tier", 1)}
                                       for e in alerts if e["asset"] == asset]})

    async def run_loop(self) -> None:
        await asyncio.sleep(15)
        while True:
            try:
                await asyncio.to_thread(self.run_once)
            except Exception as e:
                logger.warning(f"[ALTIN] döngü hatası: {e}")
            await asyncio.sleep(self.TICK_S)


gold_watch = GoldWatch()
