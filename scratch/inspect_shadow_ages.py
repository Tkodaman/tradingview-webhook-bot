import subprocess
import json
import sys
from datetime import datetime, timezone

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
    now = datetime.now(timezone.utc)
    
    stale_count = 0
    recent_count = 0
    zero_pnl_count = 0
    
    print(f"Toplam aktif gölge: {len(active)}")
    for p in active:
        opened_str = p.get("opened_at", "")
        pnl = float(p.get("unrealized_pnl_pct", 0) or 0)
        try:
            if "UTC" in opened_str:
                opened_dt = datetime.strptime(opened_str.replace(" UTC", ""), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            else:
                opened_dt = datetime.fromisoformat(opened_str)
            age_hours = (now - opened_dt).total_seconds() / 3600.0
        except Exception:
            age_hours = 999.0
            
        if abs(pnl) < 0.05:
            zero_pnl_count += 1
            if age_hours > 24:
                stale_count += 1
        else:
            recent_count += 1
            
    print(f"0% PnL olanlar: {zero_pnl_count}")
    print(f"24 saatten eski ve 0% kımıldamayan (zombi): {stale_count}")
except Exception as e:
    print("Hata:", e)
