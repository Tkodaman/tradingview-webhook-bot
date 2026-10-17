"""
TAHTA GERİ TESTİ — yarış listesindeki seçim kuralları x çıkış kuralları, gerçek Binance 5 dk mumlarıyla (çevrimdışı)
================================================================================================================
Kullanım: python -X utf8 tools/board_backtest.py [data/board_snapshots.jsonl] [--cost 0.4] [--out rapor.json]

Soru: "Podyumdan alınan varlık neden geri çekilip SL ile zarar ettiriyor?" Bu araç aynı tahta anlarını (board_recorder kaydı)
farklı SEÇİM kümeleri (podyum ilk-4, sıra kovaları, faz, giriş-hazır, ...) ve farklı ÇIKIŞ kuralları (sabit TP/SL, ATR katlı SL,
saf tutma 1/3/6 sa) ile etiketler. Sembol başına mumlar bir kez çekilir; her şey yerelde hesaplanır.

Kurallar (muhafazakâr): giriş = kayıttan SONRAKİ 5 dk mumun açılışı; aynı mumda TP ve SL = SL; maliyet gidiş-dönüş (varsayılan %0.4 =
core/config crypto_round_trip_cost_pct). Aynı sembolde 60 dk'da bir örnek (bağımlılık). Zaman sıralı eğitim %60 / test %40.
Anlamlılık: saat-kümeli t (aynı saatteki örnekler bağımsız sayılmaz). n<30 dilim gürültüdür. Çoklu karşılaştırma yanlılığı vardır:
eğitimde seçilen kural testte de pozitif değilse kanıt YOKTUR.
"""
import collections
import json
import math
import os
import sys
import time
import urllib.request

BASE = "https://data-api.binance.vision/api/v3/klines"
BAR = 300


def arg(name, default):
    if name in sys.argv:
        return type(default)(sys.argv[sys.argv.index(name) + 1])
    return default


def load(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("symbol") and (r.get("price") or 0) > 0:
                rows.append(r)
    return rows


def klines(sym, start_ms, end_ms, cache_dir):
    p = os.path.join(cache_dir, f"{sym}_{start_ms}_{end_ms}.json")
    if os.path.exists(p):
        return json.load(open(p))
    out, s = [], start_ms
    while s < end_ms:
        url = f"{BASE}?symbol={sym}&interval=5m&limit=1000&startTime={s}&endTime={end_ms}"
        for k in range(4):
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    part = json.loads(r.read())
                break
            except Exception:
                time.sleep(1 + k)
        else:
            raise RuntimeError(sym)
        if not part:
            break
        out += [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in part]
        s = part[-1][0] + 1
        if len(part) < 1000:
            break
    json.dump(out, open(p, "w"))
    return out


def path_after(bars, ts):
    """Kayıttan sonraki ilk mumdan itibaren (t, o, h, l, c) listesi."""
    t0 = (int(ts) // BAR + 1) * BAR * 1000
    lo, hi = 0, len(bars)
    while lo < hi:
        m = (lo + hi) // 2
        if bars[m][0] < t0:
            lo = m + 1
        else:
            hi = m
    return bars[lo:]


def exit_fixed(path, tp, sl, hold_bars, cost):
    """Brüt TP = tp + maliyet (net hedef tp), SL brüt. Döner: net % (maliyet düşülmüş) ya da None (yol kısa)."""
    if len(path) < hold_bars + 1:
        return None
    e = path[0][1]
    up, dn = e * (1 + (tp + cost) / 100), e * (1 - sl / 100)
    for b in path[:hold_bars]:
        if b[3] <= dn:
            return -sl - cost
        if b[2] >= up:
            return tp
    return (path[hold_bars - 1][4] / e - 1) * 100 - cost


def exit_hold(path, hold_bars, cost):
    if len(path) < hold_bars + 1:
        return None
    e = path[0][1]
    return (path[hold_bars - 1][4] / e - 1) * 100 - cost


def mfe_mae(path, hold_bars):
    if len(path) < hold_bars + 1:
        return None
    e = path[0][1]
    seg = path[:hold_bars]
    return (max(b[2] for b in seg) / e - 1) * 100, (min(b[3] for b in seg) / e - 1) * 100


def stats(vals, hours):
    n = len(vals)
    if n == 0:
        return {"n": 0}
    mean = sum(vals) / n
    wins = sum(1 for v in vals if v > 0)
    gp, gl = sum(v for v in vals if v > 0), -sum(v for v in vals if v < 0)
    # saat-kümeli standart hata
    by = collections.defaultdict(list)
    for v, h in zip(vals, hours):
        by[h].append(v - mean)
    k = len(by)
    se = math.sqrt(sum(sum(g) ** 2 for g in by.values())) / n if n > 1 else float("nan")
    t = mean / se if se and se == se and se > 0 else float("nan")
    return {"n": n, "hit": round(100 * wins / n, 1), "net": round(mean, 3), "pf": round(gp / gl, 2) if gl > 0 else None,
            "t": round(t, 2) if t == t else None, "clusters": k}


def fmt(name, s):
    if not s.get("n"):
        return f"  {name:<34} n=0"
    t = "" if s["t"] is None else f"{s['t']:+.1f}"
    return f"  {name:<34} n={s['n']:>5}  isabet %{s['hit']:>5}  net %{s['net']:+.3f}  PF {s['pf']}  t {t:>5}"


SELECT = {
    "TÜMÜ (taban)": lambda r: True,
    "podyum (uygun)": lambda r: r.get("podium"),
    "podyum ilk-4": lambda r: r.get("_pod_rank") is not None and r["_pod_rank"] <= 4,
    "sıra 1-4": lambda r: (r.get("rank") or 99) <= 4,
    "sıra 5-10": lambda r: 5 <= (r.get("rank") or 99) <= 10,
    "sıra 11-30": lambda r: 11 <= (r.get("rank") or 99) <= 30,
    "giriş-hazır": lambda r: r.get("entry_ready"),
    "geç (late)": lambda r: r.get("late"),
    "geç değil": lambda r: not r.get("late"),
    "RSI<45": lambda r: (r.get("rsi") or 50) < 45,
    "RSI>=62": lambda r: (r.get("rsi") or 50) >= 62,
    "günlük chg<0": lambda r: (r.get("chg") or 0) < 0,
    "günlük chg>3": lambda r: (r.get("chg") or 0) > 3,
    "4s chg>1": lambda r: (r.get("chg_4h") or 0) > 1,
    "4s chg<-1": lambda r: (r.get("chg_4h") or 0) < -1,
    "hacim>=2x": lambda r: (r.get("vol") or 0) >= 2,
    "rs_4h>0 (piyasadan güçlü)": lambda r: (r.get("rs_4h") or 0) > 0,
    "rs_4h<0": lambda r: (r.get("rs_4h") or 0) < 0,
    "hareketli (surge)": lambda r: r.get("surge"),
    # kovalama filtresi (chase_filter): kesitte son 1 saatin en güçlü %20'si
    "kovalama (1s ilk %20)": lambda r: r.get("_chase"),
    "kovalama değil": lambda r: r.get("_chase") is False,
    "podyum & kovalama": lambda r: r.get("podium") and r.get("_chase"),
    "podyum & kovalama değil": lambda r: r.get("podium") and r.get("_chase") is False,
}


def main():
    path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
    cost = arg("--cost", 0.4)
    out_path = arg("--out", "")
    cache = os.path.join(os.environ.get("TEMP", "/tmp"), "board_bt_cache")
    os.makedirs(cache, exist_ok=True)
    rows = load(path)
    # podyum sırası: aynı kayıt anında podyum-uygunların sıralaması
    by_ts = collections.defaultdict(list)
    for r in rows:
        by_ts[r["ts"]].append(r)
    for ts, grp in by_ts.items():
        pod = sorted([x for x in grp if x.get("podium")], key=lambda x: x.get("rank") or 999)
        for i, x in enumerate(pod):
            x["_pod_rank"] = i + 1
        vals = sorted(x["chg_1h"] for x in grp if isinstance(x.get("chg_1h"), (int, float)))
        if len(vals) >= 10:
            thr = vals[min(int(len(vals) * 0.8), len(vals) - 1)]
            for x in grp:
                v = x.get("chg_1h")
                if isinstance(v, (int, float)):
                    x["_chase"] = bool(v > 0 and v >= thr)
    # 60 dk seyreltme (sembol başına), podyum örnekleri ayrıca korunur
    rows.sort(key=lambda r: (r["symbol"], r["ts"]))
    thin, last = [], {}
    for r in rows:
        k = r["symbol"]
        if k in last and r["ts"] - last[k] < 3600:
            continue
        last[k] = r["ts"]
        thin.append(r)
    pod_extra, lastp = [], {}
    for r in rows:
        if r.get("_pod_rank") is None:
            continue
        if r["symbol"] in lastp and r["ts"] - lastp[r["symbol"]] < 3600:
            continue
        lastp[r["symbol"]] = r["ts"]
        pod_extra.append(r)
    seen = {(r["symbol"], r["ts"]) for r in thin}
    sample = thin + [r for r in pod_extra if (r["symbol"], r["ts"]) not in seen]
    t_min, t_max = min(r["ts"] for r in sample), max(r["ts"] for r in sample)
    syms = sorted({r["symbol"] for r in sample})
    print(f"örnek {len(sample)} ({len(syms)} sembol), {(t_max - t_min) / 3600:.1f} sa, maliyet %{cost}")
    bars = {}
    for s in syms:
        try:
            bars[s] = klines(s, int(t_min * 1000) - BAR * 1000, int(t_max * 1000) + 7 * 3600 * 1000, cache)
        except Exception as e:
            print("  mum yok:", s, e)
        time.sleep(0.05)
    split = t_min + 0.6 * (t_max - t_min)

    EXITS = {}
    for hold in (60, 180, 360):
        EXITS[f"tut {hold // 60}s (TP/SL yok)"] = ("hold", hold)
    for tp, sl in ((4.0, 1.3), (4.0, 2.0), (2.0, 1.0), (1.5, 1.5), (1.0, 1.0), (2.0, 2.0), (3.0, 3.0), (1.0, 2.0), (0.6, 1.5)):
        for hold in (60, 180, 360):
            EXITS[f"TP{tp}/SL{sl}/{hold // 60}s"] = ("fixed", tp, sl, hold)
    for k in (4, 8, 12):
        EXITS[f"SL {k}xATR, TP 2xSL, 3s"] = ("atr", k, 180)

    def eval_exit(r, spec):
        p = path_after(bars.get(r["symbol"], []), r["ts"])
        if spec[0] == "hold":
            return exit_hold(p, spec[1] // 5, cost)
        if spec[0] == "fixed":
            return exit_fixed(p, spec[1], spec[2], spec[3] // 5, cost)
        atr = r.get("atr_pct")
        if not atr or atr <= 0:
            return None
        sl = max(0.3, spec[1] * atr)
        return exit_fixed(p, 2 * sl, sl, spec[2] // 5, cost)

    report = {"meta": {"samples": len(sample), "symbols": len(syms), "hours": round((t_max - t_min) / 3600, 1), "cost": cost}, "res": {}}
    hour_of = lambda r: int(r["ts"] // 3600)

    # 1) Yol: MFE / MAE dağılımı (TÜMÜ ve podyum ilk-4), 3 sa
    for name in ("TÜMÜ (taban)", "podyum ilk-4"):
        mm = [mfe_mae(path_after(bars.get(r["symbol"], []), r["ts"]), 36) for r in sample if SELECT[name](r)]
        mm = [x for x in mm if x]
        if mm:
            mf = sorted(x[0] for x in mm)
            ma = sorted(x[1] for x in mm)
            q = lambda arr, p: arr[int(p * (len(arr) - 1))]
            print(f"\n[yol 3 sa] {name}: n={len(mm)}  MFE medyan %{q(mf, .5):.2f} (p75 %{q(mf, .75):.2f})  MAE medyan %{q(ma, .5):.2f} (p25 %{q(ma, .25):.2f})")
            print("   önce hangisi? +%1 mi -%1 mi: ", end="")
            first = collections.Counter()
            for r in sample:
                if not SELECT[name](r):
                    continue
                p = path_after(bars.get(r["symbol"], []), r["ts"])[:36]
                if len(p) < 36:
                    continue
                e = p[0][1]
                res = "hiçbiri"
                for b in p:
                    if b[3] <= e * 0.99:
                        res = "-%1 önce"
                        break
                    if b[2] >= e * 1.01:
                        res = "+%1 önce"
                        break
                first[res] += 1
            print(dict(first))

    # 2) seçim x çıkış
    for part in ("ALL", "train", "test"):
        part_rows = [r for r in sample if part == "ALL" or (part == "train") == (r["ts"] < split)]
        print(f"\n===== {part} =====")
        for ename, spec in EXITS.items():
            if part != "ALL" and ename not in ("tut 3s (TP/SL yok)", "TP4.0/SL1.3/6s", "TP1.0/SL1.0/3s", "TP2.0/SL2.0/3s", "TP3.0/SL3.0/6s", "SL 8xATR, TP 2xSL, 3s"):
                continue
            print(f"-- çıkış: {ename}")
            for sname, sel in SELECT.items():
                vals, hrs = [], []
                for r in part_rows:
                    if not sel(r):
                        continue
                    v = eval_exit(r, spec)
                    if v is None:
                        continue
                    vals.append(v)
                    hrs.append(hour_of(r))
                s = stats(vals, hrs)
                report["res"].setdefault(part, {}).setdefault(ename, {})[sname] = s
                print(fmt(sname, s))
    if out_path:
        json.dump(report, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("rapor:", out_path)


if __name__ == "__main__":
    main()
