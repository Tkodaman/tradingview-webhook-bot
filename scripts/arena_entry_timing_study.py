"""Kapanmış arena kayıtlarında giriş zamanlaması ve sıralama hipotezlerini ölçer.

Kullanım: python scripts/arena_entry_timing_study.py data/darwin_arena_closed.jsonl

Sorular:
  1) Geç mi alıyoruz? (girişten önceki 1s/4s koşu, ctx.chg_1h / chg_4h)
  2) Zirveyi görüp sonra SL mi oluyoruz? (mfe_pct dağılımına göre SL)
  3) Podyum sıralaması bir kenar taşıyor mu? (rank, tier)
  4) Giriş zamanlaması: zirve ne kadar sonra geliyor? (t_mfe_min)

Not: Ortalamalar kümelenmemiş (işlem bazlı) ölçülür. Kabul kapısı (n>=30 küme,
>=3 gün, deneme barajı) için darwin_control / horizon_book evidence alanlarına bakın.
"""
import json
import statistics as st
import sys
from collections import Counter


def load(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                rows.append(json.loads(line))
    return rows


def summary(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "n=0"
    win = sum(x > 0 for x in xs) / len(xs) * 100
    return f"n={len(xs)} mean_net={st.mean(xs):+.3f} med={st.median(xs):+.3f} win={win:.0f}%"


def net(r):
    return r.get("net_pct")


def bucket_mfe(v):
    if v < 0.5:
        return "<0.5"
    if v < 1:
        return "0.5-1"
    if v < 2:
        return "1-2"
    return ">=2"


def main(path):
    R = load(path)
    print(f"Kayıt: {len(R)}")
    print("TÜMÜ", summary([net(r) for r in R]))
    if R:
        span_h = (max(r["closed_ts"] for r in R) - min(r["closed_ts"] for r in R)) / 3600
        print(f"Kapanış penceresi: {span_h:.1f} saat (gün sayısı kanıt kapısı için yetersiz olabilir)")

    print("\n[1] Giriş öncesi koşu (geç alım?)")
    for k, lo, hi in [("chg_1h", -99, 0), ("chg_1h", 0, 1), ("chg_1h", 1, 99),
                      ("chg_4h", -99, 0), ("chg_4h", 0, 2), ("chg_4h", 2, 99)]:
        sel = [r for r in R if (r.get("ctx") or {}).get(k) is not None and lo <= r["ctx"][k] < hi]
        print(f"  {k} [{lo},{hi})", summary([net(r) for r in sel]))
    for k in ("chg_1h", "chg_4h"):
        print(f"  {k} ölçülmemiş", summary([net(r) for r in R if (r.get("ctx") or {}).get(k) is None]))

    print("\n[2] Zirve sonrası SL? (mfe dağılımı)")
    sl = [r for r in R if r.get("outcome") == "SL"]
    print("  SL", summary([net(r) for r in sl]))
    print("  SL mfe kovaları:", dict(Counter(bucket_mfe(r["mfe_pct"]) for r in sl)))
    print("  mfe>=1% alt kümesi", summary([net(r) for r in R if (r.get("mfe_pct") or 0) >= 1]))
    if R:
        lost = [r for r in R if net(r) is not None and net(r) < 0]
        if lost:
            never = sum(1 for r in lost if r["mfe_pct"] < 0.5)
            print(f"  Kayıpların %{never / len(lost) * 100:.1f}'i hiç +0,5%'e ulaşmadı")

    print("\n[3] Sıralama ve kademe")
    for lo, hi in [(1, 3), (4, 8), (9, 99)]:
        print(f"  rank {lo}-{hi}", summary([net(r) for r in R if lo <= (r.get("rank") or 99) <= hi]))
    for t in sorted({r.get("tier") for r in R}, key=lambda x: (x is None, x)):
        print(f"  tier {t}", summary([net(r) for r in R if r.get("tier") == t]))

    print("\n[4] Zirve zamanlaması (t_mfe_min)")
    for lo, hi in [(0, 5), (5, 15), (15, 60), (60, 10**9)]:
        print(f"  {lo}-{hi} dk", summary([net(r) for r in R
                                       if r.get("t_mfe_min") is not None and lo <= r["t_mfe_min"] < hi]))

    print("\nOtopsi nedenleri:", Counter(a for r in R for a in (r.get("autopsy") or [])).most_common(8))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    main(sys.argv[1])
