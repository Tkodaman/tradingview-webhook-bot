import time
import sys
sys.path.insert(0, '.')
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.data_ingestion.asset_universe_manager import asset_universe_manager

t0 = time.time()
active_tickers = asset_universe_manager.get_active_tickers()
t1 = time.time()
print(f"1. get_active_tickers: {t1 - t0:.2f}s")

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json"
}
columns_mtf = [
    "name", "close", "change", 
    "high|15", "low|15", "volume", "RSI|15", "MACD.macd|15", "MACD.signal|15", "EMA20|15", "EMA50|15", "EMA200|15", "ATR|15", "VWAP|15", "Stoch.K|15", "ADX|15", "Volatility.D|15", "average_volume_10d_calc", "ChaikinMoneyFlow|15", "open|15", "BB.upper|15", "BB.lower|15", "CCI20|15", "Pivot.M.Classic.S1|15",
    "high|60", "low|60", "volume|60", "RSI|60", "MACD.macd|60", "MACD.signal|60", "EMA20|60", "EMA50|60", "EMA200|60", "ATR|60", "VWAP|60", "Stoch.K|60", "ADX|60", "Volatility.D|60", "average_volume_10d_calc|60", "ChaikinMoneyFlow|60", "open|60", "BB.upper|60", "BB.lower|60", "CCI20|60", "Pivot.M.Classic.S1|60",
    "high|120", "low|120", "volume|120", "RSI|120", "MACD.macd|120", "MACD.signal|120", "EMA20|120", "EMA50|120", "EMA200|120", "ATR|120", "VWAP|120", "Stoch.K|120", "ADX|120", "Volatility.D|120", "average_volume_10d_calc|120", "ChaikinMoneyFlow|120", "open|120", "BB.upper|120", "BB.lower|120", "CCI20|120", "Pivot.M.Classic.S1|120"
]
columns_us = columns_mtf + [
    "premarket_close", "premarket_change", "premarket_volume", 
    "postmarket_close", "postmarket_change", "postmarket_volume"
]

t_us0 = time.time()
res_us = tradingview_live_client.http_client.post(
    "https://scanner.tradingview.com/america/scan",
    json={"symbols": {"tickers": active_tickers["NASDAQ"]}, "columns": columns_us},
    headers=headers
)
t_us1 = time.time()
print(f"2. TV America scan: {t_us1 - t_us0:.2f}s, status: {res_us.status_code}")

t_tr0 = time.time()
res_tr = tradingview_live_client.http_client.post(
    "https://scanner.tradingview.com/turkey/scan",
    json={"symbols": {"tickers": active_tickers["BIST"]}, "columns": columns_mtf},
    headers=headers
)
t_tr1 = time.time()
print(f"3. TV Turkey scan: {t_tr1 - t_tr0:.2f}s, status: {res_tr.status_code}")

t_cr0 = time.time()
res_crypto = tradingview_live_client.http_client.post(
    "https://scanner.tradingview.com/crypto/scan",
    json={"symbols": {"tickers": active_tickers["CRYPTO"]}, "columns": columns_mtf},
    headers=headers
)
t_cr1 = time.time()
print(f"4. TV Crypto scan: {t_cr1 - t_cr0:.2f}s, status: {res_crypto.status_code}")

# Now let's see what happens during the crypto loop in fetch_live_market_data
t_full0 = time.time()
full_res = tradingview_live_client.fetch_live_market_data()
t_full1 = time.time()
print(f"5. fetch_live_market_data total: {t_full1 - t_full0:.2f}s")
