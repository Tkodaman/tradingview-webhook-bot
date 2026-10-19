"""
PİYASA GENİŞLİĞİ KAPISI ÇALIŞMASI — giriş anında tahtanın kaç %'i yükselirken girilen işlem ne kazandırır? (19 Eki 2026)
Her tahta anında genişlik = (1 sa değişimi pozitif satır oranı; yoksa gün değişimi). Giriş = o anın tüm satırları (R0: +%4/-%2/180 dk, maliyet %0.4).
Genişlik beşte-birliklerine göre ort. net (sembol-gün kümesi), gün gün ve gün-içi (gün etkisi ayıklanmış: genişlik, günün KENDİ medyanına göre).
Çalıştır: python tools/breadth_gate_study.py scratch/board_copy.jsonl --cache scratch/candles_cache.json
"""
import json, os, statistics as S, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import outcome_label as OL
from tools.signal_timing_study import BAR, arg, load_rows
from tools.exit_rule_study import cluster

path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
cache = json.load(open(arg("--cache", "", str), encoding="utf-8"))
idx = {s: {c[0]: i for i, c in enumerate(cs)} for s, cs in cache.items()}
rows = [r for r in load_rows(path, time.time() - arg("--hours", 600.0) * 3600) if str(r["symbol"]).endswith("USDT") and (r.get("price") or 0) > 0]
snaps = {}
for r in rows:
    snaps.setdefault(round(r["ts"] / 300) * 300, []).append(r)
def breadth(lst):
    v = [(r.get("chg_1h") if r.get("chg_1h") is not None else r.get("chg")) for r in lst]
    v = [x for x in v if x is not None]
    return sum(1 for x in v if x > 0) / len(v) if len(v) >= 10 else None
B = {k: breadth(l) for k, l in snaps.items()}
ent = []
last = {}
for r in rows:
    k = round(r["ts"] / 300) * 300
    b = B.get(k)
    if b is None or r["ts"] - last.get(r["symbol"], -1e18) < 1800:
        continue
    cs = cache.get(r["symbol"]) or []
    i = idx.get(r["symbol"], {}).get(int(r["ts"] * 1000) // BAR * BAR)
    if i is None or i + 37 >= len(cs):
        continue
    L = OL.label_path(float(r["price"]), [tuple(x) for x in cs[i + 1:i + 37]], 4.0, 2.0, 0.4, 180.0)
    if not L:
        continue
    last[r["symbol"]] = r["ts"]
    ent.append((r["symbol"], int(r["ts"] // 86400), b, L["net_pct"]))
print("giriş", len(ent), "| genişlik aralığı", f"{min(e[2] for e in ent):.2f}-{max(e[2] for e in ent):.2f}")
qs = sorted(e[2] for e in ent)
edges = [qs[int(len(qs) * p)] for p in (0.2, 0.4, 0.6, 0.8)]
def q(b):
    return sum(1 for e in edges if b > e)
print("\nGENİŞLİK BEŞTE-BİRLİKLERİ (0=en dar/düşüş ... 4=en geniş/yükseliş):")
for j in range(5):
    g = [e for e in ent if q(e[2]) == j]
    m, t, n = cluster([(a, d, x) for a, d, _, x in g])
    lo, hi = min(e[2] for e in g), max(e[2] for e in g)
    print(f"  Q{j} genişlik {lo:.2f}-{hi:.2f} | giriş {len(g):>4} küme {n:>3} | net %{m:+.2f} (t={'—' if t is None else round(t,1)}) | isabet %{100*sum(1 for e in g if e[3]>0)/len(g):.1f}")
days = sorted({e[1] for e in ent})
print("\nGÜN BAZINDA (günün medyan genişliği, günün ort. neti):")
for d in days:
    g = [e for e in ent if e[1] == d]
    print(f"  {time.strftime('%d.%m', time.gmtime(d*86400))}: medyan genişlik {S.median(e[2] for e in g):.2f} | net %{S.fmean(e[3] for e in g):+.2f} | n {len(g)}")
print("\nGÜN-İÇİ (gün etkisi ayıklı: genişlik günün kendi medyanından yüksek mi?):")
med = {d: S.median(e[2] for e in ent if e[1] == d) for d in days}
for name, f in (("günün medyanının ÜSTÜ", lambda e: e[2] > med[e[1]]), ("günün medyanının ALTI", lambda e: e[2] <= med[e[1]])):
    g = [e for e in ent if f(e)]
    m, t, n = cluster([(a, d, x) for a, d, _, x in g])
    print(f"  {name}: giriş {len(g)} küme {n} | net %{m:+.2f} (t={'—' if t is None else round(t,1)})")
for d in days:
    up = [e[3] for e in ent if e[1] == d and e[2] > med[d]]
    dn = [e[3] for e in ent if e[1] == d and e[2] <= med[d]]
    print(f"  {time.strftime('%d.%m', time.gmtime(d*86400))}: üst %{S.fmean(up):+.2f} (n {len(up)}) | alt %{S.fmean(dn):+.2f} (n {len(dn)})")
