import subprocess
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-summary && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/shadow-active && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/darwin-podium-audit"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
parts = res.stdout.split("---DIVIDER---")

if len(parts) >= 3:
    try:
        summary = json.loads(parts[0].strip())
        active = json.loads(parts[1].strip())
        podium = json.loads(parts[2].strip())
        
        print("=== SHADOW SUMMARY ===")
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        
        print("\n=== SHADOW ACTIVE COUNT ===")
        print(f"Total active: {len(active.get('active_shadows', []))}")
        # Print first 5 active
        for pos in active.get('active_shadows', [])[:5]:
            print(f"Symbol: {pos.get('symbol')}, Entry: {pos.get('entry_price')}, Current: {pos.get('current_price')}, PnL: {pos.get('unrealized_pnl_pct')}%, Status: {pos.get('status')}")
            
        print("\n=== PODIUM AUDIT ===")
        print(json.dumps(podium, indent=2, ensure_ascii=False))
        
    except Exception as e:
        print("Parse error:", e)
        print("STDOUT:", res.stdout)
else:
    print("Execution output:")
    print("STDOUT:", res.stdout)
    print("STDERR:", res.stderr)
