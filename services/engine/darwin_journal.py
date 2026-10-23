"""
DARWİN AR-GE GÜNLÜĞÜ — her 2 saatlik dalgadan sonra arenanın ne BULDUĞU, ne TEŞHİS ettiği ve bota ne YAPILANDIRDIĞI
===================================================================================================================
Soru: "darwin_arena_ss her 2 saatte bir geliştiriyor mu, son raporların bulgusuyla bota ne yapılandırdı?" Cevap artık veride.

Her kayıt (data/darwin_journal.json, son 120):
  window            : son kayıttan beri kapanan seçimlerin net karnesi (grup kırılımıyla)
  findings          : kural-tabanlı teşhisler; her biri n + kanıt düzeyi taşır ("ölçüldü" | "ipucu" | "yetersiz")
  applied_changes   : bu aralıkta bota GERÇEKTEN yazılan değişiklikler (öğrenme yöneticisi kararları, gen kaymaları, sağlayıcı ağırlıkları)
  hypotheses        : kanıtı henüz yetmeyen ipuçları için "şunu sına, şu kadar örnek gerek" listesi (ertesi dalgalarda izlenir)
Hiçbir kural eşiği/ağırlığı kendiliğinden DEĞİŞTİRMEZ: yalnız teşhis eder ve kaydeder. Değişiklik yetkisi öğrenme yöneticisindedir
(>=8 saat/2 gün + saat-kümeli t kuralıyla). Kanıt düzeyi: n>=30 ve döngü-kümeli |t|>=2 -> "ölçüldü"; n>=10 ve yön tutarlı -> "ipucu".
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

KEEP = 120
MIN_N = 30
MIN_T = 2.0
HINT_N = 10
TRT = timezone(timedelta(hours=3))
GENE_EPS = 0.005
CRASH = ("PANIC_CRASH", "CRASH", "CAPITULATION")


def cluster_t(rows: List[Dict[str, Any]], key: str = "net_pct") -> Dict[str, Any]:
    """Döngü-kümeli ortalama ve t: aynı dalgadaki seçimler bağımsız sayılmaz (satır t'si yanıltıcıdır)."""
    by: Dict[str, List[float]] = {}
    for r in rows:
        v = r.get(key)
        if v is not None:
            by.setdefault(str(r.get("cycle_id")), []).append(float(v))
    cm = [statistics.fmean(v) for v in by.values()]
    n = sum(len(v) for v in by.values())
    if not cm:
        return {"n": 0, "cycles": 0, "mean": None, "t": None}
    mean = statistics.fmean(float(r[key]) for r in rows if r.get(key) is not None)
    t = None
    if len(cm) >= 3:
        sd = statistics.stdev(cm)
        t = round(statistics.fmean(cm) / (sd / len(cm) ** 0.5), 2) if sd > 1e-12 else None
    return {"n": n, "cycles": len(cm), "mean": round(mean, 3), "t": t}


def level(n: int, t: Optional[float], consistent: bool = True) -> str:
    if n >= MIN_N and t is not None and abs(t) >= MIN_T:
        return "ölçüldü"
    if n >= HINT_N and consistent:
        return "ipucu"
    return "yetersiz"


def _agg(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not rows:
        return {"n": 0}
    return {"n": len(rows), "hit_net_pct": round(100.0 * sum(1 for r in rows if (r.get("net_pct") or 0) > 0) / len(rows), 1),
            "avg_net_pct": round(statistics.fmean(r.get("net_pct") or 0.0 for r in rows), 3),
            "avg_alpha_pct": (round(statistics.fmean(a), 3) if (a := [r["alpha_pct"] for r in rows if r.get("alpha_pct") is not None]) else None)}


def _is_crash(r: Dict[str, Any]) -> bool:
    return any(c in str((r.get("council") or {}).get("regime", "")) for c in CRASH)


def diagnose(window: List[Dict[str, Any]], recent: List[Dict[str, Any]], report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """window: son kayıttan beri kapananlar; recent: son ~48 sa (kanıt için daha geniş örnek); report: arena.accuracy_report()."""
    out: List[Dict[str, Any]] = []

    def add(fid: str, text: str, n: int, t: Optional[float], consistent: bool = True, extra: Optional[Dict[str, Any]] = None) -> None:
        out.append({"id": fid, "text": text, "n": n, "t": t, "level": level(n, t, consistent), **(extra or {})})

    rows = [r for r in recent if r.get("learn", True)]
    if len(rows) >= HINT_N:
        # D1: hedef ulaşılabilirliği (TIMEOUT payı yüksek + TP payı düşük + MFE << TP)
        n = len(rows)
        to = sum(1 for r in rows if r.get("outcome") in ("TIMEOUT", "NO_MOVEMENT")) / n
        tp = sum(1 for r in rows if r.get("outcome") == "TP") / n
        mfe = statistics.fmean(r["mfe_pct"] for r in rows if r.get("mfe_pct") is not None) if any(r.get("mfe_pct") is not None for r in rows) else None
        tp_avg = statistics.fmean(r["tp_pct"] for r in rows if r.get("tp_pct"))
        if to >= 0.5 and tp <= 0.05 and mfe is not None and mfe < 0.4 * tp_avg:
            add("hedef_ulasilamaz", f"Seçimlerin %{to * 100:.0f}'i zaman aşımıyla bitti, yalnız %{tp * 100:.1f}'i TP'ye ulaştı; ortalama TP %{tp_avg:.2f} iken "
                                    f"ortalama en yüksek kâr %{mfe:.2f}. Hedef mesafesi gerçekçi olmayabilir (maliyet hedefin ~%{100 * 0.4 / tp_avg:.0f}'i).",
                n, None, True, {"metrics": {"timeout_share": round(to, 3), "tp_share": round(tp, 3), "mfe_avg": round(mfe, 3), "tp_avg": round(tp_avg, 3)}})
        # D2: kota sınıfı karşılaştırması (elit / keşif / doldurma)
        cls = {"elit": [r for r in rows if not r.get("fill") and not r.get("explore") and not r.get("probe")],
               "doldurma": [r for r in rows if r.get("fill")], "probe": [r for r in rows if r.get("probe")]}
        e, f = cls["elit"], cls["doldurma"]
        if len(e) >= HINT_N and len(f) >= HINT_N:
            diff = statistics.fmean(r["net_pct"] for r in f) - statistics.fmean(r["net_pct"] for r in e)
            if abs(diff) >= 0.15:
                ct = cluster_t(f + e)
                add("kota_sinifi", f"Doldurma slotları elit çekirdekten net %{diff:+.2f} {'iyi' if diff > 0 else 'kötü'} (doldurma n={len(f)}, elit n={len(e)}).",
                    min(len(e), len(f)), ct["t"], True, {"metrics": {"fill_avg": round(statistics.fmean(r['net_pct'] for r in f), 3),
                                                                      "elite_avg": round(statistics.fmean(r['net_pct'] for r in e), 3)}})
        # D3: rejim bağlamı (kriz rejimindeki seçimler)
        cr, ot = [r for r in rows if _is_crash(r)], [r for r in rows if not _is_crash(r)]
        if len(cr) >= HINT_N and len(ot) >= HINT_N:
            d = statistics.fmean(r["net_pct"] for r in cr) - statistics.fmean(r["net_pct"] for r in ot)
            if abs(d) >= 0.15:
                add("rejim_kriz", f"Kriz rejiminde açılan seçimler diğerlerinden net %{d:+.2f} {'iyi' if d > 0 else 'kötü'} (kriz n={len(cr)}, diğer n={len(ot)}).",
                    min(len(cr), len(ot)), cluster_t(cr + ot)["t"], True)
        # D4: alfa (grup bazında, döngü-kümeli)
        for g in ("CRYPTO", "NASDAQ", "BIST"):
            gr = [r for r in rows if r.get("group") == g and r.get("alpha_pct") is not None]
            if len(gr) >= HINT_N:
                ct = cluster_t(gr, "alpha_pct")
                if ct["mean"] is not None and abs(ct["mean"]) >= 0.15:
                    add(f"alfa_{g.lower()}", f"{g} seçimleri evren ortalamasına göre %{ct['mean']:+.2f} alfa ({ct['n']} seçim, {ct['cycles']} dalga).",
                        ct["n"], ct["t"], True, {"metrics": ct})
        # D5: seans dışı giriş (NO_MOVEMENT payı NASDAQ'ta)
        ns = [r for r in rows if r.get("group") == "NASDAQ"]
        if len(ns) >= HINT_N:
            share = sum(1 for r in ns if r.get("outcome") == "NO_MOVEMENT") / len(ns)
            if share >= 0.2:
                add("nasdaq_donuk", f"NASDAQ seçimlerinin %{share * 100:.0f}'i hiç kıpırdamadı (donuk fiyat = seans dışı giriş şüphesi).", len(ns), None, True)
    # D6: stop fitil ölçümü
    wick = (report.get("sl_wick") or {}).get("groups") or {}
    for g, w in wick.items():
        gap = (w.get("up_d_pct") or 0) - (w.get("down_d_pct") or 0)
        enough = w.get("n", 0) >= MIN_N
        if w.get("n", 0) >= HINT_N:
            add(f"stop_fitil_{g.lower()}", f"{g}: SL sonrası 2 sa içinde stop mesafesi kadar yukarı gidenler %{w['up_d_pct']}, aşağı gidenler %{w['down_d_pct']}; "
                                            f"girişe dönenler %{w['recovered_entry_pct']}." + ("" if enough else " (örnek az)"),
                w["n"], 2.0 if (enough and abs(gap) >= 15) else None, abs(gap) >= 15)
    # D7: sıralayıcı yarışı
    for name, v in (report.get("ranker_race") or {}).items():
        if name == "ROUTER" or not v.get("n"):
            continue
        t = v.get("vs_ROUTER_t")
        if v["n"] >= HINT_N and t is not None and abs(t) >= 1.5:
            add(f"siralayici_{name.lower()}", f"Sıralayıcı {name}, ROUTER'a göre {v.get('vs_ROUTER_mean'):+.3f}% alfa farkı (t={t}, n={v['n']}).", v["n"], t, True)
    if (report.get("ranker_race") or {}).get("ROUTER", {}).get("n", 0) < MIN_N:
        n_r = (report.get("ranker_race") or {}).get("ROUTER", {}).get("n", 0)
        add("siralayici_yetersiz", f"Sıralayıcı yarışı örneği {n_r}/{MIN_N}: 'router mı alternatif mi' sorusu henüz cevaplanamaz.", n_r, None, False)
    return out


def hypotheses(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Kanıtı yetmeyen ama yön gösteren bulgular -> sınanacak hipotez (kaç örnek daha gerektiği ile)."""
    hs = []
    for f in findings:
        if f["level"] == "ipucu":
            hs.append({"from": f["id"], "claim": f["text"], "needs": f"n>={MIN_N} ve döngü-kümeli |t|>={MIN_T} (şu an n={f['n']})",
                       "action_if_confirmed": "öğrenme yöneticisi/kullanıcı kararı; bu günlük kendiliğinden değiştirmez"})
    return hs


def gene_changes(prev: Dict[str, Any], now: Dict[str, Any]) -> List[str]:
    out = []
    for k, v in (now or {}).items():
        p = (prev or {}).get(k)
        if isinstance(v, (int, float)) and isinstance(p, (int, float)) and not isinstance(v, bool) and abs(v - p) >= GENE_EPS:
            out.append(f"gen {k}: {p:g} -> {v:g}")
    return out


def governor_changes(history: List[Dict[str, Any]], since_ts: float) -> List[str]:
    out = []
    for h in history or []:
        if float(h.get("ts", 0)) > since_ts:
            ev = h.get("evidence") or {}
            why = ev.get("why", "")
            if h.get("param") == "cell_adj" and ev.get("changed"):
                out.append("hücre ayarı: " + ", ".join(f"{k} {a:+g}->{b:+g}" for k, (a, b) in list(ev["changed"].items())[:6]))
            else:
                out.append(f"{h.get('param')}: {h.get('old')} -> {h.get('new')} ({why})"[:200])
    return out


def build_entry(now: float, cycle: Dict[str, Any], report: Dict[str, Any], closed_all: List[Dict[str, Any]], prev: Optional[Dict[str, Any]],
                gov_history: List[Dict[str, Any]], council: Dict[str, Any], market_sniff: str = "",
                extra_changes: Optional[List[str]] = None, source_summary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    since = float((prev or {}).get("ts", now - 7200.0))
    window = [r for r in closed_all if r.get("learn", True) and float(r.get("closed_ts", 0)) > since]
    recent = [r for r in closed_all if float(r.get("closed_ts", 0)) > now - 48 * 3600.0]
    findings = diagnose(window, recent, report)
    seen_src = set()
    for row in list((source_summary or {}).get("best") or []) + list((source_summary or {}).get("worst") or []):
        if row.get("level") == "ölçüldü" and row.get("source") not in seen_src:      # yalnız ölçülmüş kaynak bulgu olur
            seen_src.add(row["source"])
            findings.append({"id": f"kaynak_{row['source']}", "level": "ölçüldü", "n": row["n"], "t": row.get("t"),
                             "text": f"Kaynak {row['source']}: 2 sa sonraki alfa ortalama %{row['mean_alpha_pct']:+.3f} (isabet %{row['hit_pct']}, {row['hours']} saat); ağırlık çarpanı x{row.get('mult', 1.0):g}."})
    genes = report.get("genes") or {}
    changes = gene_changes((prev or {}).get("genes") or {}, genes) + governor_changes(gov_history, since)
    ew = report.get("provider_weights") or {}
    pw = (prev or {}).get("provider_weights") or {}
    changes += [f"sağlayıcı ağırlığı {k}: {pw[k]:g} -> {v:g}" for k, v in ew.items() if k in pw and abs(v - pw[k]) >= GENE_EPS]
    changes += list(extra_changes or [])
    otonom = None
    try:                                   # ufuklu otonom defter (tek yürütücü): karne + savunmacı evrimin kapattığı ufuk/katman
        from services.engine.horizon_book import horizon_book as _hb
        _ev = _hb.evolution()
        otonom = {"n_open": len(_hb.open), "overall": _ev["overall"], "kapali_ufuk": _ev["disabled_horizons"], "kapali_katman": _ev["disabled_tiers"]}
        changes += [f"otonom defter: {x} kanıtlı zararda (KANIT-) -> otomatik kapalı" for x in _ev["disabled_horizons"] + _ev["disabled_tiers"]]
    except Exception:
        pass
    return {
        "ts": now, "time_trt": datetime.fromtimestamp(now, TRT).strftime("%Y-%m-%d %H:%M"),
        "cycle_id": cycle.get("cycle_id"), "kind": cycle.get("kind"), "council": council, "market_sniff": market_sniff[:240],
        "window": {"since_trt": datetime.fromtimestamp(since, TRT).strftime("%H:%M"), **_agg(window),
                   "by_group": {g: _agg([r for r in window if r.get("group") == g]) for g in ("CRYPTO", "NASDAQ", "BIST")}},
        "overall": report.get("overall"), "evolutions": report.get("evolutions"), "open_now": report.get("open_now"),
        "findings": findings, "applied_changes": changes, "hypotheses": hypotheses(findings),
        "genes": genes, "provider_weights": ew, "source_scorecard": source_summary, "otonom_defter": otonom,
    }


# ── kalıcılık ─────────────────────────────────────────────────────────────────────────────────────
def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_journal(path: str, limit: int = 12) -> List[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rows = json.load(fh)
        return rows[-limit:] if isinstance(rows, list) else []
    except Exception:
        return []


def append_entry(path: str, entry: Dict[str, Any]) -> None:
    rows = read_journal(path, KEEP)
    rows.append(entry)
    _atomic_write(path, rows[-KEEP:])
