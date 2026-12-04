"""Rejim kovalama kapısının kanıtını VPS verisinde yeniden sınar (v2).

Kullanım:  .venv/bin/python tools/regime_chase_report.py [data/darwin_arena_closed.jsonl] [--before TS] [--boot N]
Her rejim için kural (zorlanan bileşenler; zorlanmayan rejimde rsi+late) uyan - uymayan net farkı:
  * iki zaman yarısı, kaynak içi (ana / doldurma; flash ve sonda satırları hariç),
  * aynı dalga içi eşleşik ortalama, gün-küme bootstrap %95 GA.
'DESTEKLENİYOR' = iki yarı negatif VE GA üst ucu < 0. İki yarının negatif olması tek başına yeterli sayılmaz.
Kapı devreye girdikten sonraki veride 'uyan' grup kaynak değiştirir; kesin ölçüm için --before ile dağıtım öncesini kullanın
ya da diff_src (kaynak içi) sütununa bakın. Bileşen ayrıntısı her rejimde ayrıca yazılır.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import regime_chase_gate as G  # noqa: E402


def load(path: str):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for x in fh:
            x = x.strip()
            if not x:
                continue
            try:
                rows.append(json.loads(x))
            except ValueError:
                continue
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", default=os.path.join("data", "darwin_arena_closed.jsonl"))
    ap.add_argument("--before", type=float, default=None)
    ap.add_argument("--after", type=float, default=None)
    ap.add_argument("--boot", type=int, default=400)
    a = ap.parse_args(argv)
    if not os.path.exists(a.path):
        print(f"veri yok: {a.path} (rapor atlandı)")
        return 0
    rows = load(a.path)
    rep = G.evaluate(rows, before_ts=a.before, after_ts=a.after, boot=a.boot)
    print(f"kayıt: {len(rows)}  mod: {G.mode()}  zorlanan: { {k: sorted(v) for k, v in G.ENFORCE.items()} }  kilit: {G.LATCH_S:.0f} sn")
    for reg, r in rep.items():
        flag = "DESTEKLENİYOR" if r["supported"] else "desteklenmiyor"
        warn = ""
        if r["enforced_now"] and not r["supported"]:
            warn = "  <-- UYARI: zorlanıyor ama kanıt zayıfladı"
        elif r["supported"] and not r["enforced_now"]:
            warn = "  <-- ADAY: kanıtlı ama zorlanmıyor"
        print(f"{reg:20s} n={r['n']:5d} kural={'+'.join(r['rule'])} pay={r['k_share']:.2f} yarılar={r['diff_halves']} "
              f"kaynak={r['diff_src']} dalga-içi={r['paired_cycle']}(n={r['paired_n']}) GA={r['boot_ci']}  {flag}{warn}")
        parts = []
        for c in ("rsi", "late", "chg24"):
            e = G.evaluate(rows, comps=[c], before_ts=a.before, after_ts=a.after).get(reg)
            if e:
                parts.append(f"{c}: yarılar={e['diff_halves']} dalga-içi={e['paired_cycle']}")
        if parts:
            print("    bileşenler -> " + " | ".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
