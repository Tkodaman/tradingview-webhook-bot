"""
ÇIKIŞ KURALI ÇALIŞMASI — "bot kendi fikriyle erken sat" kuralı hangi girişte işe yarar? (19 Eki 2026)
====================================================================================================
Aynı girişleri (tahta satırları) farklı çıkış kurallarıyla 5 dk mumlarda yeniden oynatır:
  R0 taban      : +%4 hedef / -%2 stop / 180 dk (bugünkü kâğıt varsayılanı)
  R1 zaman 60   : 60 dk içinde tepe < +%0.5 ise o mumun kapanışında çık (yönsüz giriş)
  R2 zaman 120  : 120 dk içinde tepe < +%1.0 ise çık
  R3 başabaş    : tepe >= +%1.0 görürse stop girişe (+maliyet payı) çekilir
  R4 izleyen    : tepe >= +%1.5 görürse stop tepenin %1.0 altında izler
  R5 R1+R3+R4   : birleşik akıllı çıkış
  R6 sıkı stop  : -%1.0 stop, +%2 hedef, 90 dk (kısa-sıkı)
Aynı mum içinde hem stop hem hedef görülürse STOP önce varsayılır (kötümser). Maliyet gidiş-dönüş %0.4.
Giriş kümeleri: TÜM tahta / klasik podyum / flash+muazzam (bot sinyali) / ilk-4. Sonuç: sembol-gün kümesi ortalama net, t, isabet, ort. süre; gün gün.
Hiçbir şeyi değiştirmez.  Çalıştır: python tools/exit_rule_study.py scratch/board_copy.jsonl --cache scratch/candles_cache.json
"""
import json
import os
import statistics as S
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import trial_bar as TB  # noqa: E402
from services.engine.signal_map import signals_of  # noqa: E402
from tools.signal_timing_study import BAR, arg, load_rows  # noqa: E402

COST = 0.4
HOLD_BARS = 36  # 180 dk / 5 dk


def simulate(px, fwd, tp=4.0, sl=2.0, hold=HOLD_BARS, tstop=None, be=None, trail=None):
    """fwd: 5 dk mumları (ts, o, h, l, c). Dönen: (net %, çıkış mumu sayısı, neden). tstop=(bar, min_mfe%), be=(trigger%), trail=(trigger%, dist%)."""
    stop = px * (1 - sl / 100.0)
    peak = px
    be_on = False
    for i, c in enumerate(fwd[:hold]):
        hi, lo, cl = c[2], c[3], c[4]
        # önce STOP (kötümser): mum içi sırayı bilmiyoruz
        if lo <= stop:
            return (stop / px - 1) * 100 - COST, i + 1, "SL"
        if hi >= px * (1 + tp / 100.0):
            return tp - COST, i + 1, "TP"
        peak = max(peak, hi)
        mfe = (peak / px - 1) * 100
        if be is not None and not be_on and mfe >= be:
            be_on = True
            stop = max(stop, px * (1 + COST / 100.0))
        if trail is not None and mfe >= trail[0]:
            stop = max(stop, peak * (1 - trail[1] / 100.0))
        if tstop is not None and i + 1 == tstop[0] and mfe < tstop[1]:
            return (cl / px - 1) * 100 - COST, i + 1, "TIME"
    last = fwd[min(hold, len(fwd)) - 1]
    return (last[4] / px - 1) * 100 - COST, min(hold, len(fwd)), "TIMEOUT"


RULES = {
    "R0 taban": dict(),
    "R1 zaman60": dict(tstop=(12, 0.5)),
    "R2 zaman120": dict(tstop=(24, 1.0)),
    "R3 başabaş": dict(be=1.0),
    "R4 izleyen": dict(trail=(1.5, 1.0)),
    "R5 birleşik": dict(tstop=(12, 0.5), be=1.0, trail=(1.5, 1.0)),
    "R6 sıkı": dict(tp=2.0, sl=1.0, hold=18),
}


def cluster(rows_vals):
    cl = {}
    for sym, day, v in rows_vals:
        cl.setdefault((sym, day), []).append(v)
    m = [S.fmean(x) for x in cl.values()]
    if len(m) < 3:
        return (S.fmean(m) if m else float("nan")), None, len(m)
    sd = S.stdev(m)
    return S.fmean(m), (S.fmean(m) / (sd / len(m) ** 0.5) if sd > 0 else None), len(m)


def main():
    path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
    cache_path = arg("--cache", "", str)
    hours = arg("--hours", 400.0)
    rows = [r for r in load_rows(path, time.time() - hours * 3600) if str(r["symbol"]).endswith("USDT") and (r.get("price") or 0) > 0]
    cache = json.load(open(cache_path, encoding="utf-8")) if cache_path and os.path.exists(cache_path) else {}
    idx = {s: {c[0]: i for i, c in enumerate(cs)} for s, cs in cache.items()}
    sets = {"TÜM tahta": lambda r: True,
            "klasik podyum": lambda r: "PODYUM" in signals_of(r),
            "flash/muazzam": lambda r: any(s in ("FLASH", "MUAZZAM") for s in signals_of(r)),
            "ilk-4": lambda r: (r.get("rank") or 999) <= 4}
    res = {sn: {rn: [] for rn in RULES} for sn in sets}
    cnt = {sn: 0 for sn in sets}
    last_take = {}
    for r in rows:
        cs = cache.get(r["symbol"]) or []
        k = idx.get(r["symbol"], {}).get(int(r["ts"] * 1000) // BAR * BAR)
        if k is None or k + HOLD_BARS + 1 >= len(cs):
            continue
        fwd = [tuple(x) for x in cs[k + 1:k + 1 + HOLD_BARS]]
        px = float(r["price"])
        day = int(r["ts"] // 86400)
        for sn, f in sets.items():
            if not f(r):
                continue
            key = (sn, r["symbol"])                       # aynı sembolde 30 dk içinde tekrar giriş sayma (örtüşme)
            if r["ts"] - last_take.get(key, -1e18) < 1800:
                continue
            last_take[key] = r["ts"]
            cnt[sn] += 1
            for rn, kw in RULES.items():
                net, bars, why = simulate(px, fwd, **kw)
                res[sn][rn].append((r["symbol"], day, net, bars, why))
    days = sorted({d for sn in res for rn in res[sn] for _, d, *_ in res[sn][rn]})
    need = TB.required_t(len(RULES) - 1)
    print(f"giriş kümeleri: {cnt} | gün {len(days)} | deneme barajı {len(RULES) - 1} kural -> |t| >= {need:.2f}")
    for sn in sets:
        print(f"\n=== {sn} ===")
        print(f"{'kural':<14}{'küme':>6}{'net%':>8}{'t':>7}{'isabet%':>9}{'ort.dk':>8}  gün gün net%")
        base = None
        for rn in RULES:
            v = res[sn][rn]
            if not v:
                continue
            m, t, n = cluster([(s, d, x) for s, d, x, *_ in v])
            hit = 100.0 * sum(1 for x in v if x[2] > 0) / len(v)
            avg_dk = 5.0 * S.fmean(x[3] for x in v)
            per = []
            for d in days:
                g = [x[2] for x in v if x[1] == d]
                per.append(f"{S.fmean(g):+.2f}" if g else "  - ")
            if rn == "R0 taban":
                base = m
            flag = "" if base is None or rn == "R0 taban" else f" Δ{m - base:+.2f}"
            print(f"{rn:<14}{n:>6}{m:>+8.2f}{('—' if t is None else f'{t:.1f}'):>7}{hit:>9.1f}{avg_dk:>8.0f}  {' '.join(per)}{flag}")


if __name__ == "__main__":
    main()
