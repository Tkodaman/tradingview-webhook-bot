"""
MTF ARAŞTIRMA — çok zaman dilimli göstergelerin GERÇEK öngörü gücü ve adil pay oranları (geriye dönük test)
==========================================================================================================
Çalıştır: python tools/mtf_research.py <klines.pkl> [çıktı.json]
Girdi: tools/mtf_fetch.py'nin indirdiği gerçek Binance mumları (5m/15m/1h/4h/1d; taker alış hacmi = XR).

Sorular:
  S1  Hangi gösterge hangi zaman diliminde öngörücü? (kesit sıra korelasyonu IC, +1sa / +4sa sonraki getiri)
  S2  Zaman dilimi ORTALAMASI (blend) ayrı ayrı kullanmaktan iyi mi? (RSI 15m/1h harmanı vs ayrı)
  S3  "Ortalamaya göre" (piyasa geneline göre normalize / idiosinkratik) ham değerden iyi mi?
  S4  Bantlar (RSI 46-58 'ideal', XR>=1.25 'süpürme' ...) gerçekten daha iyi sonuç veriyor mu? (kova analizi)
  S5  Katmanlı (makro filtre x ara trend x mikro tetik) skor, mevcut harman skorundan muazzam fırsatları daha erken yakalıyor mu?
Metodoloji: karar anı = her tam saat; yalnız KAPANMIŞ mumlar; ileri getiri 15m kapanışlarından; maliyet gidiş-dönüş %0.4;
zaman bazlı train/test (ilk %60 / son %40); IC için örtüşmeyen örnekleme (4sa ufuk için 4 saatte bir).
"""
import json
import math
import pickle
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
COST = 0.4          # %
EVENT_PCT = 2.5     # 'muazzam hareket': +4sa getiri >= %2.5


# ------------------------------------------------------------------ göstergeler
def rsi(c, n=14):
    d = c.diff()
    up, dn = d.clip(lower=0), (-d).clip(lower=0)
    au, ad = up.ewm(alpha=1 / n, adjust=False).mean(), dn.ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + au / ad.replace(0, np.nan))


def cmf(h, l, c, v, n=20):
    rng = (h - l).replace(0, np.nan)
    mfv = ((c - l) - (h - c)) / rng * v
    return mfv.rolling(n).sum() / v.rolling(n).sum()


def ema(c, n):
    return c.ewm(span=n, adjust=False).mean()


def macd_hist(c):
    m = ema(c, 12) - ema(c, 26)
    return (m - ema(m, 9)) / c * 100


def frame(k):
    a = np.array([[float(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), float(x[6]), float(x[7]), float(x[10])] for x in k])
    df = pd.DataFrame(a, columns=["t", "o", "h", "l", "c", "v", "ct", "qv", "tq"])
    return df.drop_duplicates("t").sort_values("t").reset_index(drop=True)


def xr_roll(df, w):
    tq = df["tq"].rolling(w).sum()
    q = df["qv"].rolling(w).sum()
    return tq / (q - tq).replace(0, np.nan)


def tf_features(df, tf):
    """Bir zaman dilimi için gösterge serileri; indeks = mum KAPANIŞ zamanı (ms)."""
    f = pd.DataFrame(index=df["ct"].values)
    c = df["c"]
    f["rsi"] = rsi(c).values
    f["cmf"] = cmf(df["h"], df["l"], c, df["v"]).values
    f["macd"] = macd_hist(c).values
    f["ret1"] = (c.pct_change() * 100).values
    f["dist_ema20"] = ((c / ema(c, 20) - 1) * 100).values
    f["dist_ema50"] = ((c / ema(c, 50) - 1) * 100).values
    f["dist_ema200"] = ((c / ema(c, 200) - 1) * 100).values
    f["xr1"] = xr_roll(df, 1).values
    f["xr3"] = xr_roll(df, 3).values
    n_vol = {"5m": 288, "15m": 96, "1h": 24, "4h": 18, "1d": 20}[tf]
    f["volr"] = (df["v"] / df["v"].rolling(n_vol).mean().shift(1)).values
    return f


def at(f, t_ms):
    """t_ms anında KAPANMIŞ son mumun özellikleri."""
    i = f.index.searchsorted(t_ms, side="right") - 1
    return f.iloc[i] if i >= 0 else None


# ------------------------------------------------------------------ veri seti
def build(data):
    syms = data["symbols"]
    feats, px15, px1h = {}, {}, {}
    for s in syms:
        kl = data["klines"][s]
        if len(kl["15m"]) < 2000 or len(kl["1h"]) < 300 or len(kl["4h"]) < 250 or len(kl["1d"]) < 250:
            continue
        d = {iv: frame(kl[iv]) for iv in ("5m", "15m", "1h", "4h", "1d")}
        feats[s] = {iv: tf_features(d[iv], iv) for iv in d}
        px15[s] = d["15m"].set_index("ct")["c"]
        px1h[s] = d["1h"].set_index("ct")["c"]
    syms = list(feats)
    ref = "BTCUSDT" if "BTCUSDT" in px15 else syms[0]
    t_all = sorted(px15[ref].index)                                  # referans sembolün 15m kapanışları (kesişim, halt eden sembolde boşalırdı)
    hours = [t for t in t_all if int(t + 1) % 3600000 == 0]          # 15m kapanış = ...:59:59.999 -> tam saat
    hours = hours[48:]                                               # ısınma (özellikler tam geçmişten hesaplanır; yalnız 15m yuvarlanan pencereler için)
    rows = []
    for t in hours:
        for s in syms:
            f = feats[s]
            r1, r4, r15, r1h, r4h, r1d = at(f["5m"], t), None, at(f["15m"], t), at(f["1h"], t), at(f["4h"], t), at(f["1d"], t)
            if any(x is None for x in (r15, r1h, r4h, r1d)):
                continue
            p0 = px15[s].get(t)
            p1, p4 = px15[s].get(t + 3600000), px15[s].get(t + 4 * 3600000)
            h24 = at(f["1h"], t - 24 * 3600000)
            row = {"t": t, "sym": s, "fwd1": None if not (p0 and p1) else (p1 / p0 - 1) * 100,
                   "fwd4": None if not (p0 and p4) else (p4 / p0 - 1) * 100}
            for nm in ("rsi", "cmf", "volr", "xr1", "xr3", "ret1"):
                row[f"{nm}_15"] = r15[nm]
            for nm in ("rsi", "cmf", "volr", "macd", "dist_ema20", "dist_ema50", "xr3", "ret1"):
                row[f"{nm}_1h"] = r1h[nm]
            for nm in ("rsi", "cmf", "macd", "dist_ema200", "volr"):
                row[f"{nm}_4h"] = r4h[nm]
            for nm in ("rsi", "cmf", "dist_ema200"):
                row[f"{nm}_1d"] = r1d[nm]
            if r1 is not None:
                for nm in ("rsi", "volr", "xr3", "cmf"):
                    row[f"{nm}_5"] = r1[nm]
            ser = px1h[s]
            c_now, c_24, c_4 = ser.asof(t), ser.asof(t - 24 * 3600000), ser.asof(t - 4 * 3600000)
            row["ret24"] = (c_now / c_24 - 1) * 100 if h24 is not None and c_24 else None
            row["ret4"] = (c_now / c_4 - 1) * 100 if c_4 else None
            rows.append(row)
    return pd.DataFrame(rows), syms


# ------------------------------------------------------------------ istatistik
def spearman_by_time(df, feat, tgt, step):
    ts = sorted(df["t"].unique())[::step]
    ics = []
    for t in ts:
        g = df[df["t"] == t][[feat, tgt]].dropna()
        if len(g) >= 30 and g[feat].std() > 0:
            ics.append(g[feat].rank().corr(g[tgt].rank()))
    ics = np.array(ics)
    if len(ics) < 8:
        return None
    m, sd = ics.mean(), ics.std(ddof=1)
    return {"ic": round(float(m), 4), "t": round(float(m / (sd / math.sqrt(len(ics)))), 2) if sd > 0 else 0.0, "n_times": len(ics),
            "pos_frac": round(float((ics > 0).mean()), 2)}


def bucket_table(df, feat, edges, tgt="fwd4"):
    g = df[[feat, tgt]].dropna()
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        s = g[(g[feat] >= lo) & (g[feat] < hi)][tgt]
        if len(s) >= 30:
            out.append({"range": f"[{lo},{hi})", "n": int(len(s)), "mean_pct": round(float(s.mean()), 3), "net_pct": round(float(s.mean() - COST), 3),
                        "up_pct": round(float((s > 0).mean() * 100), 1)})
    return out


def idio(df, feat):
    """Piyasa geneline göre (kesit medyanı çıkarılmış) idiosinkratik bileşen."""
    return df[feat] - df.groupby("t")[feat].transform("median")


def rank_norm(df, feat):
    return df.groupby("t")[feat].rank(pct=True) - 0.5


def topk_eval(df, score, k=4, tgt="fwd4", step=4):
    ts = sorted(df["t"].unique())[::step]
    picks, base, hits = [], [], []
    for t in ts:
        g = df[df["t"] == t][[score, tgt]].dropna()
        if len(g) < 30:
            continue
        top = g.nlargest(k, score)[tgt]
        picks.append(top.mean())
        base.append(g[tgt].mean())
        hits.append((top - COST > 0).mean())
    if not picks:
        return None
    p, b = np.array(picks), np.array(base)
    ex = p - b
    return {"top_mean_pct": round(float(p.mean()), 3), "universe_mean_pct": round(float(b.mean()), 3), "excess_pct": round(float(ex.mean()), 3),
            "excess_t": round(float(ex.mean() / (ex.std(ddof=1) / math.sqrt(len(ex)))), 2) if ex.std(ddof=1) > 0 else 0.0,
            "net_mean_pct": round(float(p.mean() - COST), 3), "hit_net_pct": round(float(np.mean(hits) * 100), 1), "n_times": len(p)}


def event_capture(df, score, tgt="fwd4", thr=EVENT_PCT, step=4, top_frac=0.10, k=4):
    ts = sorted(df["t"].unique())[::step]
    tp = ev = sel = tpk = 0
    base_n = base_ev = 0
    for t in ts:
        g = df[df["t"] == t][[score, tgt]].dropna()
        if len(g) < 30:
            continue
        isev = g[tgt] >= thr
        ev += int(isev.sum())
        base_n += len(g)
        n_top = max(1, int(len(g) * top_frac))
        top = g.nlargest(n_top, score)
        tp += int((top[tgt] >= thr).sum())
        sel += n_top
        tk = g.nlargest(k, score)
        tpk += int((tk[tgt] >= thr).sum())
    base_rate = ev / base_n if base_n else 0.0
    return {"events": ev, "base_rate_pct": round(base_rate * 100, 2), "recall_top10pct": round(tp / ev * 100, 1) if ev else None,
            "precision_top10pct": round(tp / sel * 100, 2) if sel else None, "precision_top4": round(tpk / (k * len(ts)) * 100, 2),
            "lift_top10pct": round((tp / sel) / base_rate, 2) if sel and base_rate else None}


# ------------------------------------------------------------------ skorlar
def rsi_band(x):
    """Router'ın mevcut RSI bandı (fair_rank.rsi_raw_value)."""
    return np.select([x < 35, x < 46, x <= 58, x <= 64, x <= 70], [0.05, 0.40, 1.0, 0.70, 0.25], 0.0)


def score_current(df):
    """Mevcut router mantığının YAKLAŞIK karşılığı: RSI 15m/1h HARMANI (0.4/0.6) bandı + hacim/CMF dilimi (CMF 15m) + günlük değişim."""
    rsi_b = 0.4 * df["rsi_15"] + 0.6 * df["rsi_1h"]
    s_rsi = rsi_band(rsi_b.fillna(50).values) * 20
    cmf_raw = ((df["cmf_15"].clip(-0.25, 0.25) + 0.25) / 0.5).fillna(0.5)
    vr = df["volr_1h"].fillna(1.0)
    vol_raw = np.select([vr >= 3, vr >= 1.5, vr >= 0.8], [1.0, 0.5 + (vr - 1.5) / 1.5 * 0.4, 0.25 + (vr - 0.8) / 0.7 * 0.25], np.maximum(0.05, vr * 0.25))
    s_vc = (vol_raw * 0.6 + cmf_raw * 0.4) * 25
    chg = df["ret24"].fillna(0)
    s_chg = np.select([chg < -2, chg < 0, chg <= 1.5, chg <= 3], [0.3, 0.6, 1.0, 0.6], 0.2) * 10
    return s_rsi + s_vc + s_chg


def clip01(x):
    return np.clip(x, 0.0, 1.0)


def layers(df):
    """Katmanlı kanıt: makro (yön filtresi) / ara trend (momentum) / mikro (tetik). Her bileşen 0-1; ortalama alma YOK, katman başına ayrı."""
    macro = (clip01((df["dist_ema200_1d"].fillna(0) + 10) / 12) * 0.35 + rsi_band(df["rsi_4h"].fillna(50).values) * 0.30 +
             clip01((df["cmf_4h"].fillna(0) + 0.15) / 0.30) * 0.35)
    inter = (rsi_band(df["rsi_1h"].fillna(50).values) * 0.30 + clip01((df["macd_1h"].fillna(0) + 0.15) / 0.30) * 0.25 +
             clip01((df["cmf_1h"].fillna(0) + 0.15) / 0.30) * 0.25 + clip01(1 - (df["dist_ema20_1h"].fillna(0) - 0.5).abs() / 3.0) * 0.20)
    micro = (clip01((df["xr3_15"].fillna(1) - 0.9) / 0.6) * 0.40 + clip01((df["volr_15"].fillna(1) - 0.8) / 2.2) * 0.35 +
             clip01((df["cmf_15"].fillna(0) + 0.15) / 0.30) * 0.25)
    return macro, inter, micro


FEATS = ["rsi_15", "cmf_15", "volr_15", "xr1_15", "xr3_15", "ret1_15", "rsi_1h", "cmf_1h", "volr_1h", "macd_1h", "dist_ema20_1h", "dist_ema50_1h", "xr3_1h",
         "ret1_1h", "rsi_4h", "cmf_4h", "macd_4h", "dist_ema200_4h", "volr_4h", "rsi_1d", "cmf_1d", "dist_ema200_1d", "ret24", "ret4",
         "rsi_5", "volr_5", "xr3_5", "cmf_5"]


def main(path, out):
    data = pickle.load(open(path, "rb"))
    df, syms = build(data)
    df = df.dropna(subset=["fwd1", "fwd4"]).reset_index(drop=True)
    print(f"gözlem: {len(df)}  sembol: {len(syms)}  saat: {df['t'].nunique()}")
    res = {"meta": {"obs": int(len(df)), "symbols": len(syms), "hours": int(df["t"].nunique()), "cost_pct": COST, "event_pct": EVENT_PCT}}

    # --- S1: tek gösterge IC
    ic = {}
    for f_ in FEATS:
        if f_ not in df:
            continue
        ic[f_] = {"fwd1": spearman_by_time(df, f_, "fwd1", 1), "fwd4": spearman_by_time(df, f_, "fwd4", 4)}
    res["S1_ic"] = ic

    # --- S2: harman vs ayrı
    df["rsi_blend_15_1h"] = 0.4 * df["rsi_15"] + 0.6 * df["rsi_1h"]
    df["rsi_blend_nasdaq"] = 0.30 * df["rsi_15"] + 0.35 * df["rsi_1h"] + 0.35 * df["rsi_4h"]
    res["S2_blend"] = {k: {"fwd1": spearman_by_time(df, k, "fwd1", 1), "fwd4": spearman_by_time(df, k, "fwd4", 4)}
                       for k in ("rsi_15", "rsi_1h", "rsi_4h", "rsi_blend_15_1h", "rsi_blend_nasdaq")}

    # --- S3: ham vs piyasa-geneline göre (idiosinkratik)
    s3 = {}
    for f_ in ("volr_15", "xr3_15", "ret1_15", "volr_1h", "rsi_15", "rsi_1h", "cmf_15", "cmf_1h", "xr3_1h"):
        df[f_ + "_idio"] = idio(df, f_)
        s3[f_] = {"raw_fwd1": spearman_by_time(df, f_, "fwd1", 1), "idio_fwd1": spearman_by_time(df, f_ + "_idio", "fwd1", 1),
                  "raw_fwd4": spearman_by_time(df, f_, "fwd4", 4), "idio_fwd4": spearman_by_time(df, f_ + "_idio", "fwd4", 4)}
    res["S3_raw_vs_idio"] = s3

    # --- S4: bant analizi
    res["S4_buckets"] = {
        "rsi_15": bucket_table(df, "rsi_15", [0, 30, 40, 46, 52, 58, 64, 70, 101]),
        "rsi_1h": bucket_table(df, "rsi_1h", [0, 30, 40, 46, 52, 58, 64, 70, 101]),
        "rsi_4h": bucket_table(df, "rsi_4h", [0, 35, 45, 55, 65, 75, 101]),
        "xr3_15": bucket_table(df, "xr3_15", [0, 0.7, 0.9, 1.0, 1.1, 1.25, 1.5, 100]),
        "volr_15": bucket_table(df, "volr_15", [0, 0.5, 0.8, 1.2, 1.8, 3, 100]),
        "cmf_15": bucket_table(df, "cmf_15", [-1, -0.2, -0.05, 0.05, 0.2, 1]),
        "cmf_4h": bucket_table(df, "cmf_4h", [-1, -0.15, -0.05, 0.05, 0.15, 1]),
        "dist_ema200_1d": bucket_table(df, "dist_ema200_1d", [-100, -20, -10, -3, 0, 3, 10, 30, 1000]),
        "dist_ema200_4h": bucket_table(df, "dist_ema200_4h", [-100, -10, -4, 0, 4, 10, 1000]),
        "ret24_extension": bucket_table(df, "ret24", [-100, -6, -2, 0, 2, 5, 10, 1000]),
    }

    # --- S5: skor karşılaştırması (train/test)
    ts_sorted = sorted(df["t"].unique())
    cut = ts_sorted[int(len(ts_sorted) * 0.6)]
    test = df[df["t"] >= cut].copy()
    train = df[df["t"] < cut].copy()
    for d_ in (train, test, df):
        d_["score_current"] = score_current(d_)
        m_, h_, u_ = layers(d_)
        d_["L_macro"], d_["L_inter"], d_["L_micro"] = m_, h_, u_
        d_["score_layered_eq"] = (m_ + h_ + u_) / 3.0
        d_["score_gate"] = m_ * h_ * u_                                           # hepsi birlikte (birleşik kanıt)
        d_["score_gate_soft"] = (m_ ** 0.5) * (h_ ** 0.8) * (u_ ** 1.0)           # makro yumuşak filtre, tetik tam ağırlık
    # ridge tavanı: sıra-normalize özelliklerle (tavan/kıyas), train'de eğit, test'te değerlendir
    use = [f_ for f_ in FEATS if f_ in df and df[f_].notna().mean() > 0.9]
    Xtr = pd.concat([rank_norm(train.assign(), f_).rename(f_) for f_ in use], axis=1).fillna(0).values
    ytr = (train["fwd4"] - train.groupby("t")["fwd4"].transform("mean")).values
    lam = 1e3
    w = np.linalg.solve(Xtr.T @ Xtr + lam * np.eye(Xtr.shape[1]), Xtr.T @ ytr)
    Xte = pd.concat([rank_norm(test.assign(), f_).rename(f_) for f_ in use], axis=1).fillna(0).values
    test["score_ridge"] = Xte @ w
    res["S5_ridge_weights"] = {f_: round(float(x), 4) for f_, x in sorted(zip(use, w), key=lambda kv: -abs(kv[1]))}
    grp = {"mikro_5_15": [f_ for f_ in use if f_.endswith(("_15", "_5"))], "ara_1h": [f_ for f_ in use if f_.endswith("_1h")],
           "makro_4h_1d": [f_ for f_ in use if f_.endswith(("_4h", "_1d"))], "uzanti/genel": [f_ for f_ in use if f_ in ("ret24", "ret4")]}
    tot = sum(abs(x) for x in w) or 1.0
    res["S5_ridge_layer_share_pct"] = {g: round(100 * sum(abs(w[use.index(f_)]) for f_ in fl) / tot, 1) for g, fl in grp.items()}

    comp = {}
    for nm in ("score_current", "score_layered_eq", "score_gate", "score_gate_soft", "score_ridge"):
        comp[nm] = {"ic_fwd4": spearman_by_time(test, nm, "fwd4", 4), "ic_fwd1": spearman_by_time(test, nm, "fwd1", 1),
                    "top4_fwd4": topk_eval(test, nm, 4, "fwd4", 4), "top4_fwd1": topk_eval(test, nm, 4, "fwd1", 1),
                    "events": event_capture(test, nm, "fwd4", EVENT_PCT, 4)}
    res["S5_test_composites"] = comp
    res["S5_test_period"] = {"from": int(cut), "obs": int(len(test)), "hours": int(test["t"].nunique())}
    # katman bazlı IC (test)
    res["S5_layer_ic_test"] = {nm: {"fwd1": spearman_by_time(test, nm, "fwd1", 1), "fwd4": spearman_by_time(test, nm, "fwd4", 4)}
                               for nm in ("L_macro", "L_inter", "L_micro")}
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=lambda o: None if o is None else float(o))
    print("kaydedildi:", out)
    test.to_pickle(out.replace(".json", "_test.pkl"))
    df.to_pickle(out.replace(".json", "_all.pkl"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "mtf_results.json")
