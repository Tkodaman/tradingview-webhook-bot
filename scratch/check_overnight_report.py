import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import json
import sqlite3
from datetime import datetime

print("================================================================================")
print("🌙 GECE RAPORU VE İŞLEM DETAYLARI")
print("================================================================================")

# 1. Experience Memory Engine
try:
    from services.engine.experience_memory_engine import experience_memory_engine
    trades = experience_memory_engine.trade_history
    print(f"Toplam Hafıza Kaydı: {len(trades)} işlem")
    print("\n--- SON 15 İŞLEM KAYDI (Hafıza) ---")
    for t in trades[-15:]:
        d = t if isinstance(t, dict) else t.__dict__
        ts = str(d.get("timestamp", ""))[:19]
        sym = str(d.get("symbol", ""))
        pnl = float(d.get("pnl_amount", 0) or 0)
        pnl_pct = float(d.get("pnl_pct", 0) or 0)
        win = d.get("is_win", False)
        reason = str(d.get("exit_reason", d.get("lesson_learned", "")))
        entry = float(d.get("entry_price", 0) or 0)
        exit_p = float(d.get("exit_price", 0) or 0)
        win_str = "KAZANÇ (+)" if win else "ZARAR (-)"
        print(f"[{ts}] {sym:<10} | Giriş: {entry:<8.4f} | Çıkış: {exit_p:<8.4f} | PnL: %{pnl_pct:<6.2f} (${pnl:<6.2f}) | {win_str} | Neden: {reason}")
except Exception as e:
    print(f"Memory check error: {e}")

# 2. Live Stream Positions & History
try:
    from services.market_feed.live_stream import live_trade_manager
    print("\n--- CANLI AKIŞ POZİSYONLARI ---")
    positions = getattr(live_trade_manager, "positions", {})
    print(f"Aktif Canlı Pozisyon Sayısı: {len(positions)}")
    for sym, pos in positions.items():
        print(f"Symbol: {sym} | Entry: {getattr(pos, 'entry_price', 0)} | Curr: {getattr(pos, 'current_price', 0)} | Status: {getattr(pos, 'status', '')}")

    shadow_pos = getattr(live_trade_manager, "shadow_positions", {})
    print(f"\nAktif Gölge Pozisyon Sayısı: {len(shadow_pos)}")
    for sym, pos in shadow_pos.items():
        print(f"Gölge: {sym} | Entry: {getattr(pos, 'entry_price', 0)} | Curr: {getattr(pos, 'current_price', 0)}")
except Exception as e:
    print(f"Live trade check error: {e}")

# 3. Database Check
db_path = "data/bot_database.db"
if os.path.exists(db_path):
    try:
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [r[0] for r in c.fetchall()]
        print(f"\n--- VERİTABANI TABLOLARI: {tables} ---")
        if "positions" in tables:
            c.execute("SELECT * FROM positions ORDER BY id DESC LIMIT 10")
            rows = c.fetchall()
            print(f"Positions tablosunda son {len(rows)} satır var.")
        if "trades" in tables:
            c.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 10")
            rows = c.fetchall()
            print(f"Trades tablosunda son {len(rows)} satır var.")
        conn.close()
    except Exception as e:
        print(f"DB error: {e}")
