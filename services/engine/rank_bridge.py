"""
RANK KÖPRÜSÜ — Canlı matris (market_router) sıralamasını Darwin Arena / Turnuva ile TEK KAYNAĞA bağlar.

Sorun: Router `confidence_score/tier/runway_pct` üretiyor; arena ise `confidence/hedef_pct` alanlarını arıyordu
(hiç bulamıyor, 50 sabit varsayıyordu) ve kendi momentum terimiyle YÜKSELMİŞ varlıkları ödüllendiriyordu.
Sonuç: podyumda görünen ile arenanın seçtiği ayrışıyordu. Köprü router'ın son sıralamasını yayınlar;
arena bunu taze ise (varsayılan 120 sn) kullanır, değilse kendi puanına düşer.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Iterable, Optional

_lock = threading.Lock()
_state: Dict[str, Any] = {"ts": 0.0, "rows": {}, "top4": {}, "churn": []}
CHURN_KEEP = 30

FIELDS = ("tier", "confidence_score", "rank_key", "runway_pct", "momentum_phase", "decision_gate",
          "peak_drawdown_pct", "is_late_fomo", "is_coiled_spring", "podium_eligible", "market", "rank_index", "mtf", "accel",
          "tape", "tape_block", "rs_4h", "squeeze_pct", "squeeze_min", "squeeze_src", "catalyst", "plan",
          "runway_real", "runway_wall", "runway_wall_swing", "persist_s", "cell_pts", "rank_delta", "entry_ready", "is_continuation",
          "band", "pfield", "chase_block", "is_flash", "late_runway", "late_override", "rsi", "darwin_boost",
          "regime_chase", "regime_chase_enf", "regime_chase_why", "hour_watch")


def publish(items: Iterable[Dict[str, Any]], now: Optional[float] = None) -> int:
    rows = {}
    for it in items:
        sym = str(it.get("symbol", "")).upper()
        if sym and it.get("is_reversal") and sym in rows:
            continue                      # DİP AVCISI kopya satırı: gerçek satırın (mtf, tier...) üstüne yazılmaz
        if sym:
            rows[sym] = {k: it.get(k) for k in FIELDS}
            rows[sym]["symbol"] = sym
    # Sıra oynaklığı (churn): her piyasanın podyum-uygun ilk 4'ü bir önceki yayına göre ne kadar değişti
    top4: Dict[str, list] = {}
    for r in sorted(rows.values(), key=lambda x: (x.get("rank_index") or 9999)):
        if r.get("podium_eligible") and len(top4.setdefault(str(r.get("market")), [])) < 4:
            top4[str(r.get("market"))].append(r)
    cur = {m: [x for x in (v if isinstance(v, list) else [])] for m, v in top4.items()}
    with _lock:
        prev = _state.get("top4", {})
        for m_, lst in cur.items():
            a = {x_.get("symbol") for x_ in prev.get(m_, [])} if prev.get(m_) else None
            b = {x_.get("symbol") for x_ in lst}
            if a is not None and (a or b):
                _state["churn"].append((m_, round(1.0 - len(a & b) / max(1, len(a | b)), 3)))
        _state["churn"] = _state["churn"][-CHURN_KEEP * 3:]
        _state["top4"] = {m_: [{"symbol": x_.get("symbol")} for x_ in lst] for m_, lst in cur.items()}
        _state["rows"] = rows
        _state["ts"] = now if now is not None else time.time()
    return len(rows)


def is_fresh(max_age: float = 120.0, now: Optional[float] = None) -> bool:
    now = now if now is not None else time.time()
    with _lock:
        return bool(_state["rows"]) and (now - _state["ts"]) <= max_age


def all_rows(max_age: float = 120.0, now: Optional[float] = None) -> list:
    """Son yayının tüm satırlarının kopyası; bayatsa boş (kâr teşhisi hunisi bunu kullanır, sayı uydurmaz)."""
    if not is_fresh(max_age, now):
        return []
    with _lock:
        return [dict(r) for r in _state["rows"].values()]


def get_row(symbol: str, max_age: float = 120.0, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    if not is_fresh(max_age, now):
        return None
    with _lock:
        return _state["rows"].get(str(symbol).upper())


def top(n: int = 3, eligible_only: bool = True, exclude: Iterable[str] = (), max_age: float = 120.0,
        now: Optional[float] = None) -> list:
    """Paneldeki dinamik listenin ilk sıraları (piyasa içi rank_index'e göre). Bayatsa boş: başka sıralama uydurulmaz."""
    if not is_fresh(max_age, now):
        return []
    ex = {str(s).upper() for s in exclude}
    with _lock:
        rows = [dict(r) for r in _state["rows"].values()]
    rows = [r for r in rows if r.get("rank_index") and r.get("symbol") not in ex and (r.get("podium_eligible") or not eligible_only)]
    rows.sort(key=lambda r: (int(r.get("rank_index") or 9999), -float(r.get("confidence_score") or 0)))
    return rows[:n]


def clear() -> None:
    with _lock:
        _state["rows"] = {}
        _state["ts"] = 0.0
        _state["top4"] = {}
        _state["churn"] = []


def snapshot(now: Optional[float] = None) -> Dict[str, Any]:
    """Canlı adalet denetimi için özet (podyum-uygun sayıları, 95 tavan eşitliği, bloklu, oynaklık)."""
    now = now if now is not None else time.time()
    with _lock:
        rows = list(_state["rows"].values())
        age = None if not _state["ts"] else round(now - _state["ts"], 1)
        churn = list(_state["churn"])
        top4 = dict(_state["top4"])
    per: Dict[str, Any] = {}
    for r in rows:
        m_ = str(r.get("market"))
        d = per.setdefault(m_, {"total": 0, "eligible": 0, "blocked": 0, "late": 0, "clamp_ties": 0, "tiers": {}, "tape": None, "tape_blocked": 0})
        d["total"] += 1
        d["eligible"] += 1 if r.get("podium_eligible") else 0
        d["blocked"] += 1 if r.get("decision_gate") != "ALLOW_ENTRY" else 0
        d["late"] += 1 if r.get("is_late_fomo") else 0
        d["tape"] = r.get("tape") or d["tape"]
        d["tape_blocked"] += 1 if r.get("tape_block") else 0
        t = str(r.get("tier"))
        d["tiers"][t] = d["tiers"].get(t, 0) + 1
        if (r.get("confidence_score") or 0) >= 95.0:
            d["clamp_ties"] += 1
    by_m: Dict[str, list] = {}
    for m_, v in churn:
        by_m.setdefault(m_, []).append(v)
    avg = {m_: round(sum(v) / len(v), 3) for m_, v in by_m.items()}
    return {"age_s": age, "fresh": bool(rows) and age is not None and age <= 120, "markets": per,
            "top4": {m_: [x["symbol"] for x in v] for m_, v in top4.items()}, "churn_avg": avg}
