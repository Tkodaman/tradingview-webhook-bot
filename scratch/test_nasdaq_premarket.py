import os
import requests
import json
from dotenv import load_dotenv

load_dotenv()

# Test 1: TradingView Scanner America Scan
symbols = ["NASDAQ:NVDA", "NASDAQ:TSLA", "NASDAQ:AAPL", "NASDAQ:AMD"]
columns = [
    "name", "close", "change", "volume",
    "premarket_close", "premarket_change", "premarket_volume", "premarket_gap",
    "postmarket_close", "postmarket_change", "postmarket_volume"
]

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json"
}

print("=== 1. TRADINGVIEW PREMARKET SCAN ===")
try:
    resp = requests.post(
        "https://scanner.tradingview.com/america/scan",
        json={"symbols": {"tickers": symbols}, "columns": columns},
        headers=headers,
        timeout=10
    )
    if resp.status_code == 200:
        data = resp.json().get("data", [])
        for item in data:
            s = item.get("s")
            d = item.get("d")
            print(f"Ticker: {s}")
            print(f"  Regular: close={d[1]}, change={d[2]}%, volume={d[3]}")
            print(f"  Pre-Market: price={d[4]}, change={d[5]}%, volume={d[6]}, gap={d[7]}")
            print(f"  Post-Market: price={d[8]}, change={d[9]}%, volume={d[10]}")
    else:
        print(f"TV Error: {resp.status_code} - {resp.text}")
except Exception as e:
    print(f"TV Exception: {e}")

# Test 2: Alpaca Snapshots API
print("\n=== 2. ALPACA DATA V2 SNAPSHOTS ===")
api_key = os.getenv("ALPACA_API_KEY", "") or os.getenv("APCA_API_KEY_ID", "")
secret_key = os.getenv("ALPACA_SECRET_KEY", "") or os.getenv("APCA_API_SECRET_KEY", "")

if api_key and secret_key:
    alpaca_headers = {
        "APCA-API-KEY-ID": api_key,
        "APCA-API-SECRET-KEY": secret_key,
        "Accept": "application/json"
    }
    try:
        url = "https://data.alpaca.markets/v2/stocks/snapshots?symbols=NVDA,TSLA,AAPL,AMD&feed=iex"
        a_resp = requests.get(url, headers=alpaca_headers, timeout=10)
        print(f"Alpaca Status: {a_resp.status_code}")
        if a_resp.status_code == 200:
            a_data = a_resp.json()
            for sym, snap in a_data.items():
                print(f"Alpaca {sym}:")
                lt = snap.get("latestTrade", {})
                lq = snap.get("latestQuote", {})
                db = snap.get("dailyBar", {})
                mb = snap.get("minuteBar", {})
                pb = snap.get("prevDailyBar", {})
                print(f"  latestTrade: price={lt.get('p')}, size={lt.get('s')}, time={lt.get('t')}")
                print(f"  latestQuote: bid={lq.get('bp')}x{lq.get('bs')}, ask={lq.get('ap')}x{lq.get('as')}")
                print(f"  dailyBar: volume={db.get('v')}, open={db.get('o')}, high={db.get('h')}, low={db.get('l')}, close={db.get('c')}")
                print(f"  prevDailyBar: close={pb.get('c')}, volume={pb.get('v')}")
        else:
            print(f"Alpaca Error: {a_resp.text}")
    except Exception as e:
        print(f"Alpaca Exception: {e}")
else:
    print("Alpaca keys missing.")
