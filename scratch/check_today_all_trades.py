import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from services.engine.experience_memory_engine import experience_memory_engine

print("=== 2026-10-12 BUGÜNKÜ TÜM İŞLEMLER ===")
today_trades = [t for t in experience_memory_engine.trade_history if str(getattr(t, "timestamp", "")).startswith("2026-10-12")]
print(f"Toplam Bugün Kapanan İşlem: {len(today_trades)}")

symbols_seen = {}
for t in today_trades:
    d = t if isinstance(t, dict) else t.__dict__
    sym = d.get("symbol", "")
    pnl = float(d.get("pnl_amount", 0) or 0)
    win = d.get("is_win", False)
    if sym not in symbols_seen:
        symbols_seen[sym] = {"count": 0, "pnl": 0.0, "wins": 0, "losses": 0, "last_exit": d.get("exit_reason", "")}
    symbols_seen[sym]["count"] += 1
    symbols_seen[sym]["pnl"] += pnl
    if win: symbols_seen[sym]["wins"] += 1
    else: symbols_seen[sym]["losses"] += 1

for sym, stat in symbols_seen.items():
    print(f"Symbol: {sym:<12} | Toplam İşlem: {stat['count']:<2} | Win: {stat['wins']} Loss: {stat['losses']} | Net PnL: ${stat['pnl']:<6.2f} | Son Çıkış: {stat['last_exit']}")

print("\n--- TEKİL İŞLEMLER (Kronolojik) ---")
for t in today_trades:
    d = t if isinstance(t, dict) else t.__dict__
    ts = str(d.get("timestamp", ""))[:19]
    sym = str(d.get("symbol", ""))
    pnl = float(d.get("pnl_amount", 0) or 0)
    pnl_pct = float(d.get("pnl_pct", 0) or 0)
    win = d.get("is_win", False)
    reason = str(d.get("exit_reason", d.get("lesson_learned", "")))
    entry = float(d.get("entry_price", 0) or 0)
    exit_p = float(d.get("exit_price", 0) or 0)
    print(f"{ts} | {sym:<10} | Giriş: {entry:<8.4f} | Çıkış: {exit_p:<8.4f} | PnL: %{pnl_pct:<6.2f} (${pnl:<6.2f}) | {'WIN' if win else 'LOSS'} | {reason}")
