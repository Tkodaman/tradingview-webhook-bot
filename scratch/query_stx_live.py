import sys
import os
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.stdout.reconfigure(encoding='utf-8')

from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.engine.whale_wick_detector import whale_wick_detector
from services.engine.autonomous_council import autonomous_council

# 1. Fetch live market data
live_data = tradingview_live_client.fetch_live_market_data()

# Look for STX / STXUSDT
stx_data = None
for k, v in live_data.items():
    if "STX" in k.upper():
        stx_data = v
        stx_data["key"] = k
        break

# Also calculate whale wick stats
wick_stats = whale_wick_detector.analyze_universe_wicks(live_data)
stx_wick = None
for item in wick_stats.get("all_assets", []):
    if "STX" in item.get("symbol", "").upper():
        stx_wick = item
        break

# Council verdict
council_res = autonomous_council.convene_regime_council(live_data, wick_stats)

print("=== STX LIVE DATA ===")
print(json.dumps(stx_data, indent=2, ensure_ascii=False))

print("\n=== STX WHALE WICK DATA ===")
print(json.dumps(stx_wick, indent=2, ensure_ascii=False))

print("\n=== COUNCIL VERDICT ===")
print(json.dumps(council_res["consensus"], indent=2, ensure_ascii=False))
