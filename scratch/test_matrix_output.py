import sys
sys.path.insert(0, '.')
import asyncio
from routers.market_router import get_live_buy_sell_wait_matrix

async def main():
    res = await get_live_buy_sell_wait_matrix()
    crypto = res.get('grouped', {}).get('CRYPTO', [])
    with open("scratch/matrix_results.txt", "w", encoding="utf-8") as f:
        f.write("=== LIVE CRYPTO TOP 10 RANKING ===\n")
        for i, c in enumerate(crypto[:15]):
            sym = c.get('symbol')
            conf = c.get('confidence_score')
            chg = c.get('change_pct')
            phase = c.get('momentum_phase')
            reason = (c.get('reason') or '')[:70]
            f.write(f"#{i+1:2d} | {sym:12s} | Conf: %{conf:4.1f} | Chg: %{chg:+5.2f} | Phase: {phase} | {reason}\n")
    print("SAVED TO scratch/matrix_results.txt SUCCESSFULLY")

if __name__ == "__main__":
    asyncio.run(main())
