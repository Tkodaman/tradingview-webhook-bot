import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.stdout.reconfigure(encoding='utf-8')

from services.engine.shadow_archive_engine import shadow_archive_engine
from services.engine.darwin_evolution_engine import darwin_evolution_engine

# Mock position test
class MockPos:
    symbol = "TESTUSDT"
    market = "CRYPTO"
    side = "BUY"
    entry_price = 1.00
    quantity = 100.0
    highest_price_seen = 1.05
    unrealized_pnl_pct = 5.0
    opened_at = "2026-10-12 19:00 UTC"

print("1. Testing shadow position recording...")
rec = shadow_archive_engine.record_shadow_closed(
    pos=MockPos(),
    exit_price=1.045,
    exit_reason="TP_REALIZATION",
    is_success=True,
    duration_mins=45
)
print(f"Recorded ID: {rec['archive_id']} | PnL: %{rec['pnl_pct']} | Regime: {rec['market_conditions']['regime']}")

print("2. Testing archive analytics...")
analytics = shadow_archive_engine.get_archive_analytics()
print(f"Total archived: {analytics['total_archived_trades']} | Win Rate: %{analytics['overall_win_rate']}")

print("3. Testing Darwin data size with shadow archive...")
size = darwin_evolution_engine.get_data_size_bytes()
print(f"Darwin total data size: {size} bytes")

print("✅ ALL TESTS PASSED!")
