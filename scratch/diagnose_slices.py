import sys
sys.path.insert(0, '.')
sys.stdout.reconfigure(encoding='utf-8')
import asyncio
from routers.market_router import get_live_buy_sell_wait_matrix

async def test():
    res = await get_live_buy_sell_wait_matrix()
    grouped = res.get('grouped', {})
    lines = []
    for mkt in ['BIST', 'NASDAQ', 'CRYPTO']:
        lines.append(f"\n=================== {mkt} TOP 3 BREAKDOWN ===================")
        items = grouped.get(mkt, [])[:3]
        for it in items:
            sym = it.get('symbol')
            conf = it.get('confidence_score')
            bd = it.get('score_breakdown', {})
            reason = it.get('reason')
            phase = it.get('momentum_phase')
            badge = it.get('badge')
            lines.append(f"{sym} | Total Conf: %{conf} | Phase: {phase} | Badge: {badge}")
            lines.append(f"  Breakdown: RSI: {bd.get('rsi_momentum')} | Vol: {bd.get('volume_cmf')} | Tech: {bd.get('technical')} | Chg: {bd.get('price_change')} | ML: {bd.get('ml_history')} | Qual: {bd.get('data_quality')}")
            lines.append(f"  Reason: {reason}")
            lines.append(f"  Indicators: rsi={it.get('rsi')}, vol_ratio={it.get('volume_ratio')}, xray={it.get('xray_ratio')}, cmf={it.get('cmf')}, adx={it.get('adx')}, stoch_k={it.get('stoch_k')}, chg={it.get('change_pct')}")
    with open('scratch/slices_output.txt', 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print("SAVED TO scratch/slices_output.txt")

if __name__ == '__main__':
    asyncio.run(test())
