import urllib.request, json

try:
    res = json.loads(urllib.request.urlopen("http://127.0.0.1:8000/api/market/live-feed").read())
    symbols = list(res.keys())
    print(f"Total symbols in feed: {len(symbols)}")
    print(f"First 25 symbols: {symbols[:25]}")
    for s in symbols:
        if "W" in s.upper() or "NEO" in s.upper() or "WAL" in s.upper():
            print(f"Match: {s} -> {res[s]}")
except Exception as e:
    print(f"Error: {e}")
