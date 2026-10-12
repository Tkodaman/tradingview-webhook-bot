import urllib.request
import json
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

# 1. BtcTurk STX Tickers
url_btcturk = "https://api.btcturk.com/api/v2/ticker"
req_b = urllib.request.Request(url_btcturk, headers={"User-Agent": "Mozilla/5.0"})
btcturk_stx = {}
try:
    with urllib.request.urlopen(req_b, timeout=5) as resp:
        b_data = json.loads(resp.read().decode("utf-8"))
        for item in b_data.get("data", []):
            if item.get("pair") in ["STXTRY", "STXUSDT"]:
                btcturk_stx[item["pair"]] = item
except Exception as e:
    print("BtcTurk error:", e)

# 2. Binance 5m klines (last 15 bars)
url_5m = "https://api.binance.com/api/v3/klines?symbol=STXUSDT&interval=5m&limit=15"
req_5m = urllib.request.Request(url_5m, headers={"User-Agent": "Mozilla/5.0"})
klines_5m = []
try:
    with urllib.request.urlopen(req_5m, timeout=5) as resp:
        klines_5m = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("Binance 5m error:", e)

# 3. Binance 1m klines (last 10 bars)
url_1m = "https://api.binance.com/api/v3/klines?symbol=STXUSDT&interval=1m&limit=10"
req_1m = urllib.request.Request(url_1m, headers={"User-Agent": "Mozilla/5.0"})
klines_1m = []
try:
    with urllib.request.urlopen(req_1m, timeout=5) as resp:
        klines_1m = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("Binance 1m error:", e)

# 4. Binance Depth (Orderbook snapshot)
url_depth = "https://api.binance.com/api/v3/depth?symbol=STXUSDT&limit=10"
req_d = urllib.request.Request(url_depth, headers={"User-Agent": "Mozilla/5.0"})
depth = {}
try:
    with urllib.request.urlopen(req_d, timeout=5) as resp:
        depth = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("Binance depth error:", e)

print("=== BTCTURK STX SNAPSHOT ===")
print(json.dumps(btcturk_stx, indent=2))

if klines_5m:
    print("\n=== BINANCE 5-MIN CANDLES (LAST 6) ===")
    for k in klines_5m[-6:]:
        # [open_time, open, high, low, close, volume, ...]
        t_str = time.strftime("%H:%M", time.gmtime(k[0]/1000))
        o, h, l, c, v = float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])
        direction = "🟢" if c >= o else "🔴"
        chg = ((c - o) / o) * 100
        print(f"{t_str} UTC | {direction} O:{o:.4f} H:{h:.4f} L:{l:.4f} C:{c:.4f} | Chg:%{chg:+.2f} | Vol:{v:,.0f}")

if klines_1m:
    print("\n=== BINANCE 1-MIN CANDLES (LAST 5) ===")
    for k in klines_1m[-5:]:
        t_str = time.strftime("%H:%M:%S", time.gmtime(k[0]/1000))
        o, h, l, c, v = float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])
        direction = "🟢" if c >= o else "🔴"
        chg = ((c - o) / o) * 100
        print(f"{t_str} UTC | {direction} O:{o:.4f} H:{h:.4f} L:{l:.4f} C:{c:.4f} | Chg:%{chg:+.2f} | Vol:{v:,.0f}")

if depth:
    bids = depth.get("bids", [])
    asks = depth.get("asks", [])
    total_bid_vol = sum(float(b[1]) for b in bids)
    total_ask_vol = sum(float(a[1]) for a in asks)
    ratio = total_bid_vol / total_ask_vol if total_ask_vol > 0 else 1.0
    print(f"\n=== ORDERBOOK PRESSURE (TOP 10 LEVELS) ===")
    print(f"Total Bids Vol: {total_bid_vol:,.0f} | Total Asks Vol: {total_ask_vol:,.0f}")
    print(f"Bid/Ask Pressure Ratio: {ratio:.2f} ({'Alıcı Baskısı Güçlü' if ratio > 1 else 'Satıcı Baskısı Var'})")
    if bids: print(f"Best Bid: {bids[0][0]}")
    if asks: print(f"Best Ask: {asks[0][0]}")
