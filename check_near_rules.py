import requests
import json

s = requests.Session()
s.headers.update({'User-Agent': 'Mozilla/5.0'})

# Get symbol info for NEAR_TRY
r = s.get('https://www.binance.tr/open/v1/common/symbols', timeout=10)
print('SYMBOLS STATUS:', r.status_code)
if r.status_code == 200:
    data = r.json()
    symbols = data.get('data', {}).get('list', [])
    for sym in symbols:
        if 'NEAR' in sym.get('symbol', ''):
            print(json.dumps(sym, indent=2))
