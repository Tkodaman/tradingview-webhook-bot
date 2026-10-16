"""
KARANTİNA DEĞER ÇALIŞMASI — hafıza karantinası (24 sa: 2+ ardışık zarar, 6 sa: tek zarar) zararı mı önlüyor, fırsatı mı kaçırıyor?
=================================================================================================================================
Çalıştır (VPS):  python tools/quarantine_value_study.py [--hours 120] [--max 500] [--target 4] [--sl 2] [--hold 180]

Her tahta örneği board_outcome_report ile aynı kuralla etiketlenir. Örnek anında sembolün karantina durumu, deneyim hafızasındaki
işlem geçmişinden (experience_memory_engine.trade_history, VPS yerel saati = UTC) evaluate_signal_against_memory ile AYNI kuralla
yeniden kurulur. Karşılaştırma: KİLİTLİ (24s / 6s) vs SERBEST. Kilitli dilimin isabeti/neti serbestten belirgin kötü DEĞİLSE,
kilit zarar önlemiyor, yalnız giriş kaçırıyor demektir. Ayrıca kilidi YALNIZ gölge/sanal zararların kurduğu örnekler ayrı sayılır.
Bu araç hiçbir şeyi değiştirmez.
"""
import collections
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tools import board_outcome_report as BR  # noqa: E402
from tools.rank_component_study import stats  # noqa: E402
from services.engine import outcome_label as OL  # noqa: E402


def src(t):
    if getattr(t, "is_shadow", False) or str(getattr(t, "market_regime", "")) == "SHADOW_ARENA":
        return "GÖLGE"
    if str(getattr(t, "action", "")).upper().startswith("VIRTUAL"):
        return "SANAL"
    return "GERÇEK"


def history():
    from services.engine.experience_memory_engine import experience_memory_engine as E
    by = collections.defaultdict(list)
    for t in E.trade_history:
        try:
            ts = datetime.strptime(t.timestamp, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except Exception:
            continue
        by[str(t.symbol).upper()].append((ts, bool(t.is_win), src(t)))
    for v in by.values():
        v.sort()
    return by


def status_at(hist, ts):
    """O anda karantina: ('24s'|'6s'|'SERBEST', kilidi kuran kaynaklar)."""
    past = [h for h in hist if h[0] <= ts]
    if not past or past[-1][1]:
        return "SERBEST", ""
    streak = []
    for h in reversed(past):
        if h[1]:
            break
        streak.append(h)
    age = ts - past[-1][0]
    kinds = "+".join(sorted({h[2] for h in streak}))
    if len(streak) >= 2 and age < 86400:
        return "24s", kinds
    if len(streak) == 1 and age < 6 * 3600:
        return "6s", kinds
    return "SERBEST", ""


def main():
    target, sl, hold, cost = BR.arg("--target", 4.0), BR.arg("--sl", 2.0), BR.arg("--hold", 180.0), BR.arg("--cost", 0.2)
    hours, cap = BR.arg("--hours", 120.0), int(BR.arg("--max", 500))
    now = time.time()
    rows = [r for r in BR.load(os.path.join("data", "board_snapshots.jsonl"), now - hours * 3600) if r["ts"] + hold * 60 <= now]
    rows = OL.thin(rows)
    if len(rows) > cap:
        step = len(rows) / cap
        rows = [rows[int(i * step)] for i in range(cap)]
    H = history()
    labeled = []
    for r in rows:
        try:
            c = BR.forward_candles(r["symbol"], r["ts"], int(hold / 5) + 1)
        except Exception:
            continue
        tg_r, sl_r = BR.exits_for(r, target, sl, cost, False)
        lab = OL.label_path(float(r["price"]), c, tg_r, sl_r, cost, hold)
        if lab:
            st, kinds = status_at(H.get(r["symbol"], []), r["ts"])
            labeled.append({**r, **lab, "q": st, "q_src": kinds})
        time.sleep(0.06)
    be = 100 * OL.breakeven_hit_rate(target, sl, cost)
    print(f"{len(labeled)} etiketli örnek | hedef +%{target:g} SL %{sl:g} {hold:g} dk | başabaş %{be:.1f}")
    for k in ("SERBEST", "6s", "24s"):
        part = [r for r in labeled if r["q"] == k]
        if part:
            print(f"  {k:<8}", stats(part))
    print("\n— kilit kaynağına göre —")
    for k, v in sorted(collections.Counter(r["q_src"] for r in labeled if r["q"] != "SERBEST").items(), key=lambda x: -x[1]):
        part = [r for r in labeled if r["q"] != "SERBEST" and r["q_src"] == k]
        print(f"  {k:<22}", stats(part))
    print("\n— faz x karantina (n>=10) —")
    for ph in sorted({r.get("phase") for r in labeled}, key=str):
        for k in ("SERBEST", "KİLİTLİ"):
            part = [r for r in labeled if r.get("phase") == ph and ((r["q"] == "SERBEST") == (k == "SERBEST"))]
            if len(part) >= 10:
                print(f"  {str(ph):<18} {k:<8}", stats(part))


if __name__ == "__main__":
    main()
