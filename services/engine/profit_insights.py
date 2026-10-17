"""
KÂR TEŞHİSİ — "neden kâr etmiyoruz?" sorusunu ölçülmüş veriyle yanıtlayan tek kaynak
=====================================================================================
Panel grafikleri (kâr şelalesi, karar hunisi), iç düşünce sesi (Kanıt Sayacı, Maliyet Bekçisi) ve Co-Pilot bağlamı AYNI fonksiyonlardan
beslenir; böylece admin ile LLM aynı sayıları görür.

İLKELER
  * Uydurma yok: kaynak yoksa/boşsa alan None ya da n=0 döner, "veri yok" denir.
  * Para birimleri karışmaz: gerçek TR (TRY) ve kâğıt (USD) işlemler YÜZDE üzerinden toplanır.
  * Kanıt eşiği: n >= 30 ve |t| >= 2 olmadan "pozitif/negatif" hükmü verilmez (proje kabul kuralı). Aynı döngüdeki işlemler birbirine
    bağlı olabileceğinden t bilerek iyimser değildir; hüküm yine de yalnız eşikle verilir.
  * Saf fonksiyonlar test edilir; canlı nesnelere erişim yalnız `snapshot()` içinde ve her biri hata yutularak.
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence

EVIDENCE_N = 30
T_SIG = 2.0
COST_GUARD_K = 3.0          # hedef < maliyet x 3 ise "maliyeti zor karşılar": SL bir kez vurulursa 3 hedef gerekir mantığının alt sınırı


def t_stat(xs: Sequence[float]) -> Optional[float]:
    xs = [float(x) for x in xs if x is not None]
    if len(xs) < 3:
        return None
    sd = statistics.stdev(xs)
    if sd <= 0:
        return None
    return statistics.fmean(xs) / (sd / math.sqrt(len(xs)))


def verdict(n: int, t: Optional[float]) -> str:
    if n < EVIDENCE_N or t is None:
        return "kanıt yok"
    if t >= T_SIG:
        return "pozitif"
    if t <= -T_SIG:
        return "negatif"
    return "belirsiz"


def _agg(gross: List[float], net: List[float]) -> Dict[str, Any]:
    n = len(net)
    if n == 0:
        return {"n": 0}
    g, nt = statistics.fmean(gross), statistics.fmean(net)
    return {"n": n, "gross_avg_pct": round(g, 3), "cost_avg_pct": round(g - nt, 3), "net_avg_pct": round(nt, 3),
            "gross_win_pct": round(100.0 * sum(1 for x in gross if x > 0) / n, 1),
            "net_win_pct": round(100.0 * sum(1 for x in net if x > 0) / n, 1),
            # brütte kârlı ama maliyet sonrası zararlı: "maliyetin yediği" işlem sayısı
            "eaten_by_cost": sum(1 for a, b in zip(gross, net) if a > 0 >= b),
            "t_net": None if t_stat(net) is None else round(t_stat(net), 2), "verdict": verdict(n, t_stat(net))}


def waterfall_arena(closed: Iterable[Dict[str, Any]], last: int = 100) -> Dict[str, Any]:
    """Gölge arena kapanan işlemleri (öğrenmeye giren, son `last`): brüt -> maliyet -> net, yüzde ortalamaları."""
    rows = [r for r in closed if r.get("learn", True) and r.get("pnl_pct") is not None and r.get("net_pct") is not None][-last:]
    return _agg([float(r["pnl_pct"]) for r in rows], [float(r["net_pct"]) for r in rows])


def trade_pct(t: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """Tek bir kapanmış işlemin yüzde brüt/net getirisi. Ölçülemeyen işlem None (uydurma yok)."""
    try:
        e, x, q, net = float(t["entry_price"]), float(t["exit_price"]), float(t["quantity"]), float(t["net_pnl"])
    except (KeyError, TypeError, ValueError):
        return None
    if e <= 0 or x <= 0 or q <= 0:
        return None
    sign = -1.0 if str(t.get("side", "BUY")).upper() == "SELL" else 1.0
    return {"gross_pct": sign * (x / e - 1.0) * 100.0, "net_pct": net / (e * q) * 100.0}


def waterfall_trades(history: Iterable[Dict[str, Any]], real_only: Optional[bool] = None, last: int = 50) -> Dict[str, Any]:
    """Kapanmış işlem geçmişi (en yeni önce). real_only: True = yalnız gerçek Binance TR, False = yalnız kâğıt, None = hepsi."""
    out = []
    for t in history:
        real = str(t.get("pos_id", "")).startswith("binance_tr_")
        if real_only is not None and real != real_only:
            continue
        p = trade_pct(t)
        if p:
            out.append(p)
        if len(out) >= last:
            break
    return _agg([p["gross_pct"] for p in out], [p["net_pct"] for p in out])


FUNNEL_STAGES = ("Havuz", "Veri tamam", "Kapı açık", "Geç kalınmamış", "Podyuma uygun", "Giriş hazır", "Pozisyonda")


def funnel(rows: Iterable[Dict[str, Any]], open_symbols: Iterable[str], market: str = "CRYPTO") -> Dict[str, Any]:
    """Canlı matris satırlarından karar hunisi: her aşamada kalan sayı + o aşamada elenenlerin nedenleri."""
    rs = [r for r in rows if str(r.get("market", "")).upper() == market.upper()]
    held = {str(s).upper() for s in open_symbols}
    drops: Dict[str, Dict[str, int]] = {s: {} for s in FUNNEL_STAGES[1:]}

    def bump(stage: str, why: str) -> None:
        drops[stage][why] = drops[stage].get(why, 0) + 1

    stage_rows: List[List[Dict[str, Any]]] = [rs]
    cur = []
    for r in rs:
        if r.get("decision_gate") == "DATA_BLOCKED":
            bump("Veri tamam", "veri eksik/bayat")
        else:
            cur.append(r)
    stage_rows.append(cur)
    nxt = []
    for r in cur:
        g = r.get("decision_gate")
        if g == "ALLOW_ENTRY":
            nxt.append(r)
        elif r.get("tape_block"):
            bump("Kapı açık", "piyasa yönü (tape)")
        else:
            bump("Kapı açık", {"WAIT": "bekle (koşul olgunlaşmadı)", "BLOCKED": "engellendi"}.get(str(g), str(g or "bilinmiyor").lower()))
    stage_rows.append(nxt)
    cur, nxt = nxt, []
    for r in cur:
        (bump("Geç kalınmamış", "zaten yükselmiş (geç kalma)") if r.get("is_late_fomo") else nxt.append(r))
    stage_rows.append(nxt)
    cur, nxt = nxt, []
    for r in cur:
        if r.get("podium_eligible"):
            nxt.append(r)
        elif (r.get("pfield") or {}).get("veto"):
            bump("Podyuma uygun", "olasılık alanı vetosu")
        elif r.get("chase_block"):
            bump("Podyuma uygun", "kovalama işareti")
        else:
            bump("Podyuma uygun", f"aşama {r.get('tier', '?')} (podyum için yetersiz)")
    stage_rows.append(nxt)
    cur, nxt = nxt, []
    for r in cur:
        (nxt.append(r) if r.get("entry_ready") else bump("Giriş hazır", "giriş anı gelmedi"))
    stage_rows.append(nxt)
    cur, nxt = nxt, []
    for r in cur:
        (nxt.append(r) if str(r.get("symbol", "")).upper() in held else bump("Pozisyonda", "kota/risk/nakit ya da henüz alınmadı"))
    stage_rows.append(nxt)
    return {"market": market.upper(),
            "stages": [{"stage": s, "n": len(x), "drops": dict(sorted(drops.get(s, {}).items(), key=lambda kv: -kv[1]))}
                       for s, x in zip(FUNNEL_STAGES, stage_rows)]}


HYPOTHESES = (
    ("elite", "Elit seçim (fill dışı)", lambda r: not r.get("fill")),
    ("fill", "Doldurma (geç kalınmamış)", lambda r: r.get("fill") and not r.get("late")),
    ("fill_late", "Doldurma (geç kalınmış)", lambda r: r.get("fill") and r.get("late")),
    ("probe", "Keşif (T1 probe)", lambda r: r.get("probe")),
    ("thin", "İnce likidite katmanı", lambda r: r.get("thin")),
    ("surge_slot", "Sıçrama yuvası", lambda r: r.get("surge_slot")),
    ("muazzam", "Muazzam hacim", lambda r: r.get("muazzam")),
)


def evidence(closed: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Kanıt Sayacı: her hipotez için n/30, ortalama net, t ve hüküm (gölge arena, öğrenmeye giren kapanışlar)."""
    rows = [r for r in closed if r.get("learn", True) and r.get("net_pct") is not None]
    out = []
    for key, label, pred in HYPOTHESES:
        nets = [float(r["net_pct"]) for r in rows if pred(r)]
        t = t_stat(nets)
        out.append({"key": key, "label": label, "n": len(nets), "need": EVIDENCE_N,
                    "progress_pct": round(min(100.0, 100.0 * len(nets) / EVIDENCE_N), 1),
                    "net_avg_pct": round(statistics.fmean(nets), 3) if nets else None,
                    "t": None if t is None else round(t, 2), "verdict": verdict(len(nets), t)})
    return out


def cost_guard(rows: Iterable[Dict[str, Any]], cost_of: Any, k: float = COST_GUARD_K) -> List[Dict[str, Any]]:
    """Maliyet Bekçisi: podyuma uygun ya da giriş hazır adaylardan, planlı hedefi maliyetin k katından küçük olanlar.
    cost_of(market) -> gidiş-dönüş maliyet %. Planı olmayan aday listelenmez (hedef ölçülemez)."""
    out = []
    for r in rows:
        if not (r.get("podium_eligible") or r.get("entry_ready")):
            continue
        tp = (r.get("plan") or {}).get("tp_pct")
        try:
            tp = float(tp)
            cost = float(cost_of(r.get("market")))
        except (TypeError, ValueError):
            continue
        if tp <= 0 or cost <= 0:
            continue
        ratio = tp / cost
        if round(ratio, 6) < k:                  # kayan nokta: 0.3/0.1 = 2.9999.. tam 3 katı uyarı sayılmaz
            out.append({"symbol": r.get("symbol"), "market": r.get("market"), "tp_pct": round(tp, 2), "cost_pct": round(cost, 2),
                        "ratio": round(ratio, 2), "net_if_tp_pct": round(tp - cost, 2)})
    out.sort(key=lambda x: x["ratio"])
    return out


def _median(xs: List[float]) -> Optional[float]:
    return round(statistics.median(xs), 3) if xs else None


def mae_mfe(closed: Iterable[Dict[str, Any]], last: int = 200) -> Dict[str, Any]:
    """MAE/MFE: işlemler hedefe hiç yaklaşıyor mu, yoksa önce ters mi gidiyor? Noktalar hedefe/stopa ORANLANIR:
    x = |MAE| / SL (stop mesafesinin ne kadarı kullanıldı; 1 = stop seviyesi), y = MFE / TP (hedefin ne kadarına varıldı; 1 = hedef).
    Gölge arena, öğrenmeye giren kapanışlar. TP/SL/MAE/MFE'si ölçülmemiş işlem atlanır."""
    pts = []
    for r in [r for r in closed if r.get("learn", True)][-last:]:
        try:
            mae, mfe = float(r["mae_pct"]), float(r["mfe_pct"])
            tp, sl = float(r.get("tp0") or r["tp_pct"]), float(r.get("sl0") or r["sl_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        if tp <= 0 or sl <= 0:
            continue
        pts.append({"x": round(min(abs(min(mae, 0.0)) / sl, 3.0), 3), "y": round(min(max(mfe, 0.0) / tp, 3.0), 3),
                    "mae": round(mae, 3), "mfe": round(mfe, 3), "win": bool(r.get("win")), "net": r.get("net_pct"),
                    "sym": r.get("symbol"), "out": r.get("outcome")})
    n = len(pts)
    if not n:
        return {"n": 0, "points": []}
    never_close = sum(1 for p in pts if p["y"] < 0.25)          # hedefin çeyreğine bile varamadı
    half = sum(1 for p in pts if p["y"] >= 0.5)
    adverse_first = sum(1 for p in pts if p["x"] >= 0.5 and p["y"] < 0.25)   # önce stop yönüne yarı yol, hedefe hiç gidemedi
    gave_back = sum(1 for p in pts if p["y"] >= 0.5 and not p["win"])         # hedefin yarısına vardı ama kaybetti (çıkış sorunu)
    return {"n": n, "points": pts,
            "median_mfe_pct": _median([p["mfe"] for p in pts]), "median_mae_pct": _median([p["mae"] for p in pts]),
            "never_close_pct": round(100.0 * never_close / n, 1), "reached_half_pct": round(100.0 * half / n, 1),
            "adverse_first_pct": round(100.0 * adverse_first / n, 1), "gave_back_pct": round(100.0 * gave_back / n, 1)}


def pfield_points(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Olasılık alanı saçılımı: x = başabaş için gereken olasılık, y = varlığın kendi rejiminde ölçülen P(TP önce).
    Köşegenin altı (y < x) beklenen değeri negatif bölge = veto bölgesi. Ölçülmemiş satır atlanır."""
    pts = []
    for r in rows:
        pf = r.get("pfield") or {}
        try:
            p, be = float(pf["p_tp_first"]), float(pf["breakeven"])
        except (KeyError, TypeError, ValueError):
            continue
        pts.append({"sym": r.get("symbol"), "market": r.get("market"), "x": round(be, 3), "y": round(p, 3),
                    "veto": bool(pf.get("veto")), "n": pf.get("n"), "podium": bool(r.get("podium_eligible"))})
    above = sum(1 for p in pts if p["y"] > p["x"])
    return {"n": len(pts), "points": pts, "above_breakeven": above, "vetoed": sum(1 for p in pts if p["veto"])}


def real_position_cards(positions: Iterable[Any], prices: Dict[str, Any], time_stop_hours: float,
                        age_min_of: Any, is_real: Any, stop_reason: Any) -> List[Dict[str, Any]]:
    """Gerçek TR pozisyon kartı: giriş, stop, hedef, anlık fiyat, borsa yedek stopu, zaman stopuna kalan süre ve zaman stopunun
    bu pozisyona uygulanıp uygulanmayacağı (kâr kilidi/iz sürücü varsa uygulanmaz). Fiyat ölçülemezse kart yine çıkar, alan None."""
    cards = []
    for p in positions:
        if getattr(p, "status", "") != "OPEN" or not is_real(p):
            continue
        px = None
        try:
            px = float((prices.get(p.symbol) or {}).get("price") or getattr(p, "current_price", 0) or 0) or None
        except (TypeError, ValueError):
            px = None
        age = float(age_min_of(p) or 0)
        left_min = (time_stop_hours * 60.0 - age) if (time_stop_hours > 0 and age > 0) else None
        locked = bool(getattr(p, "trailing_stop_activated", False) or getattr(p, "partial_profit_taken", False)
                      or float(getattr(p, "stop_loss_price", 0) or 0) >= float(p.entry_price or 0))
        cards.append({"symbol": p.symbol, "currency": "₺" if str(p.symbol).upper().endswith("TRY") else "$",
                      "entry": float(p.entry_price or 0), "sl": float(p.stop_loss_price or 0), "tp": float(p.target_profit_price or 0),
                      "price": px, "backup_stop": float(getattr(p, "backup_stop_price", 0) or 0) or None,
                      "qty": float(p.quantity or 0), "age_h": round(age / 60.0, 1) if age else None,
                      "time_stop_left_h": None if left_min is None else round(left_min / 60.0, 1),
                      "time_stop_applies": not locked,
                      "time_stop_due": bool(px and stop_reason(p, px, age, time_stop_hours)),
                      "pnl_pct": round((px / float(p.entry_price) - 1.0) * 100.0, 2) if px and p.entry_price else None})
    return cards


# ───────────────────────── canlı birleştirme ─────────────────────────
def snapshot(now: Optional[float] = None) -> Dict[str, Any]:
    """Panel + düşünce sesi + Co-Pilot için tek görüntü. Her parça bağımsız; biri başarısızsa diğerleri gelir."""
    now = now or time.time()
    out: Dict[str, Any] = {"ts": round(now), "evidence_rule": f"hüküm yalnız n>={EVIDENCE_N} ve |t|>={T_SIG:g}"}
    closed: List[Dict[str, Any]] = []
    try:
        from services.engine.darwin_arena_rotation import darwin_arena_rotation as _arena
        closed = list(_arena.closed_picks)
    except Exception:
        pass
    out["waterfall_arena"] = waterfall_arena(closed)
    out["evidence"] = evidence(closed)
    out["mae_mfe"] = mae_mfe(closed)
    try:
        from services.market_feed.live_stream import live_trade_manager as _ltm
        hist = list(getattr(_ltm, "trade_history", []) or [])
        held = [p.symbol for p in _ltm.positions.values() if getattr(p, "status", "") == "OPEN"]
    except Exception:
        hist, held = [], []
    try:
        from core.config import settings as _st
        from services.market_feed import live_stream as _ls
        out["real_positions"] = real_position_cards(list(_ls.live_trade_manager.positions.values()), _ls.live_trade_manager.market_prices,
                                                    float(getattr(_st, "tr_time_stop_hours", 0) or 0), _ls._shadow_age_min,
                                                    _ls._is_real_pos, _ls.real_time_stop_reason)
    except Exception:
        out["real_positions"] = []
    out["waterfall_real"] = waterfall_trades(hist, real_only=True)
    out["waterfall_paper"] = waterfall_trades(hist, real_only=False)
    rows: List[Dict[str, Any]] = []
    try:
        from services.engine import rank_bridge as _rb
        rows = _rb.all_rows(180.0, now)
    except Exception:
        rows = []
    out["matrix_fresh"] = bool(rows)
    out["funnel"] = [funnel(rows, held, m) for m in ("CRYPTO", "NASDAQ")] if rows else []
    try:
        from core.markets import get_profile
        cost_of = lambda m: get_profile(str(m or "CRYPTO").upper()).round_trip_cost_pct
    except Exception:
        cost_of = lambda m: 0.4
    out["cost_guard"] = cost_guard(rows, cost_of)
    out["pfield"] = pfield_points(rows)
    try:
        from services.engine import pending_decisions as _pd
        out["decisions"] = _pd.list_items()
    except Exception:
        out["decisions"] = []
    out["cost_source"] = _cost_source()
    try:
        from services.engine.scale_arms import scale_arms as _sa
        _sa.maybe_refresh()                        # 6 saatte bir arka planda; panel yolunu bekletmez
        out["scale_arms"] = _sa.report()
    except Exception:
        out["scale_arms"] = None
    try:
        from services.engine.runway_lab import runway_radar as _rr
        out["runway"] = _rr.report()
    except Exception:
        out["runway"] = None
    try:
        from services.engine.opportunity_pipeline import opportunity_pipeline as _op
        out["pipeline"] = _op.get()
    except Exception:
        out["pipeline"] = None
    try:
        from services.engine.feed_health import feed_health
        fh = feed_health.status(now)
        out["feed_health"] = {"ok": fh["ok"], "bad": fh["bad"], "states": {k: v["state"] for k, v in fh["sources"].items()}}
    except Exception:
        out["feed_health"] = None
    return out


_cache: Dict[str, Any] = {"ts": 0.0, "data": None}


def cached_snapshot(ttl: float = 30.0) -> Dict[str, Any]:
    """Panel (her birkaç sn) ve düşünce akışı için önbellekli görüntü: hesap 30 sn'de bir."""
    now = time.time()
    if _cache["data"] is None or now - _cache["ts"] > ttl:
        _cache["data"], _cache["ts"] = snapshot(now), now
    return _cache["data"]


def thoughts(s: Dict[str, Any]) -> List[Dict[str, str]]:
    """İç düşünce sesi satırları (kategori, mesaj, seviye). Yalnız ölçülmüş sayılar; boş veride satır üretilmez."""
    out: List[Dict[str, str]] = []
    ev = [e for e in s.get("evidence", []) if e["n"] > 0]
    if ev:
        decided = [e for e in ev if e["verdict"] in ("pozitif", "negatif")]
        parts = ", ".join(f"{e['label']} {e['n']}/{e['need']}" + ("" if e["net_avg_pct"] is None else f" (net %{e['net_avg_pct']:+.2f})")
                          for e in sorted(ev, key=lambda x: -x["n"])[:5])
        tail = ("; hüküm: " + ", ".join(f"{e['label']} {e['verdict']} (t={e['t']})" for e in decided)) if decided \
            else "; hiçbir hipotezde henüz hüküm yok (n>=30 ve |t|>=2 gerekli)"
        out.append({"category": "🧪 Kanıt Sayacı", "message": parts + tail,
                    "level": "WARNING" if any(e["verdict"] == "negatif" for e in decided) else "INFO"})
    cg = s.get("cost_guard") or []
    if cg:
        lst = ", ".join(f"{c['symbol']} (TP %{c['tp_pct']} / maliyet %{c['cost_pct']})" for c in cg[:4])
        out.append({"category": "💸 Maliyet Bekçisi",
                    "message": f"{len(cg)} adayın hedefi maliyetin {COST_GUARD_K:g} katından küçük: {lst}. Hedef vurulsa bile net küçük; tek bir stop bunu siler.",
                    "level": "WARNING"})
    m = s.get("mae_mfe") or {}
    if m.get("n", 0) >= 10:
        out.append({"category": "🎯 Giriş/Çıkış Teşhisi",
                    "message": f"Son {m['n']} gölge işlemin %{m['never_close_pct']}'i hedefin çeyreğine bile varmadı; %{m['adverse_first_pct']}'i önce stop yönüne "
                               f"yarı yol gidip hedefe hiç gitmedi. Hedefin yarısına varıp yine kaybeden %{m['gave_back_pct']} (çıkış sorunu). "
                               f"Medyan MFE %{m['median_mfe_pct']}, MAE %{m['median_mae_pct']}.",
                    "level": "WARNING" if m["never_close_pct"] >= 50 else "INFO"})
    w = s.get("waterfall_arena") or {}
    if w.get("n"):
        out.append({"category": "💸 Maliyet Gerçeği",
                    "message": f"Son {w['n']} gölge işlem: brüt ort %{w['gross_avg_pct']:+.2f}, maliyet %{w['cost_avg_pct']:.2f}, net %{w['net_avg_pct']:+.2f}; "
                               f"{w['eaten_by_cost']} işlem brütte kârlıyken maliyetle zarara döndü ({s.get('cost_source', {}).get('kind', 'varsayım')}).",
                    "level": "WARNING" if w["net_avg_pct"] < 0 else "INFO"})
    sa = s.get("scale_arms") or {}
    acc = [a for a in sa.get("arms") or [] if str(a.get("candidate", "")).startswith("KABUL")]
    if acc:
        out.append({"category": "📐 Ölçek Kolları",
                    "message": "Dış örnekte ve kabul kuralında POZİTİF kol: " + ", ".join(
                        f"{a['id']} ({a['label']}; n={a['forward']['n']}, net %{a['forward']['net_mean']:+.2f}, t={a['forward']['t']})" for a in acc)
                               + ". Kâğıda bağlama admin onayı bekliyor.", "level": "WARNING"})
    rw = s.get("runway") or {}
    rad = rw.get("radar") or {}
    if rad.get("n", 0) >= 10:
        ctl = rw.get("control") or {}
        out.append({"category": "🚀 Yol Radarı",
                    "message": f"Erken teşhis (≥%4 yol) ileriye dönük kâğıt: radar n={rad['n']} isabet %{rad['hit'] * 100:.0f} net %{rad['net_mean']:+.2f} "
                               f"(t={rad['t']}, {rad['days']} gün) | rastgele kontrol n={ctl.get('n', 0)} isabet %{(ctl.get('hit') or 0) * 100:.0f} "
                               f"net %{(ctl.get('net_mean') or 0):+.2f}; hüküm: {rw.get('verdict')}.",
                    "level": "WARNING" if str(rw.get("verdict", "")).startswith("POZİTİF") else "INFO"})
    return out


def _cost_source() -> Dict[str, Any]:
    """Maliyetin kaynağı: TR dolum kaydında gerçek ücret alanı varsa 'ölçülen', yoksa 'varsayım'. Dosya yoksa varsayım."""
    import os
    import json
    path = os.path.join(os.getcwd(), "data", "tr_fill_log.jsonl")
    n = 0
    try:
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                try:
                    raw = (json.loads(line).get("raw") or {})
                except ValueError:
                    continue
                if any(k.lower() in ("fee", "commission", "feeqty", "commissionamount") for k in raw):
                    n += 1
    except Exception:
        pass
    return {"measured_fills": n, "kind": "ölçülen" if n else "varsayım (bacak başına %0.15 + kayma; core/markets.py)"}


def context_text(s: Dict[str, Any]) -> str:
    """Co-Pilot için kısa, sayısal metin. Uydurma yok: boş parçalar 'veri yok' yazar."""
    def wf(label: str, w: Dict[str, Any]) -> str:
        if not w or not w.get("n"):
            return f"- {label}: veri yok"
        return (f"- {label}: n={w['n']} | brüt ort %{w['gross_avg_pct']:+.2f} -> maliyet %{w['cost_avg_pct']:.2f} -> net %{w['net_avg_pct']:+.2f} | "
                f"brüt kazanan %{w['gross_win_pct']}, net kazanan %{w['net_win_pct']} | maliyetin yediği {w['eaten_by_cost']} | hüküm: {w['verdict']}")
    lines = ["KÂR ŞELALESİ (ortalama yüzde):", wf("Gölge arena (son 100)", s.get("waterfall_arena")),
             wf("Gerçek Binance TR (son 50)", s.get("waterfall_real")), wf("Kâğıt (son 50)", s.get("waterfall_paper")),
             f"Maliyet kaynağı: {s.get('cost_source', {}).get('kind', 'bilinmiyor')}", "", "KARAR HUNİSİ (canlı matris):"]
    if not s.get("funnel"):
        lines.append("- canlı matris bayat/yok")
    for f in s.get("funnel", []):
        st = " -> ".join(f"{x['stage']} {x['n']}" for x in f["stages"])
        worst = max(f["stages"][1:], key=lambda x: sum(x["drops"].values()) if x["drops"] else 0)
        top = ", ".join(f"{k} {v}" for k, v in list(worst["drops"].items())[:3]) or "-"
        lines.append(f"- {f['market']}: {st} | en çok eleyen aşama: {worst['stage']} ({top})")
    lines += ["", "KANIT SAYACI (gölge arena; hüküm yalnız n>=30 ve |t|>=2):"]
    for e in s.get("evidence", []):
        avg = "-" if e["net_avg_pct"] is None else f"%{e['net_avg_pct']:+.2f}"
        lines.append(f"- {e['label']}: n={e['n']}/{e['need']} | net ort {avg} | t={e['t']} | {e['verdict']}")
    cg = s.get("cost_guard") or []
    lines += ["", f"MALİYET BEKÇİSİ (hedef < maliyet x {COST_GUARD_K:g}): " + (", ".join(
        f"{c['symbol']} (TP %{c['tp_pct']} / maliyet %{c['cost_pct']})" for c in cg[:6]) if cg else "uyarı yok")]
    lines.append("VERİ AKIŞI: " + feed_text(s.get("feed_health")))
    m = s.get("mae_mfe") or {}
    lines += ["", "GİRİŞ/ÇIKIŞ TEŞHİSİ (MAE/MFE, gölge arena):"]
    if m.get("n"):
        lines.append(f"- n={m['n']} | medyan MFE %{m['median_mfe_pct']} / medyan MAE %{m['median_mae_pct']} | hedefin çeyreğine bile varmayan %{m['never_close_pct']} | "
                     f"hedefin yarısına varan %{m['reached_half_pct']} | önce ters gidip hedefe gitmeyen %{m['adverse_first_pct']} | "
                     f"yarı yola varıp yine kaybeden (çıkış sorunu) %{m['gave_back_pct']}")
    else:
        lines.append("- veri yok")
    pf = s.get("pfield") or {}
    lines.append(f"OLASILIK ALANI (canlı adaylar): n={pf.get('n', 0)} | başabaşın üstünde {pf.get('above_breakeven', 0)} | veto {pf.get('vetoed', 0)}")
    rp = s.get("real_positions") or []
    lines.append("GERÇEK TR POZİSYONLARI: " + ("yok" if not rp else "; ".join(
        f"{c['symbol']} giriş {c['entry']:g} stop {c['sl']:g} hedef {c['tp']:g} fiyat {c['price']} (%{c['pnl_pct']}) yedek stop {c['backup_stop']} "
        f"zaman stopu {'uygulanmaz (kâr kilidi)' if not c['time_stop_applies'] else str(c['time_stop_left_h']) + ' sa kaldı'}" for c in rp)))
    try:
        from services.engine import scale_arms as _SA
        lines += ["", _SA.context_text(s.get("scale_arms"))]
    except Exception:
        pass
    try:
        from services.engine import runway_lab as _RL
        lines += ["", _RL.context_text(s.get("runway"))]
    except Exception:
        pass
    try:
        from services.engine import opportunity_pipeline as _OP
        lines += ["", _OP.context_text(s.get("pipeline"))]
    except Exception:
        pass
    try:
        from services.engine import pending_decisions as _pd
        lines += ["", "ONAY BEKLEYEN KARARLAR (onay yalnız kaydedilir, otomatik uygulanmaz):", _pd.context_text()]
    except Exception:
        pass
    return "\n".join(lines)


def feed_text(fh: Optional[Dict[str, Any]]) -> str:
    """Kaynak durumlarını olduğu gibi söyler: ısınma/beklemede 'sağlıklı' sayılmaz."""
    if not fh:
        return "bilinmiyor"
    if fh.get("bad"):
        return "BAYAT kaynak: " + ", ".join(fh["bad"])
    st = fh.get("states") or {}
    ok = [k for k, v in st.items() if v == "OK"]
    other = [f"{k} {v.lower()}" for k, v in st.items() if v != "OK"]
    if not ok:
        return "henüz doğrulanmadı (" + ", ".join(other) + ")" if other else "bilinmiyor"
    return f"{len(ok)} kaynak sağlıklı" + (f"; {', '.join(other)}" if other else "")
