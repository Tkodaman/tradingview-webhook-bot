"""
DARWIN META-STRATEJİ GERİ TESTİ — stratejiler yarışır, yalnız son dönemde KAZANAN aileye girilir, hepsi kaybediyorsa NAKİT
========================================================================================================================
Kullanım: python -X utf8 tools/darwin_meta_backtest.py [cikti_dizini]   (önce tools/entry_exit_grid.py grid_panel.pkl üretmeli)
İleriye bakma YOK: t anındaki karar yalnız giriş zamanı [t - pencere, t - tutma süresi] aralığındaki (sonucu KESİNLEŞMİŞ) işlemleri kullanır.
Aileler: MOMENTUM_SINIRLI ve DIP (entry_exit_grid tanımları). Politikalar: her zaman açık / meta (pozitif kenarlı aile) / meta-en-iyi-tek.
"""
import json
import math
import os
import sys
import tempfile

import numpy as np
import pandas as pd

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(), "ecb")
FAMS = {"MOM": "MOMENTUM_SINIRLI(+chg24<8, RSI<75)", "DIP": "DIP(rsi<40 & chg24<-2 & taker>=.55)"}
EXITS = {"4/2/6s": 72, "3/2/6s": 72, "3/1.5/4s": 48, "2/1/3s": 36}
WINDOWS_H = (24, 48, 72)
MIN_N = 12


def wil(w, n, z=1.96):
    if n == 0:
        return float("nan")
    p = w / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def entries(P, mask, okcol):
    """Sembol başına 1 saatte en çok bir giriş (bağımlı ardışık örnekler seyreltilir)."""
    m = mask & P[okcol].values.astype(bool)
    ix = np.where(m)[0]
    sym = P.sym.values
    keep, ls, li = [], None, -10 ** 9
    for i in ix:
        if sym[i] == ls and i - li < 12:
            continue
        keep.append(i)
        ls, li = sym[i], i
    return P.iloc[keep]


def summarize(df, rcol, ncol):
    n = len(df)
    if n == 0:
        return {"n": 0}
    w = int((df[rcol] == 1).sum())
    days = max(1e-9, (df.t.max() - df.t.min()) / 86400000) if n > 1 else 1.0
    return {"n": n, "isabet": round(w / n * 100, 1), "wil": round(wil(w, n) * 100, 1), "ort_net_%": round(df[ncol].mean() * 100, 3),
            "toplam_net_%": round(df[ncol].sum() * 100, 1), "gunluk_islem": round(n / days, 1)}


def main():
    blob = pd.read_pickle(os.path.join(OUT, "grid_panel.pkl"))
    P, sets = blob["P"], blob["sets"]
    P = P.sort_values("t").reset_index(drop=True) if False else P
    report = {}
    for ex, hold in EXITS.items():
        rcol, ncol, okcol = "r_" + ex, "n_" + ex, "ok_" + ex
        fam_e = {k: entries(P, sets[v], okcol).sort_values("t").reset_index(drop=True) for k, v in FAMS.items()}
        rep = {"HER_ZAMAN_" + k: summarize(e, rcol, ncol) for k, e in fam_e.items()}
        lag_ms = (hold + 1) * 300000
        for wh in WINDOWS_H:
            win_ms = wh * 3600000
            taken = {k: [] for k in fam_e}
            cash_skips = 0
            for k, e in fam_e.items():
                ts = e.t.values
                nets = e[ncol].values
                cs = np.concatenate([[0.0], np.cumsum(nets)])
                for i in range(len(e)):
                    t = ts[i]
                    lo = np.searchsorted(ts, t - win_ms, "left")
                    hi = np.searchsorted(ts, t - lag_ms, "right")          # yalnız sonucu kesinleşmiş girişler
                    n = hi - lo
                    if n >= MIN_N and (cs[hi] - cs[lo]) / n > 0:
                        taken[k].append(i)
                    else:
                        cash_skips += 1
            meta = pd.concat([fam_e[k].iloc[v] for k, v in taken.items()]) if any(taken.values()) else fam_e["MOM"].iloc[[]]
            rep[f"META_{wh}s(pozitif kenarlı aile)"] = dict(summarize(meta, rcol, ncol), nakitte_atlanan=cash_skips,
                                                           aile_payi={k: len(v) for k, v in taken.items()})
            # zaman dilimlerine göre (ilk %60 / son %40) tutarlılık
            tmin, tmax = P.t.min(), P.t.max()
            split = tmin + 0.6 * (tmax - tmin)
            rep[f"META_{wh}s_ilk60"] = summarize(meta[meta.t < split], rcol, ncol)
            rep[f"META_{wh}s_son40"] = summarize(meta[meta.t >= split], rcol, ncol)
        report[ex] = rep
    path = os.path.join(OUT, "darwin_meta_backtest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    for ex, rep in report.items():
        print("\n== çıkış", ex)
        for k, v in rep.items():
            print(f"  {k:36s} {v}")
    print("rapor:", path)


if __name__ == "__main__":
    main()
