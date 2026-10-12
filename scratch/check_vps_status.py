import json
import urllib.request

try:
    req = urllib.request.urlopen("http://127.0.0.1:8000/api/market/live-matrix", timeout=10)
    data = json.loads(req.read().decode('utf-8'))
    matrix = data.get("matrix", [])
    
    symbols_to_check = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "METISUSDT", "SUIUSDT", "TRXUSDT", "CYBERUSDT"]
    for sym in symbols_to_check:
        items = [d for d in matrix if d.get("symbol") == sym]
        if items:
            it = items[0]
            print(f"--- {sym} ---")
            print(f"Price: {it.get('price')} | High: {it.get('high')} | Low: {it.get('low')} | Chg: {it.get('change_pct')}%")
            print(f"ATR: {it.get('atr')} | ATR%: {it.get('atr_pct')}% | Runway%: {it.get('runway_pct')}%")
            print(f"Score: {it.get('confidence_score')}% | Gate: {it.get('decision_gate')} | Badge: {it.get('badge')}")
            print(f"Reason: {it.get('reason')}")
except Exception as e:
    import traceback
    traceback.print_exc()
