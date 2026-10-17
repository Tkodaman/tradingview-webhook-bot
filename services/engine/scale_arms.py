"""
ÖLÇEK & GİRİŞ KOLLARI — "brüt kayıp" sorusunun sınaması (17 Eki 2026, onay kutusu: brut_loss_review)
==================================================================================================
Bulgu: gölge arena son 100 işlemde BRÜT de negatif (t=-7.5); MAE/MFE'de işlemlerin %64.5'i hedefin çeyreğine bile varmıyor.
Kök neden adayı: arena seçimi en çok 2 saat izliyor (MAX_TRACK_SECONDS) ama hedef/stop %7/%3.5 gibi GÜNLÜK ölçekte. Varlık 2 saatte
tipik olarak günlük aralığının ~%30'u kadar oynar: hedef ufka göre ulaşılamaz, sonuç 'zaman aşımı + maliyet'.

Ne yapar: arenanın KAPANMIŞ her kripto seçimini Binance 5 dk mumlarıyla (gerçek fiyat yolu) YENİDEN OYNATIR ve aynı girişe farklı
kollar uygular — ufuk (2/6/24 sa), ufka ölçekli hedef/stop (ADR katı), geri çekilmede giriş (limit fiyat; dolmazsa işlem yok) ve
giriş süzgeçleri (kovalama yok, BTC yönü, rejim). Özellikler YALNIZ girişten önceki mumlardan hesaplanır (geleceğe bakış yok).
Aynı barda hem hedef hem stop = stop (muhafazakâr). Maliyet: piyasa profilindeki gidiş-dönüş (kripto %0.40, varsayım).

Hüküm kuralı (profit_insights ile aynı): n>=30 ve |t|>=2. Kollar çok (çoklu karşılaştırma): geriye dönük (iç örnek) kazanan
YALNIZ aday sayılır; FORWARD_FROM sonrası açılan seçimlerde (dış örnek) ve iki BTC rejiminde de pozitifse kâğıda bağlama önerilir
(Ar-Ge kabul kuralı). Bu modül hiçbir emir/ayar değiştirmez; sonuç data/scale_arms.json'a yazılır, panel ve Co-Pilot okur.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence

from services.engine import trial_bar as _tb
from services.engine.behavior_atlas import adr_at, range_levels

BASE = "https://data-api.binance.vision/api/v3/klines"
PATH = os.path.join(os.getcwd(), "data", "scale_arms.json")
SINCE2 = 1792270800                 # 17 Eki 2026 21:00 UTC: 2. kuşak kolların dış örnek başlangıcı
FORWARD_FROM = 1792263600            # 17 Eki 2026 19:00 UTC: bu andan sonra açılan seçimler dış örnek (kollar bu saatten önce donduruldu)
COST = 0.40
EVIDENCE_N, T_SIG = 30, 2.0
REFRESH_S = 6 * 3600.0
KEEP = 5000
MAX_NEW_PER_RUN = 700

Bar = Sequence[float]                 # (t_ms, o, h, l, c)

# Kollar DONDURULDU (FORWARD_FROM). Değiştirmek dış örneği sıfırlar: yeni kol eklenirse yeni FORWARD_FROM ile eklenmeli.
#   lv: "pick" = seçimin kendi TP0/SL0'ı ; "atlas" = davranış atlası menzili (0.6xADR stop, 1.2xADR hedef) ; (tp_k, sl_k) = ADR katı
#   dip: girişten sonra 'wait' saat içinde fiyat giriş x (1 - dip x ADR) seviyesine inerse orada alınır; inmezse işlem YOK (n'e girmez)
ARMS: List[Dict[str, Any]] = [
    {"id": "A0", "label": "Mevcut: seçimin TP/SL'si, 2 sa ufuk", "lv": "pick", "h": 2},
    {"id": "H6", "label": "Mevcut TP/SL, 6 sa ufuk", "lv": "pick", "h": 6},
    {"id": "H24", "label": "Mevcut TP/SL, 24 sa ufuk", "lv": "pick", "h": 24},
    {"id": "S2", "label": "Ufka ölçekli 2 sa (TP=SL=0,35×ADR)", "lv": (0.35, 0.35), "h": 2},
    {"id": "S6", "label": "Ufka ölçekli 6 sa (TP 0,6 / SL 0,45×ADR)", "lv": (0.6, 0.45), "h": 6},
    {"id": "S6R2", "label": "6 sa, R=2 (TP 0,6 / SL 0,3×ADR)", "lv": (0.6, 0.3), "h": 6},
    {"id": "ATL24", "label": "Atlas menzili, 24 sa", "lv": "atlas", "h": 24},
    {"id": "DIP6", "label": "Geri çekilmede gir (−0,15×ADR, ≤6 sa) + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "dip": 0.15, "wait": 6},
    {"id": "DIP24", "label": "Geri çekilmede gir (−0,15×ADR, ≤6 sa) + atlas 24 sa", "lv": "atlas", "h": 24, "dip": 0.15, "wait": 6},
    {"id": "NC6", "label": "Kovalama yok (son 1 sa getiri ≤ 0) + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "flt": "no_chase"},
    {"id": "PB6", "label": "24 sa'te düşmüş varlık + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "flt": "pullback24"},
    {"id": "BTC6", "label": "BTC son 4 sa yukarı + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "flt": "btc_up4h"},
    {"id": "RG6", "label": "BTC 7 g yukarı rejim + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "flt": "regime_up"},
    # 17 Eki ilk koşu (13 saatlik örnek, 167 seçim): DIP6 YUKARI dilimi n=37 +%1.59 t=5.4, AŞAĞI n=51 -%1.66 -> tek dalga, dış örnekte sınanır
    {"id": "DIPRG6", "label": "Geri çekilmede gir + BTC 7 g yukarı rejim + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "dip": 0.15, "wait": 6,
     "flt": "regime_up"},
    # 2. kuşak (admin isteği 17 Eki: 'yerel tepeden alma', 'aşağı rejimde azalt', hedef ≥%4 yol). Dış örnek SINCE2'den başlar;
    # 1. kuşağın dış örneği (FORWARD_FROM) bozulmaz. 'not_top' = 24 sa zirvesinin en az %1 altında VE son 1 sa getirisi ≤ %1.
    {"id": "NT6", "label": "Yerel tepe değil + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "flt": "not_top", "since": SINCE2},
    {"id": "NTRG6", "label": "Yerel tepe değil + BTC yukarı rejim + 6 sa ölçek", "lv": (0.6, 0.45), "h": 6, "flt": "not_top+regime_up", "since": SINCE2},
    {"id": "R4", "label": "Hedef %4 / stop %2, 24 sa", "lv": ("fix", 4.0, 2.0), "h": 24, "since": SINCE2},
    {"id": "R4NT", "label": "Hedef %4 / stop %2 + yerel tepe değil", "lv": ("fix", 4.0, 2.0), "h": 24, "flt": "not_top", "since": SINCE2},
    {"id": "R4NTRG", "label": "Hedef %4 / stop %2 + yerel tepe değil + BTC yukarı", "lv": ("fix", 4.0, 2.0), "h": 24, "flt": "not_top+regime_up",
     "since": SINCE2},
    {"id": "R4DIPRG", "label": "Hedef %4 / stop %2 + geri çekilmede gir + BTC yukarı", "lv": ("fix", 4.0, 2.0), "h": 24, "dip": 0.15, "wait": 6,
     "flt": "regime_up", "since": SINCE2},
]
ARM_IDS = [a["id"] for a in ARMS]
ARMS_VERSION = len(ARMS)
MAX_SPAN_H = max(a["h"] + a.get("wait", 0) for a in ARMS)


# ── saf hesaplar ──────────────────────────────────────────────────────────────────────────────────
def t_stat(xs: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return round(m / (sd / math.sqrt(n)), 2) if sd > 0 else None


def features(h1: Sequence[Bar], btc_h1: Sequence[Bar], entry_ms: int) -> Dict[str, Optional[float]]:
    """Girişten ÖNCE kapanmış 1 sa mumlardan: ADR14, son 1 sa/24 sa getiri, BTC 4 sa getiri, BTC 7 g rejimi."""
    past = [b for b in h1 if b[0] + 3600_000 <= entry_ms]
    bpast = [b for b in btc_h1 if b[0] + 3600_000 <= entry_ms]
    f: Dict[str, Optional[float]] = {"adr": None, "ret1h": None, "ret24h": None, "btc4h": None, "regime": None, "off_hi24": None}
    if len(past) >= 24 * 7:
        f["adr"] = adr_at(past, len(past) - 1)
    if len(past) >= 2:
        f["ret1h"] = (past[-1][4] / past[-2][4] - 1) * 100.0
    if len(past) >= 25:
        f["ret24h"] = (past[-1][4] / past[-25][4] - 1) * 100.0
        f["off_hi24"] = (max(b[2] for b in past[-24:]) / past[-1][4] - 1) * 100.0
    if len(bpast) >= 5:
        f["btc4h"] = (bpast[-1][4] / bpast[-5][4] - 1) * 100.0
    if len(bpast) >= 169:
        f["regime"] = "YUKARI" if bpast[-1][4] > bpast[-169][4] else "AŞAĞI"
    return f


def levels(arm: Dict[str, Any], pick: Dict[str, Any], feat: Dict[str, Any]) -> Optional[Dict[str, float]]:
    lv = arm["lv"]
    if isinstance(lv, tuple) and lv[0] == "fix":
        return {"tp": float(lv[1]), "sl": float(lv[2])}
    if lv == "pick":
        try:
            tp, sl = float(pick.get("tp0") or pick["tp_pct"]), float(pick.get("sl0") or pick["sl_pct"])
        except (KeyError, TypeError, ValueError):
            return None
        return {"tp": tp, "sl": sl} if tp > 0 and sl > 0 else None
    adr = feat.get("adr")
    if not adr:
        return None
    if lv == "atlas":
        r = range_levels(adr)
        return {"tp": r["tp_pct"], "sl": r["sl_pct"]} if r else None
    tp_k, sl_k = lv
    return {"tp": round(tp_k * adr, 3), "sl": round(sl_k * adr, 3)}


def passes(flt: Optional[str], feat: Dict[str, Any]) -> Optional[bool]:
    """None = süzgeç ölçülemedi (işlem sayılmaz)."""
    if not flt:
        return True
    if "+" in flt:
        parts = [passes(x, feat) for x in flt.split("+")]
        return None if None in parts else all(parts)
    if flt == "not_top":
        if feat.get("off_hi24") is None or feat.get("ret1h") is None:
            return None
        return feat["off_hi24"] >= 1.0 and feat["ret1h"] <= 1.0
    if flt == "no_chase":
        return None if feat.get("ret1h") is None else feat["ret1h"] <= 0.0
    if flt == "pullback24":
        return None if feat.get("ret24h") is None else feat["ret24h"] < 0.0
    if flt == "btc_up4h":
        return None if feat.get("btc4h") is None else feat["btc4h"] > 0.0
    if flt == "regime_up":
        return None if feat.get("regime") is None else feat["regime"] == "YUKARI"
    return None


def replay(m5: Sequence[Bar], entry_ms: int, entry_px: float, tp: float, sl: float, h: float,
           dip_pct: Optional[float] = None, wait_h: float = 0.0, cost: float = COST) -> Optional[Dict[str, Any]]:
    """5 dk yol üzerinde tek kol. Dönen: {outcome TP|SL|TO|SKIP, gross, net} ya da None (yol eksik: ufuk dolmamış/veri yok)."""
    fut = [b for b in m5 if b[0] >= entry_ms]
    if not fut or entry_px <= 0:
        return None
    i0, e = 0, float(entry_px)
    if dip_pct:
        lim = e * (1 - dip_pct / 100.0)
        nwait = int(round(wait_h * 12))
        if len(fut) < nwait:
            return None
        hit = next((k for k in range(nwait) if fut[k][3] <= lim), None)
        if hit is None:
            return {"outcome": "SKIP"}
        i0, e = hit + 1, lim                       # dolduğu barın kalanı bilinmez: yol bir sonraki bardan
    nh = int(round(h * 12))
    path = fut[i0:i0 + nh]
    if len(path) < nh:
        return None
    up, dn = e * (1 + tp / 100.0), e * (1 - sl / 100.0)
    for b in path:
        if b[3] <= dn:
            g = -sl
            return {"outcome": "SL", "gross": round(g, 4), "net": round(g - cost, 4)}
        if b[2] >= up:
            g = tp
            return {"outcome": "TP", "gross": round(g, 4), "net": round(g - cost, 4)}
    g = (path[-1][4] / e - 1) * 100.0
    return {"outcome": "TO", "gross": round(g, 4), "net": round(g - cost, 4)}


def evaluate_pick(pick: Dict[str, Any], h1: Sequence[Bar], m5: Sequence[Bar], btc_h1: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """Bir seçimin tüm kollardaki sonucu (saklanır; bir kez hesaplanır)."""
    try:
        entry_ms, e = int(float(pick["opened_ts"]) * 1000), float(pick["entry"])
    except (KeyError, TypeError, ValueError):
        return None
    feat = features(h1, btc_h1, entry_ms)
    arms: Dict[str, Any] = {}
    for a in ARMS:
        ok = passes(a.get("flt"), feat)
        if ok is None:
            continue
        if not ok:
            arms[a["id"]] = {"outcome": "FILTERED"}
            continue
        lv = levels(a, pick, feat)
        if not lv:
            continue
        dip = (a["dip"] * feat["adr"]) if a.get("dip") and feat.get("adr") else None
        if a.get("dip") and not dip:
            continue
        r = replay(m5, entry_ms, e, lv["tp"], lv["sl"], a["h"], dip, a.get("wait", 0.0))
        if r is not None:
            arms[a["id"]] = dict(r, tp=lv["tp"], sl=lv["sl"])
    if not arms:
        return None
    return {"id": pick.get("id"), "v": ARMS_VERSION, "symbol": pick.get("symbol"), "opened_ts": pick.get("opened_ts"), "regime": feat.get("regime"),
            "adr": None if feat.get("adr") is None else round(feat["adr"], 3), "kind": _kind(pick),
            "actual_net": pick.get("net_pct"), "arms": arms}


def _kind(p: Dict[str, Any]) -> str:
    for k in ("thin", "surge_slot", "probe", "explore", "fill", "late"):
        if p.get(k):
            return k
    return "elite"


def _stats(nets: List[float]) -> Dict[str, Any]:
    n = len(nets)
    if not n:
        return {"n": 0}
    t = t_stat(nets)
    m = sum(nets) / n
    return {"n": n, "net_mean": round(m, 3), "t": t, "win_pct": round(100.0 * sum(1 for x in nets if x > 0) / n, 1),
            "verdict": verdict(n, t, m)}


def verdict(n: int, t: Optional[float], mean: float) -> str:
    if n < EVIDENCE_N or t is None:
        return "kanıt yok"
    if t >= T_SIG:
        return "POZİTİF"
    if t <= -T_SIG:
        return "NEGATİF"
    return "belirsiz"


def aggregate(results: Sequence[Dict[str, Any]], forward_from: float = FORWARD_FROM) -> Dict[str, Any]:
    """Kol başına iç örnek (geriye dönük) + dış örnek (FORWARD_FROM sonrası) + rejim dilimleri + A0'a göre eşli fark."""
    out_arms = []
    for a in ARMS:
        aid = a["id"]
        rows = [(r, r["arms"][aid]) for r in results if aid in (r.get("arms") or {})]
        traded = [(r, x) for r, x in rows if x.get("outcome") in ("TP", "SL", "TO")]
        def nets(sel):
            return [x["net"] for r, x in sel]
        ff = float(a.get("since") or forward_from)
        ins = [(r, x) for r, x in traded if float(r.get("opened_ts") or 0) < ff]
        fwd = [(r, x) for r, x in traded if float(r.get("opened_ts") or 0) >= ff]
        by_rg = {rg: _stats(nets([(r, x) for r, x in traded if r.get("regime") == rg])) for rg in ("YUKARI", "AŞAĞI")}
        pair = [x["net"] - r["arms"]["A0"]["net"] for r, x in traded
                if r["arms"].get("A0", {}).get("outcome") in ("TP", "SL", "TO")]
        oc = {k: sum(1 for _, x in traded if x["outcome"] == k) for k in ("TP", "SL", "TO")}
        n_all = max(1, len(traded))
        gross = [x["gross"] for _, x in traded]
        out_arms.append({
            "id": aid, "label": a["label"], "h": a["h"], "since": a.get("since") or forward_from,
            "all": _stats(nets(traded)), "in_sample": _stats(nets(ins)), "forward": _stats(nets(fwd)), "by_regime": by_rg,
            "gross_mean": round(sum(gross) / len(gross), 3) if gross else None,
            "outcomes_pct": {k: round(100.0 * v / n_all, 1) for k, v in oc.items()},
            "skipped": sum(1 for _, x in rows if x.get("outcome") in ("SKIP", "FILTERED")),
            "vs_A0": None if aid == "A0" else {"n": len(pair), "diff_mean": round(sum(pair) / len(pair), 3) if pair else None,
                                                "t": t_stat(pair)},
            "days": _days(traded), "forward_days": _days(fwd),
            "candidate": _candidate(nets(ins), nets(fwd), by_rg, _days(fwd), regime_only="regime_up" in str(a.get("flt") or "")),
            "bar": _tb.bar(_stats(nets(fwd)).get("t"), len(ARMS)),
        })
    act = [float(r["actual_net"]) for r in results if r.get("actual_net") is not None]
    return {"n_picks": len(results), "forward_from": forward_from, "cost": COST, "rule": f"hüküm n>={EVIDENCE_N} ve |t|>={T_SIG:g}; "
            "kazanan kol dış örnekte ve iki rejimde de pozitif olmadan kâğıda bağlanmaz; "
            f"KABUL ayrıca deneme barajı ister ({len(ARMS)} kol: dış örnek t>={_tb.required_t(len(ARMS)):.2f})",
            "actual_arena": _stats(act), "arms": out_arms}


MIN_DAYS = 3                          # aynı saatteki seçimler birbirine bağlı: tek piyasa dalgası 'kanıt' sayılmaz


def _days(sel: Sequence[Any]) -> int:
    return len({int(float(r.get("opened_ts") or 0) // 86400) for r, _ in sel})


def _candidate(ins: List[float], fwd: List[float], by_rg: Dict[str, Dict[str, Any]], fwd_days: int, regime_only: bool = False) -> str:
    """KABUL kuralı (Ar-Ge): dış örnek (FORWARD_FROM sonrası) POZİTİF, en az MIN_DAYS farklı gün ve — rejim süzgeçli kol değilse —
    iki BTC rejiminde de n>=30 ve ortalama>0 -> 'KABUL (kâğıda bağla)'. İç ya da dış örnek POZİTİF ama koşul eksik -> 'aday'.
    Deneme barajı (trial_bar): kazanan len(ARMS) kol arasından seçildiği için dış örnek t'si tek-test 2.0'ı değil barajı geçmeli;
    geçemeyen 'aday' kalır (KABUL, gerçek TR kanıt kapısını besler: şansla öne çıkmış kol para açmamalı)."""
    si, sf = _stats(ins), _stats(fwd)
    both = regime_only or all((by_rg.get(rg) or {}).get("n", 0) >= EVIDENCE_N and (by_rg.get(rg) or {}).get("net_mean", -1) > 0
                              for rg in ("YUKARI", "AŞAĞI"))
    if sf.get("verdict") == "POZİTİF" and fwd_days >= MIN_DAYS and both:
        b = _tb.bar(sf.get("t"), len(ARMS))
        return "KABUL (kâğıda bağla)" if b["clears"] else f"aday (deneme barajı altında: {b['note']})"
    if "POZİTİF" in (si.get("verdict"), sf.get("verdict")):
        return "aday (dış örnek bekliyor)"
    if "NEGATİF" in (si.get("verdict"), sf.get("verdict")):
        return "ELENDİ (negatif)"
    return "-"


def best_arm(rep: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """n>=30 olan kollar içinde net ortalaması en yüksek (yalnız bilgi; hüküm 'candidate' alanında)."""
    arms = [a for a in rep.get("arms") or [] if (a.get("all") or {}).get("n", 0) >= EVIDENCE_N]
    return max(arms, key=lambda a: a["all"]["net_mean"]) if arms else None


# ── IO (canlı) ────────────────────────────────────────────────────────────────────────────────────
def _fetch(symbol: str, interval: str, start_ms: int, limit: int) -> List[List[float]]:
    url = f"{BASE}?symbol={symbol}&interval={interval}&limit={limit}&startTime={start_ms}"
    with urllib.request.urlopen(url, timeout=20) as r:
        part = json.loads(r.read())
    return [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in part]


def _usdt(symbol: str) -> str:
    s = str(symbol).upper().replace("BINANCE:", "")
    if s.endswith("_TRY"):
        return s[:-4] + "USDT"
    if s.endswith("TRY"):
        return s[:-3] + "USDT"
    return s


class ScaleArms:
    def __init__(self, path: Optional[str] = None, fetch: Optional[Callable[..., List[List[float]]]] = None):
        self.path = path or PATH
        self._fetch = fetch or _fetch
        self._lock = threading.Lock()
        self._busy = False
        self.data: Dict[str, Any] = {"ts": 0.0, "results": [], "report": None}
        self._mtime = 0.0
        try:
            with open(self.path, encoding="utf-8") as fh:
                self.data = json.load(fh)
            self._mtime = os.path.getmtime(self.path)
        except Exception:
            pass

    def _range(self, symbol: str, interval: str, start_ms: int, end_ms: int, step_ms: int) -> List[List[float]]:
        out: List[List[float]] = []
        s = start_ms
        while s < end_ms:
            part = self._fetch(symbol, interval, s, 1000)
            if not part:
                break
            out += part
            s = int(part[-1][0]) + step_ms
            if len(part) < 1000:
                break
        return out

    def run(self, closed: Sequence[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
        """Yeni kapanmış (ve en uzun kol ufku dolmuş) kripto seçimlerini yeniden oynatır, raporu yeniden kurar."""
        now = now or time.time()
        done = {r.get("id") for r in self.data.get("results") or [] if r.get("v") == ARMS_VERSION}   # kol eklenince eskiler yeniden oynatılır
        todo = [p for p in closed if p.get("group") == "CRYPTO" and p.get("id") not in done and p.get("entry")
                and p.get("opened_ts") and now - float(p["opened_ts"]) > MAX_SPAN_H * 3600 + 900][-MAX_NEW_PER_RUN:]
        new: List[Dict[str, Any]] = []
        if todo:
            t0 = int(min(float(p["opened_ts"]) for p in todo) * 1000) - 9 * 86400_000
            t1 = int(max(float(p["opened_ts"]) for p in todo) * 1000)
            btc = self._range("BTCUSDT", "1h", t0, t1, 3600_000)
            for p in todo:
                sym = _usdt(p["symbol"])
                e_ms = int(float(p["opened_ts"]) * 1000)
                try:
                    h1 = self._fetch(sym, "1h", e_ms - 15 * 86400_000, 400)
                    m5 = self._fetch(sym, "5m", e_ms - 300_000, int(MAX_SPAN_H * 12) + 30)
                except Exception:
                    continue
                r = evaluate_pick(p, h1, m5, btc)
                if r:
                    new.append(r)
                time.sleep(0.08)
        with self._lock:
            new_ids = {r.get("id") for r in new}
            res = ([r for r in self.data.get("results") or [] if r.get("id") not in new_ids] + new)[-KEEP:]
            res.sort(key=lambda r: float(r.get("opened_ts") or 0))
            rep = aggregate(res)
            rep["ts"] = now
            self.data = {"ts": now, "results": res, "report": rep}
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
            self._mtime = os.path.getmtime(self.path)
        return rep

    def maybe_refresh(self) -> bool:
        """6 saatte bir arka planda (panel/düşünce akışı yolunu bekletmez). Testte (FEED_HEALTH_NO_THREAD=1) çalışmaz."""
        if os.getenv("FEED_HEALTH_NO_THREAD") == "1" or os.getenv("SCALE_ARMS_NO_THREAD") == "1":
            return False
        with self._lock:
            if self._busy or time.time() - float(self.data.get("ts") or 0) < REFRESH_S:
                return False
            self._busy = True

        def _go():
            try:
                from services.engine.darwin_arena_rotation import darwin_arena_rotation as _arena
                self.run(list(_arena.closed_picks))
            except Exception:
                pass
            finally:
                with self._lock:
                    self._busy = False
        threading.Thread(target=_go, daemon=True, name="ScaleArms").start()
        return True

    def report(self) -> Optional[Dict[str, Any]]:
        """Dosya başka süreçte (elle yeniden kurulum) güncellendiyse yeniden okunur."""
        try:
            mt = os.path.getmtime(self.path)
            if mt > self._mtime + 1:
                with open(self.path, encoding="utf-8") as fh:
                    d = json.load(fh)
                with self._lock:
                    self.data, self._mtime = d, mt
        except Exception:
            pass
        with self._lock:
            return self.data.get("report")


scale_arms = ScaleArms()


def context_text(rep: Optional[Dict[str, Any]]) -> str:
    """Co-Pilot bağlamı: kısa, sayılarla."""
    if not rep or not rep.get("arms"):
        return "Ölçek/giriş kolları: henüz rapor yok."
    lines = [f"Ölçek/giriş kolları ({rep['n_picks']} arena seçimi 5 dk mumla yeniden oynatıldı; maliyet %{rep['cost']:g}; {rep['rule']}):"]
    for a in rep["arms"]:
        s = a["all"]
        if not s.get("n"):
            continue
        fw = a["forward"]
        lines.append(f"- {a['id']} {a['label']}: n={s['n']} net ort %{s['net_mean']:+.2f} t={s['t']} ({s['verdict']}); "
                     f"dış örnek n={fw.get('n', 0)}; hüküm: {a['candidate']}")
    return "\n".join(lines)
