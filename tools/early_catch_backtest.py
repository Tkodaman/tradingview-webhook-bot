"""Erken yakalama araştırması: Binance USDT 5dk mumları, +4% net hedef / -2% stop / 6 saat.
Kullanım: python -X utf8 -I tools/early_catch_backtest.py [gun=16] [cift=40] [cikti_dizini]
Repo dosyalarına dokunmaz; önbellek ve çıktı sistem temp altındadır.
"""
import sys, os, json, time, itertools, math, tempfile, urllib.request
import numpy as np, pandas as pd

DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 16
NPAIR = int(sys.argv[2]) if len(sys.argv) > 2 else 40
OUT = sys.argv[3] if len(sys.argv) > 3 else os.path.join(tempfile.gettempdir(), "ecb")
os.makedirs(OUT, exist_ok=True)
BASE = "https://data-api.binance.vision/api/v3"
COST, TP, SL, H = 0.002, 0.04, 0.02, 72
BAD = ("UP", "DOWN", "BULL", "BEAR")
STABLE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "EUR", "EURI", "USD1", "AEUR", "XUSD", "BFUSD", "PAXG", "WBTC", "WBETH", "USDE", "UST"}


def get(url, tries=4):
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            time.sleep(1 + k)
    raise RuntimeError(url)


def symbols():
    t = get(BASE + "/ticker/24hr")
    rows = []
    for x in t:
        s = x["symbol"]
        if not s.endswith("USDT"):
            continue
        b = s[:-4]
        if b in STABLE or any(b.endswith(w) for w in BAD):
            continue
        rows.append((float(x["quoteVolume"]), s))
    rows.sort(reverse=True)
    return [s for _, s in rows[:NPAIR]]


def klines(sym, end_ms, n):
    p = os.path.join(OUT, f"{sym}_{n}.parquet.pkl")
    if os.path.exists(p):
        return pd.read_pickle(p)
    out, end = [], end_ms
    while len(out) < n:
        k = get(f"{BASE}/klines?symbol={sym}&interval=5m&limit=1000&endTime={end}")
        if not k:
            break
        out = k + out
        end = k[0][0] - 1
        if len(k) < 1000:
            break
    out = out[-n:]
    df = pd.DataFrame(out).iloc[:, :11]
    df.columns = ["t", "o", "h", "l", "c", "v", "ct", "qv", "nt", "tbb", "tbq"]
    for c in ["o", "h", "l", "c", "v", "qv", "tbq"]:
        df[c] = df[c].astype(float)
    df["t"] = df["t"].astype("int64")
    df = df[["t", "o", "h", "l", "c", "qv", "tbq"]].drop_duplicates("t").reset_index(drop=True)
    df.to_pickle(p)
    return df


def rsi(c, n):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def label(df):
    n = len(df)
    o, h, l, c = (df[x].values for x in "ohlc")
    entry = np.full(n, np.nan)
    entry[:-1] = o[1:]
    res = np.zeros(n)  # 1 win, -1 loss, 0 timeout
    done = np.zeros(n, bool)
    net = np.full(n, np.nan)
    ok = np.zeros(n, bool)
    ok[: n - H - 1] = True
    for k in range(1, H + 1):
        idx = np.arange(n) + k  # bar i+k (entry bar is i+1 -> bars i+1..i+H)
        idx = np.arange(n) + k
        valid = idx < n
        hi = np.where(valid, h[np.minimum(idx, n - 1)], np.nan)
        lo = np.where(valid, l[np.minimum(idx, n - 1)], np.nan)
        slh = lo <= entry * (1 - SL)
        tph = hi >= entry * (1 + TP + COST)
        new = ~done
        res = np.where(new & slh, -1, np.where(new & tph, 1, res))
        done = done | (new & (slh | tph))
    cl = np.where(np.arange(n) + H < n, c[np.minimum(np.arange(n) + H, n - 1)], np.nan)
    net = np.where(res == 1, TP, np.where(res == -1, -SL - COST, cl / entry - 1 - COST))
    return res, net, ok


def main():
    end_ms = int(time.time() * 1000)
    nb = DAYS * 288 + 900
    syms = symbols()
    frames = {}
    for s in syms:
        try:
            d = klines(s, end_ms, nb)
            if len(d) > 2000:
                frames[s] = d
        except Exception as e:
            print("atla", s, e)
    print("cift:", len(frames))
    # hizalı kapanış matrisi
    cl = pd.DataFrame({s: d.set_index("t")["c"] for s, d in frames.items()}).sort_index()
    r4 = cl.pct_change(48)
    r1 = cl.pct_change(12)
    med4 = r4.median(axis=1)
    breadth = (r4 > 0).mean(axis=1)
    btc4 = r4["BTCUSDT"] if "BTCUSDT" in r4 else med4
    parts = []
    for s, d in frames.items():
        d = d.copy()
        c = d["c"]
        sma = c.rolling(20).mean(); sd = c.rolling(20).std()
        bbw = 4 * sd / sma
        d["bbw_pct"] = bbw.rolling(864).rank(pct=True)
        tr = pd.concat([d.h - d.l, (d.h - c.shift()).abs(), (d.l - c.shift()).abs()], axis=1).max(axis=1)
        d["atr_ratio"] = tr.rolling(14).mean() / tr.rolling(288).mean()
        q = d["qv"]
        d["vol5"] = q.rolling(3).mean() / q.rolling(288).mean()
        d["vol1h"] = q.rolling(12).sum() / (q.rolling(288).mean() * 12)
        d["taker"] = d["tbq"].rolling(12).sum() / q.rolling(12).sum().replace(0, np.nan)
        d["rsi"] = rsi(c, 42)
        d["d24"] = c.pct_change(288)
        d["ret1h"] = c.pct_change(12)
        d["ret4h"] = c.pct_change(48)
        tt = d["t"]
        d["rs4"] = d["ret4h"].values - med4.reindex(tt).values
        d["btc4"] = btc4.reindex(tt).values
        d["breadth"] = breadth.reindex(tt).values
        d["hour"] = pd.to_datetime(tt, unit="ms").dt.hour
        res, net, ok = label(d)
        d["res"], d["net"], d["ok"] = res, net, ok
        d["sym"] = s
        parts.append(d.drop(columns=["o", "h", "l", "qv", "tbq"]))
    P = pd.concat(parts, ignore_index=True)
    P = P.dropna(subset=["bbw_pct", "atr_ratio", "vol1h", "taker", "rsi", "d24", "rs4", "btc4", "breadth", "net"])
    P = P[P.ok].sort_values(["sym", "t"]).reset_index(drop=True)
    tmin, tmax = P.t.min(), P.t.max()
    split = tmin + 0.6 * (tmax - tmin)
    P["set"] = np.where(P.t < split - H * 300000, "train", np.where(P.t >= split, "test", "gap"))
    P = P[P.set != "gap"]
    days = (tmax - tmin) / 86400000
    print(f"gun(etiketli): {days:.1f}  ornek: {len(P)}  train={sum(P.set=='train')} test={sum(P.set=='test')}")
    P.to_pickle(os.path.join(OUT, "panel.pkl"))

    def wil(w, n, z=1.96):
        if n == 0: return float("nan")
        p = w / n
        return (p + z*z/(2*n) - z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))) / (1 + z*z/n)

    def stats(df):
        n = len(df); w = int((df.res == 1).sum())
        return dict(n=n, hit=w / n if n else float("nan"), wil=wil(w, n), net=df.net.mean() * 100 if n else float("nan"),
                    loss=(df.res == -1).mean() if n else float("nan"), to=(df.res == 0).mean() if n else float("nan"))

    def fmt(s):
        tag = " [GURULTU n<30]" if s["n"] < 30 else ""
        return f"n={s['n']} isabet={s['hit']*100:.1f}% WilsonAlt={s['wil']*100:.1f}% ortNet={s['net']:+.3f}% stop={s['loss']*100:.0f}% zamanasimi={s['to']*100:.0f}%{tag}"

    for nm in ["train", "test"]:
        print("BAZ", nm, fmt(stats(P[P.set == nm])))
    # basabas: hit*4 - loss*2.2 + to*ort_to = 0 -> kayip orani ile
    tr, te = P[P.set == "train"], P[P.set == "test"]
    print("Gunluk yon (test) BTC4sa ortalama: %.3f%%" % (te.btc4.mean()*100))

    atoms = {
        "bbw<=10p": lambda d: d.bbw_pct <= .10, "bbw<=25p": lambda d: d.bbw_pct <= .25,
        "atr<0.8": lambda d: d.atr_ratio < .8, "atr<1.0": lambda d: d.atr_ratio < 1.0,
        "vol5>=2": lambda d: d.vol5 >= 2, "vol5>=4": lambda d: d.vol5 >= 4,
        "vol1h>=1.5": lambda d: d.vol1h >= 1.5, "vol1h>=3": lambda d: d.vol1h >= 3,
        "taker>=.55": lambda d: d.taker >= .55, "taker>=.60": lambda d: d.taker >= .60,
        "rs4>=0.5%": lambda d: d.rs4 >= .005, "rs4>=1.5%": lambda d: d.rs4 >= .015,
        "rsi45-65": lambda d: d.rsi.between(45, 65), "rsi>=60": lambda d: d.rsi >= 60, "rsi<=40": lambda d: d.rsi <= 40,
        "d24 0..8%": lambda d: d.d24.between(0, .08), "d24>=8%": lambda d: d.d24 >= .08, "d24<0": lambda d: d.d24 < 0,
        "seans_EU/US(8-22)": lambda d: d.hour.between(8, 21), "seans_Asya(0-8)": lambda d: d.hour < 8,
        "BTC4sa>0": lambda d: d.btc4 > 0, "BTC4sa<0": lambda d: d.btc4 < 0,
        "yukselen>=60%": lambda d: d.breadth >= .6, "yukselen<=40%": lambda d: d.breadth <= .4,
        "ret1h<1%": lambda d: d.ret1h < .01, "ret4h<2%": lambda d: d.ret4h < .02,
    }
    M = {k: f(P).values for k, f in atoms.items()}
    sets = P.set.values
    keys = list(M)
    SYM = P.sym.values
    tidx = np.arange(len(P))

    def dedupe(mask):
        ix = np.where(mask)[0]
        keep, last_s, last_i = [], None, -999
        for i in ix:
            if SYM[i] == last_s and i - last_i < 12:
                continue
            keep.append(i); last_s, last_i = SYM[i], i
        return np.array(keep, int)

    cand = []
    ntried = 0
    for r in (1, 2, 3):
        for combo in itertools.combinations(keys, r):
            m = np.ones(len(P), bool)
            for k in combo: m &= M[k]
            ntried += 1
            mtr = m & (sets == "train")
            if mtr.sum() < 40: continue
            ix = dedupe(mtr)
            if len(ix) < 40: continue
            s = stats(P.iloc[ix])
            cand.append((s["wil"], combo, s))
    cand.sort(key=lambda x: -x[0])
    print(f"\nDenenen kural sayisi: {ntried}; train'de n>=40 olan: {len(cand)}  (COKLU KARSILASTIRMA: en iyi train kurallari sansla sisebilir)")
    print("\n== Train'e gore ilk 12 secilen kural -> TEST sonucu ==")
    rows = []
    for w, combo, s in cand[:12]:
        m = np.ones(len(P), bool)
        for k in combo: m &= M[k]
        ix = dedupe(m & (sets == "test"))
        st = stats(P.iloc[ix]) if len(ix) else dict(n=0, hit=float("nan"), wil=float("nan"), net=float("nan"), loss=float("nan"), to=float("nan"))
        rows.append((combo, s, st))
        print(" + ".join(combo)); print("   train:", fmt(s)); print("   TEST :", fmt(st))
    # test setinde 'en iyi' (n>=30) - secim yanliligi uyarisiyla
    allt = []
    for w, combo, s in cand[:300]:
        m = np.ones(len(P), bool)
        for k in combo: m &= M[k]
        ix = dedupe(m & (sets == "test"))
        if len(ix) >= 30:
            allt.append((stats(P.iloc[ix]), combo))
    allt.sort(key=lambda x: -x[0]["wil"])
    print("\n== (Train-ilk-300 icinden) TEST'te n>=30 Wilson'a gore ilk 3 (secim yanlisi var) ==")
    for st, combo in allt[:3]:
        print(" + ".join(combo)); print("   TEST :", fmt(st))
    # BTC kapisi ve gec kalma: train-ilk kural uzerinde
    top = [c for _, c, _ in cand[:3]] + ([allt[0][1]] if allt else [])
    print("\n== BTC kapisi (TEST) ==")
    for combo in top:
        m = np.ones(len(P), bool)
        for k in combo: m &= M[k]
        m &= sets == "test"
        for nm, g in [("BTC4sa<0", P.btc4.values < 0), ("BTC4sa>=0", P.btc4.values >= 0)]:
            ix = dedupe(m & g)
            print(" + ".join(combo), "|", nm, "|", fmt(stats(P.iloc[ix])) if len(ix) else "n=0")
    print("\n== Gec kalma: ret4h dilimine gore isabet (TUM test, kural yok / ve vol1h>=3 & taker>=.55) ==")
    bins = [-1, -.02, 0, .01, .02, .03, .05, 1]
    for nm, extra in [("kuralsiz", np.ones(len(P), bool)), ("vol1h>=3&taker>=.55", M["vol1h>=3"] & M["taker>=.55"])]:
        for col in ["ret4h", "ret1h"]:
            b = bins if col == "ret4h" else [-1, -.01, 0, .005, .01, .02, .04, 1]
            print(nm, col)
            sub = P[(sets == "test") & extra]
            g = pd.cut(sub[col], b)
            for k, d in sub.groupby(g, observed=True):
                print("  ", k, fmt(stats(d)))
    print("\n== Piyasa yonu (BTC4sa) kuralsiz TEST ==")
    for nm, g in [("<0", te.btc4 < 0), (">=0", te.btc4 >= 0)]:
        print(nm, fmt(stats(te[g])))


main()
