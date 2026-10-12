import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import json
from services.engine.experience_memory_engine import experience_memory_engine

trades = experience_memory_engine.trade_history
print(f"=== GÖLGE ARENA VE HAFIZA BİRİKİM ANALİZİ (Toplam: {len(trades)} İşlem) ===")

wins = [t for t in trades if getattr(t, "is_win", False)]
losses = [t for t in trades if not getattr(t, "is_win", False)]

win_rate = (len(wins) / len(trades) * 100) if trades else 0.0
total_pnl = sum(float(getattr(t, "pnl_amount", 0.0) or 0.0) for t in trades)
win_pnl = sum(float(getattr(t, "pnl_amount", 0.0) or 0.0) for t in wins)
loss_pnl = sum(float(getattr(t, "pnl_amount", 0.0) or 0.0) for t in losses)
avg_win = (win_pnl / len(wins)) if wins else 0.0
avg_loss = (loss_pnl / len(losses)) if losses else 0.0
profit_factor = abs(win_pnl / loss_pnl) if loss_pnl != 0 else 999.0

print(f"🏆 Kazanma Oranı: %{win_rate:.1f} (Kazanılan: {len(wins)}, Kaybedilen: {len(losses)})")
print(f"💰 Toplam Net PnL: ${total_pnl:.2f} | Kâr: +${win_pnl:.2f} | Zarar: -${abs(loss_pnl):.2f}")
print(f"📊 Ortalama Kazanç: +${avg_win:.2f} | Ortalama Kayıp: -${abs(avg_loss):.2f}")
print(f"⚖️ Profit Factor (Kâr Faktörü): {profit_factor:.2f}")

# Varlık bazında döküm
asset_stats = {}
for t in trades:
    sym = getattr(t, "symbol", "")
    pnl = float(getattr(t, "pnl_amount", 0.0) or 0.0)
    is_win = getattr(t, "is_win", False)
    if sym not in asset_stats:
        asset_stats[sym] = {"wins": 0, "losses": 0, "pnl": 0.0, "trades": 0}
    asset_stats[sym]["trades"] += 1
    asset_stats[sym]["pnl"] += pnl
    if is_win: asset_stats[sym]["wins"] += 1
    else: asset_stats[sym]["losses"] += 1

print("\n--- EN ÇOK KAZANDIRAN ŞAMPİYONLAR ---")
sorted_winners = sorted(asset_stats.items(), key=lambda x: x[1]["pnl"], reverse=True)
for sym, st in sorted_winners[:8]:
    wr = (st["wins"] / st["trades"] * 100) if st["trades"] else 0
    print(f"🥇 {sym:<12} | Net PnL: +${st['pnl']:<6.2f} | İşlem: {st['trades']:<2} | Win Rate: %{wr:<4.1f}")

print("\n--- EN ÇOK KAYBETTİREN TOKSİK TAHTALAR ---")
sorted_losers = sorted(asset_stats.items(), key=lambda x: x[1]["pnl"])
for sym, st in sorted_losers[:8]:
    wr = (st["wins"] / st["trades"] * 100) if st["trades"] else 0
    print(f"🩸 {sym:<12} | Net PnL: -${abs(st['pnl']):<6.2f} | İşlem: {st['trades']:<2} | Win Rate: %{wr:<4.1f}")

# Çıkış Nedenleri
reasons = {}
for t in trades:
    r = getattr(t, "exit_reason", getattr(t, "lesson_learned", "BİLİNMİYOR"))
    reasons[r] = reasons.get(r, 0) + 1

print("\n--- ÇIKIŞ NEDENLERİ DAĞILIMI ---")
for r, count in sorted(reasons.items(), key=lambda x: x[1], reverse=True)[:6]:
    print(f"• {r}: {count} adet")
