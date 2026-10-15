"""
MTF PARİTE / CANLI KOD GERİ TESTİ — uygulanan modüllerin (mtf_evidence + feature_lab) gerçek tarihsel veride yürüyen-ileri testi
============================================================================================================================
Çalıştır: python tools/mtf_parity.py <klines.pkl> <panelA_all.pkl> [çıktı.json]
Araştırma betiği (tools/mtf_walkforward.py) ile AYNI veri; fark: skor, canlı sistemde çalışan services/engine/mtf_evidence.py ve
feature_lab.py kodudur (kesit yüzdeliği, ön bilgi ağırlıkları, +4sa çözülmüş IC ile büzülen uyarlama). Saat saat ilerlenir; t anında
yalnız o ana kadar çözülmüş gözlemler görünür (sızıntı yok).
Karşılaştırma: static (yalnız ön bilgi) / adaptive (feature_lab) / legacy (mevcut router mantığının yaklaşık karşılığı).
"""
import json
import math
import os
import pickle
import sys
import tempfile

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from services.engine import mtf_evidence as ev  # noqa: E402
from services.engine.feature_lab import FeatureLab  # noqa: E402
from mtf_research import frame  # noqa: E402
import mtf_walkforward as W  # noqa: E402

COST = 0.4
MAP = {"cmf_15": "cmf_15", "volr_5": "volr_15", "xr": "xr3_15", "macd_1h": "macd_1h", "cmf_1h": "cmf_1h", "rsi_1h": "rsi_1h",
       "dist_ema20_1h": "dist_ema20_1h", "rsi_4h": "rsi_4h", "cmf_4h": "cmf_4h", "dist_ema200_1d": "dist_ema200_1d"}


def main(kl_path, panel_path, out):
    data = pickle.load(open(kl_path, "rb"))
    A = pd.read_pickle(panel_path).reset_index(drop=True)
    px = {s: pd.Series(frame(data["klines"][s]["15m"])["c"].values, index=frame(data["klines"][s]["15m"])["ct"].values) for s in A["sym"].unique()}
    times = sorted(A["t"].unique())
    lab = FeatureLab(tempfile.mkdtemp())
    res = {"static": [], "adaptive": [], "legacy": []}
    ex = {k: [] for k in res}
    nets = {k: [] for k in res}
    ev_hit = {k: [0, 0] for k in res}                  # (top10% içindeki olay, seçilen)
    base_ev, base_n = 0, 0
    wlog = []
    for i, t in enumerate(times):
        g = A[A["t"] == t]
        rows = {}
        for _, r in g.iterrows():
            row = {"market": "CRYPTO", "price": float(px[r["sym"]].get(t, np.nan)), "decision_gate": "ALLOW_ENTRY",
                   "mtf": {k: (None if pd.isna(r[v]) else float(r[v])) for k, v in MAP.items() if k != "xr"},
                   "xray_ratio": None if pd.isna(r["xr3_15"]) else float(r["xr3_15"])}
            if not math.isnan(row["price"]):
                rows[r["sym"]] = row
        if len(rows) < 30:
            continue
        now_s = t / 1000.0
        lab.record(rows, now_s)
        static = ev.cross_section(rows)
        adapt = ev.cross_section(rows, weights_fn=lambda mk: lab.weights(mk, now_s))
        gg = g.set_index("sym")
        legacy = pd.Series(W.cur_score(g).values, index=g["sym"].values)
        y = gg["fwd4"].dropna()
        for name, sc in (("static", {s: o["composite"] for s, o in static.items() if o.get("available")}),
                         ("adaptive", {s: o["composite"] for s, o in adapt.items() if o.get("available")}), ("legacy", legacy.to_dict())):
            common = [s for s in sc if s in y.index]
            if len(common) < 30:
                continue
            sv = pd.Series({s: sc[s] for s in common}); yv = y.loc[common]
            if i % 4 == 0:                                  # 4 saatlik örtüşmesiz örnekleme (hedef +4sa)
                res[name].append(sv.rank().corr(yv.rank()))
                top = yv.loc[sv.nlargest(4).index]
                ex[name].append(top.mean() - yv.mean()); nets[name].append(top.mean() - COST)
                thr = 2.5
                nt = max(1, int(len(yv) * 0.1))
                tk = yv.loc[sv.nlargest(nt).index]
                ev_hit[name][0] += int((tk >= thr).sum()); ev_hit[name][1] += len(tk)
        if i % 4 == 0:
            base_ev += int((y >= 2.5).sum()); base_n += len(y)
        if i % 100 == 0:
            wlog.append({"t": int(t), "weights": lab.weights("CRYPTO", now_s)})
    summ = {}
    br = base_ev / base_n if base_n else 0.0
    for k in res:
        v = np.array(res[k]); e = np.array(ex[k])
        if not len(v):
            continue
        summ[k] = {"ic": round(float(v.mean()), 4), "ic_t": round(float(v.mean() / (v.std(ddof=1) / math.sqrt(len(v)))), 2),
                   "top4_excess_pct": round(float(e.mean()), 3), "excess_t": round(float(e.mean() / (e.std(ddof=1) / math.sqrt(len(e)))), 2),
                   "top4_net_pct": round(float(np.mean(nets[k])), 3), "event_lift_top10": round((ev_hit[k][0] / ev_hit[k][1]) / br, 2) if ev_hit[k][1] and br else None,
                   "n": len(v)}
    out_d = {"summary_fwd4": summ, "lab": lab.status(times[-1] / 1000.0), "weights_samples": wlog[-3:]}
    json.dump(out_d, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=float)
    print(json.dumps(out_d["summary_fwd4"], ensure_ascii=False, indent=1))
    print("lab:", out_d["lab"])


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "mtf_parity.json")
