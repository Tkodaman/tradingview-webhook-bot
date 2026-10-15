"""
MUAZZAM TETİK ÇALIŞMASI — lift'in kaynağı, zaman bölünmüş doğrulama ve blok bootstrap güven aralığı
===================================================================================================
Çalıştır: python tools/mtf_trigger_study.py <klines.pkl> <panelA_all.pkl> [çıktı.json]
mtf_evidence.MEASURED sayılarının TEK kaynağı bu betiktir (denetimde "kaynaksız" bulundu).

Olay = hedef getiri, varlığın KENDİ geçmiş oynaklığına (önceki 96 adet 15m getirinin std'si, karekök-zaman ölçekli) göre >= 1.5 sigma.
Tetik = hacim kesit yüzdeliği >= %90 VE CMF(15m) kesit yüzdeliği >= %70 (+ mutlak taban: hacim oranı >= 1.2, CMF > 0).
Lift = tetikte olay oranı / tüm gözlemlerde olay oranı. Güven aralığı: GÜN bazlı blok bootstrap (aynı gün gözlemleri birlikte örneklenir).
Zaman bölünmüş: eşik seçimi ilk yarıda, ölçüm ikinci yarıda (seçim-ölçüm ayrımı); ayrıca boost'un en iyi-4 fazla getirisi yarı yarıya.
"""
import json
import os
import pickle
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from mtf_research import frame  # noqa: E402

Z = 1.5
rng = np.random.default_rng(11)


def lift_ci(df, mask, col, n_boot=1000):
    base = (df[col] >= Z).mean()
    sel = df[mask]
    if len(sel) < 30 or base == 0:
        return None
    point = (sel[col] >= Z).mean() / base
    days = df["day"].unique()
    by_day = {d: g for d, g in df.groupby("day")}
    m_by_day = {d: g[mask.loc[g.index]] for d, g in by_day.items()}
    boots = []
    for _ in range(n_boot):
        pick = rng.choice(days, size=len(days), replace=True)
        allr = pd.concat([by_day[d] for d in pick])
        sels = pd.concat([m_by_day[d] for d in pick])
        b = (allr[col] >= Z).mean()
        if len(sels) and b > 0:
            boots.append((sels[col] >= Z).mean() / b)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return {"lift": round(float(point), 2), "ci95": [round(float(lo), 2), round(float(hi), 2)], "n_trigger": int(len(sel)), "base_event_pct": round(float(base * 100), 2)}


def main(kl, panel, out):
    data = pickle.load(open(kl, "rb"))
    A = pd.read_pickle(panel).reset_index(drop=True)
    sig = {}
    for s in A["sym"].unique():
        d = frame(data["klines"][s]["15m"])
        sig[s] = pd.Series((d["c"].pct_change() * 100).rolling(96).std().values, index=d["ct"].values)
    A["sig15"] = [sig[s].get(t, np.nan) for s, t in zip(A["sym"], A["t"])]
    A = A.dropna(subset=["sig15", "fwd1", "fwd4"])
    A = A[A["sig15"] > 0].copy()
    A["z1"], A["z4"] = A["fwd1"] / (A["sig15"] * 2.0), A["fwd4"] / (A["sig15"] * 4.0)
    A["day"] = (A["t"] // 86400000).astype(int)
    for f in ("volr_15", "cmf_15"):
        A[f + "_q"] = A.groupby("t")[f].rank(pct=True)
    pct_trig = (A["volr_15_q"] >= 0.90) & (A["cmf_15_q"] >= 0.70)
    floor_trig = pct_trig & (A["volr_15"] >= 1.2) & (A["cmf_15"] > 0)
    A = A.reset_index(drop=True)
    pct_trig, floor_trig = pct_trig.reset_index(drop=True), floor_trig.reset_index(drop=True)
    res = {"universe": {"obs": int(len(A)), "symbols": int(A["sym"].nunique()), "days": int(A["day"].nunique())}, "z": Z}
    for nm, m in (("percentile_only", pct_trig), ("with_absolute_floor", floor_trig)):
        res[nm] = {"1h": lift_ci(A, m, "z1"), "4h": lift_ci(A, m, "z4")}
    # zaman bölünmüş: ilk yarı vs ikinci yarı
    cut = A["day"].median()
    for nm, sub in (("first_half", A[A["day"] <= cut]), ("second_half", A[A["day"] > cut])):
        sub = sub.reset_index(drop=True)
        m = ((sub["volr_15_q"] >= 0.90) & (sub["cmf_15_q"] >= 0.70) & (sub["volr_15"] >= 1.2) & (sub["cmf_15"] > 0))
        res[nm] = {"1h": lift_ci(sub, m, "z1", 400), "4h": lift_ci(sub, m, "z4", 400)}
    # yüzdelik eşik duyarlılığı (seçim yalnız ilk yarıda yapılsaydı)
    grid = {}
    first = A[A["day"] <= cut].reset_index(drop=True)
    for vq in (0.80, 0.90, 0.95):
        for cq in (0.50, 0.70, 0.85):
            m = (first["volr_15_q"] >= vq) & (first["cmf_15_q"] >= cq) & (first["volr_15"] >= 1.2) & (first["cmf_15"] > 0)
            if m.sum() >= 30:
                grid[f"vol>={vq}/cmf>={cq}"] = round(float((first[m]["z4"] >= Z).mean() / (first["z4"] >= Z).mean()), 2)
    res["threshold_grid_first_half_4h_lift"] = grid
    best = max(grid, key=grid.get) if grid else None
    res["best_on_first_half"] = best
    if best:
        vq, cq = [float(x.split(">=")[1]) for x in best.replace("vol", "vol").split("/")]
        second = A[A["day"] > cut].reset_index(drop=True)
        m = (second["volr_15_q"] >= vq) & (second["cmf_15_q"] >= cq) & (second["volr_15"] >= 1.2) & (second["cmf_15"] > 0)
        res["best_first_half_applied_on_second_half"] = lift_ci(second, m, "z4", 400)
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "mtf_trigger_study.json")
