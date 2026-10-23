"""
Surge siniflandirici calismasi: tahta satirlarindan 180 dk icinde +%2/+%3/+%4 (MFE) görenleri GIRIS ANI ozellikleriyle
onceden ayirt etmek mumkun mu? Yalniz numpy; gun-ileri (walk-forward) dogrulama; permutasyon plasebosu.
Kullanim: USE_POSTGRES=false python -X utf8 tools/surge_classifier_study.py [--reps 100] [--skip-fetch]
Girdi : scratch/surge/raw/board_snapshots.jsonl(.1)  (VPS'ten tar ile indirilir; bu arac VPS'e yazmaz)
Cikti : scratch/surge/klines/*.json (onbellek), scratch/surge/labels.json, scratch/surge/report.json
"""
from __future__ import annotations
import argparse, json, math, os, sys, time, datetime as dt
from collections import defaultdict
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "scratch", "surge")
RAW = os.path.join(OUT, "raw")
KL = os.path.join(OUT, "klines")
BUCKET_S = 1800.0
HORIZ = 36                    # 36 x 5 dk = 180 dk
COST = 0.4                    # % gidis-donus maliyet
KS = (2, 3, 4)
LAM = 50.0
NUM = ["chg", "chg_1h", "chg_4h", "rsi", "vol", "xr", "cmf", "atr_pct", "runway", "runway_real", "peak_dd", "persist_s", "rs_4h",
       "squeeze_pct", "rank", "cell_pts", "tier", "pf_p", "pf_be", "pf_n", "vol_d", "band_scale", "news_pulse", "rank_delta"]
BOOL = ["podium", "late", "is_flash", "entry_ready", "catalyst", "thin", "surge", "chase", "late_runway", "classic_podium"]


def fnum(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ veri
def load_boards():
    rows = []
    for p in ("board_snapshots.jsonl.1", "board_snapshots.jsonl"):
        fp = os.path.join(RAW, p)
        if not os.path.exists(fp):
            continue
        with open(fp, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if (r.get("price") or 0) > 0 and str(r.get("symbol", "")).endswith("USDT"):
                    rows.append(r)
    first = {}
    for r in rows:
        b = math.floor(r["ts"] / BUCKET_S) * BUCKET_S
        if b not in first or r["ts"] < first[b]:
            first[b] = r["ts"]
    boards = defaultdict(dict)
    for r in rows:
        b = math.floor(r["ts"] / BUCKET_S) * BUCKET_S
        if r["ts"] == first[b]:
            boards[b][r["symbol"]] = r            # (sembol, kova) basina tek satir
    return boards, rows


def btc_series(rows):
    return sorted((r["ts"], fnum(r.get("chg_1h"))) for r in rows if r["symbol"] == "BTCUSDT" and fnum(r.get("chg_1h")) is not None)


def btc_at(xs, ts):
    """ts'den ONCE (<=) en yakin BTC chg_1h; 20 dk'dan eskiyse yok."""
    lo, hi = 0, len(xs)
    while lo < hi:
        m = (lo + hi) // 2
        if xs[m][0] <= ts:
            lo = m + 1
        else:
            hi = m
    if lo == 0 or ts - xs[lo - 1][0] > 1200:
        return None
    return xs[lo - 1][1]


def fetch_klines(items, skip_fetch):
    from services.engine.board_learner import _binance_candles
    os.makedirs(KL, exist_ok=True)
    by = defaultdict(list)
    for b, sym, ts in items:
        by[sym].append(ts)
    for n, (sym, tss) in enumerate(sorted(by.items())):
        fp = os.path.join(KL, sym + ".json")
        c = {"covered": [0, 0], "k": {}, "bad": False}
        if os.path.exists(fp):
            c = json.load(open(fp))
        lo, hi = min(tss), max(tss) + 11000
        if c.get("bad") or skip_fetch or (c["covered"][0] and c["covered"][0] <= lo and c["covered"][1] >= hi):
            continue
        t = lo
        try:
            while t < hi:
                got = _binance_candles(sym, t, 1000)
                time.sleep(0.12)
                if not got:
                    break
                for o, op, h, l, cl in got:
                    c["k"][str(o)] = [op, h, l, cl]
                t = got[-1][0] / 1000.0 + 299
                if len(got) < 1000:
                    break
            c["covered"] = [lo, hi]
        except Exception as e:
            msg = str(e)
            if "400" in msg:
                c["bad"] = True
            print("fetch fail", sym, msg[:80], file=sys.stderr)
            time.sleep(1.0)
        json.dump(c, open(fp, "w"))
        if n % 20 == 0:
            print("klines", n, "/", len(by), sym, len(c["k"]), flush=True)


_KC = {}


def load_k(sym):
    if sym in _KC:
        return _KC[sym]
    fp = os.path.join(KL, sym + ".json")
    if not os.path.exists(fp):
        _KC[sym] = None
        return None
    c = json.load(open(fp))
    ks = sorted((int(k), v) for k, v in c["k"].items())
    _KC[sym] = (np.array([k for k, _ in ks], dtype=np.int64), np.array([v for _, v in ks], dtype=float)) if ks else None
    return _KC[sym]


def label_row(sym, ts):
    kk = load_k(sym)
    if kk is None:
        return None
    t, a = kk
    i = int(np.searchsorted(t, int(ts * 1000) + 1))
    if i >= len(t) or t[i] - ts * 1000 > 600000:
        return None
    end = t[i] + HORIZ * 300000
    j = int(np.searchsorted(t, end))
    w = a[i:j]
    tw = t[i:j]
    if len(w) < HORIZ - 2 or (tw[-1] - tw[0]) > (HORIZ + 1) * 300000:
        return None
    e = w[0, 0]
    mfe = (w[:, 1].max() / e - 1) * 100
    mae = (w[:, 2].min() / e - 1) * 100
    r = {"entry": float(e), "mfe": float(mfe), "mae": float(mae)}
    for k in KS:
        hit = np.nonzero(w[:, 1] >= e * (1 + k / 100))[0]
        r["tth%d" % k] = float((hit[0] + 1) * 5) if len(hit) else None
    for tp in KS:
        for sl in (1.5, 2.0):          # SL ve TP ayni mumdaysa SL once (muhafazakar)
            out = None
            for q in range(len(w)):
                if w[q, 2] <= e * (1 - sl / 100):
                    out = -sl
                    break
                if w[q, 1] >= e * (1 + tp / 100):
                    out = float(tp)
                    break
            if out is None:
                out = (w[-1, 3] / e - 1) * 100
            r["sim_%d_%s" % (tp, sl)] = float(out)
    return r


# ------------------------------------------------------------------ ozellikler
def pct_rank(vals):
    out = np.full(len(vals), np.nan)
    idx = [i for i, v in enumerate(vals) if v is not None]
    if not idx:
        return out
    arr = np.array([vals[i] for i in idx], float)
    order = arr.argsort(kind="mergesort")
    rk = np.empty(len(arr))
    srt = arr[order]
    i0 = 0
    while i0 < len(srt):
        i1 = i0
        while i1 + 1 < len(srt) and srt[i1 + 1] == srt[i0]:
            i1 += 1
        rk[order[i0:i1 + 1]] = (i0 + i1) / 2.0
        i0 = i1 + 1
    rk = rk / max(1, len(arr) - 1)
    for j, i in enumerate(idx):
        out[i] = rk[j]
    return out


def build(boards, btcx, labels):
    phases = sorted({r.get("phase") or "NA" for b in boards.values() for r in b.values()})
    tapes = sorted({r.get("tape") or "NA" for b in boards.values() for r in b.values()})
    recs = []
    for b in sorted(boards):
        rs = list(boards[b].values())
        n = len(rs)
        if n < 5:
            continue
        ts0 = rs[0]["ts"]
        bt = btc_at(btcx, ts0)
        c1 = [fnum(r.get("chg_1h")) for r in rs]
        breadth = float(np.mean([1.0 if (v is not None and v > 0) else 0.0 for v in c1]))
        pr = {k: pct_rank([fnum(r.get(k)) for r in rs]) for k in NUM}
        for i, r in enumerate(rs):
            lab = labels.get("%s|%d" % (r["symbol"], int(b)))
            f_raw = [np.nan if fnum(r.get(k)) is None else fnum(r.get(k)) for k in NUM]
            f_rank = [pr[k][i] for k in NUM]
            extra = [1.0 if r.get(k) else 0.0 for k in BOOL]
            extra += [1.0 if (r.get("phase") or "NA") == p else 0.0 for p in phases]
            extra += [1.0 if (r.get("tape") or "NA") == p else 0.0 for p in tapes]
            extra += [np.nan if bt is None else bt, breadth]
            recs.append({"b": b, "day": dt.datetime.fromtimestamp(b, dt.timezone.utc).strftime("%Y-%m-%d"), "sym": r["symbol"],
                         "row": r, "raw": f_raw, "rank": f_rank, "extra": extra, "lab": lab, "n": n})
    extra_names = ["b_" + k for k in BOOL] + ["ph_" + p for p in phases] + ["tp_" + p for p in tapes] + ["btc_1h", "breadth_1h"]
    return recs, extra_names


def matrix(recs, kind, extra_names):
    R = np.array([r["raw"] for r in recs], float)
    K = np.array([r["rank"] for r in recs], float)
    E = np.array([r["extra"] for r in recs], float)
    parts, names = [], []
    if kind in ("raw", "both"):
        parts.append(R)
        names += ["raw_" + k for k in NUM]
    if kind in ("rank", "both"):
        parts.append(K)
        names += ["rk_" + k for k in NUM]
    parts.append(E)
    names += extra_names
    return np.hstack(parts), names


class Prep:
    def fit(self, X):
        with np.errstate(all="ignore"):
            import warnings
            warnings.simplefilter("ignore")
            self.lo = np.nanpercentile(X, 1, axis=0)
            self.hi = np.nanpercentile(X, 99, axis=0)
            Xc = np.clip(X, self.lo, self.hi)
            self.mu = np.nan_to_num(np.nanmean(Xc, axis=0))
            self.sd = np.nan_to_num(np.nanstd(Xc, axis=0))
        self.keep = np.where(self.sd > 1e-9)[0]
        frac = np.isnan(X).mean(axis=0)
        self.miss = np.array([j for j in range(X.shape[1]) if 0.0 < frac[j] < 1.0], int)
        return self

    def tf(self, X):
        Xc = np.clip(X, self.lo, self.hi)
        Z = (Xc - self.mu) / np.where(self.sd > 1e-9, self.sd, 1.0)
        M = np.isnan(X[:, self.miss]).astype(float)
        Z = np.nan_to_num(Z, nan=0.0)
        return np.hstack([Z[:, self.keep], M])


def fit_logit(Z, y, lam=LAM, it=15):
    n, d = Z.shape
    A = np.hstack([np.ones((n, 1)), Z])
    w = np.zeros(d + 1)
    w[0] = math.log(max(y.mean(), 1e-4) / max(1 - y.mean(), 1e-4))
    P = np.eye(d + 1) * lam
    P[0, 0] = 0
    for _ in range(it):
        p = 1 / (1 + np.exp(-np.clip(A @ w, -30, 30)))
        g = A.T @ (p - y) + P @ w
        H = (A * (p * (1 - p))[:, None]).T @ A + P + 1e-6 * np.eye(d + 1)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-5:
            break
    return w


def predict(w, Z):
    return 1 / (1 + np.exp(-np.clip(np.hstack([np.ones((len(Z), 1)), Z]) @ w, -30, 30)))


def auc(s, y):
    y = np.asarray(y)
    pos = y == 1
    if pos.sum() == 0 or (~pos).sum() == 0:
        return None
    r = pct_rank(list(s)) * (len(s) - 1) + 1
    return float((r[pos].sum() - pos.sum() * (pos.sum() + 1) / 2) / (pos.sum() * (~pos).sum()))


# ------------------------------------------------------------------ walk-forward
_XC = {}


def walk_forward(recs, idx_lab, kind, target, extra_names, shuffle_rng=None, want_coef=False):
    days = sorted({recs[i]["day"] for i in idx_lab})
    y_all = np.array([recs[i]["lab"][target] for i in idx_lab], float)
    dd = np.array([recs[i]["day"] for i in idx_lab])
    if shuffle_rng is not None:       # gun ici etiket karistirma
        for d in days:
            m = np.nonzero(dd == d)[0]
            y_all[m] = y_all[shuffle_rng.permutation(m)]
    if kind not in _XC:
        _XC[kind] = matrix([recs[i] for i in idx_lab], kind, extra_names)
    X, fnames = _XC[kind]
    ts = np.array([recs[i]["b"] for i in idx_lab])
    pred, coefs = {}, {}
    for di, d in enumerate(days):
        if di < 2:
            continue
        d0 = dt.datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()
        tr = np.nonzero((dd < d) & (ts < d0 - HORIZ * 300))[0]      # 180 dk gomme (embargo): etiket ortusmesi yok
        te = np.nonzero(dd == d)[0]
        if len(tr) < 300 or y_all[tr].sum() < 10 or len(te) == 0:
            continue
        pp = Prep().fit(X[tr])
        Ztr = pp.tf(X[tr])
        Zte = pp.tf(X[te])
        w = fit_logit(Ztr, y_all[tr])
        p = predict(w, Zte)
        for j, q in zip(te, p):
            pred[idx_lab[j]] = float(q)
        if want_coef:
            nm = [fnames[k] for k in pp.keep] + ["MISS_" + fnames[k] for k in pp.miss]
            coefs[d] = dict(zip(nm, w[1:].tolist()))
    return pred, coefs


# ------------------------------------------------------------------ olcum
def evaluate_picks(recs, scores, target, picker):
    byb = defaultdict(list)
    for i in scores:
        byb[recs[i]["b"]].append(i)
    out = {"hits": 0.0, "picks": 0, "exp": 0.0, "clusters": defaultdict(lambda: [0.0, 0.0, 0]), "aucs": [], "days": defaultdict(lambda: [0.0, 0, 0.0])}
    for b, ix in byb.items():
        if len(ix) < 5:
            continue
        y = np.array([recs[i]["lab"][target] for i in ix], float)
        base = y.mean()
        sel = picker(ix)
        a = auc([scores[i] for i in ix], y)
        if a is not None and np.std([scores[i] for i in ix]) > 0:
            out["aucs"].append(a)
        for i in sel:
            yy = recs[i]["lab"][target]
            day = recs[i]["day"]
            out["hits"] += yy
            out["picks"] += 1
            out["exp"] += base
            c = out["clusters"][(recs[i]["sym"], day)]
            c[0] += yy
            c[1] += base
            c[2] += 1
            d = out["days"][day]
            d[0] += yy
            d[1] += 1
            d[2] += base
    return out


def summarize_eval(o, rng, nboot=1000):
    if o["picks"] == 0:
        return None
    cl = list(o["clusters"].values())
    H = np.array([c[0] for c in cl])
    E = np.array([c[1] for c in cl])
    prec = o["hits"] / o["picks"]
    base = o["exp"] / o["picks"]
    ex = H - E
    t = float(ex.mean() / (ex.std(ddof=1) / math.sqrt(len(ex)))) if len(ex) > 2 and ex.std() > 0 else None
    lifts = []
    for _ in range(nboot):
        s = rng.integers(0, len(cl), len(cl))
        e = E[s].sum()
        if e > 0:
            lifts.append(H[s].sum() / e)
    ci = [float(np.percentile(lifts, 2.5)), float(np.percentile(lifts, 97.5))] if lifts else None
    perday = {d: {"prec": v[0] / v[1], "base": v[2] / v[1], "n": v[1]} for d, v in sorted(o["days"].items())}
    return {"n_picks": o["picks"], "clusters": len(cl), "days": len(o["days"]), "prec": prec, "base": base,
            "lift": prec / base if base > 0 else None, "lift_ci95": ci, "t_cluster": t,
            "auc_mean_bucket": float(np.mean(o["aucs"])) if o["aucs"] else None, "per_day": perday}


def top_k(scores, k):
    return lambda ix: sorted(ix, key=lambda i: -scores[i])[:k]


def top_frac(scores, fr):
    return lambda ix: sorted(ix, key=lambda i: -scores[i])[:max(1, int(math.ceil(fr * len(ix))))]


def sim_expect(recs, scores, picker, tp, sl):
    byb = defaultdict(list)
    for i in scores:
        byb[recs[i]["b"]].append(i)
    cl = defaultdict(lambda: [0.0, 0])
    allv = []
    for b, ix in byb.items():
        if len(ix) < 5:
            continue
        for i in picker(ix):
            v = recs[i]["lab"]["sim_%d_%s" % (tp, sl)] - COST
            c = cl[(recs[i]["sym"], recs[i]["day"])]
            c[0] += v
            c[1] += 1
            allv.append(v)
    if not allv:
        return None
    S = np.array([c[0] for c in cl.values()])
    N = np.array([c[1] for c in cl.values()])
    m = S.sum() / N.sum()
    se = math.sqrt(((S - m * N) ** 2).sum()) / N.sum()
    return {"n": int(N.sum()), "clusters": len(cl), "net_mean_pct": float(m), "ci95": [float(m - 1.96 * se), float(m + 1.96 * se)],
            "win_rate": float(np.mean(np.array(allv) > 0))}


# ------------------------------------------------------------------ ana
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=100)
    ap.add_argument("--skip-fetch", action="store_true")
    a = ap.parse_args()
    rng = np.random.default_rng(7)
    boards, rows = load_boards()
    btcx = btc_series(rows)
    items = [(b, s, boards[b][s]["ts"]) for b in boards for s in boards[b] if len(boards[b]) >= 5]
    print("kovalar", len(boards), "satir", len(items), "sembol", len({s for _, s, _ in items}), flush=True)
    now = time.time()
    items = [it for it in items if it[2] < now - 3.2 * 3600]
    fetch_klines(items, a.skip_fetch)
    labels = {}
    for b, s, ts in items:
        r = label_row(s, ts)
        if r:
            for k in KS:
                r["y%d" % k] = 1.0 if r["mfe"] >= k else 0.0
                r["yn%d" % k] = 1.0 if r["mfe"] >= k + COST else 0.0
            labels["%s|%d" % (s, int(b))] = r
    json.dump(labels, open(os.path.join(OUT, "labels.json"), "w"))
    print("etiketli", len(labels), "/", len(items), flush=True)
    recs, extra_names = build(boards, btcx, labels)
    lab_idx = [i for i, r in enumerate(recs) if r["lab"]]
    rep = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(), "n_rows_labeled": len(lab_idx), "n_rows_unlabeled": len(items) - len(lab_idx),
           "n_symbols": len({recs[i]["sym"] for i in lab_idx}), "days": sorted({recs[i]["day"] for i in lab_idx})}
    base = {}
    for d in rep["days"]:
        ix = [i for i in lab_idx if recs[i]["day"] == d]
        base[d] = {"n": len(ix), **{"y%d" % k: float(np.mean([recs[i]["lab"]["y%d" % k] for i in ix])) for k in KS},
                   **{"yn%d" % k: float(np.mean([recs[i]["lab"]["yn%d" % k] for i in ix])) for k in KS}}
    rep["base_rate_by_day"] = base
    rep["base_rate_pooled"] = {"y%d" % k: float(np.mean([recs[i]["lab"]["y%d" % k] for i in lab_idx])) for k in KS}
    rep["base_rate_pooled_net"] = {"yn%d" % k: float(np.mean([recs[i]["lab"]["yn%d" % k] for i in lab_idx])) for k in KS}
    ttl = {k: [recs[i]["lab"]["tth%d" % k] for i in lab_idx if recs[i]["lab"]["tth%d" % k]] for k in KS}
    rep["median_minutes_to_hit"] = {str(k): (float(np.median(v)) if v else None) for k, v in ttl.items()}

    def moving(i):
        v = fnum(recs[i]["row"].get("chg_1h"))
        return v is not None and v >= 1.5
    mv = {}
    for k in KS:
        hits = [i for i in lab_idx if recs[i]["lab"]["y%d" % k] == 1]
        m1 = [i for i in lab_idx if moving(i)]
        m0 = [i for i in lab_idx if not moving(i)]
        mv[str(k)] = {"hits": len(hits), "share_already_moving": float(np.mean([moving(i) for i in hits])) if hits else None,
                      "share_rows_moving": len(m1) / len(lab_idx),
                      "p_hit_if_moving": float(np.mean([recs[i]["lab"]["y%d" % k] for i in m1])) if m1 else None,
                      "p_hit_if_not_moving": float(np.mean([recs[i]["lab"]["y%d" % k] for i in m0]))}
    rep["already_moving_chg1h_ge_1.5"] = mv

    from services.engine import rank_variant_tournament as RT

    def rkv(i):
        v = fnum(recs[i]["row"].get("rank"))
        return v if v is not None else 9999

    model_pred = {}
    for kind in ("rank", "raw", "both"):
        for k in KS:
            tg = "y%d" % k
            model_pred[(kind, tg)] = walk_forward(recs, lab_idx, kind, tg, extra_names, want_coef=(kind == "both"))
            print("fit", kind, tg, len(model_pred[(kind, tg)][0]), flush=True)
    test_idx = sorted(model_pred[("both", "y2")][0].keys())
    rep["test_days"] = sorted({recs[i]["day"] for i in test_idx})
    rep["n_test_rows"] = len(test_idx)
    rep["test_base_rate"] = {"y%d" % k: float(np.mean([recs[i]["lab"]["y%d" % k] for i in test_idx])) for k in KS}

    def heur_pick(name):
        def f(ix):
            byid = {id(recs[i]["row"]): i for i in ix}
            rws = [recs[i]["row"] for i in ix]
            if name == "DYL_rank":
                return sorted(ix, key=rkv)[:4]
            if name == "ATR_top4":
                return sorted(ix, key=lambda i: -(fnum(recs[i]["row"].get("atr_pct")) or 0))[:4]
            if name == "rsi<55":
                return sorted([i for i in ix if (fnum(recs[i]["row"].get("rsi")) or 99) < 55], key=rkv)[:4]
            if name == "vol>=1.3":
                return sorted([i for i in ix if (fnum(recs[i]["row"].get("vol")) or 0) >= 1.3], key=rkv)[:4]
            if name == "ERKEN_BILESIK":
                return [byid[id(r)] for r in RT.pick_erken_bilesik(rws) if id(r) in byid][:4]
            if name == "GEC_DEGIL":
                return [byid[id(r)] for r in RT.pick_gec_degil(rws) if id(r) in byid][:4]
        return f
    HN = ["DYL_rank", "rsi<55", "vol>=1.3", "ERKEN_BILESIK", "GEC_DEGIL", "ATR_top4"]
    sc0 = {i: 0.0 for i in test_idx}
    rep["heuristics_top4"] = {}
    for hn in HN:
        rep["heuristics_top4"][hn] = {}
        for k in KS:
            rep["heuristics_top4"][hn]["y%d" % k] = summarize_eval(evaluate_picks(recs, sc0, "y%d" % k, heur_pick(hn)), rng)
    rep["single_feature_auc_test_rows"] = {}
    for k in NUM:
        j = NUM.index(k)
        rep["single_feature_auc_test_rows"][k] = {}
        for tg in ("y2", "y3", "y4"):
            sc1 = {i: (recs[i]["rank"][j] if recs[i]["rank"][j] == recs[i]["rank"][j] else 0.5) for i in test_idx}
            o = evaluate_picks(recs, sc1, tg, top_k(sc1, 4))
            rep["single_feature_auc_test_rows"][k][tg] = float(np.mean(o["aucs"])) if o["aucs"] else None
    trials = len(model_pred) + len(HN) * len(KS)
    rep["trials"] = trials
    from services.engine.trial_bar import required_t
    rep["required_t"] = required_t(trials)
    rep["models"] = {}
    for (kind, tg), (pred, coefs) in model_pred.items():
        sc = dict(pred)
        m = {}
        m["top4"] = summarize_eval(evaluate_picks(recs, sc, tg, top_k(sc, 4)), rng)
        m["top10pct"] = summarize_eval(evaluate_picks(recs, sc, tg, top_frac(sc, 0.10)), rng)
        yt = np.array([recs[i]["lab"][tg] for i in sc])
        st = np.array([sc[i] for i in sc])
        m["auc_pooled"] = auc(st, yt)
        m["auc_by_day"] = {}
        for d in sorted({recs[i]["day"] for i in sc}):
            ii = [i for i in sc if recs[i]["day"] == d]
            m["auc_by_day"][d] = auc([sc[i] for i in ii], [recs[i]["lab"][tg] for i in ii])
        dec = np.array_split(np.argsort(st), 10)
        m["calibration"] = [{"decile": j + 1, "mean_pred": float(st[ix].mean()), "actual": float(yt[ix].mean()), "n": int(len(ix))} for j, ix in enumerate(dec)]
        if kind == "both":
            names = sorted({n for c in coefs.values() for n in c})
            stat = []
            for n in names:
                v = [c[n] for c in coefs.values() if n in c]
                stat.append({"feat": n, "mean": float(np.mean(v)), "pos": int(sum(x > 0 for x in v)), "folds": len(v)})
            stat.sort(key=lambda s: -abs(s["mean"]))
            m["top_coefs"] = stat[:12]
        rep["models"]["%s|%s" % (kind, tg)] = m
    sc = dict(model_pred[("both", "y2")][0])
    rep["expectancy_net_after_0.4"] = {}
    for tp in KS:
        for sl in (1.5, 2.0):
            e = {"model_both_y2_top4": sim_expect(recs, sc, top_k(sc, 4), tp, sl),
                 "model_both_y2_top10pct": sim_expect(recs, sc, top_frac(sc, .1), tp, sl),
                 "all_rows": sim_expect(recs, sc, lambda ix: list(ix), tp, sl)}
            s2 = model_pred[("both", "y%d" % tp)][0]
            e["model_both_ytp_top4"] = sim_expect(recs, s2, top_k(s2, 4), tp, sl)
            for hn in HN:
                e["heur_" + hn] = sim_expect(recs, sc0, heur_pick(hn), tp, sl)
            rep["expectancy_net_after_0.4"]["tp%d_sl%s" % (tp, sl)] = e
    rep["placebo"] = {}
    for k in KS:
        tg = "y%d" % k
        sc_ = model_pred[("both", tg)][0]
        o = evaluate_picks(recs, sc_, tg, top_k(sc_, 4))
        obs = o["hits"] / o["picks"] - o["exp"] / o["picks"]
        obs_auc = float(np.mean(o["aucs"]))
        prng = np.random.default_rng(100 + k)
        ex, au = [], []
        for _ in range(a.reps):
            pp, _c = walk_forward(recs, lab_idx, "both", tg, extra_names, shuffle_rng=prng)
            o2 = evaluate_picks(recs, pp, tg, top_k(pp, 4))
            ex.append(o2["hits"] / o2["picks"] - o2["exp"] / o2["picks"])
            au.append(float(np.mean(o2["aucs"])))
        rep["placebo"][tg] = {"obs_excess_prec_top4": obs, "obs_auc_bucket": obs_auc, "null_excess_mean": float(np.mean(ex)),
                              "null_excess_p95": float(np.percentile(ex, 95)), "p_excess": float((1 + sum(x >= obs for x in ex)) / (1 + len(ex))),
                              "null_auc_mean": float(np.mean(au)), "p_auc": float((1 + sum(x >= obs_auc for x in au)) / (1 + len(au))), "reps": a.reps}
        print("placebo", tg, rep["placebo"][tg], flush=True)
    json.dump(rep, open(os.path.join(OUT, "report.json"), "w"), indent=1, ensure_ascii=False, default=float)
    print("OK", os.path.join(OUT, "report.json"))


if __name__ == "__main__":
    main()
