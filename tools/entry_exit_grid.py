"""
GİRİŞ KÜMESİ x ÇIKIŞ AYARI IZGARASI — hangi giriş tanımı hangi TP/SL/süre ile gerçekten kâr üretiyor?
=====================================================================================================
Kullanım: python -X utf8 tools/entry_exit_grid.py [gun=21] [cift=60] [cikti_dizini]
late_gate_study ile AYNI panel ve mum önbelleği (ağ yeniden indirmez). Zaman sıralı eğitim %60 / test %40.
Kümeler: router'ın 'erken' (geç kalınmamış) kümesi, momentum+göreli güç (late_gate_study testinde en iyi), dip dönüşü, taban.
Çıkışlar: sabit TP/SL ve süre ızgarası (maliyet %0.2, aynı mumda ikisi = SL). Okuma: Wilson alt sınır > başabaş değilse kanıt yok.
"""
import json
import math
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import late_gate_study as L  # noqa: E402

COST = 0.002
GRID = [(0.015, 0.010, 24), (0.02, 0.01, 36), (0.02, 0.015, 48), (0.03, 0.015, 48), (0.03, 0.02, 72), (0.04, 0.02, 72), (0.05, 0.025, 144)]


def label_grid(c, h, l, o, tp, sl, hold):
    n = len(c)
    entry = np.full(n, np.nan)
    entry[:-1] = o[1:]
    res = np.zeros(n)
    done = np.zeros(n, bool)
    for k in range(1, hold + 1):
        idx = np.minimum(np.arange(n) + k, n - 1)
        valid = (np.arange(n) + k) < n
        hi = np.where(valid, h[idx], np.nan)
        lo = np.where(valid, l[idx], np.nan)
        slh = lo <= entry * (1 - sl)
        tph = hi >= entry * (1 + tp + COST)
        new = ~done
        res = np.where(new & slh, -1, np.where(new & tph, 1, res))
        done = done | (new & (slh | tph))
    cl = c[np.minimum(np.arange(n) + hold, n - 1)]
    net = np.where(res == 1, tp, np.where(res == -1, -sl - COST, cl / entry - 1 - COST))
    ok = np.zeros(n, bool)
    ok[: n - hold - 1] = True
    return res, net, ok


def main():
    L.DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 21
    L.NPAIR = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    if len(sys.argv) > 3:
        L.OUT = sys.argv[3]
    import time
    end_ms = int(time.time() * 1000)
    nb = L.DAYS * 288 + 900
    frames = {}
    for s in L.symbols():
        try:
            d = L.klines(s, end_ms, nb)
            if len(d) > 3000:
                frames[s] = d
        except Exception as e:
            print("atla", s, e)
    cl = pd.DataFrame({s: d.set_index("t")["c"] for s, d in frames.items()}).sort_index()
    med24 = cl.pct_change(288).median(axis=1)
    med4 = cl.pct_change(48).median(axis=1)
    parts = []
    for s, d in frames.items():
        d = d.copy()
        c, q = d["c"], d["qv"]
        d["chg24"] = c.pct_change(288) * 100
        d["rsi1h"] = L.rsi_1h(c)
        hi24, lo24 = d["h"].rolling(288).max(), d["l"].rolling(288).min()
        d["peak_dd"] = (hi24 - c) / hi24 * 100
        d["pos"] = (c - lo24) / (hi24 - lo24).replace(0, np.nan)
        d["ret1h"] = c.pct_change(12) * 100
        d["ret4h"] = c.pct_change(48) * 100
        d["vol5"] = q.rolling(3).mean() / q.rolling(288).mean()
        d["taker"] = d["tbq"].rolling(12).sum() / q.rolling(12).sum().replace(0, np.nan)
        tt = d["t"]
        d["med24"] = med24.reindex(tt).values * 100
        d["rs4"] = d["ret4h"].values - med4.reindex(tt).values * 100
        cv, hv, lv, ov = (d[x].values for x in "chlo")
        for tp, sl, hold in GRID:
            r, nt, ok = label_grid(cv, hv, lv, ov, tp, sl, hold)
            key = f"{tp*100:g}/{sl*100:g}/{hold*5//60}s"
            d["r_" + key], d["n_" + key], d["ok_" + key] = r, nt, ok
        d["sym"] = s
        parts.append(d.drop(columns=["o", "h", "l", "qv", "tbq"]))
    P = pd.concat(parts, ignore_index=True).dropna(subset=["chg24", "rsi1h", "peak_dd", "pos", "ret4h", "vol5", "rs4"])
    P = P.sort_values(["sym", "t"]).reset_index(drop=True)
    tmin, tmax = P.t.min(), P.t.max()
    split = tmin + 0.6 * (tmax - tmin)
    P["set"] = np.where(P.t < split - 144 * 300000, "train", np.where(P.t >= split, "test", "gap"))
    P = P[P.set != "gap"].reset_index(drop=True)
    P["regime"] = np.where(P.med24 > 1.0, "BOGA", np.where(P.med24 < -1.0, "AYI", "YATAY"))
    late = (P.chg24 > 1.8) | (P.rsi1h > 56) | (P.peak_dd > 1.2) | (P.pos > 0.68) | (P.ret1h > 2.5) | (P.ret4h > 5)
    sets = {
        "TABAN": np.ones(len(P), bool),
        "ROUTER_ERKEN(geç değil)": (~late).values,
        "MOMENTUM(rs4>=1 & vol5>=2 & chg24>1.8)": ((P.rs4 >= 1) & (P.vol5 >= 2) & (P.chg24 > 1.8)).values,
        "MOMENTUM_SINIRLI(+chg24<8, RSI<75)": ((P.rs4 >= 1) & (P.vol5 >= 2) & (P.chg24 > 1.8) & (P.chg24 < 8) & (P.rsi1h < 75)).values,
        "DIP(rsi<40 & chg24<-2 & taker>=.55)": ((P.rsi1h < 40) & (P.chg24 < -2) & (P.taker >= .55)).values,
    }
    out = {"meta": {"gun": round((tmax - tmin) / 86400000, 1), "cift": len(frames)}, "sonuc": {}}
    for nm, m in sets.items():
        out["sonuc"][nm] = {}
        for tp, sl, hold in GRID:
            key = f"{tp*100:g}/{sl*100:g}/{hold*5//60}s"
            be = (sl + COST) / (tp + sl + COST)
            row = {"basabas_%": round(be * 100, 1)}
            for part in ("train", "test"):
                mm = m & (P.set == part).values & P["ok_" + key].values.astype(bool)
                ix = L.dedupe_idx(P, mm)
                if len(ix) == 0:
                    row[part] = {"n": 0}
                    continue
                d = P.iloc[ix]
                w = int((d["r_" + key] == 1).sum())
                row[part] = {"n": len(ix), "hit": round(w / len(ix) * 100, 1), "wil": round(L.wil(w, len(ix)) * 100, 1),
                             "net": round(d["n_" + key].mean() * 100, 3)}
            out["sonuc"][nm][key] = row
    keep = ["t", "sym", "set", "regime"] + [c for c in P.columns if c.startswith(("r_", "n_", "ok_"))]
    pd.to_pickle({"P": P[keep], "sets": sets}, os.path.join(L.OUT, "grid_panel.pkl"))   # meta-strateji (Darwin yarışı) analizi için
    path = os.path.join(L.OUT, "entry_exit_grid.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for nm, rows in out["sonuc"].items():
        print("\n==", nm)
        for key, r in rows.items():
            t = r.get("test", {})
            tr = r.get("train", {})
            print(f"  {key:10s} başabaş %{r['basabas_%']:5.1f} | train n={tr.get('n')} net={tr.get('net')} | TEST n={t.get('n')} isabet={t.get('hit')} wil={t.get('wil')} net={t.get('net')}")
    print("rapor:", path)


if __name__ == "__main__":
    main()
