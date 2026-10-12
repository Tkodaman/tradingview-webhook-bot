import subprocess
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

# Script to query full active shadow details and check databases/files on VPS
remote_code = """
import json
import os
import sqlite3
from pathlib import Path
from services.market_feed.live_stream import live_trade_manager

# 1. Active shadow stats
active = []
for sym, pos in live_trade_manager.shadow_positions.items():
    active.append({
        'symbol': pos.symbol,
        'entry_price': pos.entry_price,
        'current_price': pos.current_price,
        'pnl_pct': pos.unrealized_pnl_pct,
        'take_profit': pos.take_profit_price,
        'stop_loss': pos.stop_loss_price,
        'status': pos.status,
        'strategy': pos.strategy,
        'duration_min': round((__import__('time').time() - pos.entry_timestamp)/60, 1)
    })

# Sort active by pnl_pct descending
active.sort(key=lambda x: x['pnl_pct'], reverse=True)

# 2. Check SQLite trade_journal or database files
db_files = [f for f in os.listdir('.') if f.endswith('.db') or f.endswith('.json')]

# 3. Check trade_journal if table exists
journal_trades = []
if os.path.exists('trade_journal.db'):
    try:
        conn = sqlite3.connect('trade_journal.db')
        c = conn.cursor()
        c.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = c.fetchall()
        for t in tables:
            c.execute(f"SELECT COUNT(*) FROM {t[0]}")
            cnt = c.fetchone()[0]
            journal_trades.append({'table': t[0], 'count': cnt})
        conn.close()
    except Exception as e:
        journal_trades.append({'error': str(e)})

print(json.dumps({
    'total_active': len(active),
    'top_gainers': active[:8],
    'top_losers': active[-8:],
    'avg_pnl': round(sum(x['pnl_pct'] for x in active)/len(active), 2) if active else 0,
    'positive_count': len([x for x in active if x['pnl_pct'] > 0]),
    'negative_count': len([x for x in active if x['pnl_pct'] < 0]),
    'neutral_count': len([x for x in active if x['pnl_pct'] == 0]),
    'journal_db_info': journal_trades,
    'workspace_db_files': [f for f in db_files if 'trade' in f or 'memory' in f or 'shadow' in f or 'darwin' in f]
}, indent=2, ensure_ascii=False))
"""

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    f"--command=python3 -c \"{remote_code}\""
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
print(res.stdout)
if res.stderr:
    print("STDERR:", res.stderr)
