"""
MTF ARAŞTIRMA — gerçek geçmiş veri indirici (Binance herkese açık mum verisi; taker alış hacmi dahil = XR'nin tarihsel karşılığı)
================================================================================================================================
Çalıştır: python tools/mtf_fetch.py [çıktı.pkl]
İndirilen: en likit N USDT çifti (stabil/meme/kaldıraçlı hariç) için 5m (14 gün), 15m (30 gün), 1h (41 gün), 4h (166 gün), 1d (400 gün).
Kline alanları: [open_time, open, high, low, close, volume, close_time, quote_vol, trades, taker_buy_base, taker_buy_quote, ignore].
Bu betik yalnız VERİ çeker; analiz tools/mtf_research.py içindedir. Uydurma/sentetik veri yoktur.
"""
import os
import pickle
import sys
import time

import requests

BASE = "https://data-api.binance.vision/api/v3"
STABLE = ("USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "USD1", "RLUSD", "XUSD", "EUR", "TRY", "AEUR")
JUNK = ("UP", "DOWN", "BULL", "BEAR")
MEME = ("DOGE", "SHIB", "PEPE", "WIF", "BONK", "FLOKI", "MEME", "BOME", "TURBO", "NEIRO", "TRUMP", "PNUT", "GOAT")
SPEC = {"5m": (14 * 288, 300), "15m": (30 * 96, 900), "1h": (1000, 3600), "4h": (1000, 14400), "1d": (400, 86400)}


def universe(n=80):
    r = requests.get(f"{BASE}/ticker/24hr", timeout=20).json()
    rows = []
    for t in r:
        s = t["symbol"]
        if not s.endswith("USDT"):
            continue
        b = s[:-4]
        if any(b.startswith(x) or b == x for x in STABLE) or any(b.endswith(x) for x in JUNK) or b in MEME:
            continue
        rows.append((float(t["quoteVolume"]), s))
    rows.sort(reverse=True)
    return [s for _, s in rows[:n]]


def klines(symbol, interval, total):
    out, end = [], None
    while len(out) < total:
        lim = min(1000, total - len(out))
        params = {"symbol": symbol, "interval": interval, "limit": lim}
        if end:
            params["endTime"] = end
        for attempt in range(4):
            try:
                r = requests.get(f"{BASE}/klines", params=params, timeout=20)
                if r.status_code == 429:
                    time.sleep(5 * (attempt + 1))
                    continue
                r.raise_for_status()
                chunk = r.json()
                break
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        else:
            break
        if not chunk:
            break
        out = chunk + out
        end = chunk[0][0] - 1
        time.sleep(0.05)
        if len(chunk) < lim:
            break
    return out


def main(path, workers=6, n=80):
    from concurrent.futures import ThreadPoolExecutor
    syms = universe(n)
    print(f"evren: {len(syms)} sembol: {syms[:8]}...", flush=True)
    data = {"symbols": syms, "fetched_at": time.time(), "klines": {}}

    def one(s):
        return s, {iv: klines(s, iv, n) for iv, (n, _) in SPEC.items()}

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for s, kl in ex.map(one, syms):
            data["klines"][s] = kl
            done += 1
            print(f"  {done}/{len(syms)} {s}: " + ", ".join(f"{iv}={len(v)}" for iv, v in kl.items()), flush=True)
    with open(path, "wb") as fh:
        pickle.dump(data, fh)
    print("kaydedildi:", path)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.environ.get("TEMP", "."), "mtf_klines.pkl"))
