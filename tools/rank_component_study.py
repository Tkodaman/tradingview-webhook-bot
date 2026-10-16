"""
SIRALAMA BİLEŞEN ÇALIŞMASI — router sırası neden ters çalışıyor? (ilk 4 kötü, 11+ daha iyi gözlemi)
==================================================================================================
Çalıştır (VPS'te, tahta kaydının olduğu yerde):
  python tools/rank_component_study.py [data/board_snapshots.jsonl] [--target 4.0] [--sl 2.0] [--hold 180] [--hours 96] [--max 900]

Her tahta örneği board_outcome_report ile AYNI kuralla etiketlenir (yol-bağımlı TP/SL, maliyet düşülmüş net). Sonra her sayısal bileşen için:
  * Spearman ρ (bileşen ↔ net sonuç): pozitif = bileşen yüksekken sonuç iyi; NEGATİF = bileşen sıralamayı TERS yönde itiyor.
  * beşte-birlik (kantil) dilimler: n, isabet %, Wilson alt %, ortalama net %.
  * rütbe (tier) İÇİNDE sıra etkisi: aynı rütbedeki adaylar arasında rank_key yüksek olan gerçekten daha mı iyi?
Okuma: n<30 dilim gürültüdür; ρ'nun |ρ|<0.05 kısmı anlamsız. Bu araç hiçbir şeyi değiştirmez (yalnız rapor).
"""
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools import board_outcome_report as BR  # noqa: E402
from services.engine import outcome_label as OL  # noqa: E402

FEATURES = ["rank_key", "rank", "tier", "persist_s", "cell_pts", "runway_real", "rs_4h", "rsi", "vol", "xr", "cmf", "chg",
            "chg_1h", "chg_4h", "squeeze_pct", "peak_dd", "atr_pct", "rank_delta"]


def spearman(xs, ys):
    n = len(xs)
    if n < 10:
        return None

    def ranks(v):
        o = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[o[j + 1]] == v[o[i]]:
                j += 1
            for k in range(i, j + 1):
                r[o[k]] = (i + j) / 2.0
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    vy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return cov / (vx * vy) if vx > 0 and vy > 0 else None


def wilson_lo(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    a = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - a) / d


def stats(rows):
    n = len(rows)
    tp = sum(1 for r in rows if r["outcome"] == "TP")
    lo = wilson_lo(tp, n)
    return {"n": n, "hit": round(100 * tp / n, 1) if n else None, "lo": round(100 * lo, 1) if lo is not None else None,
            "net": round(sum(r["net_pct"] for r in rows) / n, 2) if n else None}


def quintiles(rows, f):
    have = sorted((r for r in rows if isinstance(r.get(f), (int, float))), key=lambda r: r[f])
    if len(have) < 25:
        return []
    out = []
    for q in range(5):
        part = have[int(q * len(have) / 5): int((q + 1) * len(have) / 5)]
        if part:
            out.append((f"Q{q + 1} [{part[0][f]:.3g}..{part[-1][f]:.3g}]", stats(part)))
    return out


def main():
    path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
    target, sl, hold, cost = BR.arg("--target", 4.0), BR.arg("--sl", 2.0), BR.arg("--hold", 180.0), BR.arg("--cost", 0.2)
    hours, cap = BR.arg("--hours", 96.0), int(BR.arg("--max", 900))
    now = time.time()
    rows = [r for r in BR.load(path, now - hours * 3600) if r["ts"] + hold * 60 <= now]
    rows = OL.thin(rows)
    if len(rows) > cap:
        step = len(rows) / cap
        rows = [rows[int(i * step)] for i in range(cap)]
    labeled = []
    for r in rows:
        try:
            c = BR.forward_candles(r["symbol"], r["ts"], int(hold / 5) + 1)
        except Exception:
            continue
        tg_r, sl_r = BR.exits_for(r, target, sl, cost, False)
        lab = OL.label_path(float(r["price"]), c, tg_r, sl_r, cost, hold)
        if lab:
            labeled.append({**r, **lab})
        time.sleep(0.06)
    if not labeled:
        print("etiketli örnek yok")
        return
    be = 100 * OL.breakeven_hit_rate(target, sl, cost)
    print(f"{len(labeled)} etiketli örnek | hedef +%{target:g} SL %{sl:g} süre {hold:g} dk | başabaş isabet %{be:.1f}")
    print("GENEL", stats(labeled))
    print("\n— SIRA KOVASI —")
    for name, lo, hi in (("1-4", 1, 4), ("5-10", 5, 10), ("11-20", 11, 20), ("21+", 21, 9999)):
        part = [r for r in labeled if lo <= (r.get("rank") or 9999) <= hi]
        if part:
            print(f"  {name:<6}", stats(part))
    print("\n— BİLEŞEN ↔ NET SONUÇ (Spearman ρ; negatif = sıralamayı ters iter) —")
    rho = {}
    for f in FEATURES:
        pairs = [(float(r[f]), float(r["net_pct"])) for r in labeled if isinstance(r.get(f), (int, float))]
        s = spearman([p[0] for p in pairs], [p[1] for p in pairs]) if pairs else None
        rho[f] = s
        print(f"  {f:<12} n={len(pairs):>4}  ρ={'' if s is None else f'{s:+.3f}'}")
    for f in FEATURES:
        qs = quintiles(labeled, f)
        if qs:
            print(f"\n  [{f}] (ρ {rho[f]:+.3f})" if rho.get(f) is not None else f"\n  [{f}]")
            for lab, st in qs:
                print(f"     {lab:<30} {st}")
    print("\n— RÜTBE İÇİNDE rank_key ETKİSİ —")
    for t in sorted({r.get("tier") for r in labeled if r.get("tier") is not None}):
        part = [r for r in labeled if r.get("tier") == t and isinstance(r.get("rank_key"), (int, float))]
        if len(part) < 20:
            print(f"  tier {t}: n={len(part)} (yetersiz)")
            continue
        s = spearman([r["rank_key"] for r in part], [r["net_pct"] for r in part])
        part.sort(key=lambda r: r["rank_key"])
        half = len(part) // 2
        print(f"  tier {t}: n={len(part)} ρ={s:+.3f} | alt yarı {stats(part[:half])} | üst yarı {stats(part[half:])}")
    print("\n— FAZ —")
    by = {}
    for r in labeled:
        by.setdefault(r.get("phase"), []).append(r)
    for k, v in sorted(by.items(), key=lambda kv: -len(kv[1])):
        print(f"  {str(k):<20}", stats(v))
    out = BR.arg("--json", None, str)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump({"rho": rho, "n": len(labeled)}, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
