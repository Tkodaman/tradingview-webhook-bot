import time
import sys
import concurrent.futures
sys.path.insert(0, '.')
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.data_ingestion.asset_universe_manager import asset_universe_manager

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

active_tickers = asset_universe_manager.get_active_tickers()

t0 = time.time()
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
    fut_us = executor.submit(tradingview_live_client.http_client.post, "https://scanner.tradingview.com/america/scan", json={"symbols": {"tickers": active_tickers["NASDAQ"]}, "columns": columns_us}, headers=headers)
    fut_tr = executor.submit(tradingview_live_client.http_client.post, "https://scanner.tradingview.com/turkey/scan", json={"symbols": {"tickers": active_tickers["BIST"]}, "columns": columns_mtf}, headers=headers)
    fut_crypto = executor.submit(tradingview_live_client.http_client.post, "https://scanner.tradingview.com/crypto/scan", json={"symbols": {"tickers": active_tickers["CRYPTO"]}, "columns": columns_mtf}, headers=headers)

    res_us = fut_us.result()
    res_tr = fut_tr.result()
    res_crypto = fut_crypto.result()
t1 = time.time()
print(f"Parallel fetch took: {t1 - t0:.2f}s (Statuses: US={res_us.status_code}, TR={res_tr.status_code}, CRYPTO={res_crypto.status_code})")
