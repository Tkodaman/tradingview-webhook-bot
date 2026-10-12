import time
import sys
sys.path.insert(0, '.')

from services.data_ingestion.tradingview_live_client import tradingview_live_client

# Temporarily mock the slow REST branch by setting a dummy wss_data or bypass
print("Testing fetch speed...")
t0 = time.time()
res = tradingview_live_client.fetch_live_market_data()
t1 = time.time()
print(f"Total symbols: {len(res)}, Elapsed time: {t1 - t0:.2f}s")
