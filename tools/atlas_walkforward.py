"""
ATLAS İLERİYE-YÜRÜYEN SINAMA — Olasılık Alanı vetosu ('bu varlık bu rejimde bunu yapmıyor') gerçekten kötüleri mi eliyor?
=========================================================================================================================
Kullanım: python -X utf8 tools/atlas_walkforward.py [gun=180] [cift=60]
Repo dosyalarına dokunmaz; mum önbelleği sistem temp altında.

Yöntem: 1 sa Binance mumları. Her 15 günlük TEST penceresi için atlas YALNIZ pencere başından 24 sa önceye kadar sonucu kapanmış
örneklerle kurulur (services/engine/behavior_atlas.build_symbol(until_ms)). Pencere içinde 6 saatte bir her varlık için:
menzil TP/SL (o anki geriye dönük ADR'den), 24 sa ufuk, maliyet %0.4. 'ÇÖKTÜ' (veto) vs 'GEÇTİ' karşılaştırılır; rejime göre ayrı.
Kalibrasyon: P(TP önce) posterior'u dilimlerine göre gerçekleşen TP-önce oranı. Gün-kümeli t.
Zorlama şartı: elenenler geçenlerden İKİ rejimde de (n >= 30) kötü ve fark anlamlı olmalı.
"""
import collections
import json
import math
import os
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import behavior_atlas as BA  # noqa: E402

DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 180
NPAIR = int(sys.argv[2]) if len(sys.argv) > 2 else 60
CACHE = os.path.join(tempfile.gettempdir(), "atlas_wf")
os.makedirs(CACHE, exist_ok=True)
BAD = ("UP", "DOWN", "BULL", "BEAR")
STABLE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "EUR", "EURI", "USD1", "AEUR", "XUSD", "BFUSD", "PAXG", "WBTC", "WBETH", "USDE", "UST", "RLUSD", "XAUT"}


def get(url):
    for k in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            time.sleep(1 + k)
    raise RuntimeError(url)


def symbols():
    rows = []
    for x in get("https://data-api.binance.vision/api/v3/ticker/24hr"):
        s = x["symbol"]
        if not s.endswith("USDT"):
            continue
        b = s[:-4]
        if b in STABLE or any(b.endswith(w) for w in BAD) or s.endswith("BUSDT") and len(b) > 4 and b[-1] == "B" and b[:-1].isupper() and b[:-1] in ("QQQ", "NVDA", "TSLA", "MU", "CRCL", "SPY", "AAPL", "MSTR", "COIN", "HOOD", "AMZN", "GOOGL", "META", "MSFT"):
            continue
        rows.append((float(x["quoteVolume"]), s))
    rows.sort(reverse=True)
    return [s for _, s in rows[:NPAIR]]


def klines(sym, days):
    p = os.path.join(CACHE, f"{sym}_{days}.json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 12 * 3600:
        return json.load(open(p))
    end = int(time.time() * 1000)
    start = end - days * 86400000
    out = []
    while start < end:
        part = get(f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=1h&limit=1000&startTime={start}")
        if not part:
            break
        out += [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in part]
        start = int(part[-1][0]) + 1
        if len(part) < 1000:
            break
    out = out[:-1]
    json.dump(out, open(p, "w"))
    return out


def tstat(vals, days):
    n = len(vals)
    if n < 2:
        return None
    m = sum(vals) / n
    by = collections.defaultdict(float)
    for v, d in zip(vals, days):
        by[d] += v - m
    se = math.sqrt(sum(x * x for x in by.values())) / n
    return round(m / se, 2) if se > 0 else None


def main():
    t0 = time.time()
    syms = symbols()
    btc = klines("BTCUSDT", DAYS + 8)
    regimes = BA.regime_series(btc)
    data = {}
    for s in syms:
        try:
            k = klines(s, DAYS)
            if len(k) > 24 * 60:
                data[s] = k
        except Exception as e:
            print("atla", s, e)
    print(f"{len(data)} çift, {DAYS} gün")
    t_end = min(k[-1][0] for k in data.values())
    first_test = t_end - (DAYS - 90) * 86400000
    res = collections.defaultdict(lambda: {"v": [], "d": [], "o": collections.Counter()})
    calib = collections.defaultdict(lambda: [0, 0])
    w = first_test
    while w + 15 * 86400000 <= t_end:
        until = w - 24 * 3600 * 1000
        recs = {s: BA.build_symbol(s, k, regimes, until_ms=until) for s, k in data.items()}
        recs = {s: r for s, r in recs.items() if r}
        types = BA.merge_types(recs)
        fcache = {}
        for s, k in data.items():
            rec = recs.get(s)
            if not rec:
                continue
            for i, b in enumerate(k):
                if b[0] < w or b[0] >= w + 15 * 86400000 or (i % BA.SAMPLE_EVERY):
                    continue
                rg = regimes.get(int(b[0]))
                a = BA.adr_at(k, i)
                if not rg or not a:
                    continue
                lv = BA.range_levels(a)
                o = BA.first_touch(k, i, lv["tp_pct"], lv["sl_pct"])
                if o is None:
                    continue
                key = (s, rg)
                if key not in fcache:
                    fcache[key] = BA.possibility(rec, (types.get(rec["archetype"]) or {}).get(rg), rg)
                f = fcache[key]
                if not f:
                    continue
                e = b[4]
                net = (lv["tp_pct"] if o == "TP" else (-lv["sl_pct"] if o == "SL" else (k[i + BA.H_OUTCOME][4] / e - 1) * 100.0)) - BA.COST
                grp = ("ÇÖKTÜ" if f["veto"] else "GEÇTİ")
                for g in (f"{grp}|{rg}", f"{grp}|TÜMÜ"):
                    res[g]["v"].append(net)
                    res[g]["d"].append(int(b[0] // 86400000))
                    res[g]["o"][o] += 1
                bucket = min(9, int(f["p_tp_first"] * 10))
                if o in ("TP", "SL"):
                    calib[bucket][0] += 1 if o == "TP" else 0
                    calib[bucket][1] += 1
        w += 15 * 86400000
    print("\n[VETO] grup | n | ort.net % | t(gün) | TP/SL/TO oranı")
    for g in sorted(res):
        v = res[g]["v"]
        oc = res[g]["o"]
        n = len(v)
        print(f"  {g:<16} n={n:>6}  net %{sum(v) / n:+.3f}  t {tstat(v, res[g]['d'])}  TP {oc['TP'] / n:.2f} SL {oc['SL'] / n:.2f} TO {oc['TO'] / n:.2f}")
    print("\n[KALİBRASYON] posterior P(TP önce) dilimi -> gerçekleşen (yalnız TP/SL sonuçlananlar)")
    for bkt in sorted(calib):
        a, n = calib[bkt]
        print(f"  %{bkt * 10}-{bkt * 10 + 10}: n={n:>6}  gerçekleşen %{a / n * 100:.1f}" if n else "")
    print(f"\nsüre {time.time() - t0:.0f} sn")


if __name__ == "__main__":
    main()
