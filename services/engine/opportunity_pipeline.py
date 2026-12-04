"""
FIRSAT OLGUNLAŞMA HATTI — "bu varlık alıma ne kadar yakın, ne eksik?" (18 Eki 2026)
================================================================================
Düşünce akışı ve canlı istihbarat her şeyi tek tek söylüyordu (taker baskısı, rütbe, faz) ama bir varlığın ALIMA giden yolda nerede
durduğunu söylemiyordu; bot "muazzam" derken DYL'de yoktu (AUSDT). Hat, botun KENDİ giriş kapılarını sırayla okur ve her varlığa tek
bir aşama verir; eksik koşulu gerçek sayıyla yazar. Kaynak, DYL ile AYNI satırlardır (market_router -> rank_bridge): iki ekran
birbirinden farklı şey söyleyemez.

Kontrol listesi (sıra önemli; ilk bloklayan 'eksik' olarak yazılır):
  veri       decision_gate != DATA_BLOCKED          (eksik/bayat veri: aşama verilmez)
  kapı       decision_gate == ALLOW_ENTRY
  geç kalma  is_late_fomo değil                     (yükselmiş: geri çekilme beklenir)
  kovalama   chase_block değil                      (son 1 sa en güçlü %20)
  yön        tape_block değil                       (piyasa yönü)
  olasılık   olasılık alanı veto değil              (varlık bu rejimde hedefe stoptan önce gitmiyor)
  yol        runway_real >= eşik (varsayılan %4; OPPORTUNITY_RUNWAY_MIN)  (önündeki duvara kadar yer; ölçülemediyse bilinmiyor, bloklamaz)
  podyum     podium_eligible                        (yalnız yukarıdakiler geçtiyse sorulur)
  hazır      entry_ready                            (kalıcılık: sırada tutunma)
Aşama: hepsi geçti = GİRİŞE HAZIR; tek eksik = RAMAK KALA; iki eksik = OLGUNLAŞIYOR; daha fazlası = İZLEMEDE.
Yakınlık = geçen koşul / sorulan koşul. Akışa YALNIZ aşama değişimi yazılır (tekrar yok); 10 dk'da bir tek satır özet.
Bu modül emir vermez, eşik değiştirmez: yalnız okur ve anlatır. Gerçek TR alımı kanıt kapısıyla kapalıdır (tr_live_entries).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

MIN_RUNWAY = 4.0
STAGES = ("İZLEMEDE", "OLGUNLAŞIYOR", "RAMAK KALA", "GİRİŞE HAZIR")
STAGE_RANK = {s: i for i, s in enumerate(STAGES)}
SUMMARY_EVERY_S = 600.0
SYMBOL_COOLDOWN_S = 900.0
KEEP = 40


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def runway_min() -> float:
    """Yol eşiği: OPPORTUNITY_RUNWAY_MIN ayarı; okunamazsa varsayılan MIN_RUNWAY (eski davranış)."""
    try:
        from core.config import settings
        v = _f(settings.opportunity_runway_min)
        return v if v is not None and v > 0 else MIN_RUNWAY
    except Exception:
        return MIN_RUNWAY


def checklist(row: Dict[str, Any], min_runway: float = MIN_RUNWAY) -> List[Tuple[str, Optional[bool], str]]:
    """(anahtar, geçti mi [None = ölçülemedi], eksikse açıklama). Sayılar satırdaki ölçümden; ölçülmeyen yazılmaz."""
    gate = str(row.get("decision_gate") or "")
    chg = _f(row.get("change_pct"))
    pf = row.get("pfield") or {}
    rw = _f(row.get("runway_real"))
    wall = _f(row.get("runway_wall"))
    out: List[Tuple[str, Optional[bool], str]] = [
        ("veri", gate != "DATA_BLOCKED", "veri kapısı kapalı (eksik ya da bayat veri)"),
        ("kapı", gate == "ALLOW_ENTRY", f"karar kapısı {gate or 'bilinmiyor'}"),
        ("geç kalma", not row.get("is_late_fomo"),
         "yükselmiş; geri çekilme bekleniyor" + (f" (gün %{chg:+.1f})" if chg is not None else "")),
        ("kovalama", not row.get("chase_block"), "son 1 saatin en güçlü %20'sinde (kovalama)"),
        ("rejim kovalama", not row.get("regime_chase_enf"),
         "rejim kovalama kapısı: " + ", ".join(str(x) for x in (row.get("regime_chase_why") or [])) if row.get("regime_chase_enf") else ""),
        ("yön", not row.get("tape_block"), f"piyasa yönü {row.get('tape') or 'zayıf'}"),
        ("olasılık", not pf.get("veto"),
         (f"olasılık alanı: P(hedef önce) %{pf['p_tp_first'] * 100:.0f} < başabaş %{pf['breakeven'] * 100:.0f} (n={pf.get('n')})"
          if pf.get("p_tp_first") is not None and pf.get("breakeven") is not None else "olasılık alanı veto")),
        ("yol", None if rw is None else rw >= min_runway,
         (f"yol %{rw:.1f} < %{min_runway:g}" + (f" (direnç %{wall:.1f})" if wall is not None else "")) if rw is not None else "yol ölçülemedi"),
    ]
    if all(ok is not False for _, ok, _ in out):
        out.append(("podyum", bool(row.get("podium_eligible")), "podyuma uygun değil (rütbe/güven barajı)"))
        if row.get("podium_eligible"):
            out.append(("hazır", bool(row.get("entry_ready")), "sırada tutunma (kalıcılık) bekleniyor"))
    return out


def assess(row: Dict[str, Any], min_runway: float = MIN_RUNWAY) -> Optional[Dict[str, Any]]:
    """Tek satırın aşaması. Kapalı piyasa, ters (dip avcısı kopyası) ya da sembolsüz satır None."""
    sym = str(row.get("symbol") or "")
    if not sym or row.get("is_reversal") or row.get("is_market_open") is False:
        return None
    cl = checklist(row, min_runway)
    if cl[0][1] is False:
        return None                                              # veri yok: aşama uydurulmaz
    fails = [(k, why) for k, ok, why in cl if ok is False]
    asked = [ok for _, ok, _ in cl if ok is not None]
    stage = STAGES[3] if not fails else STAGES[2] if len(fails) == 1 else STAGES[1] if len(fails) == 2 else STAGES[0]
    rw = _f(row.get("runway_real"))
    return {"symbol": sym, "market": row.get("market"), "stage": stage, "missing": [w for _, w in fails], "missing_keys": [k for k, _ in fails],
            "proximity": round(100.0 * sum(1 for ok in asked if ok) / len(asked)) if asked else None,
            "runway": None if rw is None else round(rw, 2), "rank": row.get("rank_index"), "tier": row.get("tier"),
            "confidence": _f(row.get("confidence_score")), "change_pct": _f(row.get("change_pct")),
            "unknown": [k for k, ok, _ in cl if ok is None]}


class OpportunityPipeline:
    def __init__(self, emit: Any = None):
        self._lock = threading.Lock()
        self._emit = emit
        self.last: Dict[str, str] = {}
        self.last_emit: Dict[str, float] = {}
        self.snapshot: Dict[str, Any] = {"ts": 0.0, "items": [], "counts": {}}
        self._last_summary = 0.0

    def _say(self, category: str, symbol: str, message: str, level: str, blink: bool = False) -> None:
        try:
            if self._emit:
                self._emit(category, symbol, message, level)
                return
            from services.engine.bot_thought_stream import bot_thought_stream
            bot_thought_stream.add_throttled(category=category, symbol=symbol, message=message, level=level, cooldown_sec=60, blink=blink)
        except Exception:
            pass

    def update(self, rows: Iterable[Dict[str, Any]], now: Optional[float] = None, radar: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
        now = now or time.time()
        mr = runway_min()
        rows_list = list(rows)
        items = [a for a in (assess(r, mr) for r in rows_list) if a]
        radar = radar or {}
        for a in items:
            if a["symbol"] in radar:
                a["radar_score"] = radar[a["symbol"]]
        items.sort(key=lambda a: (-STAGE_RANK[a["stage"]], -(a["proximity"] or 0), a["rank"] or 9999))
        counts = {s: sum(1 for a in items if a["stage"] == s) for s in STAGES}
        with self._lock:
            for a in items:
                self._transition(a, now)
            if self._emit is None:                                # üretim yolu; testler gerçek deftere yazmaz
                try:
                    from services.engine.signal_ledger import signal_ledger
                    by_sym = {str(r.get("symbol") or "").upper(): r for r in rows_list}
                    for a in items:
                        if a.get("became_ready"):
                            r = by_sym.get(a["symbol"].upper()) or {}
                            signal_ledger.record("HAZIR", a["symbol"], r.get("price"), r, now)
                except Exception:
                    pass
            seen = {a["symbol"] for a in items}
            for sym in [s for s in self.last if s not in seen]:
                self.last.pop(sym, None)
            self.snapshot = {"ts": now, "items": items[:KEEP], "counts": counts, "min_runway": mr}
            if now - self._last_summary >= SUMMARY_EVERY_S and items:
                self._last_summary = now
                self._say("🧭 Fırsat Hattı", "GLOBAL", summary_text(self.snapshot), "INFO")
        return self.snapshot

    def _transition(self, a: Dict[str, Any], now: float) -> None:
        sym, st = a["symbol"], a["stage"]
        prev = self.last.get(sym)
        self.last[sym] = st
        if prev == st or (prev is None and STAGE_RANK[st] < 2):
            return                                               # ilk görülen yalnız ramak kala/hazır ise yazılır
        if now - self.last_emit.get(sym, 0.0) < SYMBOL_COOLDOWN_S and STAGE_RANK[st] < 3:
            return
        up = prev is None or STAGE_RANK[st] > STAGE_RANK[prev]
        extra = f" Yol radarı adayı (puan {a['radar_score']:+.2f})." if a.get("radar_score") is not None else ""
        facts = " | ".join(x for x in (
            f"yakınlık %{a['proximity']}" if a["proximity"] is not None else "",
            f"yol %{a['runway']}" if a["runway"] is not None else "yol ölçülemedi",
            f"güven %{a['confidence']:.0f}" if a["confidence"] is not None else "",
            f"gün %{a['change_pct']:+.2f}" if a["change_pct"] is not None else "") if x)
        if st == "GİRİŞE HAZIR":
            msg = f"GİRİŞE HAZIR: botun bütün giriş kapıları geçti.{extra} [{facts}] Gerçek TR alımı kanıt kapısıyla kapalı; giriş kâğıtta."
            lvl = "SUCCESS"
        elif st == "RAMAK KALA":
            msg = f"RAMAK KALA — tek eksik: {a['missing'][0]}.{extra} [{facts}]"
            lvl = "WARNING" if up else "INFO"
        elif up:
            msg = f"OLGUNLAŞIYOR — eksikler: {'; '.join(a['missing'])}.{extra} [{facts}]"
            lvl = "INFO"
        else:
            msg = f"{prev} → {st}: {'; '.join(a['missing'][:2]) or 'koşul değişti'}. [{facts}]"
            lvl = "INFO"
        self.last_emit[sym] = now
        if st == "GİRİŞE HAZIR" and up:
            a["became_ready"] = True                              # sinyal defterine (update sonunda) yazılır
        self._say(f"🧭 {st.title()}" if st != "GİRİŞE HAZIR" else "🧭 Girişe Hazır", sym, msg, lvl, blink=(st == "GİRİŞE HAZIR" and up))

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.snapshot)


def summary_text(snap: Dict[str, Any]) -> str:
    c = snap.get("counts") or {}
    items = snap.get("items") or []
    near = [a for a in items if a["stage"] in ("GİRİŞE HAZIR", "RAMAK KALA")][:4]
    head = (f"Hazır {c.get('GİRİŞE HAZIR', 0)} · ramak kala {c.get('RAMAK KALA', 0)} · olgunlaşan {c.get('OLGUNLAŞIYOR', 0)} · "
            f"izlemede {c.get('İZLEMEDE', 0)}.")
    if not near:
        blockers: Dict[str, int] = {}
        for a in items:
            for k in a["missing_keys"][:1]:
                blockers[k] = blockers.get(k, 0) + 1
        top = ", ".join(f"{k} {v}" for k, v in sorted(blockers.items(), key=lambda kv: -kv[1])[:3])
        return head + (f" Alıma yakın varlık yok; en çok bloklayan: {top}." if top else "")
    return head + " En yakınlar: " + "; ".join(
        f"{a['symbol']} {a['stage'].lower()}" + (f" (eksik: {a['missing'][0]})" if a["missing"] else "") for a in near) + "."


def context_text(snap: Optional[Dict[str, Any]]) -> str:
    if not snap or not snap.get("items"):
        return "FIRSAT HATTI: canlı matris yok/bayat."
    lines = ["FIRSAT HATTI (botun kendi kapıları; DYL ile aynı kaynak): " + summary_text(snap)]
    for a in snap["items"][:8]:
        lines.append(f"- {a['symbol']} [{a['stage']}] yakınlık %{a['proximity']} yol {a['runway']} | eksik: {'; '.join(a['missing']) or 'yok'}")
    return "\n".join(lines)


opportunity_pipeline = OpportunityPipeline()
