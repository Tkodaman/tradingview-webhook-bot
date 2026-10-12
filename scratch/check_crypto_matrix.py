import asyncio
import json
from routers.market_router import get_live_buy_sell_wait_matrix

async def main():
    res = await get_live_buy_sell_wait_matrix()
    cryptos = res.get("CRYPTO", [])
    print(f"Total cryptos returned: {len(cryptos)}")
    for i, x in enumerate(cryptos[:20]):
        sym = x.get("symbol", "")
        conf = x.get("confidence_score", 0.0)
        chg = x.get("change_pct", 0.0)
        rsi = x.get("rsi", 0.0)
        vol = x.get("volume_ratio", 0.0)
        badge = x.get("badge", "")
        reason = x.get("reason", "")
        breakdown = x.get("score_breakdown", {})
        print(f"#{i+1:02d} {sym:10} | Conf: {conf:5.1f} | Chg: {chg:+6.2f}% | RSI: {rsi:4.1f} | Vol: {vol:4.2f}x | Badge: {badge} | Reason: {reason[:45]}")
        if i < 5:
            print(f"    Breakdown: {breakdown}")

if __name__ == "__main__":
    asyncio.run(main())
