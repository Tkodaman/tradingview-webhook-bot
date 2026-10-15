"""
MTF GERİ TEST (yürüyen-ileri / walk-forward) — adil yarış skorunun tasarım karşılaştırması
=========================================================================================
Çalıştır: python tools/mtf_walkforward.py <panelA_all.pkl> <panelB_df.pkl> [çıktı.json]
  Panel A: 15m/1h/4h/1d özellikleri, saatlik karar (kısa, ~30 gün)   -> hedef +1sa / +4sa
  Panel B: 4h/1d özellikleri, 4 saatlik karar (uzun, ~166 gün)        -> hedef +4sa / +24sa
Stratejiler (hepsi KESİT YÜZDELİĞİ özellikleriyle; karar anında yalnız o ana kadar bilinen veri):
  cur        mevcut router mantığının yaklaşık karşılığı (RSI harmanı bandı + hacim/CMF dilimi + 24sa değişim)  [yalnız panel A]
  blend_avg  "ortalamaya göre": aynı tür göstergenin zaman dilimleri ORTALAMASI (RSI/CMF/hacim) ile skor
  prior      katmanlı, tasarım ilkesinden (ölçümden bağımsız) sabit işaret/ağırlık: mikro tetik + ara momentum + makro 'uzamamış'
  adapt      prior + canlı ölçüm: yalnız karar anından ÖNCEKİ (ufuk kadar gecikmeli) sıra korelasyonlarından büzülerek güncellenen ağırlık
  eqw        tüm özellikler eşit ağırlık, işaret prior'dan (kontrol)
Ölçütler: ortalama IC, en iyi-4 aşırı getiri (evren ortalamasına göre) ve maliyet sonrası, isabet, muazzam-olay yakalama (precision/lift).
Sızıntı önlemi: adapt ağırlıkları t anında yalnız hedefi t'den en az 'ufuk' önce çözülmüş gözlemlerle hesaplanır.
"""
import json
import math
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
COST = 0.4

# (özellik, katman, ön-işaret, ön-ağırlık). Ön işaret/ağırlık TASARIM ilkesidir (admin: yükselmemiş + teyitli aday):
#  mikro  = teyit/tetik (CMF, hacim, taker alış), ara = momentum dönüşü, makro = uzamamış (aşırı yükselmemiş) ve birikim
PRIOR_A = [
    ("cmf_15", "micro", +1, 0.30), ("volr_15", "micro", +1, 0.30), ("xr3_15", "micro", +1, 0.40),
    ("macd_1h", "inter", +1, 0.30), ("cmf_1h", "inter", +1, 0.30), ("rsi_1h", "inter", -1, 0.20), ("dist_ema20_1h", "inter", -1, 0.20),
    ("rsi_4h", "macro", -1, 0.35), ("cmf_4h", "macro", +1, 0.35), ("dist_ema200_1d", "macro", -1, 0.30),
]
PRIOR_B = [
    ("macd_4h", "inter", +1, 0.30), ("cmf_4h", "inter", +1, 0.35), ("rsi_4h", "inter", -1, 0.35),
    ("xr_4h", "micro", +1, 0.35), ("volr_4h", "micro", +1, 0.35), ("ret1", "micro", -1, 0.30),
    ("rsi_1d", "macro", -1, 0.40), ("cmf_1d", "macro", +1, 0.30), ("dist_ema200_1d", "macro", -1, 0.30),
]
LAYER_SHARE = {"micro": 0.40, "inter": 0.35, "macro": 0.25}


def pct(df, f):
    return df.groupby("t")[f].rank(pct=True) * 2.0 - 1.0          # [-1, +1]


def build_scores(df, prior, weights_by_t=None):
    """Katman içi ağırlık normalize edilir; katman payı LAYER_SHARE (ölçümle değişen yalnız katman İÇİ dağılım ve işaret)."""
    P = {f: pct(df, f) for f, *_ in prior}
    out = pd.Series(0.0, index=df.index)
    for layer, share in LAYER_SHARE.items():
        fs = [(f, s, w) for f, l, s, w in prior if l == layer]
        if not fs:
            continue
        den = sum(abs(w) for _, _, w in fs) or 1.0
        for f, s, w in fs:
            out = out + share * (w * s / den) * P[f].fillna(0.0)
    return out


def ic_by_time(df, feat, tgt):
    res = {}
    for t, g in df.groupby("t"):
        g = g[[feat, tgt]].dropna()
        if len(g) >= 30 and g[feat].std() > 0:
            res[t] = g[feat].rank().corr(g[tgt].rank())
    return pd.Series(res)


def adaptive_scores(df, prior, tgt, horizon_steps, window=40, n0=30.0, min_n=12):
    """Her karar anı için ağırlıkları yalnız GEÇMİŞ (hedefi çözülmüş) sıra korelasyonlarından güncelle."""
    times = sorted(df["t"].unique())
    ics = {f: ic_by_time(df, f, tgt) for f, *_ in prior}
    P = {f: pct(df, f) for f, *_ in prior}
    score = pd.Series(0.0, index=df.index)
    for k, t in enumerate(times):
        idx = df.index[df["t"] == t]
        usable = times[:max(0, k - horizon_steps)]                    # hedefi t'den önce çözülmüş anlar
        usable = usable[-window:]
        for layer, share in LAYER_SHARE.items():
            fs = [(f, s, w) for f, l, s, w in prior if l == layer]
            if not fs:
                continue
            ws = []
            for f, s, w in fs:
                ser = ics[f].reindex(usable).dropna()
                if len(ser) >= min_n and ser.std(ddof=1) > 0:
                    tstat = ser.mean() / (ser.std(ddof=1) / math.sqrt(len(ser)))
                    shrink = len(ser) / (len(ser) + n0)
                    learned = float(np.clip(tstat / 3.0, -1.0, 1.0)) * abs(w)            # yön + büyüklük ölçümden, en çok |ön ağırlık|
                    ws.append((1 - shrink) * (s * w) + shrink * learned)
                else:
                    ws.append(s * w)
            den = sum(abs(x) for x in ws) or 1.0
            for (f, _, _), wv in zip(fs, ws):
                score.loc[idx] += share * (wv / den) * P[f].loc[idx].fillna(0.0)
    return score


def evaluate(df, score, tgt, step, k=4, event_thr=None):
    ts = sorted(df["t"].unique())[::step]
    ex, nets, hits, ics, tp, sel, ev, base_n = [], [], [], [], 0, 0, 0, 0
    for t in ts:
        g = df[df["t"] == t]
        s, y = score.loc[g.index], g[tgt]
        m = (~s.isna()) & (~y.isna())
        if m.sum() < 30:
            continue
        s, y = s[m], y[m]
        top = y.loc[s.nlargest(k).index]
        ex.append(top.mean() - y.mean())
        nets.append(top.mean() - COST)
        hits.append(float((top - COST > 0).mean()))
        ics.append(s.rank().corr(y.rank()))
        if event_thr is not None:
            isev = y >= event_thr
            ev += int(isev.sum()); base_n += len(y)
            tk = y.loc[s.nlargest(max(1, int(len(y) * 0.1))).index]
            tp += int((tk >= event_thr).sum()); sel += len(tk)
    if not ex:
        return None
    ex, ics = np.array(ex), np.array(ics)
    sd = ex.std(ddof=1)
    out = {"ic": round(float(ics.mean()), 4), "ic_t": round(float(ics.mean() / (ics.std(ddof=1) / math.sqrt(len(ics)))), 2),
           "excess_pct": round(float(ex.mean()), 3), "excess_t": round(float(ex.mean() / (sd / math.sqrt(len(ex)))), 2) if sd > 0 else 0.0,
           "net_pct": round(float(np.mean(nets)), 3), "hit_net_pct": round(float(np.mean(hits) * 100), 1), "n": len(ex)}
    if event_thr is not None and sel and ev:
        br = ev / base_n
        out["event_lift_top10"] = round((tp / sel) / br, 2)
        out["event_precision_top10_pct"] = round(100 * tp / sel, 2)
        out["event_base_pct"] = round(100 * br, 2)
    return out


def cur_score(df):
    def band(x):
        return np.select([x < 35, x < 46, x <= 58, x <= 64, x <= 70], [0.05, 0.40, 1.0, 0.70, 0.25], 0.0)
    rsi_b = (0.4 * df["rsi_15"] + 0.6 * df["rsi_1h"]).fillna(50)
    cmf_raw = ((df["cmf_15"].clip(-0.25, 0.25) + 0.25) / 0.5).fillna(0.5)
    vr = df["volr_1h"].fillna(1.0)
    vol_raw = np.select([vr >= 3, vr >= 1.5, vr >= 0.8], [1.0, 0.5 + (vr - 1.5) / 1.5 * 0.4, 0.25 + (vr - 0.8) / 0.7 * 0.25], np.maximum(0.05, vr * 0.25))
    chg = df["ret24"].fillna(0)
    s_chg = np.select([chg < -2, chg < 0, chg <= 1.5, chg <= 3], [0.3, 0.6, 1.0, 0.6], 0.2)
    return pd.Series(band(rsi_b.values) * 20 + (vol_raw * 0.6 + cmf_raw * 0.4) * 25 + s_chg * 10, index=df.index)


def blend_avg_score(df, cols):
    """'Ortalamaya göre': aynı göstergenin zaman dilimlerini ORTALAYIP tek değer yapar (RSI ort, CMF ort, hacim ort, işaretler prior)."""
    parts = []
    for fam, sign in (("rsi", -1), ("cmf", +1), ("volr", +1), ("xr3", +1)):
        fs = [c for c in cols if c.startswith(fam + "_") and c in df]
        if fs:
            avg = df[fs].mean(axis=1)
            tmp = pd.DataFrame({"t": df["t"], "v": avg})
            parts.append(sign * (tmp.groupby("t")["v"].rank(pct=True) * 2 - 1).fillna(0))
    return sum(parts) / max(1, len(parts))


def run_panel(df, prior, tgts, steps, event_thr, with_cur):
    out = {}
    cols = [f for f, *_ in prior]
    for tgt, step in zip(tgts, steps):
        res = {}
        if with_cur:
            res["cur"] = evaluate(df, cur_score(df), tgt, step, event_thr=event_thr[tgt])
        res["blend_avg"] = evaluate(df, blend_avg_score(df, [c for c in df.columns if c.split("_")[0] in ("rsi", "cmf", "volr", "xr3")]), tgt, step, event_thr=event_thr[tgt])
        res["prior"] = evaluate(df, build_scores(df, prior), tgt, step, event_thr=event_thr[tgt])
        eq = [(f, l, s, 1.0) for f, l, s, _ in prior]
        res["eqw"] = evaluate(df, build_scores(df, eq), tgt, step, event_thr=event_thr[tgt])
        res["adapt"] = evaluate(df, adaptive_scores(df, prior, tgt, horizon_steps=step), tgt, step, event_thr=event_thr[tgt])
        for k, v in LAYER_SHARE.items():
            lp = [p for p in prior if p[1] == k]
            if lp:
                sc = build_scores(df, [(f, "micro" if False else l, s, w) for f, l, s, w in lp])
                res[f"only_{k}"] = evaluate(df, sc, tgt, step, event_thr=event_thr[tgt])
        out[tgt] = res
    return out


def main(pa, pb, out):
    A = pd.read_pickle(pa).reset_index(drop=True)
    B = pd.read_pickle(pb).reset_index(drop=True)
    for c in ("ret24",):
        if c not in A:
            A[c] = 0.0
    res = {"panel_A": run_panel(A, PRIOR_A, ["fwd1", "fwd4"], [1, 4], {"fwd1": 1.2, "fwd4": 2.5}, True),
           "panel_B": run_panel(B, PRIOR_B, ["fwd4", "fwd24"], [1, 6], {"fwd4": 2.5, "fwd24": 6.0}, False),
           "meta": {"A_obs": int(len(A)), "A_times": int(A["t"].nunique()), "B_obs": int(len(B)), "B_times": int(B["t"].nunique())}}
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("kaydedildi:", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "mtf_walkforward.json")
