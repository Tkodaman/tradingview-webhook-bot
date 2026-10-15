"""
MTF ARAŞTIRMA (uzun örnek) — makro/ara trend göstergelerinin ~5 aylık, çok rejimli doğrulaması
==============================================================================================
Çalıştır: python tools/mtf_research_long.py <klines.pkl> [çıktı.json]
Kısa örnek (30 gün 15m) tek rejimdi; burada 4h mumlarla (en fazla 1000 mum ~166 gün) + günlük mumlarla aylık kararlılık ölçülür.
Özellikler 4h kapanışında hesaplanır (yalnız kapanmış mumlar): rsi_4h, cmf_4h, dist_ema200_4h, macd_4h, xr_4h (taker alış/satış),
xr3_4h (12 saatlik), volr_4h, ret6 (24sa), ret1 (son mum); günlük: rsi_1d, cmf_1d, dist_ema200_1d (asof).
Hedef: +4sa (1 mum) ve +24sa (6 mum) getiri. İstatistik: kesit sıra korelasyonu (IC), aylık kırılım, piyasa yönü (BTC 24sa) kırılımı.
"""
import json
import math
import pickle
import sys
import warnings

import numpy as np
import pandas as pd

sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from mtf_research import cmf, ema, frame, macd_hist, rsi, xr_roll  # noqa: E402

warnings.filterwarnings("ignore")
COST = 0.4


def build_long(data):
    rows = []
    syms = [s for s in data["symbols"] if len(data["klines"][s]["4h"]) >= 600 and len(data["klines"][s]["1d"]) >= 250]
    f4, f1d, c4 = {}, {}, {}
    for s in syms:
        d4, d1 = frame(data["klines"][s]["4h"]), frame(data["klines"][s]["1d"])
        f = pd.DataFrame(index=d4["ct"].values)
        f["rsi_4h"] = rsi(d4["c"]).values
        f["cmf_4h"] = cmf(d4["h"], d4["l"], d4["c"], d4["v"]).values
        f["dist_ema200_4h"] = ((d4["c"] / ema(d4["c"], 200) - 1) * 100).values
        f["macd_4h"] = macd_hist(d4["c"]).values
        f["xr_4h"] = xr_roll(d4, 1).values
        f["xr3_4h"] = xr_roll(d4, 3).values
        f["volr_4h"] = (d4["v"] / d4["v"].rolling(18).mean().shift(1)).values
        f["ret1"] = (d4["c"].pct_change() * 100).values
        f["ret6"] = (d4["c"].pct_change(6) * 100).values
        f["fwd4"] = (d4["c"].shift(-1) / d4["c"] - 1).values * 100
        f["fwd24"] = (d4["c"].shift(-6) / d4["c"] - 1).values * 100
        f4[s] = f
        g = pd.DataFrame(index=d1["ct"].values)
        g["rsi_1d"] = rsi(d1["c"]).values
        g["cmf_1d"] = cmf(d1["h"], d1["l"], d1["c"], d1["v"]).values
        g["dist_ema200_1d"] = ((d1["c"] / ema(d1["c"], 200) - 1) * 100).values
        f1d[s] = g
    ref = "BTCUSDT" if "BTCUSDT" in f4 else syms[0]
    for t in f4[ref].index:
        for s in syms:
            f = f4[s]
            if t not in f.index:
                continue
            r = f.loc[t].to_dict()
            g = f1d[s]
            i = g.index.searchsorted(t, side="right") - 1
            if i < 0:
                continue
            r.update(g.iloc[i].to_dict())
            r["t"], r["sym"] = t, s
            rows.append(r)
    df = pd.DataFrame(rows).dropna(subset=["fwd4", "fwd24", "rsi_4h", "dist_ema200_4h", "rsi_1d"]).reset_index(drop=True)
    btc = f4[ref]["ret6"]
    df["btc24"] = df["t"].map(btc.to_dict())
    return df, syms


def ic_series(df, feat, tgt):
    out = []
    for t, g in df.groupby("t"):
        g = g[[feat, tgt]].dropna()
        if len(g) >= 30 and g[feat].std() > 0:
            out.append((t, g[feat].rank().corr(g[tgt].rank())))
    return out


def summarize(ics):
    v = np.array([x[1] for x in ics])
    if len(v) < 10:
        return None
    sd = v.std(ddof=1)
    return {"ic": round(float(v.mean()), 4), "t": round(float(v.mean() / (sd / math.sqrt(len(v)))), 2) if sd > 0 else 0.0, "n": len(v),
            "pos_frac": round(float((v > 0).mean()), 2)}


def main(path, out):
    data = pickle.load(open(path, "rb"))
    df, syms = build_long(data)
    t0, t1 = pd.to_datetime(df["t"].min(), unit="ms"), pd.to_datetime(df["t"].max(), unit="ms")
    print(f"uzun örnek: {len(df)} gözlem, {len(syms)} sembol, {df['t'].nunique()} karar anı, {t0:%Y-%m-%d} .. {t1:%Y-%m-%d}")
    feats = ["rsi_4h", "cmf_4h", "dist_ema200_4h", "macd_4h", "xr_4h", "xr3_4h", "volr_4h", "ret1", "ret6", "rsi_1d", "cmf_1d", "dist_ema200_1d"]
    res = {"meta": {"obs": int(len(df)), "symbols": len(syms), "times": int(df["t"].nunique()), "from": str(t0), "to": str(t1)}, "ic": {}, "monthly": {}, "by_btc_dir": {}}
    df["month"] = pd.to_datetime(df["t"], unit="ms").dt.strftime("%Y-%m")
    for f_ in feats:
        res["ic"][f_] = {tg: summarize(ic_series(df, f_, tg)) for tg in ("fwd4", "fwd24")}
        mo = {}
        for m, g in df.groupby("month"):
            s_ = summarize(ic_series(g, f_, "fwd24"))
            if s_:
                mo[m] = s_["ic"]
        res["monthly"][f_] = mo
        up, dn = df[df["btc24"] > 0], df[df["btc24"] <= 0]
        res["by_btc_dir"][f_] = {"btc_up": (summarize(ic_series(up, f_, "fwd24")) or {}).get("ic"), "btc_down": (summarize(ic_series(dn, f_, "fwd24")) or {}).get("ic")}
    # kova: aşırı bölgeler (24sa getiri, net)
    def bk(feat, edges):
        o = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            s_ = df[(df[feat] >= lo) & (df[feat] < hi)]["fwd24"]
            if len(s_) >= 100:
                o.append({"range": f"[{lo},{hi})", "n": int(len(s_)), "mean": round(float(s_.mean()), 3), "net": round(float(s_.mean() - COST), 3), "up_pct": round(float((s_ > 0).mean() * 100), 1)})
        return o
    res["buckets"] = {"rsi_4h": bk("rsi_4h", [0, 30, 40, 50, 60, 70, 101]), "rsi_1d": bk("rsi_1d", [0, 30, 40, 50, 60, 70, 101]),
                      "xr_4h": bk("xr_4h", [0, 0.7, 0.9, 1.1, 1.3, 1.6, 100]), "cmf_4h": bk("cmf_4h", [-1, -0.15, -0.05, 0.05, 0.15, 1]),
                      "volr_4h": bk("volr_4h", [0, 0.6, 1.0, 1.6, 2.5, 100]), "dist_ema200_1d": bk("dist_ema200_1d", [-100, -20, -8, 0, 8, 25, 1000])}
    res["universe_mean_fwd24_pct"] = round(float(df["fwd24"].mean()), 3)
    res["universe_mean_fwd4_pct"] = round(float(df["fwd4"].mean()), 3)
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    df.to_pickle(out.replace(".json", "_df.pkl"))
    print("kaydedildi:", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "mtf_long.json")
