"""
SİNYAL ZAMANLAMA ÇALIŞMASI — "podyumdan alsak geç mi kalıyoruz, yoksa yukarı esneyip geri mi geliyor?" (18 Eki 2026)
====================================================================================================================
Çalıştır:  python tools/signal_timing_study.py data/board_snapshots.jsonl [--hours 120] [--cache scratch/candles.json] [--tp 4.0] [--sl 2.0] [--hold 180]
Girdi: tahta kayıtları (board_recorder). Her sembol için Binance 5 dk mumları (sembol başına 1-2 çağrı) -> tüm satırlar yerelde etiketlenir.

Bölüm A (küme karnesi): PODYUM-only / FLASH-only / FLASH+PODYUM / MUAZZAM / sinyalsiz. Hedef isabeti, ort. net, MFE/MAE, 'esneyip geri' payı
  (MFE >= %1.5 görüp net<0 bitenler), zirveye dakika, girişte zaten ne kadar yükselmiş (4 sa dipten).
Bölüm B (yükseliş başına zamanlama): mumlardan 'yükseliş olayları' (3 sa içinde >= +%tp) bulunur; her olay için tahtada İLK flash / İLK podyum / İLK muazzam
  satırı ve o anda hareketin ne kadarı bitmişti (lateness) ölçülür: 'geç kalıyoruz' sorusunun cevabı.
Hiçbir şeyi değiştirmez; yalnız ölçer. Yorum kuralı: n<30 dilimler gürültü; aynı olayın ardışık satırları bağımlıdır (sembol-30dk seyreltmesi uygulanır).
"""
import json
import os
import statistics as st
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import outcome_label as OL  # noqa: E402
from services.engine.signal_map import signals_of  # noqa: E402

BASE = "https://data-api.binance.vision/api/v3"
BAR = 300_000


def arg(name, default, cast=float):
    return cast(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def load_rows(path, since):
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for ln in fh:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("ts", 0) >= since and r.get("price"):
                rows.append(r)
    return rows


def fetch_candles(sym, t0_ms, t1_ms):
    out, s = [], t0_ms
    while s < t1_ms:
        r = requests.get(f"{BASE}/klines", params={"symbol": sym, "interval": "5m", "startTime": s, "limit": 1000}, timeout=25)
        if r.status_code != 200:
            break
        part = r.json()
        if not part:
            break
        out += [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in part]
        s = int(part[-1][0]) + BAR
        if len(part) < 1000:
            break
        time.sleep(0.05)
    return out


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 2) if xs else None


def pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def main():
    path = next((a for a in sys.argv[1:] if a.endswith(".jsonl")), os.path.join("data", "board_snapshots.jsonl"))
    hours, tp, sl, hold = arg("--hours", 120.0), arg("--tp", 4.0), arg("--sl", 2.0), arg("--hold", 180.0)
    cache_path = arg("--cache", "", str)
    PRE_S = arg("--pre-min", 60.0) * 60      # yükselişten en çok bu kadar ÖNCE ateşlenen sinyal 'yakaladı' sayılır (daha eskisi ilgisiz)
    now = time.time()
    rows = load_rows(path, now - hours * 3600)
    syms = sorted({r["symbol"] for r in rows if str(r["symbol"]).endswith("USDT")})
    print(f"{len(rows)} tahta satırı, {len(syms)} sembol, son {hours:g} sa | hedef net +%{tp:g} / stop -%{sl:g} / {hold:g} dk")
    cache = json.load(open(cache_path, encoding="utf-8")) if cache_path and os.path.exists(cache_path) else {}
    t_lo = int(min(r["ts"] for r in rows) * 1000) - 6 * 3600_000
    t_hi = int(max(r["ts"] for r in rows) * 1000) + int(hold * 60_000) + BAR
    candles = {}
    for i, s in enumerate(syms):
        if s in cache:
            candles[s] = [tuple(x) for x in cache[s]]
            continue
        try:
            candles[s] = fetch_candles(s, t_lo, t_hi)
        except Exception as e:
            print("  mum alınamadı", s, e)
            candles[s] = []
        if (i + 1) % 25 == 0:
            print(f"  mum çekildi {i + 1}/{len(syms)}")
    if cache_path:
        json.dump({k: v for k, v in candles.items()}, open(cache_path, "w", encoding="utf-8"))
    idx = {s: {c[0]: i for i, c in enumerate(cs)} for s, cs in candles.items()}

    def bar_at(sym, ts):
        cs = candles.get(sym) or []
        if not cs:
            return None
        k = idx[sym].get(int(ts * 1000) // BAR * BAR)
        return k

    # ---------------- A: küme karnesi ----------------
    seen, labeled = set(), []
    for r in sorted(rows, key=lambda r: r["ts"]):
        sym = r["symbol"]
        k = bar_at(sym, r["ts"])
        if k is None:
            continue
        sg = "+".join(signals_of(r)) or "sinyal yok"
        key = (sym, sg, int(r["ts"] // 1800))
        if key in seen:
            continue
        seen.add(key)
        cs = candles[sym]
        fwd = cs[k + 1:k + 1 + int(hold / 5) + 1]
        lab = OL.label_path(float(r["price"]), fwd, tp, sl, 0.2, hold)
        if not lab:
            continue
        past4h = cs[max(0, k - 48):k + 1]
        low4 = min((c[3] for c in past4h), default=float(r["price"]))
        peak_min = None
        px0 = float(r["price"])
        best = 0.0
        for j, c in enumerate(fwd[:int(hold / 5)]):
            g = (c[2] / px0 - 1) * 100
            if g > best:
                best, peak_min = g, (j + 1) * 5
        labeled.append({"sig": sg, "sym": sym, "ts": r["ts"], "lab": lab, "runup4h": (px0 / low4 - 1) * 100 if low4 > 0 else None, "peak_min": peak_min,
                        "late": bool(r.get("late")), "rank": r.get("rank"), "k": k, "px0": px0, "phase": r.get("phase")})
    be = OL.breakeven_hit_rate(tp, sl, 0.2)
    print(f"\n=== A. KÜME KARNESİ (başabaş isabet %{100 * be:.1f}) | etiketlenen satır: {len(labeled)} ===")
    print(f"{'küme':<24}{'n':>5}{'TP%':>7}{'SL%':>7}{'net':>7}{'MFE':>7}{'MAE':>7}{'esneyip geri%':>14}{'MFE>=2%':>9}{'zirve dk':>9}{'4s dipten':>10}")
    for sg in ("PODYUM", "FLASH", "FLASH+PODYUM", "MUAZZAM", "MUAZZAM+FLASH", "MUAZZAM+PODYUM", "MUAZZAM+FLASH+PODYUM", "sinyal yok"):
        g = [x for x in labeled if x["sig"] == sg]
        if not g:
            continue
        n = len(g)
        tpn = sum(1 for x in g if x["lab"]["outcome"] == "TP")
        sln = sum(1 for x in g if x["lab"]["outcome"] == "SL")
        stretch = sum(1 for x in g if x["lab"]["mfe_pct"] >= 1.5 and x["lab"]["net_pct"] < 0)
        reach2 = sum(1 for x in g if x["lab"]["mfe_pct"] >= 2.0)
        print(f"{sg:<24}{n:>5}{pct(tpn, n):>7}{pct(sln, n):>7}{round(sum(x['lab']['net_pct'] for x in g) / n, 2):>7}{med([x['lab']['mfe_pct'] for x in g]):>7}"
              f"{med([x['lab']['mae_pct'] for x in g]):>7}{pct(stretch, n):>14}{pct(reach2, n):>9}{str(med([x['peak_min'] for x in g])):>9}{str(med([x['runup4h'] for x in g])):>10}"
              + ("   (n<30: gürültü)" if n < 30 else ""))

    # küme-dayanıklı t: aynı sembol-gün satırları bağımlı -> her (sembol, gün) kümesinin ortalaması tek gözlem; deneme barajı 3 küme (PODYUM/FLASH/MUAZZAM*) için
    from services.engine import trial_bar as TB
    print("\n--- küme-dayanıklı anlamlılık (sembol-gün kümeleri; deneme barajı: 3 küme -> t >= %.2f) ---" % TB.required_t(3))
    for sg in ("PODYUM", "FLASH", "FLASH+PODYUM", "sinyal yok"):
        g = [x for x in labeled if x["sig"] == sg]
        cl = {}
        for x in g:
            cl.setdefault((x["sym"], int(x["ts"] // 86400)), []).append(x["lab"]["net_pct"])
        means = [sum(v) / len(v) for v in cl.values()]
        days = len({k[1] for k in cl})
        m = sum(means) / len(means) if means else 0
        if len(means) > 2:
            sd = (sum((v - m) ** 2 for v in means) / (len(means) - 1)) ** 0.5
            t = m / (sd / len(means) ** 0.5) if sd > 0 else None
        else:
            t = None
        tp_cl = [1.0 if any(n == tp for n in v) else 0.0 for v in cl.values()]
        print(f"{sg:<14} satır {len(g):>4} | bağımsız küme {len(means):>3} | gün {days} | küme-ort. net %{m:+.2f} | t={None if t is None else round(t, 2)} | "
              f"kümelerin %{100 * sum(tp_cl) / max(len(tp_cl), 1):.0f}'inde en az bir hedef")

    # ---------------- A2: çıkış ölçeği ızgarası (aynı satırlar, farklı hedef/stop) ----------------
    # Deneme sayısı = ızgara hücresi x küme: gerekli t deneme barajıyla yükselir (şansla öne çıkan hücre kabul sayılmaz).
    if "--grid" in sys.argv:
        cost = arg("--cost", 0.4)
        combos = [(1.5, 1.0), (2.0, 1.0), (2.0, 1.5), (3.0, 1.5), (4.0, 2.0)]
        trials = len(combos) * 3
        print(f"\n=== A2. ÇIKIŞ ÖLÇEĞİ (maliyet %{cost:g}; küme-dayanıklı; deneme barajı {trials} deneme -> t >= {TB.required_t(trials):.2f}) ===")
        for sg in ("FLASH", "PODYUM", "sinyal yok"):
            g = [x for x in labeled if x["sig"] == sg]
            for (tpx, slx) in combos:
                cl = {}
                tps = 0
                for x in g:
                    cs = candles[x["sym"]]
                    lab = OL.label_path(x["px0"], cs[x["k"] + 1:x["k"] + 1 + int(hold / 5) + 1], tpx, slx, cost, hold)
                    if lab:
                        cl.setdefault((x["sym"], int(x["ts"] // 86400)), []).append(lab["net_pct"])
                        tps += lab["outcome"] == "TP"
                means = [sum(v) / len(v) for v in cl.values()]
                m = sum(means) / len(means) if means else 0
                t = None
                if len(means) > 2:
                    sd = (sum((v - m) ** 2 for v in means) / (len(means) - 1)) ** 0.5
                    t = m / (sd / len(means) ** 0.5) if sd > 0 else None
                be2 = OL.breakeven_hit_rate(tpx, slx, cost)
                nrows = sum(len(v) for v in cl.values())
                print(f"{sg:<11} TP+%{tpx:<3g} SL-%{slx:<3g} | satır {nrows:>4} isabet %{100 * tps / max(nrows, 1):>4.1f} (başabaş %{100 * be2:.0f}) | küme {len(means):>3} küme-ort. net %{m:+.2f} t={None if t is None else round(t, 2)}")
            print()

    # ---------------- B: yükseliş olayları ----------------
    by_sym_rows = {}
    for r in rows:
        by_sym_rows.setdefault(r["symbol"], []).append(r)
    for v in by_sym_rows.values():
        v.sort(key=lambda r: r["ts"])
    events = []
    n_fwd = int(180 / 5)
    for s, cs in candles.items():
        i = 12
        while i < len(cs) - n_fwd - 1:
            base = cs[i][4]
            win = cs[i + 1:i + 1 + n_fwd]
            top = max(win, key=lambda c: c[2])
            if base > 0 and (top[2] / base - 1) * 100 >= tp:
                events.append({"sym": s, "i": i, "t0": cs[i][0] / 1000.0, "base": base, "peak_ts": top[0] / 1000.0, "peak": top[2],
                               "gain": (top[2] / base - 1) * 100})
                i += n_fwd                       # aynı dalga tekrar sayılmasın
            else:
                i += 1
    print(f"\n=== B. YÜKSELİŞ OLAYLARI (3 sa içinde >= +%{tp:g}): toplam {len(events)} ===")
    on_board = [e for e in events if any(e["t0"] - PRE_S <= r["ts"] <= e["peak_ts"] for r in by_sym_rows.get(e["sym"], []))]
    print(f"tahtada görünen (yükselişten en çok {PRE_S / 60:g} dk önce → zirveye): {len(on_board)} ({pct(len(on_board), len(events))}%)")
    stat = {"MUAZZAM": [], "FLASH": [], "PODYUM": []}
    for e in on_board:
        rs = [r for r in by_sym_rows[e["sym"]] if e["t0"] - PRE_S <= r["ts"] <= e["peak_ts"]]
        for name in stat:
            first = next((r for r in rs if name in signals_of(r)), None)
            if first is None:
                stat[name].append(None)
                continue
            k = bar_at(e["sym"], first["ts"])
            px = float(first["price"])
            done = (px / e["base"] - 1) * 100
            frac = done / e["gain"] * 100 if e["gain"] > 0 else None
            stat[name].append({"lead_min": (e["peak_ts"] - first["ts"]) / 60.0, "done_pct": done, "done_frac": frac, "start_lag_min": (first["ts"] - e["t0"]) / 60.0})
    print(f"{'sinyal':<10}{'yakalanan%':>11}{'zirveden önce dk (med)':>24}{'başlangıçtan sonra dk':>23}{'girişte yükselmiş %':>21}{'hareketin %kaçı bitmişti':>26}")
    for name, v in stat.items():
        got = [x for x in v if x]
        print(f"{name:<10}{pct(len(got), len(on_board)):>11}{str(med([x['lead_min'] for x in got])):>24}{str(med([x['start_lag_min'] for x in got])):>23}"
              f"{str(med([x['done_pct'] for x in got])):>21}{str(med([x['done_frac'] for x in got])):>26}")
    both = 0
    flash_first = pod_first = 0
    for e in on_board:
        rs = [r for r in by_sym_rows[e["sym"]] if e["t0"] - PRE_S <= r["ts"] <= e["peak_ts"]]
        f = next((r["ts"] for r in rs if "FLASH" in signals_of(r)), None)
        p = next((r["ts"] for r in rs if "PODYUM" in signals_of(r)), None)
        if f and p:
            both += 1
            flash_first += f < p
            pod_first += p < f
        elif f:
            flash_first += 1
        elif p:
            pod_first += 1
    print(f"\nflash ile podyum aynı olayda: ikisi de yakaladığı {both}; flash önce {flash_first} | podyum önce {pod_first} (yalnız-biri-yakaladı dahil)")
    print("Okuma: 'hareketin %kaçı bitmişti' yüksekse o sinyal geç kalıyor; 'yakalanan%' düşükse o sinyal yükselişleri hiç görmüyor.")


if __name__ == "__main__":
    main()
