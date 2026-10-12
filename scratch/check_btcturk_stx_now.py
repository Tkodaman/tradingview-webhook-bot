import urllib.request
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

url_btcturk = "https://api.btcturk.com/api/v2/ticker"
req = urllib.request.Request(url_btcturk, headers={"User-Agent": "Mozilla/5.0"})
try:
    with urllib.request.urlopen(req, timeout=5) as resp:
        b_data = json.loads(resp.read().decode("utf-8"))
        for item in b_data.get("data", []):
            if item.get("pair") in ["STXTRY", "STXUSDT"]:
                print(f"BtcTurk {item['pair']}: Last {item['last']} | High {item['high']} | Chg %{item['dailyPercent']}")
except Exception as e:
    print("Error:", e)
