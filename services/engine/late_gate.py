"""
GEÇ-KALMA KAPISI — "yükselmiş ama önünde hâlâ yol olan" adayı DYL yarışına geri alan, KANITLA kendini ayarlayan kural (18 Eki 2026)
=================================================================================================================================
Sorun: router'ın 'geç kalınmış' tanımı çok sert (gün > %1.8, RSI > 56, zirveden > %1.2 düşüş, mum tepesi, 1s/4s ivme). Gün içinde %6 yükselmiş
ama önünde %10 yolu olan varlık podyuma hiç giremiyordu (AMPUSDT vakası: DYL #13 'GEÇ KALINDI', arena doldurmasında yakalandı).
Kanıt (VPS arena, 3 gün, 501 kapanan kripto): geç-kalınmış doldurma isabet %37 / net -0.50 (n=27) vs elit %19.5 / -0.64 (n=174) ->
yön destekleyici, büyüklük anlamsız. Bu yüzden kural kalıcı olarak değil, DENEME olarak açılır ve botun kendi sonuçlarıyla yönetilir:
  * Aday (late_runway): geç kalınmış + giriş izni + kripto + gerçek yol >= LATE_RUNWAY_MIN + RSI < LATE_RSI_MAX + tuzak/panik değil.
  * Mod DENEME (başlangıç): aday podyuma alınır (late_override=True, ölçüm için işaretli). Veto'lar (olasılık alanı, veri bloklu) yine bağlar.
  * Mod SIKI (otomatik): arena kanıtı geç adayların elitten KÖTÜ olduğunu gösterirse (n>=30, >=3 gün, küme Welch t <= -baraj) override kapanır.
  * Mod GEVŞEK (otomatik): elitten İYİ (t >= baraj) ise override açık kalır ve yol eşiği LATE_RUNWAY_RELAXED'e iner.
  * LATE_RELAX ortam değişkeni: auto (varsayılan) | on | off.
Bu modül gerçek emir vermez; DYL sırası ve gölge arena seçimini etkiler (otonom gerçek alım ayrı kapıyla kapalı).
"""
from __future__ import annotations

import json
import os
import statistics
import threading
import time
from typing import Any, Dict, List, Optional

LATE_RUNWAY_MIN = 3.0          # kullanıcı hedefi: "en az %3-%4 daha yükselecek" -> önünde >= %3 gerçek yol (ATR payı ile duvarın küçüğü)
LATE_RUNWAY_RELAXED = 2.0
LATE_RSI_MAX = 72.0
# PUAN TABANI (18 Eki, kullanıcı: "güven skoru az olan en başta olmasın"): kapı yalnız yol/faza bakıyordu; puanı 29 olan aday
# podyumda 67 puanlı adayın önüne geçiyordu. Tahta: kripto podyum-dışı en yüksek puan 54-67 aralığında. 45 bir TAHMİN; kanıtla ayarlanacak.
LATE_SCORE_MIN = 45.0
BAD_PHASES = {"TRAP_DISTRIBUTION", "PANIC_DUMP"}
MIN_N, MIN_DAYS = 30, 3
CACHE_S = 600.0
PICKS_PATH = os.path.join("data", "darwin_arena_picks.json")

_lock = threading.Lock()
_cache: Dict[str, Any] = {"ts": 0.0, "status": None}


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def is_late_group(p: Dict[str, Any]) -> bool:
    """Arena kaydı 'geç kalınmış aday' mı: kapının podyuma aldığı (late_override) ya da doldurmanın geç işaretli örneği."""
    return bool(p.get("late_override") or (p.get("fill") and p.get("late") and not p.get("flash_slot")))


def is_elite(p: Dict[str, Any]) -> bool:
    return not p.get("fill") and not p.get("late_override")


def _clusters(rows: List[Dict[str, Any]]) -> List[float]:
    cl: Dict[Any, List[float]] = {}
    for r in rows:
        cl.setdefault((r.get("symbol"), int((_f(r.get("closed_ts")) or 0.0) // 86400)), []).append(float(r["net_pct"]))
    return [sum(v) / len(v) for v in cl.values()]


def _welch(a: List[float], b: List[float]) -> Optional[float]:
    if len(a) < 3 or len(b) < 3:
        return None
    va, vb = statistics.variance(a), statistics.variance(b)
    se = (va / len(a) + vb / len(b)) ** 0.5
    return (statistics.fmean(a) - statistics.fmean(b)) / se if se > 0 else None


def evaluate(closed: List[Dict[str, Any]]) -> Dict[str, Any]:
    """SAF: kapanan arena kayıtlarından (kripto) mod hükmü."""
    from services.engine.trial_bar import required_t
    rows = [p for p in closed if p.get("group") == "CRYPTO" and _f(p.get("net_pct")) is not None]
    late = [p for p in rows if is_late_group(p)]
    elite = [p for p in rows if is_elite(p)]
    cl_l, cl_e = _clusters(late), _clusters(elite)
    days = len({int((_f(p.get("closed_ts")) or 0.0) // 86400) for p in late})
    t = _welch(cl_l, cl_e)
    need = required_t(2)
    out = {"late_n": len(late), "late_clusters": len(cl_l), "late_days": days, "elite_n": len(elite),
           "late_net": round(statistics.fmean(p["net_pct"] for p in late), 3) if late else None,
           "elite_net": round(statistics.fmean(p["net_pct"] for p in elite), 3) if elite else None,
           "late_hit_pct": round(100.0 * sum(1 for p in late if p.get("win")) / len(late), 1) if late else None,
           "elite_hit_pct": round(100.0 * sum(1 for p in elite if p.get("win")) / len(elite), 1) if elite else None,
           "t": None if t is None else round(t, 2), "need_t": need}
    if len(late) < MIN_N or days < MIN_DAYS or t is None:
        out["mode"], out["why"] = "DENEME", f"kanıt birikiyor (n={len(late)}/{MIN_N}, gün {days}/{MIN_DAYS}): geç-ama-yolu-var adayı yarışta, ölçülüyor"
    elif t <= -need:
        out["mode"], out["why"] = "SIKI", f"geç adaylar elitten kötü (t={t:.2f} <= -{need}): 'yüksekten alınmaz' kuralı geri geldi"
    elif t >= need:
        out["mode"], out["why"] = "GEVŞEK", f"geç adaylar elitten iyi (t={t:.2f} >= {need}): yol eşiği %{LATE_RUNWAY_RELAXED:g}'e indi"
    else:
        out["mode"], out["why"] = "DENEME", f"fark anlamsız (t={t:.2f}): deneme sürüyor"
    return out


def status(now: Optional[float] = None, picks_path: str = PICKS_PATH) -> Dict[str, Any]:
    now = time.time() if now is None else now
    forced = os.getenv("LATE_RELAX", "auto").strip().lower()
    with _lock:
        if _cache["status"] is None or now - _cache["ts"] > CACHE_S:
            try:
                with open(picks_path, encoding="utf-8") as fh:
                    closed = (json.load(fh) or {}).get("closed") or []
            except Exception:
                closed = []
            _cache["status"], _cache["ts"] = evaluate(closed), now
        st = dict(_cache["status"])
    if forced in ("on", "off"):
        st["mode"] = "GEVŞEK" if forced == "on" else "SIKI"
        st["why"] = f"elle ayar (LATE_RELAX={forced})"
    st["active"] = st["mode"] != "SIKI"
    st["runway_min"] = LATE_RUNWAY_RELAXED if st["mode"] == "GEVŞEK" else LATE_RUNWAY_MIN
    return st


def candidate(m: Dict[str, Any], runway_min: float = LATE_RUNWAY_MIN) -> bool:
    """SAF: satır 'geç kalınmış ama önünde gerçek yol var' adayı mı."""
    late = bool(m.get("is_late_fomo")) or m.get("momentum_phase") == "LATE_MOMENTUM"
    rr, rsi = _f(m.get("runway_real")), _f(m.get("rsi"))
    score = _f(m.get("rank_key"))
    if score is None:
        score = _f(m.get("confidence_score"))
    return bool(late and not m.get("podium_eligible") and str(m.get("market")) == "CRYPTO"
                and score is not None and score >= LATE_SCORE_MIN
                and m.get("decision_gate") == "ALLOW_ENTRY" and not m.get("is_reversal")
                and m.get("momentum_phase") not in BAD_PHASES
                and rr is not None and rr >= runway_min and (rsi is None or rsi < LATE_RSI_MAX))


def apply(m: Dict[str, Any], st: Optional[Dict[str, Any]] = None) -> bool:
    """Aday satırı işaretler (late_runway); kapı açıksa podyuma alır (late_override). Dönen: podyuma alındı mı."""
    st = st or status()
    m["late_runway"] = candidate(m, st["runway_min"])
    if not (m["late_runway"] and st["active"]):
        return False
    m["late_override"] = True
    m["was_late"] = True
    # Rütbe sıralamada puandan önce gelir; geç aday rütbe 1'de kalırsa podyum-uygun olsa da listenin dibinde kalırdı (kapı göstermelik olurdu).
    # Podyum asgarisi rütbe 2'ye alınır: rütbe 2'nin İÇİNDE kendi (FOMO tavanlı) puanıyla yarışır, VCP/füze rütbelerinin önüne geçmez.
    m["tier_was"] = m.get("tier")
    m["tier"] = max(int(m.get("tier") or 0), 2)
    m["podium_eligible"] = True
    m["is_late_fomo"] = False
    m["reason"] = (f"🔁 GEÇ AMA YOLU VAR (önünde %{float(m['runway_real']):.1f} gerçek yol; kapı {st['mode']}: {st['why']}) | "
                   + str(m.get("reason") or ""))
    return True
