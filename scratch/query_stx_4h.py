import urllib.request
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

# Binance 4h klines for STXUSDT (last 30 bars)
url = "https://api.binance.com/api/v3/klines?symbol=STXUSDT&interval=4h&limit=30"
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
try:
    with urllib.request.urlopen(req, timeout=5) as resp:
        klines = json.loads(resp.read().decode("utf-8"))
        print("=== 4H SWING HIGHS & RESISTANCE (LAST 30 BARS) ===")
        highs = [float(k[2]) for k in klines]
        closes = [float(k[4]) for k in klines]
        sorted_highs = sorted(set(highs), reverse=True)
        print("Top 5 Swing Highs:", sorted_highs[:5])
        print("Current 4H Bar Open/Close:", klines[-1][1], klines[-1][4])
except Exception as e:
    print("Error:", e)
