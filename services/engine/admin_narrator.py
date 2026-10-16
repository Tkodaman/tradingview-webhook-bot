"""
ADMİN ANLATICISI — botun iç kararını admin'e tek, zengin ve TUTARLI bir cümle akışıyla anlatır (düşünce akışı / yakın takip)
=========================================================================================================================
Eski mesajlar parça parçaydı ve birbiriyle çelişebiliyordu ("güvenle işleme sokuyorum" -> aynı saniyede "Darwin reddetti").
Bu modül bir adayın son kararını TEK mesajda toplar:
  * Gördüğüm   : skor/baraj, hacim, XR, RSI, 24s değişim
  * Router     : canlı matrisin görüşü (tier, faz, sıra, geç kalınmış mı) — iki karar mercii çelişiyorsa açıkça söylenir
  * Piyasa     : senaryo oyun kitabı (senaryo/duruş) ve ham rejim
  * Karar      : hangi kapı, neden
  * Ne değişirse: girişi açacak somut koşul (ölçülebilir eşik)
  * Şimdi      : ne yapıyorum (gölgede izliyorum, yakın takip, girdim…)
Saf biçimlendirme (compose) + hata yutan bağlam okuyucular. Uydurma yok: okunamayan alan yazılmaz.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

_Y = "color:#facc15;font-weight:bold"   # sayı vurgusu
_G = "color:#4ade80;font-weight:bold"
_R = "color:#f87171;font-weight:bold"


def _n(v: Any, fmt: str = "{:.2f}") -> Optional[str]:
    try:
        return fmt.format(float(v))
    except (TypeError, ValueError):
        return None


def router_view(sym: str) -> Dict[str, Any]:
    """Canlı matrisin bu varlık için görüşü (yoksa boş: uydurulmaz)."""
    try:
        from services.engine.rank_bridge import get_row
        r = get_row(sym, max_age=300.0) or {}
    except Exception:
        r = {}
    if not r:
        return {}
    return {"tier": r.get("tier"), "phase": r.get("momentum_phase"), "rank": r.get("rank_index"), "late": bool(r.get("is_late_fomo")),
            "podium": bool(r.get("podium_eligible")), "htf": (r.get("mtf") or {}).get("htf")}


def scenario_view(market: str) -> Dict[str, Any]:
    try:
        from services.engine.scenario_playbook import scenario_playbook
        p = scenario_playbook.get(market)
        st = scenario_playbook.state.get(str(market).upper()) or {}
        return {"scenario": p["scenario"], "posture": p["posture"], "raw": st.get("raw")}
    except Exception:
        return {}


def compose(sym: str, verdict: str, *, facts: Dict[str, Any], gate: str = "", reason: str = "", need: str = "",
            now: str = "", router: Optional[Dict[str, Any]] = None, scenario: Optional[Dict[str, Any]] = None,
            momentum_view: bool = False) -> str:
    """Tek mesaj (HTML, panel düşünce akışı). verdict: 'GİRDİM' / 'BEKLİYORUM' / 'REDDETTİM' / 'YAKIN TAKİP' vb."""
    seen: List[str] = []
    sc, req = _n(facts.get("score"), "{:.1f}"), _n(facts.get("required"), "{:.1f}")
    if sc:
        seen.append(f"skor <span style='{_Y}'>{sc}</span>" + (f" (baraj {req})" if req else ""))
    for key, lab, fmt in (("vol", "hacim", "{:.2f}x"), ("xr", "XR", "{:.2f}"), ("rsi", "RSI", "{:.0f}"), ("chg", "24s", "%{:+.2f}")):
        v = _n(facts.get(key), fmt)
        if v:
            seen.append(f"{lab} <span style='{_Y}'>{v}</span>")
    parts = [f"Admin, <b>{sym}</b> — <span style='{_G if verdict.startswith('GİRDİM') else _R if verdict.startswith(('RED', 'GİRMİYORUM')) else _Y}'>{verdict}</span>."]
    if seen:
        parts.append("Gördüğüm: " + ", ".join(seen) + ".")
    rv = router or {}
    if rv:
        rtxt = f"Canlı matris: tier {rv.get('tier')}, faz {rv.get('phase') or '?'}" + (f", sıra {rv.get('rank')}" if rv.get("rank") else "")
        rtxt += ", geç kalınmış" if rv.get("late") else (", podyuma uygun" if rv.get("podium") else ", podyum dışı")
        if momentum_view and (rv.get("late") or not rv.get("podium")):
            rtxt += " — <i>iki görüş çelişiyor: ben momentumu güçlü görüyorum, matris 'yüksekten alınmaz' diyor</i>"
        parts.append(rtxt + ".")
    sv = scenario or {}
    if sv.get("scenario"):
        parts.append(f"Piyasa: {sv['scenario']} / {sv.get('posture')}" + (f" (ham rejim {sv['raw']})" if sv.get("raw") else "") + ".")
    if gate or reason:
        parts.append(f"Karar kapısı: <b>{gate}</b>" + (f" — {reason}" if reason else "") + ".")
    if need:
        parts.append(f"Ne değişirse girerim: <span style='{_Y}'>{need}</span>.")
    if now:
        parts.append(f"Şimdi: {now}.")
    return " ".join(parts)


def narrate(stream: Any, title: str, sym: str, verdict: str, market: str, level: str = "INFO", cooldown_sec: int = 300, **kw) -> None:
    """Düşünce akışına yaz (hata akışı durdurmaz)."""
    try:
        msg = compose(sym, verdict, router=kw.pop("router", None) or router_view(sym),
                      scenario=kw.pop("scenario", None) or scenario_view(market), **kw)
        stream.add_throttled(title, sym, msg, level, cooldown_sec=cooldown_sec)
    except Exception:
        pass
