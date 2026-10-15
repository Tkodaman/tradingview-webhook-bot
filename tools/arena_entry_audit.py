"""
ARENA GİRİŞ DENETİMİ — gölge seçimler giriş anında 'ivmelenmiş' miydi? (gerçek Binance mumlarıyla)
================================================================================================
Çalıştır: python tools/arena_entry_audit.py <darwin_arena_picks.json> [--hours 14]
  (dosya VPS'teki data/darwin_arena_picks.json; yerelde yalnız scratch/ kopyası vardır)

Her KRİPTO seçim için, seçimin açıldığı andaki 1s/4s/24s kapanış değişimi ve 1s RSI(14) Binance 1s mumlarından HESAPLANIR
(botun kaydettiği ctx'e güvenilmez: eski kayıtlarda yoktu). Sonra seçim sonucu (TP/SL/zaman aşımı) ivme kovasına göre ayrıştırılır.
Limitler fair_rank.ACCEL_LIMITS ile ORTAKTIR. Hisse/BIST seçimleri bu araçta değerlendirilmez (Binance verisi yok).
"""
import json
import os
import statistics
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import fair_rank as FR  # noqa: E402

BASE = "https://data-api.binance.vision/api/v3"


def hourly(symbol, end_ms, n=40):
    r = requests.get(f"{BASE}/klines", params={"symbol": symbol, "interval": "1h", "endTime": end_ms, "limit": n}, timeout=20)
    r.raise_for_status()
    return [(int(k[0]), float(k[4])) for k in r.json()]


def rsi14(closes):
    if len(closes) < 15:
        return None
    gains = losses = 0.0
    for i in range(1, 15):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / 14, losses / 14
    for i in range(15, len(closes)):
        d = closes[i] - closes[i - 1]
        ag, al = (ag * 13 + max(d, 0)) / 14, (al * 13 + max(-d, 0)) / 14
    return 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    store = json.load(open(sys.argv[1], encoding="utf-8"))
    hours = float(sys.argv[sys.argv.index("--hours") + 1]) if "--hours" in sys.argv else 14.0
    picks = [p for p in store.get("open", []) + store.get("closed", [])
             if p.get("group") == "CRYPTO" and p["opened_ts"] >= time.time() - hours * 3600]
    print(f"{len(picks)} kripto seçim (son {hours:g} sa)")
    rows = []
    for p in picks:
        try:
            ks = [k for k in hourly(p["symbol"], int(p["opened_ts"] * 1000)) if k[0] <= p["opened_ts"] * 1000]
        except Exception as e:
            print(f"  {p['symbol']}: mum alınamadı ({e})")
            continue
        px = [c for _, c in ks]
        if len(px) < 25:
            continue
        c1, c4, c24 = [(px[-1] / px[-1 - h] - 1) * 100 for h in (1, 4, 24)]
        flags = FR.accel_reasons(c1, c4, c24, "CRYPTO")
        rows.append({"sym": p["symbol"], "src": p.get("source", "?"), "out": p.get("outcome", "OPEN"), "net": p.get("net_pct"),
                     "c1": c1, "c4": c4, "c24": c24, "rsi": rsi14(px), "flags": flags})
        time.sleep(0.1)
    print(f"{'sembol':<14}{'kaynak':<18}{'sonuç':<12}{'net%':>7}{'1s%':>7}{'4s%':>7}{'24s%':>8}{'RSI':>6}  ivme")
    for r in sorted(rows, key=lambda r: -r["c4"]):
        print(f"{r['sym']:<14}{r['src']:<18}{r['out']:<12}{(r['net'] if r['net'] is not None else float('nan')):>7.2f}"
              f"{r['c1']:>7.2f}{r['c4']:>7.2f}{r['c24']:>8.2f}{(r['rsi'] or 0):>6.1f}  {' '.join(r['flags']) or '-'}")
    if not rows:
        return
    moved = [r for r in rows if r["flags"]]
    calm = [r for r in rows if not r["flags"]]
    print(f"\nİvmelenmiş girişler: {len(moved)}/{len(rows)}  (kaynak ARENA yedek yolu: {sum(1 for r in rows if r['src'] == 'ARENA')})")
    for name, grp in (("ivmelenmiş", moved), ("ivmelenmemiş", calm)):
        done = [r for r in grp if r["net"] is not None]
        if done:
            print(f"  {name:<13} n={len(done):<3} ort. net %{statistics.fmean(r['net'] for r in done):+.2f}  "
                  f"isabet %{100 * sum(1 for r in done if r['net'] > 0) / len(done):.0f}")


if __name__ == "__main__":
    main()
