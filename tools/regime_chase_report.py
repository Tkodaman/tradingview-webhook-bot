"""Rejim kovalama kapısının kanıtını VPS verisinde yeniden sınar.

Kullanım:  .venv/bin/python tools/regime_chase_report.py [data/darwin_arena_closed.jsonl]
Her rejim zamanla ikiye bölünür; kurala uyan ile uymayan seçimlerin net farkı iki yarıda da negatifse 'destekleniyor'.
Zorlanan rejim artık desteklenmiyorsa ya da desteklenen yeni bir rejim çıkarsa ENFORCE_REGIMES güncellenmelidir.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import regime_chase_gate as G  # noqa: E402


def main(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(x) for x in fh if x.strip()]
    rep = G.evaluate(rows)
    print(f"kayıt: {len(rows)}  mod: {G.mode()}  zorlanan: {sorted(G.ENFORCE_REGIMES)}")
    for reg, r in rep.items():
        flag = "DESTEKLENİYOR" if r["supported"] else "desteklenmiyor"
        warn = ""
        if r["enforced_now"] and not r["supported"]:
            warn = "  <-- UYARI: zorlanıyor ama kanıt artık yok"
        elif r["supported"] and not r["enforced_now"]:
            warn = "  <-- ADAY: kanıtlı ama zorlanmıyor"
        print(f"{reg:22s} n={r['n']:5d}  yarı farkları={r['diff_halves']}  {flag}{warn}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("data", "darwin_arena_closed.jsonl")))
