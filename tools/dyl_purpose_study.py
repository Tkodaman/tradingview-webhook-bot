"""
DYL AMAÇ ÇALIŞMASI — "liste yukarıdan aşağı gerçekten en iyiden kötüye mi sıralıyor?" (18 Eki 2026)
================================================================================================
DYL'nin amacı: yüzlerce varlıktan yükselme potansiyeli en yüksek adayları süzüp ÜSTTEN AŞAĞI sıralamak. Bu araç o iddiayı sınar:
  C. Sıra-IC: her bağımsız tahta anında (örtüşmesiz adım) sıra ile ileri getiri arasındaki Spearman korelasyonu. IC>0 = üstteki gerçekten daha iyi.
     Aynı anlarda alternatif sıralayıcılar (1s/4s değişim, hacim, CMF, RSI, yol, kalıcılık...) da ölçülür; deneme barajı aday sayısına göre.
  D. Sıra kovaları (1-4 / 5-10 / 11-20 / 21+): ileri getiri, sembol-gün kümesi dayanıklı.
  E. "Yükselip sonra stop": +%1 / +%2 gördükten SONRA -%SL'ye inen pay; sıra kovası, faz, giriş-hazır ve flash'a göre.
  F. Gerçek yol kovaları (<2 / 2-2.5 / 2.5-3 / 3-4 / 4+): fırsat hattının yol eşiği sorusu.
Çalıştır: python tools/dyl_purpose_study.py <tahta.jsonl> --cache scratch/candles_cache.json [--hours 130] [--sl 2.0] [--cost 0.4]
Mum önbelleği yoksa signal_timing_study ile aynı yoldan çekilir. Hiçbir şeyi değiştirmez.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import outcome_label as OL  # noqa: E402
from services.engine import trial_bar as TB  # noqa: E402
from services.engine.signal_map import signals_of  # noqa: E402
from tools.signal_timing_study import BAR, arg, fetch_candles, load_rows  # noqa: E402

N3 = 36  # 180 dk / 5 dk


def ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2.0
        i = j + 1
    return r


def spearman(a, b):
    if len(a) < 5:
        return None
    ra, rb = ranks(a), ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va > 0 and vb > 0 else None


def tstat(xs):
    xs = [x for x in xs if x is not None]
    n = len(xs)
    if n < 3:
        return None, None, n
    m = sum(xs) / n
    sd = (sum((x - m) ** 2 for x in xs) / (n - 1)) ** 0.5
    return round(m, 4), (round(m / (sd / n ** 0.5), 2) if sd > 0 else None), n


def cluster_mean(rows, key):
    cl = {}
    for r in rows:
        v = key(r)
        if v is not None:
            cl.setdefault((r["symbol"], int(r["ts"] // 86400)), []).append(v)
    return tstat([sum(v) / len(v) for v in cl.values()])


def main():
    path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
    hours, sl, cost = arg("--hours", 130.0), arg("--sl", 2.0), arg("--cost", 0.4)
    cache_path = arg("--cache", "", str)
    rows = [r for r in load_rows(path, time.time() - hours * 3600) if str(r["symbol"]).endswith("USDT")]
    cache = json.load(open(cache_path, encoding="utf-8")) if cache_path and os.path.exists(cache_path) else {}
    syms = sorted({r["symbol"] for r in rows})
    t_lo = int(min(r["ts"] for r in rows) * 1000) - 6 * 3600_000
    t_hi = int(max(r["ts"] for r in rows) * 1000) + 4 * 3600_000
    candles = {}
    for s in syms:
        candles[s] = [tuple(x) for x in cache[s]] if s in cache else fetch_candles(s, t_lo, t_hi)
    idx = {s: {c[0]: i for i, c in enumerate(cs)} for s, cs in candles.items()}
    # ileri yol özellikleri (her satır)
    feat = []
    for r in rows:
        cs = candles.get(r["symbol"]) or []
        k = idx.get(r["symbol"], {}).get(int(r["ts"] * 1000) // BAR * BAR)
        if k is None or k + N3 + 1 >= len(cs):
            continue
        px = float(r["price"])
        fwd = cs[k + 1:k + 1 + N3]
        r60 = (fwd[11][4] / px - 1) * 100 - cost
        r180 = (fwd[-1][4] / px - 1) * 100 - cost
        i1 = next((j for j, c in enumerate(fwd) if c[2] >= px * 1.01), None)
        i2 = next((j for j, c in enumerate(fwd) if c[2] >= px * 1.02), None)
        isl = next((j for j, c in enumerate(fwd) if c[3] <= px * (1 - sl / 100.0)), None)
        lab = OL.label_path(px, fwd, 4.0, 2.0, cost, 180.0)
        feat.append({**r, "_r60": r60, "_r180": r180, "_mfe": max((c[2] / px - 1) * 100 for c in fwd),
                     "_pump1_stop": (i1 is not None and isl is not None and i1 < isl), "_pump2_stop": (i2 is not None and isl is not None and i2 < isl),
                     "_hit1": i1 is not None, "_hit2": i2 is not None, "_stop": isl is not None, "_net42": lab["net_pct"] if lab else None,
                     "_sig": "+".join(signals_of(r))})
    print(f"{len(feat)} satır ileri yolla etiketlendi ({len(syms)} sembol, son {hours:g} sa) | maliyet %{cost:g}, stop -%{sl:g}")

    # ---------- C: sıra-IC (örtüşmesiz anlar) ----------
    snaps = {}
    for f in feat:
        snaps.setdefault(round(f["ts"] / 300) * 300, []).append(f)
    keys = sorted(snaps)
    scorers = {
        "DYL sırası (üst=iyi)": lambda f: -(f.get("rank") or 999),
        "rank_key": lambda f: f.get("rank_key"),
        "1s değişim": lambda f: f.get("chg_1h"),
        "4s değişim": lambda f: f.get("chg_4h"),
        "gün değişim": lambda f: f.get("chg"),
        "hacim oranı": lambda f: f.get("vol"),
        "CMF": lambda f: f.get("cmf"),
        "RSI": lambda f: f.get("rsi"),
        "gerçek yol": lambda f: f.get("runway_real"),
        "kalıcılık (sn)": lambda f: f.get("persist_s"),
    }
    trials = len(scorers)
    for horizon, field, step_s in (("60 dk", "_r60", 3600), ("180 dk", "_r180", 10800)):
        chosen, last = [], -1e18
        for k in keys:
            if k - last >= step_s and len(snaps[k]) >= 10:
                chosen.append(k)
                last = k
        print(f"\n=== C. SIRA-IC ({horizon} ileri net getiri; {len(chosen)} örtüşmesiz an; deneme barajı {trials} sıralayıcı -> t >= {TB.required_t(trials):.2f}) ===")
        for name, fn in scorers.items():
            ics = []
            for k in chosen:
                pts = [(fn(f), f[field]) for f in snaps[k] if fn(f) is not None]
                if len(pts) >= 8:
                    ics.append(spearman([p[0] for p in pts], [p[1] for p in pts]))
            m, t, n = tstat(ics)
            flag = "" if t is None else ("  <- ANLAMLI" if abs(t) >= TB.required_t(trials) else "")
            print(f"  {name:<22} ort. IC {('—' if m is None else f'{m:+.3f}'):>7} | t={t} | an={n}{flag}")

    # ---------- D: sıra kovaları ----------
    def rb(f):
        rk = f.get("rank") or 999
        return "1-4" if rk <= 4 else "5-10" if rk <= 10 else "11-20" if rk <= 20 else "21+"
    print("\n=== D. SIRA KOVALARI (sembol-gün kümesi dayanıklı) ===")
    for b in ("1-4", "5-10", "11-20", "21+"):
        g = [f for f in feat if rb(f) == b]
        m60, t60, n = cluster_mean(g, lambda f: f["_r60"])
        m180, t180, _ = cluster_mean(g, lambda f: f["_r180"])
        m42, t42, _ = cluster_mean(g, lambda f: f["_net42"])
        print(f"  sıra {b:<6} satır {len(g):>5} küme {n:>4} | 60dk net %{m60:+.2f} (t={t60}) | 180dk net %{m180:+.2f} (t={t180}) | +4/-2 net %{m42:+.2f} (t={t42})")

    # ---------- E: yükselip sonra stop ----------
    print(f"\n=== E. 'YÜKSELİP SONRA STOP' (180 dk içinde; stop -%{sl:g}) ===")

    def rate(g, k):
        return f"%{100.0 * sum(1 for f in g if f[k]) / len(g):.1f}" if g else "—"

    def show(label, g):
        if not g:
            return
        h1 = [f for f in g if f["_hit1"]]
        h2 = [f for f in g if f["_hit2"]]
        p1 = (f"%{100.0 * sum(1 for f in h1 if f['_pump1_stop']) / len(h1):.0f}" if h1 else "—")
        p2 = (f"%{100.0 * sum(1 for f in h2 if f['_pump2_stop']) / len(h2):.0f}" if h2 else "—")
        print(f"  {label:<30} n {len(g):>5} | +%1 gördü {rate(g, '_hit1'):>6} | +%2 gördü {rate(g, '_hit2'):>6} | stop {rate(g, '_stop'):>6} | "
              f"+%1 görüp stop {p1:>4} | +%2 görüp stop {p2:>4}" + ("  (n<30)" if len(g) < 30 else ""))
    show("TÜMÜ", feat)
    for b in ("1-4", "5-10", "11-20", "21+"):
        show(f"sıra {b}", [f for f in feat if rb(f) == b])
    show("klasik podyum", [f for f in feat if "PODYUM" in f["_sig"]])
    show("podyum + giriş-hazır", [f for f in feat if "PODYUM" in f["_sig"] and f.get("entry_ready")])
    show("flash", [f for f in feat if "FLASH" in f["_sig"]])
    phases = {}
    for f in feat:
        phases.setdefault(f.get("phase") or "?", []).append(f)
    for ph, g in sorted(phases.items(), key=lambda x: -len(x[1]))[:8]:
        show(f"faz {ph}", g)

    # ---------- F: gerçek yol kovaları ----------
    print("\n=== F. GERÇEK YOL KOVALARI (+%4/-%2 net, sembol-gün kümesi) ===")

    def wb(f):
        v = f.get("runway_real")
        if v is None:
            return None
        return "<2" if v < 2 else "2-2.5" if v < 2.5 else "2.5-3" if v < 3 else "3-4" if v < 4 else "4+"
    for b in ("<2", "2-2.5", "2.5-3", "3-4", "4+"):
        g = [f for f in feat if wb(f) == b]
        if not g:
            continue
        m42, t42, n = cluster_mean(g, lambda f: f["_net42"])
        m180, t180, _ = cluster_mean(g, lambda f: f["_r180"])
        tp = sum(1 for f in g if f["_net42"] is not None and f["_net42"] >= 3.99)
        print(f"  yol {b:<6} satır {len(g):>5} küme {n:>4} | hedef %{100.0 * tp / len(g):.1f} | +4/-2 net %{m42:+.2f} (t={t42}) | 180dk net %{m180:+.2f} (t={t180}) | +%2 gördü {rate(g, '_hit2')}")


if __name__ == "__main__":
    main()
