"""Gölge arena davranış karnesi + ileri (walk-forward) backtest:
  python tools/arena_behavior_study.py --picks data/darwin_arena_picks.json --archive data/shadow_history_archive.json [--out rapor.json]
  (--picks data/darwin_arena_closed.jsonl: kırpılmamış salt-ekleme geçmişi; arşiv rejimi çıkış anına ait = "@cikis", karar için kullanma)
Kapanmış gölge seçimleri varlık grubu (CRYPTO/NASDAQ/BIST), tür (kripto majör/alt), piyasa rejimi, giriş fazı, seçim türü/bayrak
ve tek sembol bazında net getiriyle karnelenir. Kanıt kuralı botla aynı: bağımsız birim sembol-gün kümesi, küme>=30, >=3 gün,
t >= deneme barajı (aile içi hücre sayısı). Backtest: hükümler yalnız geçmiş günlerden çıkarılır, ertesi günde sınanır (bakış sızıntısı yok).
Yalnız okur; hiçbir eşik/ağırlık değiştirmez."""
import argparse, json, math, os, statistics, sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import trial_bar as TB  # noqa: E402

MIN_CLUSTERS = 30
MIN_DAYS = 3
MAJORS = {"BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"}
# arenanın gidiş-dönüş maliyet varsayımı grup başına (arena kapanış kodu: kripto 0,4 / NASDAQ 0,1 / BIST 0,3)
COST = {"CRYPTO": 0.4, "NASDAQ": 0.1, "BIST": 0.3}


def day_of(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%d")


def load_picks(path):
    with open(path, "r", encoding="utf-8") as f:
        if path.endswith(".jsonl"):                       # salt-ekleme kalıcı kayıt (darwin_arena_closed.jsonl): kırpılmamış geçmiş
            closed = [json.loads(x) for x in f if x.strip()]
        else:
            closed = json.load(f).get("closed") or []
    rows = []
    for r in closed:
        if r.get("net_pct") is None or not r.get("opened_ts"):
            continue
        g = r.get("group") or "?"
        sym = r.get("symbol") or "?"
        flags = [k for k in ("muazzam", "probe", "explore", "fill", "late") if r.get(k)]
        rows.append({
            "src": "picks", "symbol": sym, "group": g, "day": day_of(r["opened_ts"]), "ts": float(r["opened_ts"]),
            "type": (("KRIPTO_MAJOR" if sym in MAJORS else "KRIPTO_ALT") if g == "CRYPTO" else g),
            "regime": (r.get("council") or {}).get("regime") or "?",
            "stance": (r.get("council") or {}).get("stance") or "?",
            "phase": (r.get("feat") or {}).get("phase") or "?",
            "kind": r.get("kind") or "?", "flag": "+".join(flags) or "temel", "outcome": r.get("outcome") or "?",
            "net": float(r["net_pct"]), "alpha": r.get("alpha_pct"), "mfe": r.get("mfe_pct"), "tp": r.get("tp0") or r.get("tp_pct"),
        })
    return rows


def load_archive(path):
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    rows = []
    for r in d:
        try:
            ts = datetime.strptime(r["opened_at"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
        except (KeyError, ValueError):
            continue
        g = r.get("market_group") or "?"
        sym = r.get("symbol") or "?"
        mc = r.get("market_conditions") or {}
        rows.append({
            "src": "archive", "symbol": sym, "group": g, "day": day_of(ts), "ts": ts,
            "type": (("KRIPTO_MAJOR" if sym in MAJORS else "KRIPTO_ALT") if g == "CRYPTO" else g),
            # DİKKAT: arşiv rejimi KAPANIŞ anında yazılır (shadow_archive_engine) -> sonuç sızıntılı; yalnız betimleyici
            "regime": (mc.get("regime") or "?") + "@cikis", "stance": mc.get("stance") or "?", "phase": "?", "kind": "ARSIV",
            "flag": "temel", "outcome": (r.get("execution_scenario") or {}).get("exit_reason") or "?",
            # arşiv pnl_pct brüt; net için grubun maliyeti düşülür. MFE: asset_behavior.mfe_pct (unrealized_peak_pct son getiridir)
            "net": float(r.get("pnl_pct") or 0.0) - COST.get(g, 0.4), "alpha": None, "mfe": (r.get("asset_behavior") or {}).get("mfe_pct"), "tp": None,
        })
    return rows


def card(rows):
    """Sembol-gün kümeli ortalama ve t. Satır t'si değil: aynı sembolün aynı gündeki seçimleri bağımsız sayılmaz."""
    by = defaultdict(list)
    for r in rows:
        by[(r["symbol"], r["day"])].append(r["net"])
    cm = [statistics.fmean(v) for v in by.values()]
    days = len({r["day"] for r in rows})
    out = {"n": len(rows), "clusters": len(cm), "days": days,
           "mean_net": round(statistics.fmean(r["net"] for r in rows), 3) if rows else None,
           "cluster_mean": round(statistics.fmean(cm), 3) if cm else None,
           "hit_pct": round(100.0 * sum(1 for r in rows if r["net"] > 0) / len(rows), 1) if rows else None, "t": None}
    if len(cm) >= 3:
        sd = statistics.stdev(cm)
        if sd > 1e-12:
            out["t"] = round(statistics.fmean(cm) / (sd / math.sqrt(len(cm))), 2)
    return out


def verdict(c, trials):
    req = TB.required_t(trials)
    if c["clusters"] < MIN_CLUSTERS or c["days"] < MIN_DAYS or c["t"] is None:
        return "YETERSIZ", req
    if c["t"] >= req:
        return "KANIT+", req
    if c["t"] <= -req:
        return "KANIT-", req
    return "FARKSIZ", req


def family(rows, keyf):
    cells = defaultdict(list)
    for r in rows:
        cells[keyf(r)].append(r)
    trials = len(cells)
    out = []
    for k, rs in cells.items():
        c = card(rs)
        v, req = verdict(c, trials)
        out.append({"cell": k, **c, "verdict": v, "required_t": req})
    out.sort(key=lambda x: (x["cluster_mean"] if x["cluster_mean"] is not None else 0.0))
    return out


FAMILIES = {
    "grup": lambda r: r["group"],
    "tur": lambda r: r["type"],
    "rejim": lambda r: r["regime"],
    "grup_x_rejim": lambda r: f'{r["group"]}|{r["regime"]}',
    "tur_x_rejim": lambda r: f'{r["type"]}|{r["regime"]}',
    "faz": lambda r: r["phase"],
    "secim_turu": lambda r: f'{r["kind"]}|{r["flag"]}',
    "elit_mi_dolum_mu": lambda r: "dolum" if "fill" in r["flag"] else "elit",
    "sembol": lambda r: r["symbol"],
}


def walk_forward(rows, keyf, min_train_clusters=10):
    """Her gün D için: D'den önceki günlerden hücre karnesi; karne ortalaması negatif VE t<=-1 olan hücreler D günü 'atla'.
    Kural bilerek gevşek (öğrenme hızı için); hüküm ancak sınama gününde tabanı yenerse anlamlıdır."""
    days = sorted({r["day"] for r in rows})
    res = []
    for i, d in enumerate(days[1:], 1):
        train = [r for r in rows if r["day"] < d]
        test = [r for r in rows if r["day"] == d]
        cells = defaultdict(list)
        for r in train:
            cells[keyf(r)].append(r)
        skip = set()
        for k, rs in cells.items():
            c = card(rs)
            if c["clusters"] >= min_train_clusters and c["t"] is not None and c["t"] <= -1.0:
                skip.add(k)
        kept = [r for r in test if keyf(r) not in skip]
        # hepsi atlandıysa o gün nakitte kalınmıştır: getiri 0 (günü düşürmek kuralı kayırır/cezalandırır)
        res.append({"day": d, "n_test": len(test), "skip_cells": sorted(skip), "base": card(test)["cluster_mean"] if test else None,
                    "filtered": card(kept)["cluster_mean"] if kept else 0.0, "n_kept": len(kept)})
    # sınama günlerinin birleşik karşılaştırması (eşleşmiş: aynı günler)
    pairs = [(x["base"], x["filtered"]) for x in res if x["base"] is not None and x["filtered"] is not None]
    diff = [f - b for b, f in pairs]
    summ = {"test_days": len(pairs), "mean_uplift": round(statistics.fmean(diff), 3) if diff else None,
            "days_better": sum(1 for x in diff if x > 0)}
    return {"days": res, "summary": summ}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--picks")
    ap.add_argument("--archive")
    ap.add_argument("--out")
    a = ap.parse_args()
    report = {}
    for name, path, loader in (("picks", a.picks, load_picks), ("archive", a.archive, load_archive)):
        if not path:
            continue
        rows = loader(path)
        if not rows:
            report[name] = {"n": 0}
            continue
        span = [min(r["ts"] for r in rows), max(r["ts"] for r in rows)]
        fams = {fn: family(rows, kf) for fn, kf in FAMILIES.items() if not (name == "archive" and fn in ("faz", "secim_turu", "elit_mi_dolum_mu"))}
        report[name] = {
            "span_utc": [datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M") for t in span],
            "all": card(rows), "families": fams,
            "walk_forward": {fn: walk_forward(rows, FAMILIES[fn]) for fn in ("grup_x_rejim", "tur_x_rejim", "sembol")},
        }
        if name == "picks":
            mf = [r for r in rows if r["mfe"] is not None and r["tp"]]
            report[name]["mfe_vs_tp"] = {"n": len(mf), "reached_tp_pct": round(100.0 * sum(1 for r in mf if r["mfe"] >= r["tp"]) / len(mf), 1) if mf else None,
                                         "reached_quarter_tp_pct": round(100.0 * sum(1 for r in mf if r["mfe"] >= r["tp"] / 4) / len(mf), 1) if mf else None}
            oc = defaultdict(list)
            for r in rows:
                oc[r["outcome"]].append(r["net"])
            report[name]["outcomes"] = {k: {"n": len(v), "mean_net": round(statistics.fmean(v), 3)} for k, v in oc.items()}
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    for name, rep in report.items():
        if not rep.get("all"):
            continue
        al = rep["all"]
        print(f"\n=== {name} {rep['span_utc'][0]} -> {rep['span_utc'][1]} | n={al['n']} küme={al['clusters']} gün={al['days']} "
              f"net={al['mean_net']} küme-ort={al['cluster_mean']} isabet=%{al['hit_pct']} t={al['t']}")
        for fn, cells in rep["families"].items():
            print(f"-- {fn} ({len(cells)} hücre, baraj t={TB.required_t(len(cells))})")
            show = cells if len(cells) <= 14 else cells[:6] + cells[-6:]
            for c in show:
                print(f"   {c['cell']:<34} n={c['n']:>4} küme={c['clusters']:>3} gün={c['days']} net={c['mean_net']:>7} "
                      f"küme-ort={c['cluster_mean']:>7} isabet=%{c['hit_pct']:>5} t={c['t']} {c['verdict']}")
        for fn, wf in rep["walk_forward"].items():
            print(f"-- ileri backtest ({fn}): {wf['summary']}")
        if "mfe_vs_tp" in rep:
            print(f"-- MFE/hedef: {rep['mfe_vs_tp']}")
            print(f"-- sonuç türleri: {rep['outcomes']}")


if __name__ == "__main__":
    main()
