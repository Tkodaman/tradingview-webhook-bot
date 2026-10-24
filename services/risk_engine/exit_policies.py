"""
ÇIKIŞ POLİTİKASI YARIŞI — AYNI giriş, aynı fiyat yolu, farklı çıkış politikaları (karşı-olgusal, sanal)
=====================================================================================================
Hangi çıkış politikasının gerçekten daha iyi olduğunu tahminle değil ÖLÇÜMLE bilmek için: arena her seçimi, tek bir fiyat yolu üzerinde
paralel olarak şu politikalarla yürütür ve sonuçları eşleştirilmiş (paired) kıyaslar:
  FIXED     : yalnız ilk TP/SL                 TRAIL : eski iz sürücü (hedefin %50'sinde kurulur)
  DYN       : dynamic_exit R1-R4 + T1-T3       DYN_PLUS : DYN + R5-R7 + 1R'de 1/3 kademe satış
  DYN_PLUS_SCALE (yalnız tier-1 probe): yarım boyutla gir, kanıt gelince ikinci yarıyı ekle (DYN_PLUS çıkışıyla)
Saf (ağ/IO yok). Getiri, TÜM sermaye üzerinden % ve gidiş-dönüş maliyeti düşülmüş (yarım boyutlu giriş yatırılmayan yarıdan kazanç/zarar
yazmaz: sermaye ağırlıklı adil kıyas). Zaman: dakika; ufuk bittiğinde açık kalan politikalar o fiyattan kapatılır (TIMEOUT).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from services.risk_engine import dynamic_exit as DX

RACE_POLICIES = DX.POLICIES
SCALE_POLICY = "DYN_PLUS_SCALE"
SCALE_FIRST_W, SCALE_ADD_W = 0.5, 0.5
SCALE_MIN_PROGRESS = 0.20           # hedefe ilerleme >= %20 ve katalizör çürümedi + piyasa RISK_OFF değil: ikinci yarıyı ekle
# KÂR GERİ VERME KURALI (24 Eki, konsey: zarar nedenleri arasında 'kâr geri verildi' ~460): kâr zirvesi >= hedefin yarısına ulaşınca
# zirve kârının en az GIVEBACK_KEEP'i kilitlenir. Yalnız GÖLGE yarışında ölçülür; RACE_POLICIES'e EKLENMEZ (öğrenme yöneticisi canlı
# politikayı oradan seçer; bu kural canlıya ancak kanıtla terfi eder).
GIVEBACK_POLICY = "GIVEBACK50"
GIVEBACK_ARM_FRAC = 0.5             # zirve kârı >= tp0 * 0,5
GIVEBACK_KEEP = 0.5                 # zirve kârının %50'si kilitlenir (geri verilebilecek en fazla %50)
# HIZLI BAŞARISIZLIK (24 Eki, SL dissection: SL'lerin tepe-dip medyanı 53 dk; ilk 10 dk'da hiç +%0,2 görmeyenler SL'lerin %44'ü, ort. net
# −1,13 vs kalan −0,28): 10. dakikada zirve kârı < %0,2 ve fiyat giriş −%(SL·0,5) altındaysa çık. Yalnız gölge yarış (RACE_POLICIES dışı).
FAST_POLICY = "FASTFAIL10"
FAST_MIN_MIN, FAST_PEAK_PCT, FAST_CUT_FRAC = 10.0, 0.2, 0.5


class PolicyRace:
    def __init__(self, entry: float, tp_pct: float, sl_pct: float, atr_pct: Optional[float], tier: Optional[int], tape0: Optional[str],
                 hold_min: float, cost_pct: float, probe: bool = False, be_min_pct: float = 0.0):
        self.entry, self.tp0, self.sl0 = float(entry), float(tp_pct), float(sl_pct)
        self.be_min = float(be_min_pct or 0.0)          # canlıdaki başa-baş tabanı (dynamic_exit.be_floor)
        self.atr0 = float(atr_pct) if atr_pct else None
        self.tier, self.tape0 = tier, tape0 or "UNKNOWN"
        self.hold_min, self.cost = float(hold_min), float(cost_pct)
        names = list(RACE_POLICIES) + [GIVEBACK_POLICY, FAST_POLICY] + ([SCALE_POLICY] if probe else [])
        self.st: Dict[str, Dict[str, Any]] = {n: self._new(n) for n in names}

    # ── durum ───────────────────────────────────────────────────────────────────────────────
    def _new(self, name: str) -> Dict[str, Any]:
        e = self.entry
        w0 = SCALE_FIRST_W if name == SCALE_POLICY else 1.0
        return {"sl": e * (1 - self.sl0 / 100), "tp": e * (1 + self.tp0 / 100), "peak": e, "qty_w": w0, "avg_in": e, "invested": w0,
                "realized": 0.0, "done": False, "outcome": None, "rung": False, "scaled": False, "stop_pct": -self.sl0}

    def to_dict(self) -> Dict[str, Any]:
        return {"e": self.entry, "tp0": self.tp0, "sl0": self.sl0, "atr0": self.atr0, "tier": self.tier, "tape0": self.tape0,
                "hold": self.hold_min, "cost": self.cost, "st": self.st, "be_min": self.be_min}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PolicyRace":
        r = cls(d["e"], d["tp0"], d["sl0"], d.get("atr0"), d.get("tier"), d.get("tape0"), d["hold"], d["cost"], be_min_pct=d.get("be_min", 0.0))
        r.st = d["st"]
        return r

    @property
    def done(self) -> bool:
        return all(s["done"] for s in self.st.values())

    # ── işlemler ────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _sell(s: Dict[str, Any], frac: float, px: float) -> None:
        if s["qty_w"] <= 0 or frac <= 0:
            return
        s["realized"] += frac * s["qty_w"] * (px / s["avg_in"] - 1.0) * 100.0
        s["qty_w"] *= (1.0 - frac)

    @staticmethod
    def _buy(s: Dict[str, Any], w: float, px: float) -> None:
        tot = s["qty_w"] + w
        s["avg_in"] = (s["qty_w"] * s["avg_in"] + w * px) / tot
        s["qty_w"] = tot
        s["invested"] += w

    def _close(self, s: Dict[str, Any], px: float, outcome: str) -> None:
        self._sell(s, 1.0, px)
        s["done"], s["outcome"], s["exit_px"] = True, outcome, px

    # ── adım ────────────────────────────────────────────────────────────────────────────────
    def step(self, price: float, elapsed_min: float, ctx: Optional[Dict[str, Any]] = None, macro_level: int = 0) -> None:
        if price <= 0:
            return
        ctx = ctx or {}
        e = self.entry
        for name, s in self.st.items():
            if s["done"]:
                continue
            s["peak"] = max(s["peak"], price)
            if name == FAST_POLICY:
                peak_pnl = (s["peak"] / e - 1.0) * 100.0
                if (elapsed_min >= FAST_MIN_MIN and peak_pnl < FAST_PEAK_PCT
                        and price <= e * (1 - FAST_CUT_FRAC * self.sl0 / 100)):
                    self._close(s, price, "FASTFAIL")
                    continue
            base = DX_BASE.get(name)
            if name == "TRAIL":
                peak_pnl = (s["peak"] / e - 1.0) * 100.0
                if peak_pnl >= 0.5 * self.tp0:
                    s["stop_pct"] = max(s["stop_pct"], peak_pnl - max(self.sl0 * 0.6, 0.4), 0.1)
                    s["sl"] = max(s["sl"], e * (1 + s["stop_pct"] / 100))
            elif name == GIVEBACK_POLICY:
                peak_pnl = (s["peak"] / e - 1.0) * 100.0
                if peak_pnl >= GIVEBACK_ARM_FRAC * self.tp0:
                    s["sl"] = max(s["sl"], e * (1 + GIVEBACK_KEEP * peak_pnl / 100))
            elif base:
                feats = DX.POLICY_FEATURES[base]
                res = DX.manage(entry=e, price=price, peak=s["peak"], sl=s["sl"], tp=s["tp"], init_tp=e * (1 + self.tp0 / 100),
                                init_sl=e * (1 - self.sl0 / 100), elapsed_min=elapsed_min, max_hold_min=self.hold_min,
                                atr_pct_now=ctx.get("atr_pct_now"), atr_pct_entry=self.atr0, tape_now=ctx.get("tape_now"),
                                tape_entry=self.tape0, cost_pct=self.cost, giveback=feats["giveback"],
                                fuse=bool(feats["fuse"] and (self.tier or 0) >= DX.FUSE_MIN_TIER),
                                macro_level=macro_level if feats["macro"] else 0, be_min_pct=self.be_min)
                if res["sl_changed"]:
                    s["sl"] = res["sl"]
                if res["tp_changed"]:
                    s["tp"] = res["tp"]
                if feats["ladder"]:
                    f = DX.ladder_due(e, e * (1 - self.sl0 / 100), price, s["rung"], feats.get("ladder_frac", DX.LADDER_FRAC))
                    if f > 0:
                        self._sell(s, f, price)
                        s["rung"] = True
                if name == SCALE_POLICY and not s["scaled"]:
                    prog = (s["peak"] - e) / (e * self.tp0 / 100)
                    if (prog >= SCALE_MIN_PROGRESS and ctx.get("catalyst") is not False and ctx.get("tape_now") != "RISK_OFF"
                            and price >= s["sl"] * 1.0 and price > e):
                        self._buy(s, SCALE_ADD_W, price)
                        s["scaled"] = True
            # çıkış kontrolü: önce hedef, sonra stop, sonra ufuk
            if price >= s["tp"]:
                self._close(s, price, "TP")
            elif price <= s["sl"]:
                self._close(s, price, "LOCK" if s["sl"] >= e else "SL")
            elif elapsed_min >= self.hold_min:
                self._close(s, price, "TIMEOUT")

    def results(self, price: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
        """Politika başına net getiri % (tüm sermaye, maliyet düşülmüş). Açık olanlar `price` ile işaretlenir (varsa)."""
        out = {}
        for name, s in self.st.items():
            pnl = s["realized"]
            if not s["done"] and price:
                pnl += s["qty_w"] * (price / s["avg_in"] - 1.0) * 100.0
            out[name] = {"pnl_pct": round(pnl - self.cost * s["invested"], 4), "outcome": s["outcome"], "done": s["done"],
                         "rung": s["rung"], "scaled": s["scaled"]}
        return out


# DYN/DYN_PLUS ve probe ölçekli politika dynamic_exit özellik kümesine eşlenir
DX_BASE = {"DYN": "DYN", "DYN_PLUS": "DYN_PLUS", "DYN_HALF": "DYN_HALF", SCALE_POLICY: "DYN_PLUS"}


# ── eşleştirilmiş istatistik (öğrenme yöneticisi ve rapor kullanır) ──────────────────────────────────
def paired_stats(results: List[Dict[str, Any]], a: str, b: str) -> Dict[str, Any]:
    """results: [{pol: {pnl_pct}}]. a - b eşleştirilmiş fark: n, ortalama, t (n>=3 ve varyans>0 değilse t=None)."""
    d = [r[a]["pnl_pct"] - r[b]["pnl_pct"] for r in results if a in r and b in r]
    n = len(d)
    if n == 0:
        return {"n": 0, "mean": None, "t": None}
    m = sum(d) / n
    if n < 3:
        return {"n": n, "mean": round(m, 4), "t": None}
    var = sum((x - m) ** 2 for x in d) / (n - 1)
    if var <= 1e-12:                         # fark (sayısal olarak) sabit: t anlamsız
        return {"n": n, "mean": round(m, 4), "t": None}
    return {"n": n, "mean": round(m, 4), "t": round(m / ((var / n) ** 0.5), 3)}
