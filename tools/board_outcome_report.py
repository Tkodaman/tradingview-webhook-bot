"""
TAHTA ÇIKTI RAPORU — yarış listesindeki adaylar gerçekten NET +%X'e (stopa gitmeden) gitti mi? (Binance mumlarıyla)
====================================================================================================================
Çalıştır:
  python tools/board_outcome_report.py [data/board_snapshots.jsonl] [--target 4.0] [--sl 2.0] [--hold 180] [--cost 0.2]
                                       [--hours 72] [--max 600] [--min-rank 0] [--json rapor.json] [--band-exits] [--flash-only]

Girdi: services/engine/board_recorder.py'nin yazdığı jsonl (tahta anlık görüntüleri; VPS'te data/board_snapshots.jsonl).
Her örnek için girişten sonraki 5 dk mumları alınır; etiket yol-bağımlıdır (önce TP mi SL mi; aynı mumda ikisi = SL, muhafazakâr).
Örnekler (sembol, faz) başına 30 dk'da bir seyreltilir (ardışık turlar bağımsız değildir). Raporlanan dilimler:
  faz, sıra kovası, giriş-hazır (kalıcılık), gerçek yol kovası, günlük değişim kovası, RSI kovası, 4s değişim kovası.
Okuma kuralı: 'hit_lo' (Wilson alt sınır) başabaş isabetin ÜSTÜNDE değilse o dilimin kârlı olduğu KANITLANMAMIŞTIR.
Dinamik bant (dynamic_bands): 'bant ölçeği' ve 'bant etkisi' dilimleri. 'bant etkisi' = sabit kural ivme yüzünden geç derdi ama bant
ise kabul etti (GENİŞLETTİ) / bant sıkılaştırdı / ikisi aynı. --band-exits: her örnek kendi oynaklığından TP/SL ile (canlıdaki gibi)
etiketlenir; o zaman başabaş satır başına değişir, ortalama net'e bakın.
Eşik ayarı için yalnız n >= 30 dilimlere güven; küçük n = gürültü. Bu araç hiçbir şeyi otomatik değiştirmez.
"""
import json
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import outcome_label as OL  # noqa: E402

BASE = "https://data-api.binance.vision/api/v3"


def arg(name, default, cast=float):
    return cast(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def load(path, since_ts):
    rows = []
    for p in (path + ".1", path):
        if not os.path.exists(p):
            continue
        with open(p, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("ts", 0) >= since_ts and (r.get("price") or 0) > 0:
                    rows.append(r)
    return rows


def forward_candles(symbol, ts, n):
    r = requests.get(f"{BASE}/klines", params={"symbol": symbol, "interval": "5m", "startTime": int(ts * 1000) + 1, "limit": n}, timeout=20)
    r.raise_for_status()
    return [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in r.json()]


def bucket(v, edges, labels):
    if v is None:
        return "?"
    for e, lab in zip(edges, labels):
        if v < e:
            return lab
    return labels[-1] if len(labels) > len(edges) else "?"


def is_flash(r):
    """auto_runner FLASH IMPULSE kapısının tahta kaydından yaklaşığı: hacim>=1.8, kurumsal onay (CMF>=0.04 ya da XR>=1.10), RSI<=72,
    iğne (peak_dd)<=2.5, son 1 sa yeşil. Alanlardan biri kayıtta yoksa False (uydurma yok)."""
    def f(k):
        try:
            return float(r.get(k))
        except (TypeError, ValueError):
            return None
    vol, cmf, xr, rsi, dd, c1 = f("vol"), f("cmf"), f("xr"), f("rsi"), f("peak_dd"), f("chg_1h")
    if None in (vol, rsi, dd, c1) or (cmf is None and xr is None):
        return False
    return vol >= 1.8 and ((cmf is not None and cmf >= 0.04) or (xr is not None and xr >= 1.10)) and rsi <= 72.0 and dd <= 2.5 and c1 > 0


DIMS = {
    "flash (hacim≥1.8, onaylı, RSI≤72, iğne≤2.5, 1s yeşil)": lambda r: "FLASH" if is_flash(r) else "flash değil",
    "faz": lambda r: r.get("phase") or "?",
    "sıra": lambda r: bucket(r.get("rank"), (5, 11), ("1-4", "5-10", "11+")),
    "giriş-hazır": lambda r: "hazır" if r.get("entry_ready") else "değil",
    "gerçek yol %": lambda r: bucket(r.get("runway_real"), (2, 2.5, 3, 4), ("<2", "2-2.5", "2.5-3", "3-4", "4+")),
    "günlük chg %": lambda r: bucket(r.get("chg"), (0, 1.5, 3, 6), ("<0", "0-1.5", "1.5-3", "3-6", "6+")),
    "RSI": lambda r: bucket(r.get("rsi"), (45, 55, 62), ("<45", "45-55", "55-62", "62+")),
    "4s chg %": lambda r: bucket(r.get("chg_4h"), (0, 1, 3), ("<0", "0-1", "1-3", "3+")),
    "bant ölçeği": lambda r: ("veri yok" if r.get("band_scale") is None or r.get("band_src") != "VOL_D"
                              else bucket(r.get("band_scale"), (0.85, 1.15, 1.6), ("<0.85 sakin", "0.85-1.15 tipik", "1.15-1.6 oynak", "1.6+ çok oynak"))),
    "bant etkisi": lambda r: band_effect(r),
    # hareket radarı (METIS tipi): ilk tetikte girilseydi? 'geç' kilidiyle birlikte okunur
    # likidite katmanı: ince ($2M-$5M, denetimli) giriş sonuçları ana havuzdan ayrı okunur
    "likidite katmanı": lambda r: ("kayıt yok" if "thin" not in r else ("ince $2-5M" if r.get("thin") else "ana $5M+")),
    "hareketli": lambda r: ("kayıt yok" if "surge" not in r else
                            ("⚡ hareketli+geç" if r.get("surge") and r.get("late") else ("⚡ hareketli" if r.get("surge") else "değil"))),
}


def band_effect(r):
    """Sabit ivme kuralı ile bandın hükmü farklı mı? (yalnız bant alanları kaydedilmiş örnekler)"""
    if "accel_static" not in r or r.get("band_src") is None:
        return "kayıt yok"
    st, dy = bool(r.get("accel_static")), bool(r.get("accel"))
    if st and not dy:
        return "GENİŞLETTİ"
    if dy and not st:
        return "SIKILAŞTIRDI"
    return "aynı (geç)" if st else "aynı (temiz)"


def exits_for(r, target, sl, cost, band_exits):
    """(net hedef, stop). --band-exits ve oynaklık ölçülmüşse canlıdaki bant TP/SL'si; aksi halde sabit."""
    if band_exits and r.get("vol_d"):
        from services.engine.dynamic_bands import vol_tp_sl
        v = vol_tp_sl(r.get("vol_d"), "CRYPTO", r.get("band_tape"))
        if v:
            return max(0.3, v["tp"] - cost), v["sl"]
    return target, sl


def main():
    path = next((a for a in sys.argv[1:] if not a.startswith("--") and not a.replace(".", "").isdigit() and a.endswith(".jsonl")),
                os.path.join("data", "board_snapshots.jsonl"))
    target, sl, hold, cost = arg("--target", 4.0), arg("--sl", 2.0), arg("--hold", 180.0), arg("--cost", 0.2)
    hours, cap = arg("--hours", 72.0), int(arg("--max", 600))
    min_rank = int(arg("--min-rank", 0))
    band_exits = "--band-exits" in sys.argv
    flash_only = "--flash-only" in sys.argv          # yalnız FLASH koşulunu sağlayan kayıtlar (seyreltme öncesi) -> az görülen dilim için yeterli n
    now = time.time()
    rows = [r for r in load(path, now - hours * 3600) if r["ts"] + hold * 60 <= now and (not min_rank or (r.get("rank") or 9999) <= min_rank)
            and (not flash_only or is_flash(r))]
    rows = OL.thin(rows)
    if len(rows) > cap:
        step = len(rows) / cap
        rows = [rows[int(i * step)] for i in range(cap)]
    print(f"{len(rows)} örnek (seyreltilmiş, son {hours:g} sa) | hedef net +%{target:g}  SL %{sl:g}  süre {hold:g} dk  maliyet %{cost:g}")
    labeled = []
    for r in rows:
        try:
            c = forward_candles(r["symbol"], r["ts"], int(hold / 5) + 1)
        except Exception as e:
            print(f"  {r['symbol']}: mum alınamadı ({e})")
            continue
        tg_r, sl_r = exits_for(r, target, sl, cost, band_exits)
        lab = OL.label_path(float(r["price"]), c, tg_r, sl_r, cost, hold)
        if lab:
            labeled.append({**r, **lab})
        time.sleep(0.08)
    if not labeled:
        print("etiketlenebilen örnek yok (kayıt henüz yetersiz ya da süre dolmadı).")
        return
    be = OL.breakeven_hit_rate(target, sl, cost)
    allr = OL.aggregate(labeled, lambda r: "TÜMÜ")["TÜMÜ"]
    amb = sum(1 for r in labeled if r["ambiguous"])
    print(f"\nBAŞABAŞ isabet = %{100 * be:.1f}  (kazanç +{target:g}, kayıp -{sl + cost:g}, zaman aşımı ~0 varsayımı)"
          + ("  [--band-exits: TP/SL satır başına; başabaş yaklaşık, ORT.NET'e bakın]" if band_exits else ""))
    print(f"GENEL: n={allr['n']} TP={allr['tp']} SL={allr['sl']} TO={allr['timeout']} isabet %{allr['hit_pct']} (alt sınır %{allr['hit_lo_pct']}) "
          f"ort.net %{allr['avg_net_pct']:+.2f}  | aynı-mumda-belirsiz {amb}")
    report = {"params": {"target": target, "sl": sl, "hold": hold, "cost": cost, "band_exits": band_exits},
              "breakeven_pct": round(100 * be, 1), "overall": allr, "dims": {}}
    for dim, fn in DIMS.items():
        agg = OL.aggregate(labeled, fn)
        report["dims"][dim] = {str(k): v for k, v in agg.items()}
        print(f"\n— {dim} —   {'dilim':<14}{'n':>5}{'TP':>5}{'SL':>5}{'TO':>5}{'isabet%':>9}{'alt%':>7}{'ort.net%':>10}  durum")
        for k, v in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
            if v["n"] < 30:
                st = "n<30: gürültü"
            elif v["hit_lo_pct"] is not None and v["hit_lo_pct"] > 100 * be:
                st = "KANITLI KÂRLI"
            elif v["hit_pct"] < 100 * be:
                st = "başabaş altı"
            else:
                st = "belirsiz"
            print(f"              {str(k):<14}{v['n']:>5}{v['tp']:>5}{v['sl']:>5}{v['timeout']:>5}{v['hit_pct']:>9.1f}"
                  f"{(v['hit_lo_pct'] if v['hit_lo_pct'] is not None else float('nan')):>7.1f}{v['avg_net_pct']:>10.2f}  {st}")
    out = arg("--json", None, str)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print(f"\nJSON: {out}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
    else:
        main()
