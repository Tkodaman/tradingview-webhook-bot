"""
DAVRANIŞ ATLASI + OLASILIK ALANI — Darwin SS'nin varlık davranış birimi (17 Eki 2026)
=====================================================================================
Soru: "Bu varlık (ve türü) bu piyasa rejiminde nasıl davranır; daha önemlisi NEYİ YAPMAZ?"

1) ATLAS (geçmiş birikimi, günde bir yenilenir): Binance 1 sa mumlarından her varlık için
   * menzil: ADR14 (son 14 günün ortalama gün içi aralığı %), 6 sa MAE (en derin düşüş) ve 24 sa MFE (en yüksek çıkış) yüzdelikleri
   * hücreler: varlık x rejim ve TÜR (asset_intelligence arketipi) x rejim için 'menzil TP'si mi önce, menzil SL'si mi önce, yoksa
     24 sa içinde hiçbiri mi' sayımları (6 saatte bir örnek; her örnekte o ANKİ geriye dönük ADR ile; geleceğe bakış yok).
   Rejim: BTC'nin 7 günlük getirisi > 0 -> YUKARI, aksi AŞAĞI (konseyin dış örnek sınamasıyla aynı tanım).

2) MENZİL STOPU (gerçek pozisyon): SL/TP sabit yüzde ya da kısa ATR değil, varlığın KENDİ dönemsel aralığından:
   SL = clamp(max(0.6 x ADR14, 6 sa MAE p80), %1.6, %6) ; TP = clamp(max(1.2 x ADR14, 1.5 x SL), -, %12).
   Gerekçe (17 Eki geri testi): %1.3'lük stop 3 sa gürültüsünün içindeydi (MAE p25 -%1.59).

3) OLASILIK ALANI ("kuantum" benzetmesi; gerçek kuantum hesabı DEĞİL, Bayesçi olasılık):
   * Süperpozisyon: aday tek bir 'al/alma' tahminine indirgenmez; üç sonucun (TP önce / SL önce / zaman aşımı) tüm dağılımı tutulur.
   * Ön bilgi (prior): TÜR x rejim hücresi; varlık hücresi ona doğru büzülür (az veride tür davranışı baskın, çok veride varlığın kendisi).
   * 'Yapmadığı': P(TP önce) olasılığının BAŞABAŞIN altında olduğuna >= %90 güven ve n >= 30 -> 'çöker' (aday elenir: bu varlık bu
     rejimde bunu yapmıyor). Gözlem (tetik) olasılığı yükseltmez; yalnız güçlü olumsuz kanıt eler. Kesinlik iddiası yoktur.
   Zorlama: yalnız ileriye-yürüyen sınamada elenenlerin geçenlerden anlamlı kötü olduğu rejimde (VETO_REGIMES; bkz. aşağı).
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

BASE = "https://data-api.binance.vision/api/v3/klines"
ATLAS_DAYS = 90
REFRESH_S = 24 * 3600.0
H_OUTCOME = 24                # sonuç ufku (1 sa bar)
SAMPLE_EVERY = 6              # 6 saatte bir örnek (bağımlılık)
SL_ADR_K, TP_ADR_K = 0.6, 1.2
SL_MIN, SL_MAX, TP_MAX = 1.6, 6.0, 12.0
COST = 0.4
VETO_CONF, VETO_MIN_N = 0.90, 30
PRIOR_STRENGTH = 20.0         # tür hücresinin varlık hücresine ön bilgi ağırlığı (sözde örnek)
VETO_ENFORCE = False          # tüm rejimlerde zorlama KAPALI (iki-rejim kabul kuralı geçmedi)
# İleriye-yürüyen sınama (tools/atlas_walkforward.py, 17 Eki: 58 çift x 180 gün, atlas her 15 günlük pencerede yalnız geçmişle):
#   AŞAĞI : ÇÖKTÜ n=3862 net -%1.21 (t -3.5) | GEÇTİ n=3778 net -%0.67  -> veto kötüleri AYIRIYOR (savunma kanıtı)
#   YUKARI: ÇÖKTÜ n=86   net -%0.06          | GEÇTİ n=1630 net -%0.21  -> AYIRMIYOR (az ve ters) -> gözlem
# Kalibrasyon: sıralama doğru yönde (%12 -> %22-24) ama iyimser. Bu bir KÂR kuralı değil: geçenler de ortalamada negatif.
VETO_REGIMES = {"AŞAĞI"}      # zorlama yalnız kanıtlı rejimde (savunma: 'defansa anında')


def enforced(f: Optional[Dict[str, Any]]) -> bool:
    """Bu olasılık alanı hükmü podyumdan elemeli mi? (veto + zorlama açık rejim)"""
    return bool(f and f.get("veto") and (VETO_ENFORCE or f.get("regime") in VETO_REGIMES))

Bar = Sequence[float]         # (t_ms, o, h, l, c)


# ── saf hesaplar ──────────────────────────────────────────────────────────────────────────────────
def _q(vals: List[float], p: float) -> Optional[float]:
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, int(p * (len(s) - 1))))]


def adr_at(bars: Sequence[Bar], i: int, days: int = 14) -> Optional[float]:
    """i. bara kadar (dahil) son `days` günün ortalama gün içi aralığı (%). 24 barlık bloklar; geleceğe bakmaz."""
    rs = []
    for d in range(days):
        hi_i, lo_i = i - 24 * (d + 1) + 1, i - 24 * d
        if hi_i < 0:
            break
        seg = bars[hi_i:lo_i + 1]
        h, l, c = max(b[2] for b in seg), min(b[3] for b in seg), seg[-1][4]
        if c > 0:
            rs.append((h - l) / c * 100.0)
    return sum(rs) / len(rs) if len(rs) >= max(3, days // 2) else None


def excursions(bars: Sequence[Bar], i: int, h: int) -> Optional[Tuple[float, float]]:
    """(MFE %, MAE %) i. barın kapanışında girilip sonraki h bar içinde."""
    if i + h >= len(bars):
        return None
    e = bars[i][4]
    seg = bars[i + 1:i + 1 + h]
    return (max(b[2] for b in seg) / e - 1) * 100.0, (min(b[3] for b in seg) / e - 1) * 100.0


def range_levels(adr: Optional[float], mae6_p80: Optional[float] = None) -> Optional[Dict[str, float]]:
    if not adr or adr <= 0:
        return None
    sl = max(SL_ADR_K * adr, abs(mae6_p80) if mae6_p80 is not None else 0.0)
    sl = min(SL_MAX, max(SL_MIN, sl))
    tp = min(TP_MAX, max(TP_ADR_K * adr, 1.5 * sl))
    return {"sl_pct": round(sl, 3), "tp_pct": round(tp, 3), "adr_pct": round(adr, 3)}


def first_touch(bars: Sequence[Bar], i: int, tp_pct: float, sl_pct: float, h: int = H_OUTCOME) -> Optional[str]:
    """'TP' | 'SL' | 'TO' (zaman aşımı). Aynı barda ikisi = SL (muhafazakâr)."""
    if i + h >= len(bars):
        return None
    e = bars[i][4]
    up, dn = e * (1 + tp_pct / 100.0), e * (1 - sl_pct / 100.0)
    for b in bars[i + 1:i + 1 + h]:
        if b[3] <= dn:
            return "SL"
        if b[2] >= up:
            return "TP"
    return "TO"


def regime_series(btc: Sequence[Bar]) -> Dict[int, str]:
    """saat başı ts(ms) -> 'YUKARI' | 'AŞAĞI' (BTC 7 günlük getiri)."""
    out = {}
    for i in range(168, len(btc)):
        out[int(btc[i][0])] = "YUKARI" if btc[i][4] > btc[i - 168][4] else "AŞAĞI"
    return out


def archetype_of(symbol: str) -> str:
    base = str(symbol).upper().replace("USDT", "").replace("_TRY", "").replace("TRY", "")
    try:
        from services.risk_engine.asset_intelligence import AssetIntelligenceEngine as _A
        if base in _A.CRYPTO_L1_MAJORS:
            return "CRYPTO_L1_MAJOR"
        if base in _A.CRYPTO_HIGH_BETA:
            return "CRYPTO_HIGH_BETA"
    except Exception:
        pass
    return "CRYPTO_ALTCOIN_STANDARD"


def _cell_add(cell: Dict[str, Any], outcome: str, net: float) -> None:
    cell[outcome] = cell.get(outcome, 0) + 1
    cell["n"] = cell.get("n", 0) + 1
    cell["net_sum"] = round(cell.get("net_sum", 0.0) + net, 4)


def build_symbol(symbol: str, bars: Sequence[Bar], regimes: Dict[int, str], until_ms: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Tek varlığın atlas kaydı. until_ms verilirse yalnız o ana kadar SONUCU KAPANMIŞ örnekler kullanılır (ileriye-yürüyen sınama)."""
    if until_ms is not None:
        bars = [b for b in bars if b[0] <= until_ms]
    if len(bars) < 24 * 20:
        return None
    last = len(bars) - 1
    adr_now = adr_at(bars, last)
    mae6, mfe24 = [], []
    for i in range(max(0, len(bars) - 24 * 30), len(bars) - 24):
        x6, x24 = excursions(bars, i, 6), excursions(bars, i, 24)
        if x6:
            mae6.append(x6[1])
        if x24:
            mfe24.append(x24[0])
    lv = range_levels(adr_now, _q(mae6, 0.2))          # MAE negatif: p20 = derin kuyruğun %80'i
    cells: Dict[str, Dict[str, Any]] = {}
    for i in range(24 * 14, len(bars) - H_OUTCOME - 1, SAMPLE_EVERY):
        rg = regimes.get(int(bars[i][0]))
        a = adr_at(bars, i)
        if not rg or not a:
            continue
        l = range_levels(a)
        o = first_touch(bars, i, l["tp_pct"], l["sl_pct"])
        if o is None:
            continue
        e = bars[i][4]
        net = (l["tp_pct"] if o == "TP" else (-l["sl_pct"] if o == "SL" else (bars[i + H_OUTCOME][4] / e - 1) * 100.0)) - COST
        _cell_add(cells.setdefault(rg, {}), o, net)
    if not lv:
        return None
    return {"archetype": archetype_of(symbol), **lv, "mae6_p80": _q(mae6, 0.2), "mfe24_p60": _q(mfe24, 0.6), "cells": cells,
            "bars": len(bars)}


def merge_types(symbols: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    types: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for rec in symbols.values():
        for rg, c in (rec.get("cells") or {}).items():
            t = types.setdefault(rec["archetype"], {}).setdefault(rg, {})
            for k in ("TP", "SL", "TO", "n"):
                t[k] = t.get(k, 0) + int(c.get(k, 0))
            t["net_sum"] = round(t.get("net_sum", 0.0) + float(c.get("net_sum", 0.0)), 4)
    return types


def _beta_cdf(x: float, a: float, b: float, steps: int = 2000) -> float:
    """Düzenlenmiş eksik beta I_x(a,b), sayısal (scipy gerekmez). a,b > 0."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lnorm = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    h = x / steps
    s = 0.0
    for k in range(steps):
        u = (k + 0.5) * h
        s += math.exp(lnorm + (a - 1) * math.log(u) + (b - 1) * math.log(1 - u))
    return min(1.0, s * h)


def possibility(sym_rec: Optional[Dict[str, Any]], type_cell: Optional[Dict[str, Any]], regime: str,
                sl_pct: Optional[float] = None, tp_pct: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Olasılık alanı: TP önce / SL önce / zaman aşımı; P(TP önce | TP ya da SL) posterior'u (tür ön bilgisiyle büzülmüş) ve 'yapmadığı' hükmü."""
    if not sym_rec:
        return None
    cell = (sym_rec.get("cells") or {}).get(regime) or {}
    tc = type_cell or {}
    sl = float(sl_pct or sym_rec.get("sl_pct") or 0)
    tp = float(tp_pct or sym_rec.get("tp_pct") or 0)
    if sl <= 0 or tp <= 0:
        return None
    t_tp, t_sl = float(tc.get("TP", 0)), float(tc.get("SL", 0))
    t_dec = t_tp + t_sl
    prior_p = (t_tp + 1.0) / (t_dec + 2.0) if t_dec > 0 else 0.5
    a0, b0 = 1.0 + PRIOR_STRENGTH * prior_p, 1.0 + PRIOR_STRENGTH * (1 - prior_p)
    n_tp, n_sl, n_to = float(cell.get("TP", 0)), float(cell.get("SL", 0)), float(cell.get("TO", 0))
    a, b = a0 + n_tp, b0 + n_sl
    p_mean = a / (a + b)
    be = (sl + COST) / (tp + sl)                                   # başabaş P(TP önce): p*(tp-c) = (1-p)*(sl+c)
    p_below = _beta_cdf(be, a, b)
    n = int(n_tp + n_sl + n_to)
    tot = max(1.0, n_tp + n_sl + n_to)
    collapsed = bool(n >= VETO_MIN_N and p_below >= VETO_CONF)
    return {"regime": regime, "n": n, "p_tp_first": round(p_mean, 3), "breakeven": round(be, 3), "p_below_be": round(p_below, 3),
            "dist": {"TP": round(n_tp / tot, 3), "SL": round(n_sl / tot, 3), "TO": round(n_to / tot, 3)},
            "net_mean": round(float(cell.get("net_sum", 0.0)) / tot, 3) if n else None,
            "prior_type_p": round(prior_p, 3), "sl_pct": sl, "tp_pct": tp,
            "state": "ÇÖKTÜ (yapmıyor)" if collapsed else ("SÜPERPOZİSYON" if n >= 10 else "VERİ AZ"), "veto": collapsed}


# ── IO / önbellek (canlı) ─────────────────────────────────────────────────────────────────────────
class BehaviorAtlas:
    def __init__(self, path: Optional[str] = None):
        self.path = path or os.path.join(os.getcwd(), "data", "behavior_atlas.json")
        self._lock = threading.Lock()
        self._busy = False
        self.data: Dict[str, Any] = {"ts": 0.0, "symbols": {}, "types": {}, "regime_now": None}
        try:
            with open(self.path, encoding="utf-8") as fh:
                self.data = json.load(fh)
        except Exception:
            pass

    @staticmethod
    def usdt_of(symbol: str) -> str:
        s = str(symbol).upper().replace("BINANCE:", "")
        if s.endswith("_TRY"):
            return s[:-4] + "USDT"
        if s.endswith("TRY"):
            return s[:-3] + "USDT"
        return s

    def _klines(self, sym: str, days: int) -> List[List[float]]:
        end = int(time.time() * 1000)
        start = end - days * 86400000
        out: List[List[float]] = []
        while start < end:
            url = f"{BASE}?symbol={sym}&interval=1h&limit=1000&startTime={start}"
            with urllib.request.urlopen(url, timeout=20) as r:
                part = json.loads(r.read())
            if not part:
                break
            out += [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in part]
            start = int(part[-1][0]) + 1
            if len(part) < 1000:
                break
            time.sleep(0.05)
        return out[:-1] if out else out                       # son (kapanmamış) bar dışarıda

    def rebuild(self, symbols: List[str]) -> Dict[str, Any]:
        btc = self._klines("BTCUSDT", ATLAS_DAYS + 8)
        regimes = regime_series(btc)
        recs: Dict[str, Any] = {}
        for s in sorted({self.usdt_of(x) for x in symbols}):
            try:
                rec = build_symbol(s, self._klines(s, ATLAS_DAYS), regimes)
                if rec:
                    recs[s] = rec
            except Exception:
                continue
            time.sleep(0.05)
        data = {"ts": time.time(), "symbols": recs, "types": merge_types(recs),
                "regime_now": regimes.get(int(btc[-1][0])) if btc else None, "days": ATLAS_DAYS}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, self.path)
        with self._lock:
            self.data = data
        return data

    def maybe_refresh(self, symbols: List[str]) -> bool:
        """Günde bir arka planda yeniden kurar (ticaret döngüsünü bekletmez)."""
        with self._lock:
            if self._busy or time.time() - float(self.data.get("ts") or 0) < REFRESH_S or not symbols:
                return False
            self._busy = True

        def _run():
            try:
                self.rebuild(symbols)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._busy = False
        threading.Thread(target=_run, daemon=True, name="BehaviorAtlas").start()
        return True

    def record(self, symbol: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return (self.data.get("symbols") or {}).get(self.usdt_of(symbol))

    def ranges(self, symbol: str) -> Optional[Dict[str, float]]:
        rec = self.record(symbol)
        if not rec:
            return None
        return {"sl_pct": rec["sl_pct"], "tp_pct": rec["tp_pct"], "adr_pct": rec["adr_pct"], "asof": self.data.get("ts")}

    def field(self, symbol: str, regime: Optional[str] = None) -> Optional[Dict[str, Any]]:
        rec = self.record(symbol)
        if not rec:
            return None
        rg = regime or self.data.get("regime_now")
        if not rg:
            return None
        with self._lock:
            tcell = ((self.data.get("types") or {}).get(rec["archetype"]) or {}).get(rg)
        return possibility(rec, tcell, rg)

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            syms = dict(self.data.get("symbols") or {})
            types = dict(self.data.get("types") or {})
            rg = self.data.get("regime_now")
        vetoes = []
        for s, rec in syms.items():
            f = possibility(rec, (types.get(rec["archetype"]) or {}).get(rg), rg) if rg else None
            if f and f["veto"]:
                vetoes.append({"symbol": s, "p_tp_first": f["p_tp_first"], "breakeven": f["breakeven"], "n": f["n"]})
        tsum = {}
        for t, cells in types.items():
            for r, c in cells.items():
                n = int(c.get("n", 0))
                if n:
                    tsum[f"{t}|{r}"] = {"n": n, "tp_first": round(c.get("TP", 0) / n, 3), "sl_first": round(c.get("SL", 0) / n, 3),
                                        "net_mean": round(float(c.get("net_sum", 0.0)) / n, 3)}
        return {"ts": self.data.get("ts"), "regime_now": rg, "symbols": len(syms), "types": tsum,
                "collapsed_now": sorted(vetoes, key=lambda v: v["p_tp_first"])[:15],
                "veto_enforced": bool(VETO_ENFORCE or (rg in VETO_REGIMES)), "veto_regimes": sorted(VETO_REGIMES)}


behavior_atlas = BehaviorAtlas()
