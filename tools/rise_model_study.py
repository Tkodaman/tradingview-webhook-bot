"""
YÜKSELİŞ POTANSİYELİ MODELİ ÇALIŞMASI — "botun tüm özelliklerinden öğrenen bir sıra, DYL'nin tepesini gerçekten en iyi yapar mı?" (18 Eki 2026)
=====================================================================================================================================
Sorun: DYL sırası elle verilmiş puanların toplamı; ölçümde ileri getiriyi sıralamıyor (IC~0) ve ilk 4 en kötü kova.
Bu araç, tahta satırlarının TÜM özelliklerini (RSI, 1s/4s/gün değişim, hacim, CMF, ATR, gerçek yol, zirveden geri çekilme, kalıcılık,
rölatif güç, sıkışma, olasılık alanı, flash, podyum, hücre puanı, router puanı...) anlık-görüntü içinde sıraya çevirip
İLERİYE DÖNÜK (gün bazlı yürüyen pencere: önceki günlerle eğit, sonraki günde sına) bir model eğitir ve şunu ölçer:
  * örneklem dışı sıra-IC (model sırası vs ileri 180 dk net getiri) — DYL sırasıyla aynı anlarda
  * model ilk-4 vs DYL ilk-4: ileri net, +%2 görme oranı, +%4/-%2 net (sembol-gün kümesi)
  * gün gün: model hangi günlerde DYL'yi yeniyor (tek güne yaslanma yok)
Deneme barajı: (model x hedef) sayısı kadar. Çalıştır:
  python tools/rise_model_study.py scratch/board_copy.jsonl --cache scratch/candles_cache.json [--hours 400] [--cost 0.4]
Hiçbir şeyi değiştirmez.
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import outcome_label as OL  # noqa: E402
from services.engine import trial_bar as TB  # noqa: E402
from tools.dyl_purpose_study import N3, cluster_mean, spearman, tstat  # noqa: E402
from tools.signal_timing_study import BAR, arg, fetch_candles, load_rows  # noqa: E402

NUM = ("rsi", "chg", "chg_1h", "chg_4h", "vol", "xr", "cmf", "atr_pct", "runway", "runway_real", "peak_dd", "persist_s",
       "rs_4h", "squeeze_pct", "cell_pts", "rank_delta", "pf_p", "pf_be", "rank", "rank_key", "tier", "vol_d")
BOOL = ("is_flash", "podium", "late", "entry_ready", "classic_podium", "chase", "thin", "surge", "pf_veto")
STEP_S = 10800  # örtüşmesiz an aralığı (180 dk)


def f_(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def featurize(snap):
    """Anlık görüntü içinde her sayısal özelliği yüzdelik sıraya çevirir (eksik = 0.5) + ham bool'lar. Rejimden bağımsız göreli ölçek."""
    n = len(snap)
    cols = []
    for k in NUM:
        vals = [f_(r.get(k)) for r in snap]
        present = [(v, i) for i, v in enumerate(vals) if v is not None]
        col = [0.5] * n
        if len(present) >= 2:
            present.sort()
            for j, (_, i) in enumerate(present):
                col[i] = j / (len(present) - 1)
        cols.append(col)
        cols.append([0.0 if v is not None else 1.0 for v in vals])   # eksiklik göstergesi
    for k in BOOL:
        cols.append([1.0 if r.get(k) else 0.0 for r in snap])
    return np.array(cols, dtype=float).T


def main():
    path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
    hours, cost = arg("--hours", 400.0), arg("--cost", 0.4)
    cache_path = arg("--cache", "", str)
    rows = [r for r in load_rows(path, time.time() - hours * 3600) if str(r["symbol"]).endswith("USDT")]
    cache = json.load(open(cache_path, encoding="utf-8")) if cache_path and os.path.exists(cache_path) else {}
    syms = sorted({r["symbol"] for r in rows})
    t_lo = int(min(r["ts"] for r in rows) * 1000) - 6 * 3600_000
    t_hi = int(max(r["ts"] for r in rows) * 1000) + 4 * 3600_000
    candles = {s: ([tuple(x) for x in cache[s]] if s in cache else fetch_candles(s, t_lo, t_hi)) for s in syms}
    idx = {s: {c[0]: i for i, c in enumerate(cs)} for s, cs in candles.items()}

    snaps = {}
    for r in rows:
        cs = candles.get(r["symbol"]) or []
        k = idx.get(r["symbol"], {}).get(int(r["ts"] * 1000) // BAR * BAR)
        if k is None or k + N3 + 1 >= len(cs):
            continue
        px = float(r["price"])
        fwd = cs[k + 1:k + 1 + N3]
        lab = OL.label_path(px, fwd, 4.0, 2.0, cost, 180.0)
        r["_r180"] = (fwd[-1][4] / px - 1) * 100 - cost
        r["_mfe"] = max((c[2] / px - 1) * 100 for c in fwd)
        r["_hit2"] = 1.0 if r["_mfe"] >= 2.0 else 0.0
        r["_net42"] = lab["net_pct"] if lab else None
        r["_px"], r["_fwd"] = px, fwd
        snaps.setdefault(round(r["ts"] / 300) * 300, []).append(r)
    keys = [k for k in sorted(snaps) if len(snaps[k]) >= 15]
    days = sorted({int(k // 86400) for k in keys})
    print(f"{sum(len(snaps[k]) for k in keys)} satır, {len(keys)} anlık görüntü, {len(days)} gün, {len(syms)} sembol | maliyet %{cost:g}")
    if len(days) < 3:
        print("En az 3 gün gerekli.")
        return

    X_by, Y_by = {}, {}
    for k in keys:
        X_by[k] = featurize(snaps[k])
        s = snaps[k]
        r180 = np.array([r["_r180"] for r in s])
        Y_by[k] = {"rel180": r180 - r180.mean(), "mfe": np.array([r["_mfe"] for r in s])}

    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    models = {"RIDGE": lambda: Ridge(alpha=10.0),
              "GBM": lambda: HistGradientBoostingRegressor(max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=80, l2_regularization=1.0)}
    targets = ("rel180", "mfe")
    trials = len(models) * len(targets) + 1          # +1: DYL sırası
    need_t = TB.required_t(trials)
    print(f"deneme barajı: {trials} sıralayıcı -> |t| >= {need_t:.2f}")

    # yürüyen pencere: test günü d için eğitim = d'den önceki tüm günler; 180 dk etiket sızıntısına karşı d başından 4 sa önceki anlar
    preds = {}   # (model,hedef) -> {k: skor dizisi}
    for d in days[1:]:
        tr_keys = [k for k in keys if k < d * 86400 - 4 * 3600]
        te_keys = [k for k in keys if int(k // 86400) == d]
        if len(tr_keys) < 20 or not te_keys:
            continue
        Xtr = np.vstack([X_by[k] for k in tr_keys])
        for tg in targets:
            ytr = np.concatenate([Y_by[k][tg] for k in tr_keys])
            for mn, mk in models.items():
                m = mk().fit(Xtr, ytr)
                for k in te_keys:
                    preds.setdefault((mn, tg), {})[k] = m.predict(X_by[k])

    test_keys = sorted({k for p in preds.values() for k in p})
    chosen, last = [], -1e18
    for k in test_keys:
        if k - last >= STEP_S:
            chosen.append(k)
            last = k
    print(f"örneklem dışı: {len(test_keys)} an ({len(chosen)} örtüşmesiz), test günleri {len({int(k // 86400) for k in test_keys})}")

    scorers = {"DYL sırası": lambda k: np.array([-(f_(r.get("rank")) or 999.0) for r in snaps[k]])}
    scorers["ATR tabanı"] = lambda k: np.array([f_(r.get("atr_pct")) or 0.0 for r in snaps[k]])
    scorers["1s değişim"] = lambda k: np.array([f_(r.get("chg_1h")) or 0.0 for r in snaps[k]])
    for (mn, tg), p in preds.items():
        scorers[f"{mn}->{tg}"] = (lambda k, p=p: p[k])

    print(f"\n=== ÖRNEKLEM DIŞI SIRA-IC (180 dk net; örtüşmesiz anlar) ===")
    for name, fn in scorers.items():
        ics = [spearman(list(fn(k)), [r["_r180"] for r in snaps[k]]) for k in chosen]
        ics_m = [spearman(list(fn(k)), [r["_mfe"] for r in snaps[k]]) for k in chosen]
        m, t, n = tstat(ics)
        mm, tm, _ = tstat(ics_m)
        flag = "  <- ANLAMLI" if t is not None and abs(t) >= need_t else ""
        print(f"  {name:<14} IC(180dk) {('—' if m is None else f'{m:+.3f}'):>7} t={t} | IC(MFE) {('—' if mm is None else f'{mm:+.3f}'):>7} t={tm} | an={n}{flag}")

    print("\n=== İLK-4 KARŞILAŞTIRMASI (tüm örneklem dışı anlar; sembol-gün kümesi) ===")
    per_day = {}
    for name, fn in scorers.items():
        top = []
        for k in test_keys:
            sc = fn(k)
            order = np.argsort(-sc, kind="stable")[:4]
            for i in order:
                top.append(snaps[k][i])
        m180, t180, n = cluster_mean(top, lambda r: r["_r180"])
        m42, t42, _ = cluster_mean(top, lambda r: r["_net42"])
        hit2 = 100.0 * sum(r["_hit2"] for r in top) / len(top)
        print(f"  {name:<14} küme {n:>4} | 180dk net %{m180:+.2f} (t={t180}) | +4/-2 net %{m42:+.2f} (t={t42}) | +%2 gördü %{hit2:.1f}")
        for r in top:
            per_day.setdefault(name, {}).setdefault(int(r["ts"] // 86400), []).append(r["_r180"])
    print("\n=== ÇIKIŞ IZGARASI: ilk-4, hedef/stop net (180 dk; sembol-gün kümesi; KEŞİF, örneklem içi seçim) ===")
    grid = [(tp, sl) for tp in (1.0, 1.5, 2.0, 3.0) for sl in (1.0, 2.0, 3.0)]
    for name in ("DYL sırası", "ATR tabanı", "GBM->mfe", "GBM->rel180"):
        fn = scorers.get(name)
        if fn is None:
            continue
        top = [snaps[k][i] for k in test_keys for i in np.argsort(-fn(k), kind="stable")[:4]]
        cells = []
        for tp, sl in grid:
            def nt(r, tp=tp, sl=sl):
                L = OL.label_path(r["_px"], r["_fwd"], tp, sl, cost, 180.0)
                return L["net_pct"] if L else None
            m, t, _ = cluster_mean(top, nt)
            cells.append(f"{tp:g}/{sl:g}:{m:+.2f}({t})")
        print(f"  {name:<12} " + " ".join(cells))
    allr = [r for k in test_keys for r in snaps[k]]
    mA, tA, nA = cluster_mean(allr, lambda r: r["_r180"])
    print(f"  {'TÜM TAHTA':<14} küme {nA:>4} | 180dk net %{mA:+.2f} (t={tA}) | +%2 gördü %{100.0 * sum(r['_hit2'] for r in allr) / len(allr):.1f}")

    print("\n=== GÜN GÜN İLK-4 180 dk ORT. NET (%) ===")
    dd = sorted({d for v in per_day.values() for d in v})
    print("  " + " " * 14 + "".join(f"{time.strftime('%m-%d', time.gmtime(d * 86400)):>9}" for d in dd))
    for name, v in per_day.items():
        print(f"  {name:<14}" + "".join(f"{(sum(v[d]) / len(v[d]) if d in v else float('nan')):>+9.2f}" for d in dd))


if __name__ == "__main__":
    main()
