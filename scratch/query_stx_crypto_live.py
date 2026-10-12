import urllib.request
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

# 1. Binance Ticker 24hr for STXUSDT
url_binance = "https://api.binance.com/api/v3/ticker/24hr?symbol=STXUSDT"
req = urllib.request.Request(url_binance, headers={"User-Agent": "Mozilla/5.0"})

stx_binance = {}
try:
    with urllib.request.urlopen(req, timeout=5) as resp:
        stx_binance = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("Binance error:", e)

# 2. Binance Klines (1h and 4h) for STXUSDT to get EMA, ATR, Support/Resistance
url_klines_1h = "https://api.binance.com/api/v3/klines?symbol=STXUSDT&interval=1h&limit=50"
req_k = urllib.request.Request(url_klines_1h, headers={"User-Agent": "Mozilla/5.0"})
klines_1h = []
try:
    with urllib.request.urlopen(req_k, timeout=5) as resp:
        klines_1h = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("Klines error:", e)

# 3. BtcTurk Ticker for STX (if available, e.g. STXTRY or STXUSDT)
url_btcturk = "https://api.btcturk.com/api/v2/ticker"
req_b = urllib.request.Request(url_btcturk, headers={"User-Agent": "Mozilla/5.0"})
btcturk_stx = []
try:
    with urllib.request.urlopen(req_b, timeout=5) as resp:
        b_data = json.loads(resp.read().decode("utf-8"))
        for item in b_data.get("data", []):
            if "STX" in item.get("pair", ""):
                btcturk_stx.append(item)
except Exception as e:
    print("BtcTurk error:", e)

print("=== BINANCE STXUSDT 24HR ===")
print(json.dumps(stx_binance, indent=2))

print("\n=== BTCTURK STX TICKERS ===")
print(json.dumps(btcturk_stx, indent=2))

if klines_1h:
    closes = [float(k[4]) for k in klines_1h]
    highs = [float(k[2]) for k in klines_1h]
    lows = [float(k[3]) for k in klines_1h]
    last_close = closes[-1]
    last_high = highs[-1]
    last_low = lows[-1]
    
    # 24h high/low from klines
    recent_high_24h = max(highs[-24:])
    recent_low_24h = min(lows[-24:])
    
    print("\n=== TECHNICAL LEVELS (1H KLINES) ===")
    print(f"Current Price: {last_close}")
    print(f"24h Range: Low {recent_low_24h} - High {recent_high_24h}")
    print(f"Last 5 Closes: {closes[-5:]}")
