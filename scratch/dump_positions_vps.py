import json
import sys
sys.path.insert(0, '.')
from services.market_feed.live_stream import live_trade_manager

positions = []
for p in live_trade_manager.positions.values():
    positions.append({
        "id": p.id,
        "symbol": p.symbol,
        "entry_price": p.entry_price,
        "current_price": p.current_price,
        "stop_loss_price": p.stop_loss_price,
        "target_profit_price": p.target_profit_price,
        "status": p.status,
        "opened_at": p.opened_at,
        "unrealized_pnl": p.unrealized_pnl,
        "unrealized_pnl_pct": p.unrealized_pnl_pct
    })
print("COUNT:", len(positions))
print(json.dumps(positions, indent=2))
