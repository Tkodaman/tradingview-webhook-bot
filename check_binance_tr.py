import requests
import json

s = requests.Session()
s.headers.update({'User-Agent': 'Mozilla/5.0'})

# 1. Depth (Tahta derinliği)
r = s.get('https://www.binance.tr/open/v1/market/depth?symbol=NEAR_TRY&limit=5', timeout=5)
print('DEPTH NEAR_TRY:', r.status_code, r.text)

# 2. 24hr ticker
r2 = s.get('https://www.binance.tr/open/v1/market/ticker/24hr?symbol=NEAR_TRY', timeout=5)
print('TICKER 24HR NEAR_TRY:', r2.status_code, r2.text)

# 3. Last trade
r3 = s.get('https://www.binance.tr/open/v1/market/trades?symbol=NEAR_TRY&limit=5', timeout=5)
print('PUBLIC TRADES NEAR_TRY:', r3.status_code, r3.text)
