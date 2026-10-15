"""
ERKEN SİNYAL KANITLARI — "yükselmemiş" yetmez; "yükselmeye hazır" için SAF (ağ/IO'suz) yardımcılar
===================================================================================================
Sorun (canlı gözlem: BERA/LDO podyumdan alındı, yükselmedi, SL'ye gitti; otomatik işlemlerde isabet %38.9):
  * VCP tanımı (günlük % düz + CMF/XR hafif pozitif + RSI 36-54) düz duran hemen her varlığı tier 4 yapıyordu.
  * Piyasa yönü kapısı yoktu: düşen tahtada 'düz kalan' varlık genelde gecikmeli düşen varlıktır.
  * TP/SL girişin niteliğinden bağımsızdı (düz aday için %7 hedef / %3.5 stop).

Kanıt katmanları (HER BİRİ tri-state: True / False / None=ölçülemedi). Ölçülemeyen kanıt cezalandırılmaz AMA 'tam kanıt' sayılmaz;
ölçülmüş ve olumsuz kanıt kapıyı kapatır (uydurma değer yok):
  1) PİYASA YÖNÜ (tape): grubun 4s medyanı + yükselen oranı (+ kriptoda BTC 4s). RISK_OFF'ta yalnız rölatif güçlü (piyasadan iyi) aday geçer.
  2) SIKIŞMA YAŞI (squeeze): bant genişliğinin KENDİ geçmişine göre yüzdeliği + kaç dakikadır dar. Geçmiş yetmezse kesit (akranlara göre) yüzdelik.
  3) KATALİZÖR: mikro tetik (5dk hacim yüzdeliği + CMF) ya da mutlak taban (5dk göreli hacim >= 1.2 ve CMF > 0).
  4) RÖLATİF GÜÇ: varlığın 4s değişimi - grup medyanı (bounded sıralama puanı).
  5) ÇIKIŞ PLANI: TP/SL/süre, varlığın GERÇEK oynaklığından (ATR) ve sıkışma durumundan türetilir.
Eşikler TAHMİNDİR; arena probe + kaçırılan patlama denetimi (darwin_arena_rotation.early_detection_report) ile ayarlanmalıdır.
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

# ── Piyasa yönü ──────────────────────────────────────────────────────────────────────────────────
TAPE_MIN_N = 15                      # grupta 4s verisi olan en az bu kadar varlık (yoksa UNKNOWN: kapı uygulanmaz)
BTC_RISK_OFF_4H = -1.5               # BTC 4s % değişim bunun altındaysa kripto RISK_OFF
BREADTH_OFF, MEDIAN_OFF = 0.30, -0.8
BREADTH_ON, MEDIAN_ON = 0.60, 0.30
RS_MIN_RISK_OFF = 0.5                # RISK_OFF'ta geçmek için piyasa medyanından en az bu kadar iyi (4s %, puan)
RS_PTS_PER_PCT, RS_PTS_CAP = 1.5, 3.0  # rölatif güç sıralama puanı: clip(rs, -2, +2) * 1.5

# ── Sıkışma ─────────────────────────────────────────────────────────────────────────────────────
SQ_SAMPLE_S = 300.0                  # sembol başına örnekleme aralığı
SQ_KEEP = 288                        # 24 sa
SQ_MIN_SAMPLES = 24                  # 2 sa: kendi geçmişine göre yüzdelik için asgari
SQ_PCT_OK = 0.30                     # kendi geçmişinin en dar %30'u
SQ_MIN_MINUTES = 30.0                # ve en az bu kadar süredir dar
SQ_XSEC_OK = 0.25                    # geçmiş yetersizse: akranlarının en dar %25'i
SQ_SAVE_EVERY_S = 120.0

# ── Katalizör ───────────────────────────────────────────────────────────────────────────────────
CAT_MIN_VOLR5, CAT_MIN_CMF15 = 1.2, 0.0


def _num(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def percentile_rank(value: float, values: Iterable[float]) -> Optional[float]:
    """value'nun values içindeki yüzdeliği (0=en düşük, 1=en yüksek; bağlar yarım). Boşsa None."""
    vs = [v for v in values if v is not None]
    if not vs:
        return None
    lo = sum(1 for v in vs if v < value)
    eq = sum(1 for v in vs if v == value)
    return (lo + 0.5 * eq) / len(vs)


# ── 1) Piyasa yönü ──────────────────────────────────────────────────────────────────────────────
def tape_state(rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """rows: {symbol, market, chg_4h, [chg_1h]}. Dönen: grup -> {state, median_4h, breadth, btc_4h, n}.
    state: RISK_OFF / NEUTRAL / RISK_ON / UNKNOWN (veri yetersiz: kapı uygulanmaz)."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        c4 = _num(r.get("chg_4h"))
        if c4 is None:
            continue
        by.setdefault(str(r.get("market") or "?"), []).append({"sym": str(r.get("symbol", "")).upper(), "c4": c4})
    out: Dict[str, Dict[str, Any]] = {}
    for mk, lst in by.items():
        n = len(lst)
        if n < TAPE_MIN_N:
            out[mk] = {"state": "UNKNOWN", "n": n, "median_4h": None, "breadth": None, "btc_4h": None}
            continue
        med = statistics.median(x["c4"] for x in lst)
        breadth = sum(1 for x in lst if x["c4"] > 0) / n
        btc = next((x["c4"] for x in lst if x["sym"] in ("BTCUSDT", "BTC")), None) if mk == "CRYPTO" else None
        if (btc is not None and btc <= BTC_RISK_OFF_4H) or (breadth <= BREADTH_OFF and med <= MEDIAN_OFF):
            st = "RISK_OFF"
        elif breadth >= BREADTH_ON and med >= MEDIAN_ON:
            st = "RISK_ON"
        else:
            st = "NEUTRAL"
        out[mk] = {"state": st, "n": n, "median_4h": round(med, 3), "breadth": round(breadth, 3),
                   "btc_4h": None if btc is None else round(btc, 3)}
    return out


def relative_strength(chg_4h: Any, tape: Optional[Dict[str, Any]]) -> Optional[float]:
    c, med = _num(chg_4h), _num((tape or {}).get("median_4h"))
    return None if c is None or med is None else round(c - med, 3)


def rs_points(rs: Optional[float]) -> float:
    if rs is None:
        return 0.0
    try:
        from services.engine import learned_params
        w = float(learned_params.get("rs_weight", 1.0))      # öğrenme yöneticisi, sıralayıcı yarışına göre ayarlar
    except Exception:
        w = 1.0
    return round(max(-RS_PTS_CAP * w, min(RS_PTS_CAP * w, max(-2.0, min(2.0, rs)) * RS_PTS_PER_PCT * w)), 3)


def tape_blocks(tape: Optional[Dict[str, Any]], rs: Optional[float]) -> bool:
    """RISK_OFF'ta yalnız piyasadan açıkça iyi (rs >= RS_MIN_RISK_OFF) aday geçer; rs ölçülemediyse geçmez (kanıt yok)."""
    if not tape or tape.get("state") != "RISK_OFF":
        return False
    return rs is None or rs < RS_MIN_RISK_OFF


# ── 2) Sıkışma yaşı ─────────────────────────────────────────────────────────────────────────────
class SqueezeTracker:
    """Sembol başına bant genişliği geçmişi (5 dk örnek, 24 sa). Kalıcı (yeniden başlatmada 2 sa ısınma beklenmez)."""

    def __init__(self, path: Optional[str] = None):
        self._lock = threading.Lock()
        self.path = path
        self.hist: Dict[str, Deque[Tuple[float, float]]] = {}
        self._last_save = time.time()
        self._load()

    def _load(self) -> None:
        try:
            if self.path and os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as fh:
                    for sym, pts in (json.load(fh) or {}).items():
                        self.hist[sym] = deque(((float(t), float(b)) for t, b in pts), maxlen=SQ_KEEP)
        except Exception:
            self.hist = {}

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            snap = {s: list(d) for s, d in self.hist.items()}
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(snap, fh)
            os.replace(tmp, self.path)
            self._last_save = time.time()
        except Exception:
            pass

    def record(self, sym: str, bb_width: Any, now: Optional[float] = None) -> None:
        bb, now = _num(bb_width), now if now is not None else time.time()
        if bb is None or bb <= 0:
            return
        with self._lock:
            d = self.hist.setdefault(sym.upper(), deque(maxlen=SQ_KEEP))
            if not d or now - d[-1][0] >= SQ_SAMPLE_S:
                d.append((now, bb))

    def maybe_save(self, now: Optional[float] = None) -> None:
        if (now if now is not None else time.time()) - self._last_save >= SQ_SAVE_EVERY_S:
            self.save()

    def evidence(self, sym: str, current_bb: Any, xsec_values: Optional[Iterable[float]] = None) -> Dict[str, Any]:
        """{ok: True/False/None, pct, minutes, n, src}. ok=None: ne geçmiş ne kesit yeterli (ölçülemedi)."""
        cur = _num(current_bb)
        if cur is None or cur <= 0:
            return {"ok": None, "pct": None, "minutes": None, "n": 0, "src": "NONE"}
        with self._lock:
            pts = list(self.hist.get(sym.upper(), ()))
        if len(pts) >= SQ_MIN_SAMPLES and len({b for _, b in pts}) > 1:      # sabit seri bilgi taşımaz (yüzdelik anlamsız)
            vals = [b for _, b in pts]
            pct = percentile_rank(cur, vals)
            thr = sorted(vals)[int(SQ_PCT_OK * (len(vals) - 1))]
            minutes = 0.0
            if cur <= thr:
                newest = pts[-1][0]
                oldest = newest
                for t, b in reversed(pts):
                    if b <= thr:
                        oldest = t
                    else:
                        break
                minutes = (newest - oldest) / 60.0 + SQ_SAMPLE_S / 60.0
            return {"ok": bool(pct is not None and pct <= SQ_PCT_OK and minutes >= SQ_MIN_MINUTES),
                    "pct": None if pct is None else round(pct, 3), "minutes": round(minutes, 1), "n": len(pts), "src": "OWN"}
        xs = [v for v in (xsec_values or []) if v is not None and v > 0]
        if len(xs) >= TAPE_MIN_N and len(set(xs)) > 1:
            pct = percentile_rank(cur, xs)
            return {"ok": bool(pct is not None and pct <= SQ_XSEC_OK), "pct": None if pct is None else round(pct, 3),
                    "minutes": None, "n": len(pts), "src": "XSEC"}
        return {"ok": None, "pct": None, "minutes": None, "n": len(pts), "src": "NONE"}

    def coverage(self) -> Dict[str, int]:
        with self._lock:
            return {"symbols": len(self.hist), "ready": sum(1 for d in self.hist.values() if len(d) >= SQ_MIN_SAMPLES)}


# ── 3) Katalizör ────────────────────────────────────────────────────────────────────────────────
def catalyst(trigger: Optional[Dict[str, Any]], raw: Optional[Dict[str, Any]]) -> Optional[bool]:
    """True: mikro tetik ya da mutlak taban (5dk göreli hacim >= 1.2 ve CMF(15m) > 0). False: ölçüldü, yok. None: ölçülemedi."""
    if trigger and trigger.get("muazzam"):
        return True
    raw = raw or {}
    vol, cmf = _num(raw.get("volr_5")), _num(raw.get("cmf_15"))
    if vol is None or cmf is None:
        return None
    return bool(vol >= CAT_MIN_VOLR5 and cmf > CAT_MIN_CMF15)


# ── 5) Girişe uygun çıkış planı ─────────────────────────────────────────────────────────────────
_PLAN = {  # market: (atr_tp_mult, atr_sl_mult, tp_min, tp_max, sl_min, sl_max, max_hold_min)
    "CRYPTO": (2.2, 1.3, 1.4, 6.0, 0.9, 3.0, 180),
    "NASDAQ": (2.0, 1.2, 1.0, 4.0, 0.6, 2.0, 120),
    "BIST": (2.0, 1.2, 1.0, 4.0, 0.6, 2.0, 120),
}


def exit_plan(atr_pct: Any, market: str, squeeze_ok: Optional[bool] = None, swing_low_pct: Any = None) -> Optional[Dict[str, float]]:
    """Gerçek oynaklıktan TP/SL/süre. Düz aday için sabit %7/%3.5 yerine ATR çarpanı; sıkışma kanıtlıysa hedef biraz geniş (patlama
    beklentisi), yoksa dar tutulur. ATR ölçülemediyse None (çağıran kendi varsayılanına döner). TP >= 1.6*SL korunur."""
    a = _num(atr_pct)
    if a is None or a <= 0:
        return None
    tm, sm, tp_lo, tp_hi, sl_lo, sl_hi, hold = _PLAN.get(str(market).upper(), _PLAN["CRYPTO"])
    sl = max(sl_lo, min(sl_hi, a * sm))
    # YAPISAL STOP: son 60 dk dibinin hemen altı, ATR stopunun makul bandındaysa (0.6x-1.6x) stop oraya hizalanır (dip kırılırsa tez bozulur;
    # dip çok yakınsa gürültüye, çok uzaksa fazla riske takılmaz -> ATR stopu kalır). Hizalama bandın dışına taşmaz.
    sw = _num(swing_low_pct)
    if sw is not None and sw > 0:
        struct = sw + 0.25 * a
        if 0.6 * sl <= struct <= 1.6 * sl:
            sl = max(sl_lo, min(sl_hi, struct))
    tp = max(tp_lo, min(tp_hi, a * tm * (1.25 if squeeze_ok else 1.0)))
    try:      # tahta öğrenicisinin ızgara kanıtından ölçekler (varsayılan 1.0; sınırlar learned_params.BOUNDS)
        from services.engine import learned_params
        tp *= float(learned_params.get("exit_tp_scale", 1.0))
        sl *= float(learned_params.get("exit_sl_scale", 1.0))
    except Exception:
        pass
    tp = max(tp, sl * 1.6)
    return {"tp_pct": round(tp, 2), "sl_pct": round(sl, 2), "max_hold_min": hold}


# Tekil örnek: veri dizini çalışma dizinine göre (diğer arena dosyalarıyla aynı kural)
squeeze_tracker = SqueezeTracker(os.path.join(os.getcwd(), "data", "squeeze_history.json"))
