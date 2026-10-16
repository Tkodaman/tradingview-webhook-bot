"""
CEZA KURALI ÇALIŞMASI — auto_runner puan cezaları kanıtlı kaybedeni mi vuruyor, yoksa kazananı mı bastırıyor?
==============================================================================================================
Çalıştır (VPS):  python tools/penalty_rule_study.py [--hours 120] [--max 500] [--target 4] [--sl 2] [--hold 180]

Tahta örnekleri board_outcome_report ile aynı kuralla etiketlenir (etiketler data/board_label_cache.json'da önbelleğe alınır;
aynı örnek ikinci kez mum çekmez). Her kural için tahtada kaydedilen alanlardan (chg, rsi, cmf, vol, late) TETİKLENİR / TETİKLENMEZ
ayrımı yapılır ve sonuçlar karşılaştırılır. "Fark" = tetiklenen isabet - tetiklenmeyen isabet. Fark POZİTİF ve n>=30 ise ceza
KAZANANI bastırıyordur (çakışma); negatifse ceza haklıdır. Tek rejim kanıtı: kuralı kaldırmadan önce ikinci rejimde tekrar ölç.
Kural eşikleri services/engine/auto_runner.py ve routers/market_router.py'den kopyalanmıştır (satır numarası açıklamada).
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools import board_outcome_report as BR  # noqa: E402
from tools.rank_component_study import stats  # noqa: E402
from services.engine import outcome_label as OL  # noqa: E402

CACHE = os.path.join("data", "board_label_cache.json")


def num(r, k, d=None):
    v = r.get(k)
    return float(v) if isinstance(v, (int, float)) else d


RULES = {
    "FALLING_KNIFE -30 (auto_runner ~1144)": lambda r: num(r, "chg", 0) <= -5 or (num(r, "chg", 0) <= -3 and num(r, "rsi", 50) < 30),
    "CMF<-0.08 -12 (auto_runner ~1161)": lambda r: num(r, "cmf", 0) < -0.08,
    "DÜŞEN GÜN chg<0 (dip ailesi)": lambda r: num(r, "chg", 0) < 0,
    "RSI>=68 I1 -6 (auto_runner ~705)": lambda r: num(r, "rsi", 50) >= 68,
    "RSI>56 geç-kalma (router)": lambda r: num(r, "rsi", 50) > 56,
    "POMPA chg>=6 -10 (auto_runner ~856)": lambda r: num(r, "chg", 0) >= 6,
    "AŞIRI HACİM vol>10&chg>3 -5 (~1170)": lambda r: num(r, "vol", 0) > 10 and num(r, "chg", 0) > 3,
    "DÜŞÜK HACİM vol<0.8": lambda r: num(r, "vol", 1) < 0.8,
    "GEÇ KALINDI bayrağı (router late)": lambda r: bool(r.get("late")),
    "YAVAŞ VARLIK atr_pct<0.5": lambda r: num(r, "atr_pct", 1) < 0.5,
}


def label_all(rows, target, sl, hold, cost):
    try:
        with open(CACHE, encoding="utf-8") as fh:
            cache = json.load(fh)
    except Exception:
        cache = {}
    out, fresh = [], 0
    for r in rows:
        key = f"{r['symbol']}|{r['ts']}|{target}|{sl}|{hold}|{cost}"
        lab = cache.get(key)
        if lab is None:
            try:
                c = BR.forward_candles(r["symbol"], r["ts"], int(hold / 5) + 1)
            except Exception:
                continue
            tg_r, sl_r = BR.exits_for(r, target, sl, cost, False)
            lab = OL.label_path(float(r["price"]), c, tg_r, sl_r, cost, hold) or {}
            cache[key] = lab
            fresh += 1
            time.sleep(0.06)
        if lab:
            out.append({**r, **lab})
    try:
        tmp = CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(tmp, CACHE)
    except Exception:
        pass
    return out, fresh


def main():
    target, sl, hold, cost = BR.arg("--target", 4.0), BR.arg("--sl", 2.0), BR.arg("--hold", 180.0), BR.arg("--cost", 0.2)
    hours, cap = BR.arg("--hours", 120.0), int(BR.arg("--max", 500))
    now = time.time()
    rows = [r for r in BR.load(os.path.join("data", "board_snapshots.jsonl"), now - hours * 3600) if r["ts"] + hold * 60 <= now]
    rows = OL.thin(rows)
    if len(rows) > cap:
        step = len(rows) / cap
        rows = [rows[int(i * step)] for i in range(cap)]
    labeled, fresh = label_all(rows, target, sl, hold, cost)
    be = 100 * OL.breakeven_hit_rate(target, sl, cost)
    print(f"{len(labeled)} etiketli örnek ({fresh} yeni mum) | hedef +%{target:g} SL %{sl:g} {hold:g} dk | başabaş %{be:.1f}")
    print("GENEL", stats(labeled))
    print(f"\n{'kural':<42}{'tetik':>32}{'tetiksiz':>32}  fark  hüküm")
    for name, fn in RULES.items():
        a = [r for r in labeled if fn(r)]
        b = [r for r in labeled if not fn(r)]
        if not a or not b:
            print(f"{name:<42} tetik n={len(a)} / tetiksiz n={len(b)} (karşılaştırılamaz)")
            continue
        sa, sb = stats(a), stats(b)
        diff = sa["hit"] - sb["hit"]
        if sa["n"] < 30:
            verdict = "n<30: gürültü"
        elif diff > 3 and sa["net"] > sb["net"]:
            verdict = "CEZA KAZANANI BASTIRIYOR"
        elif diff < -3:
            verdict = "ceza haklı"
        else:
            verdict = "etkisiz"
        print(f"{name:<42}{str((sa['n'], sa['hit'], sa['net'])):>32}{str((sb['n'], sb['hit'], sb['net'])):>32}  {diff:+5.1f}  {verdict}")


if __name__ == "__main__":
    main()
