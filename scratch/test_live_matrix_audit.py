import asyncio
import json
import sys
import os
sys.path.insert(0, os.path.abspath("."))
from routers.market_router import get_live_buy_sell_wait_matrix

async def run_audit():
    res = await get_live_buy_sell_wait_matrix()
    grouped = res.get("grouped", {})
    crypto_list = grouped.get("CRYPTO", [])
    
    print(f"=== TOP 12 CRYPTO CANDIDATES (Total: {len(crypto_list)}) ===")
    output_rows = []
    for idx, item in enumerate(crypto_list[:12], 1):
        output_rows.append({
            "rank": idx,
            "symbol": item.get("symbol"),
            "tier": item.get("tier"),
            "confidence_score": item.get("confidence_score"),
            "badge": item.get("badge"),
            "change_pct": item.get("change_pct"),
            "volume_ratio": item.get("volume_ratio"),
            "cmf": item.get("cmf"),
            "xray_ratio": item.get("xray_ratio"),
            "reason": item.get("reason"),
            "momentum_phase": item.get("momentum_phase")
        })
    with open("scratch/live_matrix_audit_result.json", "w", encoding="utf-8") as f:
        json.dump(output_rows, f, indent=2, ensure_ascii=False)
    print("SUCCESS: Wrote top 12 audit rows to scratch/live_matrix_audit_result.json")

if __name__ == "__main__":
    asyncio.run(run_audit())
