"""
DİNAMİK BANT — eşikler varlığın KENDİ oynaklığına, grubuna, piyasa yönüne ve BTC'ye göre ölçeklenir (SAF; ağ/IO yok)
=================================================================================================================
Sorun: "geç kalındı" kapısı (değişim %0-8, ivme 1s/4s, yol %3, iğne %1.2) ve TP/SL (kripto SL %1.8-2.4) her varlık için AYNIYDI.
Günlük normal hareketi %2 olan bir varlık için +%8 çok geç, %12 olan biri için erkendir. Aynı %2.4 stop da birinde geniş,
ötekinde gürültü stopudur.

Ölçü birimi: TradingView 'Volatility.M' (varlığın AYLIK ortalama günlük oynaklığı, %) -> satırda `vol_d`. Ölçülemediyse ölçek 1.0.
'Volatility.D' KULLANILMAZ: bugünün aralığıdır, pompanın kendisi sınırı genişletirdi (STRK: günlük %37.5, aylık %19.5).

  k_vol = vol_d / grup_medyanı(vol_d)   [0.6, 2.2]   -> grubun TİPİK varlığı için 1.0: mevcut eşikler aynen kalır;
                                                         sakin varlıkta sıkılaşır, oynak varlıkta genişler (yalnız yeniden dağıtım).
  tape_f = RISK_ON 1.15 / NEUTRAL 1.0 / RISK_OFF 0.85  -> piyasa yönü (early_signal.tape_state; kriptoda BTC 4s dahil)
  scale  = k_vol * tape_f                [0.55, 2.5]

Kullanım:
  * Devam kapısı: değişim tavanı ve ivme limitleri x scale; yol ve iğne x k_vol (oynak varlık daha çok yol ister);
    RSI tavanı yönle +/-3.
  * BTC oranı (kripto alt'lar): BTC 4s yükselişteyken ivme kapısı ALT/BTC paritesindeki değişime bakar
    ((1+a)/(1+b)-1). BTC'nin taşıdığı hareket 'geç kalma' sayılmaz; BTC düşerken mutlak değişim kullanılır.
  * TP/SL: SL = vol_d x 0.5 (yarım tipik gün), TP = SL x R (RISK_ON 2.2 / NEUTRAL 1.8 / RISK_OFF 1.5). İz sürücü
    (dynamic_exit) R biriminde çalıştığı için başa-baş, kademe ve kâr-geri-verme de böylece varlığa özel olur.
Çarpanlar TAHMİNDİR: kapı kanıtı (kaçırılan yükselenler) ve arena sonuçlarıyla n>=30 olmadan değiştirilmemeli.
"""
from __future__ import annotations

import statistics
from typing import Any, Dict, Iterable, Optional

MIN_REF_N = 8                        # grup medyanı için asgari ölçülmüş varlık
K_MIN, K_MAX = 0.6, 2.2
SCALE_MIN, SCALE_MAX = 0.55, 2.5
TAPE_F = {"RISK_ON": 1.15, "NEUTRAL": 1.0, "RISK_OFF": 0.85}
RSI_SHIFT = {"RISK_ON": 3.0, "RISK_OFF": -3.0}
RSI_FLOOR, RSI_CEIL = 55.0, 78.0
WICK_BASE = 1.2                      # fair_rank'taki sabit iğne sınırı (tipik varlık)

SL_K = 0.5                           # SL = günlük oynaklığın yarısı
RR_BY_TAPE = {"RISK_ON": 2.2, "NEUTRAL": 1.8, "RISK_OFF": 1.5}
SL_BOUNDS = {"CRYPTO": (1.2, 7.0), "STOCK": (0.8, 4.5)}
MIN_RR = {"CRYPTO": 1.5, "STOCK": 1.25}


def _num(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and v > 0 else None


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def group_refs(rows: Iterable[Dict[str, Any]]) -> Dict[str, float]:
    """Piyasa -> ölçülmüş varlıkların vol_d medyanı (n < MIN_REF_N ise o piyasa yok -> ölçek 1.0)."""
    by: Dict[str, list] = {}
    for r in rows:
        v = _num(r.get("vol_d"))
        if v is not None:
            by.setdefault(str(r.get("market") or "?").upper(), []).append(v)
    return {m: round(statistics.median(vs), 4) for m, vs in by.items() if len(vs) >= MIN_REF_N}


def band(vol_d: Any, market: str, refs: Dict[str, float], tape: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Varlık bandı. Eksik veri -> k_vol 1.0 (src VERI_YOK / GRUP_YOK); yön bilinmiyorsa tape_f 1.0."""
    mk = str(market or "").upper()
    v, ref = _num(vol_d), refs.get(mk)
    if v is None:
        k, src = 1.0, "VERI_YOK"
    elif ref is None:
        k, src = 1.0, "GRUP_YOK"
    else:
        k, src = _clamp(v / ref, K_MIN, K_MAX), "VOL_D"
    state = str((tape or {}).get("state") or "UNKNOWN")
    tf = TAPE_F.get(state, 1.0)
    return {"vol_d": v, "ref": ref, "k_vol": round(k, 3), "tape": state, "tape_f": tf,
            "scale": round(_clamp(k * tf, SCALE_MIN, SCALE_MAX), 3), "rsi_shift": RSI_SHIFT.get(state, 0.0),
            "btc_4h": _f((tape or {}).get("btc_4h")), "src": src}


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def scaled_cont_limits(base: Dict[str, float], b: Dict[str, Any]) -> Dict[str, float]:
    """fair_rank.cont_limits() çıktısını banda göre ölçekler (accel_scale aynen kalır; ivme ölçeği accel_reasons'a ayrıca verilir)."""
    s, k = float(b.get("scale", 1.0)), float(b.get("k_vol", 1.0))
    return {
        "max_chg": round(base["max_chg"] * s, 2),
        "max_rsi": round(_clamp(base["max_rsi"] + float(b.get("rsi_shift", 0.0)), RSI_FLOOR, RSI_CEIL), 1),
        "accel_scale": base["accel_scale"],
        "min_runway": round(base["min_runway"] * k, 2),
        "max_wick": round(WICK_BASE * k, 2),
    }


def btc_relative_4h(chg_4h: Any, symbol: str, market: str, b: Dict[str, Any]) -> Optional[float]:
    """Kripto alt'larda BTC 4s yükselişteyken ALT/BTC paritesinin 4s değişimi; aksi halde mutlak değişim. Eksik -> None."""
    c = _f(chg_4h)
    if c is None:
        return None
    btc = b.get("btc_4h")
    sym = str(symbol or "").upper()
    if str(market).upper() != "CRYPTO" or btc is None or btc <= 0 or sym in ("BTCUSDT", "BTC"):
        return c
    return round(((1.0 + c / 100.0) / (1.0 + btc / 100.0) - 1.0) * 100.0, 3)


def vol_tp_sl(vol_d: Any, market: str, tape_state: Optional[str] = None) -> Optional[Dict[str, float]]:
    """Günlük oynaklıktan (tp_pct, sl_pct). vol_d yoksa None (çağıran eski ATR yoluna düşer)."""
    v = _num(vol_d)
    if v is None:
        return None
    kind = "CRYPTO" if str(market).upper() == "CRYPTO" else "STOCK"
    lo, hi = SL_BOUNDS[kind]
    sl = _clamp(v * SL_K, lo, hi)
    rr = max(RR_BY_TAPE.get(str(tape_state or ""), RR_BY_TAPE["NEUTRAL"]), MIN_RR[kind])
    return {"tp": round(sl * rr, 2), "sl": round(sl, 2), "rr": rr}
