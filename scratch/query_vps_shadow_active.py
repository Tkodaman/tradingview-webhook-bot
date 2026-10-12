import subprocess
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-active"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
try:
    data = json.loads(res.stdout)
    active = data.get("active_shadows", [])
    print(f"Toplam Açık Gölge Pozisyon Sayısı: {len(active)}")
    
    # Sort by unrealized_pnl_pct descending
    sorted_pos = sorted(active, key=lambda x: float(x.get('unrealized_pnl_pct', 0)), reverse=True)
    
    print("\n🟢 EN ÇOK KÂRDA OLAN İLK 10 GÖLGE POZİSYON:")
    for p in sorted_pos[:10]:
        print(f"  {p.get('symbol'):<12} | Giriş: {p.get('entry_price'):<10} | Anlık: {p.get('current_price'):<10} | PnL: %{p.get('unrealized_pnl_pct'):<6} | TP: {p.get('take_profit_price')} | SL: {p.get('stop_loss_price')}")
        
    print("\n🔴 EN ÇOK GERİDE OLAN İLK 10 GÖLGE POZİSYON:")
    for p in sorted_pos[-10:]:
        print(f"  {p.get('symbol'):<12} | Giriş: {p.get('entry_price'):<10} | Anlık: {p.get('current_price'):<10} | PnL: %{p.get('unrealized_pnl_pct'):<6} | TP: {p.get('take_profit_price')} | SL: {p.get('stop_loss_price')}")
        
    pnl_list = [float(x.get('unrealized_pnl_pct', 0)) for x in active]
    pos_count = len([x for x in pnl_list if x > 0])
    neg_count = len([x for x in pnl_list if x < 0])
    zero_count = len([x for x in pnl_list if x == 0])
    avg_pnl = sum(pnl_list) / len(pnl_list) if pnl_list else 0
    
    print(f"\nGENEL DURUM:")
    print(f"  Kârda olanlar: {pos_count}")
    print(f"  Zararda olanlar: {neg_count}")
    print(f"  Başa baş (0%): {zero_count}")
    print(f"  Ortalama PnL: %{avg_pnl:.2f}")

except Exception as e:
    print("Error:", e)
    print("STDOUT:", res.stdout[:500])
    print("STDERR:", res.stderr)
