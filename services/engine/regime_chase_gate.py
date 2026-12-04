"""
REJİME DUYARLI KOVALAMA KAPISI — ısınmış / geç kripto adayını yalnız KANITLI rejim + bileşen ikilisinde podyumdan çıkarır (4 Ara 2026)
====================================================================================================================================
Bileşenler (giriş anı, kanıttaki arena tanımlarıyla birebir):
  rsi   : RSI (rsi_mtf, yoksa rsi; 0.4·RSI15 + 0.6·RSI60 harmanı) > 55
  late  : late_override (geç-kalma kapısının podyuma aldığı) ya da arena 'late' bayrağı
  chg24 : günlük değişim (TradingView 'change', UTC gün başından) > %1.5            -> yalnız GÖZLEM
  late_wide : router is_late_fomo / was_late                                         -> yalnız GÖZLEM
              (arena 'late' kümesi is_late_fomo + late_override + ivme-bloklu doldurmayı birlikte içeriyordu; canlıda
               zorlama, ölçülen etkinin en net olduğu late_override ile sınırlı, geniş bayrak etiketlenip ileri veride sınanır)

Kanıt (Darwin arena, 23 Eki - 25 Kas 2026, 7.106 kapanan kripto; konsey B denetimi):
  MEGA_BULL  : RSI>55 farkı -0.36 (gün-küme %95 GA -0.46..-0.24), eşik 50-65 düz, iki yarıda tutarlı; geç -0.21.
               Tüm bileşenler (K) sembol×gün Welch p=0.0005 (Holm 0.002). 24s bileşeni dalga içinde ~0, sabit-etkili OLS'de ters
               işaretli -> ZORLANMAZ. Zorlanan: rsi + late.
  CHOPPY     : Holm sonrası anlamsız (0.11-0.17), medyan farkı ~0 (kuyruk), bir çeyrekte işaret dönüyor -> GÖZLEM
               (yalnız-late -0.30 [-0.59,-0.03] post-hoc bulundu; ileri veride doğrulanınca ENFORCE'a eklenebilir).
  TRENDING_BULL, PANIC_CRASH, diğerleri: etki yok/tutarsız -> GÖZLEM.
  Büyüklük: kapı sonrası kalan brüt ~0, maliyet ~0.40 -> KÂR kuralı DEĞİL, kayıp azaltıcı negatif filtre.

Kararlılık (konsey A denetimi):
  * Rejim kilidi: zorlanan rejimden çıkınca kapı LATCH_S (30 dk) daha zorlamayı sürdürür (rejim 5 dk'da bir yeniden hesaplanıyor,
    TRENDING_BULL şeridinde gidip geliyordu -> podyum/entry_ready toplu titremesi).
  * RSI histerezisi: RSI ile engellenen sembol HOLD_S (10 dk) içinde RSI <= RSI_MAX - RSI_HYST'e inmeden serbest kalmaz.
  * Etiketler (regime_chase, regime_chase_enf, regime_chase_why) rank_bridge, board ve arena kaydına taşınır (ölçüm sürer).
  * Tüm giriş yolları kapıya uyar (denetim A2): horizon_book.maturity (tek otonom huni) ve initiative_ledger.eligible
    regime_chase_enf satırı reddeder; kapı classic_podium'u da düşürür.

Reddedilenler: sembol karantinası (ters), PANIC_CRASH giriş kesimi, 15. dk teyitli giriş. İzlenen (sınırda): TSİ 21-23 saatleri
(gün-küme GA [-0.40,-0.02] ama gün-içi eşleşik p=0.12) -> satıra 'hour_watch' bayrağı, zorlama yok.

Mod (REGIME_CHASE_GATE): auto (varsayılan) | all (her rejimde rsi+late) | off (yalnız işaretle).
Yeniden doğrulama: tools/regime_chase_report.py (kaynak ayrımlı, dalga içi eşleşik, gün-küme bootstrap).
"""
from __future__ import annotations

import math
import os
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

CHG24_MAX = 1.5
RSI_MAX = 55.0
RSI_HYST = 2.0
HOLD_S = 600.0
try:
    LATCH_S = float(os.getenv("REGIME_CHASE_LATCH_S", "1800") or 1800)
except ValueError:
    LATCH_S = 1800.0
WATCH_HOURS_TRT = (21, 22, 23)
ENFORCE: Dict[str, frozenset] = {"MEGA_BULL": frozenset({"rsi", "late"})}
ENFORCE_ALL = frozenset({"rsi", "late"})
ENFORCE_REGIMES = frozenset(ENFORCE)          # geri uyum
TRT = timezone(timedelta(hours=3))

_lock = threading.Lock()
_latch: Dict[str, Any] = {"until": 0.0, "reg": ""}
_hot: Dict[str, float] = {}
_stats: Dict[str, Any] = {"ts": 0.0, "regime": "", "effective": "", "enforced": [], "removed": 0, "marked": 0, "eligible_left": None}


def _f(v: Any) -> Optional[float]:
    """Sonlu sayı ya da None (NaN/inf/metin/bool 'ölçülmedi' sayılır)."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _flag(v: Any) -> bool:
    """Bayrak: True / sıfırdan farklı sayı / 'true','1','yes','evet'. 'false' gibi metin bayrak sayılmaz."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v == v and v != 0
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes", "evet")
    return False


def _norm_mode(m: Any) -> str:
    m = str(m or "auto").strip().lower()
    return m if m in ("auto", "all", "off") else "auto"


def mode() -> str:
    return _norm_mode(os.getenv("REGIME_CHASE_GATE", "auto"))


def current_regime() -> str:
    try:
        from services.engine.autonomous_council import autonomous_council
        return str(autonomous_council.current_state.get("active_regime", "") or "").upper()
    except Exception:
        return ""


def _rsi_of(m: Dict[str, Any]) -> Optional[float]:
    r = _f(m.get("rsi_mtf"))
    return r if r is not None else _f(m.get("rsi"))


def components(m: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Durumsuz (saf) bileşenler: [(ad, açıklama)]. Ölçülmemiş alan bileşen üretmez."""
    out: List[Tuple[str, str]] = []
    rsi = _rsi_of(m)
    if rsi is not None and rsi > RSI_MAX:
        out.append(("rsi", f"RSI {rsi:.0f}"))
    if _flag(m.get("late_override")) or _flag(m.get("late")):
        out.append(("late", "geç"))
    elif _flag(m.get("is_late_fomo")) or _flag(m.get("was_late")):
        out.append(("late_wide", "geç(geniş)"))
    chg = _f(m.get("change_pct"))
    if chg is not None and chg > CHG24_MAX:
        out.append(("chg24", f"gün %{chg:+.1f}"))
    return out


def chase_reasons(m: Dict[str, Any]) -> List[str]:
    """Geri uyum: açıklama listesi (durumsuz)."""
    return [t for _, t in components(m)]


def effective_regime(regime: str, now: Optional[float] = None) -> str:
    """Rejim kilidi: zorlanan rejime girişte hemen; çıkışta LATCH_S boyunca son zorlanan rejim geçerli kalır."""
    now = time.time() if now is None else now
    reg = str(regime or "").strip().upper()
    with _lock:
        if reg in ENFORCE:
            _latch.update(until=now + LATCH_S, reg=reg)
            return reg
        if now < float(_latch["until"]) and _latch["reg"]:
            return str(_latch["reg"])
    return reg


def enforced_set(regime: str, gate_mode: Optional[str] = None) -> frozenset:
    gm = _norm_mode(gate_mode) if gate_mode is not None else mode()
    if gm == "off":
        return frozenset()
    if gm == "all":
        return ENFORCE_ALL
    return ENFORCE.get(str(regime or "").strip().upper(), frozenset())


def enforced_in(regime: str, gate_mode: Optional[str] = None) -> bool:
    return bool(enforced_set(regime, gate_mode))


def _hour_watch(now: float) -> bool:
    return datetime.fromtimestamp(now, TRT).hour in WATCH_HOURS_TRT


def apply(rows: Iterable[Dict[str, Any]], regime: Optional[str] = None, gate_mode: Optional[str] = None,
          now: Optional[float] = None, latch: bool = True) -> int:
    """Kripto satırlarını işaretler; zorlanan (rejim, bileşen) ikilisinde podyum-uygun satırı podyumdan çıkarır.
    Dönen: çıkarılan sayısı. Satır alanları: regime_chase (herhangi bileşen), regime_chase_enf (zorlandı), regime_chase_why, hour_watch."""
    now = time.time() if now is None else float(now)
    raw = str(regime if regime is not None else current_regime() or "").strip().upper()
    reg = effective_regime(raw, now) if latch else raw
    enf = enforced_set(reg, gate_mode)
    hw = _hour_watch(now)
    n = marked = left = 0
    for m in rows:
        if str(m.get("market") or "").upper() != "CRYPTO" or m.get("is_reversal"):
            continue
        m["hour_watch"] = hw
        comps = components(m)
        sym = str(m.get("symbol") or "")
        # RSI histerezisi: yakın zamanda RSI ile engellenen sembol eşiğin biraz altına inmeden serbest kalmaz
        if "rsi" in enf and sym and not any(c == "rsi" for c, _ in comps):
            with _lock:
                t_hot = _hot.get(sym)
            rsi = _rsi_of(m)
            if t_hot is not None and now - t_hot < HOLD_S and rsi is not None and rsi > RSI_MAX - RSI_HYST:
                comps.append(("rsi", f"RSI {rsi:.0f} (soğuma bekleniyor)"))
        m["regime_chase"] = bool(comps)
        hit = [t for c, t in comps if c in enf]
        m["regime_chase_enf"] = bool(hit)
        if not comps:
            m.pop("regime_chase_why", None)
            if m.get("podium_eligible"):
                left += 1
            continue
        marked += 1
        m["regime_chase_why"] = [t for _, t in comps]
        if sym and "rsi" in enf and any(c == "rsi" and "soğuma" not in t for c, t in comps):
            with _lock:
                _hot[sym] = now
        if hit and m.get("podium_eligible"):
            m["podium_eligible"] = False
            m["entry_ready"] = False
            m["classic_podium"] = False      # horizon_book / signal_map / board bayat klasik podyumu okumasın (denetim A2-K1)
            if m.get("flash_priority") or m.get("flash_override"):
                m["flash_priority"] = False
                m["flash_vetoed"] = True
                m.pop("flash_override", None)
            lab = reg or "rejim?"
            if reg != raw:
                lab += f" kilidi, şimdi {raw or '?'}"
            m["reason"] = f"🧭 REJİM KOVALAMA KAPISI ({lab}: {', '.join(hit)}) | " + str(m.get("reason") or "")
            n += 1
        elif m.get("podium_eligible"):
            left += 1
    with _lock:
        for s in [s for s, t in _hot.items() if now - t > 4 * HOLD_S]:
            _hot.pop(s, None)
        _stats.update(ts=now, regime=raw, effective=reg, enforced=sorted(enf), removed=n, marked=marked, eligible_left=left)
    return n


def stats() -> Dict[str, Any]:
    with _lock:
        return dict(_stats)


def reset_state() -> None:
    """Testler için: kilit ve histerezis belleğini sıfırlar."""
    with _lock:
        _latch.update(until=0.0, reg="")
        _hot.clear()


# ---------------------------------------------------------------------------------------------------------- yeniden doğrulama
def _rows_for_eval(closed: List[Dict[str, Any]], before_ts: Optional[float] = None, after_ts: Optional[float] = None):
    out = []
    for r in closed:
        if not isinstance(r, dict) or str(r.get("group") or "").upper() != "CRYPTO":
            continue
        if r.get("flash_slot") or r.get("probe"):      # kaynak karışmasın (konsey A #6)
            continue
        net, ts = _f(r.get("net_pct")), _f(r.get("opened_ts"))
        if net is None or ts is None:
            continue
        if before_ts is not None and ts >= before_ts:
            continue
        if after_ts is not None and ts < after_ts:
            continue
        ctx = r.get("ctx") if isinstance(r.get("ctx"), dict) else {}
        council = r.get("council") if isinstance(r.get("council"), dict) else {}
        row = {"change_pct": ctx.get("chg_24h"), "rsi": ctx.get("rsi"), "late": r.get("late"), "late_override": r.get("late_override")}
        comps = {c for c, _ in components(row)}
        out.append({"reg": str(council.get("regime") or "").upper(), "ts": ts, "net": net, "comps": comps,
                    "src": "fill" if r.get("fill") else "main", "cycle": str(r.get("cycle_id") or ""),
                    "day": int(ts // 86400)})
    return out


def _mean(v: List[float]) -> Optional[float]:
    return sum(v) / len(v) if v else None


def evaluate(closed: List[Dict[str, Any]], min_n: int = 300, comps: Optional[Iterable[str]] = None,
             before_ts: Optional[float] = None, after_ts: Optional[float] = None, boot: int = 0, seed: int = 20261204) -> Dict[str, Any]:
    """Rejim başına: kural (varsayılan: o rejimde zorlanan bileşenler, yoksa rsi+late) uyan - uymayan net farkı.
    diff_halves: zaman yarıları; diff_src: kaynak (main/fill) içi; paired_cycle: aynı dalga içi eşleşik ortalama;
    boot_ci: gün-küme bootstrap %95 GA (boot>0 ise). 'supported' = iki yarı negatif VE (boot varsa) GA üst ucu < 0."""
    rows = _rows_for_eval(closed, before_ts, after_ts)
    out: Dict[str, Any] = {}
    for reg in sorted({x["reg"] for x in rows}):
        g = sorted((x for x in rows if x["reg"] == reg), key=lambda x: x["ts"])
        if len(g) < min_n:
            continue
        rule = frozenset(comps) if comps is not None else (ENFORCE.get(reg) or ENFORCE_ALL)
        for x in g:
            x["k"] = bool(x["comps"] & rule)

        def diff(part):
            a = [x["net"] for x in part if x["k"]]
            b = [x["net"] for x in part if not x["k"]]
            return round(_mean(a) - _mean(b), 3) if len(a) >= 20 and len(b) >= 20 else None

        half = len(g) // 2
        halves = [diff(g[:half]), diff(g[half:])]
        by_src = {s: diff([x for x in g if x["src"] == s]) for s in ("main", "fill")}
        cyc: Dict[str, List[dict]] = {}
        for x in g:
            cyc.setdefault(x["cycle"], []).append(x)
        pd_ = []
        for v in cyc.values():
            a = [x["net"] for x in v if x["k"]]
            b = [x["net"] for x in v if not x["k"]]
            if a and b:
                pd_.append(_mean(a) - _mean(b))
        ci = None
        if boot > 0:
            days: Dict[int, List[dict]] = {}
            for x in g:
                days.setdefault(x["day"], []).append(x)
            keys = list(days)
            rng = random.Random(seed)
            ds = []
            for _ in range(boot):
                samp = [x for k in (rng.choice(keys) for _ in keys) for x in days[k]]
                d = diff(samp)
                if d is not None:
                    ds.append(d)
            if len(ds) >= 20:
                ds.sort()
                ci = [round(ds[int(0.025 * len(ds))], 3), round(ds[max(0, int(0.975 * len(ds)) - 1)], 3)]
        supported = all(d is not None and d < 0 for d in halves) and (ci is None or ci[1] < 0)
        out[reg] = {"n": len(g), "rule": sorted(rule), "k_share": round(sum(x["k"] for x in g) / len(g), 3),
                    "diff_halves": halves, "diff_src": by_src,
                    "paired_cycle": round(_mean(pd_), 3) if pd_ else None, "paired_n": len(pd_),
                    "boot_ci": ci, "supported": supported, "enforced_now": reg in ENFORCE}
    return out
