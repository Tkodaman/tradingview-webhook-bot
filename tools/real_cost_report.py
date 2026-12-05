"""Gerçek maliyet raporu (Ar-Ge raporu öneri C3): arena kapanışlarında giriş anı makası (spread0) ile varsayılan maliyeti kıyaslar.

Model: piyasa emriyle gidiş-dönüş = komisyon (iki taraf) + bir kez makas (alışta ask, satışta bid).
Kullanım: python -m tools.real_cost_report [--file data/darwin_arena_closed.jsonl] [--fee 0.20] [--assumed 0.40]
"""
import argparse
import json
import statistics as st


def load(path):
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("group") == "CRYPTO" and isinstance(r.get("spread0"), (int, float)) and isinstance(r.get("pnl_pct"), (int, float)):
                    out.append(r)
    except FileNotFoundError:
        pass
    return out


def summarize(rows, fee=0.20, assumed=0.40):
    if not rows:
        return {"n": 0}
    sp = [float(r["spread0"]) for r in rows]
    real = [fee + s for s in sp]
    gross = [float(r["pnl_pct"]) for r in rows]
    buckets = {}
    for r, s in zip(rows, sp):
        b = "<=0.02" if s <= 0.02 else "0.02-0.05" if s <= 0.05 else "0.05-0.10" if s <= 0.10 else ">0.10"
        buckets.setdefault(b, []).append(float(r["pnl_pct"]) - fee - s)
    return {
        "n": len(rows), "spread_median": round(st.median(sp), 4), "spread_p90": round(sorted(sp)[int(0.9 * (len(sp) - 1))], 4),
        "real_cost_mean": round(st.fmean(real), 4), "assumed_cost": assumed,
        "gross_mean": round(st.fmean(gross), 4),
        "net_assumed_mean": round(st.fmean(gross) - assumed, 4),
        "net_real_mean": round(st.fmean(g - c for g, c in zip(gross, real)), 4),
        "share_spread_gt_0_10": round(sum(s > 0.10 for s in sp) / len(sp), 4),
        "net_real_by_spread": {k: {"n": len(v), "mean": round(st.fmean(v), 4)} for k, v in sorted(buckets.items())},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="data/darwin_arena_closed.jsonl")
    ap.add_argument("--fee", type=float, default=0.20)
    ap.add_argument("--assumed", type=float, default=0.40)
    a = ap.parse_args()
    s = summarize(load(a.file), a.fee, a.assumed)
    if not s["n"]:
        print("GERCEK MALIYET: henuz spread0 kayitli kapanis yok (olcum yeni basladi)")
        return
    print(f"GERCEK MALIYET n={s['n']} makas medyan={s['spread_median']} p90={s['spread_p90']} "
          f"gercek_maliyet={s['real_cost_mean']} varsayilan={s['assumed_cost']} brut={s['gross_mean']} "
          f"net(varsayilan)={s['net_assumed_mean']} net(gercek)={s['net_real_mean']} makas>0.10 payi={s['share_spread_gt_0_10']}")
    for k, v in s["net_real_by_spread"].items():
        print(f"  makas {k:10s} n={v['n']:5d} net(gercek)={v['mean']:+.3f}")


if __name__ == "__main__":
    main()
