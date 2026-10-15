"""
GEÇ-KALMA KAPISI ARAŞTIRMASI — router'ın 'GEÇ KALINDI' etiketi gerçekten kötü girişleri mi ayıklıyor, yoksa fırsatları mı siliyor?
=================================================================================================================================
Kullanım: python -X utf8 tools/late_gate_study.py [gun=21] [cift=60] [cikti_dizini]
Repo dosyalarına dokunmaz; önbellek/çıktı sistem temp altındadır (early_catch_backtest ile aynı mum önbelleği biçimi).

Router (routers/market_router.py) is_late_fomo = chg24>1.8 | RSI>56 | zirveden geri çekilme>1.2 | gün aralığında konum>0.68 | ivme(1s>2.5, 4s>5).
Bu araç her alt koşulu Binance 5 dk mumlarından yeniden üretir ve şunları ölçer (eğitim %60 / test %40, zaman sıralı, arada boşluk):
  1) Her alt koşul işaretli vs işaretsiz: isabet (TP4/SL2/6s, maliyet %0.2), ort. net, Wilson alt sınır, 2 sa patlama (+%5) oranı
  2) Rejime göre (evren medyan 24s değişimi: BOĞA / YATAY / AYI) — sabit eşik boğada mı fazla mı kesiyor?
  3) Alternatif geç-kalma tanımları: işaretsiz kümenin kalitesi (net) korunurken aday havuzu ne kadar büyüyor?
  4) Erken tespit imzaları (dip dönüşü, sıkışma, alıcı baskısı): eğitimde seç, testte doğrula
Okuma: Wilson alt sınır başabaşın (≈%35.5) üstünde değilse kârlılık KANITLANMAMIŞTIR. n<30 = gürültü. Çoklu karşılaştırma yanlılığı vardır.
"""
import itertools
import json
import math
import os
import sys
import tempfile
import time
import urllib.request

import numpy as np
import pandas as pd

DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 21
NPAIR = int(sys.argv[2]) if len(sys.argv) > 2 else 60
OUT = sys.argv[3] if len(sys.argv) > 3 else os.path.join(tempfile.gettempdir(), "ecb")
os.makedirs(OUT, exist_ok=True)
BASE = "https://data-api.binance.vision/api/v3"
COST, TP, SL, H = 0.002, 0.04, 0.02, 72          # +%4 net / -%2 / 6 saat (5 dk mum)
PUMP, PH = 0.05, 24                               # arena 'patlama': 2 saatte +%5
BAD = ("UP", "DOWN", "BULL", "BEAR")
STABLE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "EUR", "EURI", "USD1", "AEUR", "XUSD", "BFUSD", "PAXG", "WBTC", "WBETH", "USDE", "UST", "RLUSD"}
BREAKEVEN = (SL + COST) / (TP + SL + COST)


def get(url, tries=4):
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            time.sleep(1 + k)
    raise RuntimeError(url)


def symbols():
    rows = []
    for x in get(BASE + "/ticker/24hr"):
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
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 6 * 3600:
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


def rsi_1h(c):
    """Saatlik RSI14: her 5 dk barında son saatlik kapanışlar üzerinden (12 bar adımlı seri, ileri doldurma; geleceğe bakmaz)."""
    hourly = c.iloc[11::12]
    r = rsi(hourly.reset_index(drop=True), 14)
    r.index = hourly.index
    return r.reindex(c.index).ffill()


def label(df):
    n = len(df)
    o, h, l, c = (df[x].values for x in "ohlc")
    entry = np.full(n, np.nan)
    entry[:-1] = o[1:]
    res = np.zeros(n)
    done = np.zeros(n, bool)
    for k in range(1, H + 1):
        idx = np.minimum(np.arange(n) + k, n - 1)
        valid = (np.arange(n) + k) < n
        hi = np.where(valid, h[idx], np.nan)
        lo = np.where(valid, l[idx], np.nan)
        slh = lo <= entry * (1 - SL)
        tph = hi >= entry * (1 + TP + COST)
        new = ~done
        res = np.where(new & slh, -1, np.where(new & tph, 1, res))     # aynı mumda ikisi = SL (muhafazakâr)
        done = done | (new & (slh | tph))
    cl = c[np.minimum(np.arange(n) + H, n - 1)]
    net = np.where(res == 1, TP, np.where(res == -1, -SL - COST, cl / entry - 1 - COST))
    # 2 sa patlama: sonraki 24 barın en yükseği girişin +%5 üstü
    fmax = pd.Series(h[::-1]).rolling(PH, min_periods=1).max().values[::-1]
    fmax = np.concatenate([fmax[1:], [np.nan]])
    pump = (fmax / entry - 1) >= PUMP
    ok = np.zeros(n, bool)
    ok[: n - H - 1] = True
    return res, net, pump, ok


def wil(w, n, z=1.96):
    if n == 0:
        return float("nan")
    p = w / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def build():
    end_ms = int(time.time() * 1000)
    nb = DAYS * 288 + 900
    frames = {}
    for s in symbols():
        try:
            d = klines(s, end_ms, nb)
            if len(d) > 3000:
                frames[s] = d
        except Exception as e:
            print("atla", s, e)
    cl = pd.DataFrame({s: d.set_index("t")["c"] for s, d in frames.items()}).sort_index()
    med24 = cl.pct_change(288).median(axis=1)
    r4 = cl.pct_change(48)
    breadth = (r4 > 0).mean(axis=1)
    med4 = r4.median(axis=1)
    parts = []
    for s, d in frames.items():
        d = d.copy()
        c, q = d["c"], d["qv"]
        d["chg24"] = c.pct_change(288) * 100
        d["rsi1h"] = rsi_1h(c)
        d["rsi5m42"] = rsi(c, 42)
        hi24, lo24 = d["h"].rolling(288).max(), d["l"].rolling(288).min()
        d["peak_dd"] = (hi24 - c) / hi24 * 100
        d["pos"] = (c - lo24) / (hi24 - lo24).replace(0, np.nan)
        d["ret1h"] = c.pct_change(12) * 100
        d["ret4h"] = c.pct_change(48) * 100
        d["vol1h"] = q.rolling(12).sum() / (q.rolling(288).mean() * 12)
        d["vol5"] = q.rolling(3).mean() / q.rolling(288).mean()
        d["taker"] = d["tbq"].rolling(12).sum() / q.rolling(12).sum().replace(0, np.nan)
        sma, sd = c.rolling(20).mean(), c.rolling(20).std()
        d["bbw_pct"] = (4 * sd / sma).rolling(864).rank(pct=True)
        tt = d["t"]
        d["med24"] = med24.reindex(tt).values * 100
        d["breadth"] = breadth.reindex(tt).values
        d["rs4"] = d["ret4h"].values - med4.reindex(tt).values * 100
        d["hour"] = pd.to_datetime(tt, unit="ms").dt.hour
        d["res"], d["net"], d["pump"], d["ok"] = label(d)
        d["sym"] = s
        parts.append(d.drop(columns=["o", "h", "l", "qv", "tbq"]))
    P = pd.concat(parts, ignore_index=True)
    P = P.dropna(subset=["chg24", "rsi1h", "peak_dd", "pos", "ret4h", "vol1h", "taker", "med24", "bbw_pct", "net"])
    P = P[P.ok].sort_values(["sym", "t"]).reset_index(drop=True)
    tmin, tmax = P.t.min(), P.t.max()
    split = tmin + 0.6 * (tmax - tmin)
    P["set"] = np.where(P.t < split - H * 300000, "train", np.where(P.t >= split, "test", "gap"))
    P = P[P.set != "gap"].reset_index(drop=True)
    P["regime"] = np.where(P.med24 > 1.0, "BOGA", np.where(P.med24 < -1.0, "AYI", "YATAY"))
    return P, (tmax - tmin) / 86400000, len(frames)


def dedupe_idx(P, mask, gap=12):
    """Aynı sembolde ardışık bağımlı örnekleri seyrelt (1 saatte en çok bir örnek)."""
    ix = np.where(mask)[0]
    sym = P.sym.values
    keep, ls, li = [], None, -10 ** 9
    for i in ix:
        if sym[i] == ls and i - li < gap:
            continue
        keep.append(i)
        ls, li = sym[i], i
    return np.array(keep, int)


def stats(P, mask):
    ix = dedupe_idx(P, mask)
    n = len(ix)
    if n == 0:
        return dict(n=0)
    d = P.iloc[ix]
    w = int((d.res == 1).sum())
    return dict(n=n, hit=round(w / n * 100, 1), wil=round(wil(w, n) * 100, 1), net=round(d.net.mean() * 100, 3),
                pump=round(d.pump.mean() * 100, 1), stop=round((d.res == -1).mean() * 100, 1))


def late_masks(P, rsi_col="rsi1h"):
    return {
        "chg24>1.8": P.chg24 > 1.8,
        "RSI>56": P[rsi_col] > 56,
        "geri_cekilme>1.2": P.peak_dd > 1.2,
        "konum>0.68": P.pos > 0.68,
        "ivme(1s>2.5|4s>5)": (P.ret1h > 2.5) | (P.ret4h > 5.0),
    }


def main():
    t0 = time.time()
    P, days, npair = build()
    report = {"meta": {"gun": round(days, 1), "cift": npair, "ornek": int(len(P)), "basabas_isabet": round(BREAKEVEN * 100, 1),
                       "etiket": f"TP+%{TP*100:.0f} net / SL-%{SL*100:.0f} / {H*5//60} sa, maliyet %{COST*100:.1f}; patlama: 2 sa içinde +%{PUMP*100:.0f}"}}
    print(json.dumps(report["meta"], ensure_ascii=False))
    TE = (P.set == "test").values
    TR = (P.set == "train").values
    ALL = np.ones(len(P), bool)

    # 1) baz ve alt koşullar (TEST), rejime göre
    out1 = {}
    for rg in ("TUMU", "BOGA", "YATAY", "AYI"):
        rmask = ALL if rg == "TUMU" else (P.regime == rg).values
        row = {"baz": stats(P, TE & rmask)}
        lm = late_masks(P)
        late_or = np.zeros(len(P), bool)
        for k, m in lm.items():
            m = m.values
            late_or |= m
            row[k] = {"isaretli": stats(P, TE & rmask & m), "isaretsiz": stats(P, TE & rmask & ~m)}
        row["GEC_KALINDI(router OR)"] = {"isaretli": stats(P, TE & rmask & late_or), "isaretsiz": stats(P, TE & rmask & ~late_or),
                                         "isaretli_payi_%": round(late_or[TE & rmask].mean() * 100, 1) if (TE & rmask).any() else None}
        out1[rg] = row
    report["alt_kosullar_test"] = out1

    # 2) RSI eşiği taraması (TEST): RSI tek başına bir eşiği aşınca net getiri düşüyor mu?
    rs = {}
    for lo, hi in ((0, 40), (40, 50), (50, 56), (56, 62), (62, 68), (68, 75), (75, 101)):
        for rg in ("BOGA", "YATAY", "AYI"):
            m = TE & (P.rsi1h >= lo).values & (P.rsi1h < hi).values & (P.regime == rg).values
            rs[f"{rg} RSI {lo}-{hi}"] = stats(P, m)
    report["rsi_dilimleri_test"] = rs
    cg = {}
    for lo, hi in ((-100, -5), (-5, -2), (-2, 0), (0, 1.8), (1.8, 4), (4, 8), (8, 100)):
        cg[f"chg24 {lo}..{hi}"] = stats(P, TE & (P.chg24 >= lo).values & (P.chg24 < hi).values)
    report["chg24_dilimleri_test"] = cg

    # 3) Alternatif geç-kalma tanımları: işaretsiz (=adaya izin verilen) küme büyürken kalite korunuyor mu?
    vol_k = P.groupby("sym").ret1h.transform(lambda x: x.abs().rolling(288, min_periods=50).mean()).fillna(0.5).values  # varlık oynaklığı (1s ort. mutlak)
    alts = {
        "MEVCUT": (P.chg24 > 1.8) | (P.rsi1h > 56) | (P.peak_dd > 1.2) | (P.pos > 0.68) | (P.ret1h > 2.5) | (P.ret4h > 5),
        "A_rejim_RSI(boğa66/yatay60/ayı56)": (P.chg24 > 1.8) | (P.rsi1h > np.where(P.regime == "BOGA", 66, np.where(P.regime == "YATAY", 60, 56)))
                                            | (P.peak_dd > 1.2) | (P.pos > 0.68) | (P.ret1h > 2.5) | (P.ret4h > 5),
        "B_RSI_tek_basina_yetmez(2/5 kosul)": ((P.chg24 > 1.8).astype(int) + (P.rsi1h > 56).astype(int) + (P.peak_dd > 1.2).astype(int)
                                              + (P.pos > 0.68).astype(int) + ((P.ret1h > 2.5) | (P.ret4h > 5)).astype(int)) >= 2,
        "C_goreli(evren medyanina gore chg/RSI)": ((P.chg24 - P.med24) > 1.8) | (P.rsi1h > 62) | (P.peak_dd > 1.2) | (P.pos > 0.80)
                                                 | (P.ret1h > 2.5) | (P.ret4h > 5),
        "D_oynaklik_olcekli(chg>3xvol,RSI>64)": (P.chg24 > np.maximum(1.8, 3.0 * vol_k)) | (P.rsi1h > 64) | (P.peak_dd > np.maximum(1.2, 1.5 * vol_k))
                                                | (P.pos > 0.85) | (P.ret1h > 2.5) | (P.ret4h > 5),
        "E_yalniz_gercek_gec(ivme|chg>4|RSI>70)": (P.ret1h > 2.5) | (P.ret4h > 5) | (P.chg24 > 4) | (P.rsi1h > 70),
    }
    a_out = {}
    for k, m in alts.items():
        m = m.values
        a_out[k] = {"izinli(isaretsiz)_TEST": stats(P, TE & ~m), "gec(isaretli)_TEST": stats(P, TE & m),
                    "izinli_payi_%": round((~m[TE]).mean() * 100, 1),
                    "izinli_TRAIN": stats(P, TR & ~m)}
    report["alternatif_tanimlar"] = a_out

    # 4) Erken tespit imzaları: atomlar, eğitimde Wilson'a göre seç -> testte doğrula
    atoms = {
        "dip:chg24<-2": P.chg24 < -2, "dip:RSI<45": P.rsi1h < 45, "dip:RSI<38": P.rsi1h < 38,
        "alici:taker>=.55": P.taker >= .55, "alici:taker>=.60": P.taker >= .60,
        "hacim:vol1h>=1.5": P.vol1h >= 1.5, "hacim:vol1h>=3": P.vol1h >= 3, "hacim:vol5>=2": P.vol5 >= 2,
        "sikisma:bbw<=15p": P.bbw_pct <= .15, "sikisma:bbw<=30p": P.bbw_pct <= .30,
        "goreli:rs4>=1": P.rs4 >= 1.0, "goreli:rs4<=-2": P.rs4 <= -2.0,
        "sakin:ret1h<0.5": P.ret1h < 0.5, "donus:ret1h>0.3": P.ret1h > 0.3,
        "konum<0.35": P.pos < 0.35, "konum>0.68": P.pos > 0.68,
        "rejim:BOGA": P.regime == "BOGA", "rejim:AYI": P.regime == "AYI", "rejim:YATAY": P.regime == "YATAY",
        "genislik>=.6": P.breadth >= .6, "genislik<=.4": P.breadth <= .4,
        "RSI>56(gec?)": P.rsi1h > 56, "chg24>1.8(gec?)": P.chg24 > 1.8,
    }
    M = {k: v.values for k, v in atoms.items()}
    cand = []
    for r in (1, 2, 3):
        for combo in itertools.combinations(M, r):
            m = np.ones(len(P), bool)
            for k in combo:
                m &= M[k]
            s = stats(P, TR & m)
            if s.get("n", 0) >= 60:
                cand.append((s["wil"], combo, s))
    cand.sort(key=lambda x: -x[0])
    sig = []
    for w, combo, s in cand[:25]:
        m = np.ones(len(P), bool)
        for k in combo:
            m &= M[k]
        sig.append({"kural": " + ".join(combo), "train": s, "TEST": stats(P, TE & m)})
    report["erken_imzalar(train_secimi->test)"] = sig
    report["denenen_kural"] = len(cand)
    report["sure_sn"] = round(time.time() - t0)
    path = os.path.join(OUT, "late_gate_study.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print("rapor:", path)


if __name__ == "__main__":
    main()
