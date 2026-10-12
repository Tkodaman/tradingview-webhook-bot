import subprocess
import json
import time
import sys

sys.stdout.reconfigure(encoding='utf-8')

# 1. Read baseline
try:
    with open("scratch/shadow_test_baseline.json", "r", encoding="utf-8") as f:
        baseline = json.load(f)
except Exception as e:
    baseline = {}

# 2. Fetch live data after test
cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-active && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/regime-council"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
parts = res.stdout.split("---DIVIDER---")

post_test = {
    "timestamp": time.time(),
    "time_str": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
    "total_positions": 0,
    "pnl_distribution": {},
    "stx_status": {},
    "delta": {},
    "council_verdict": {}
}

if len(parts) >= 2:
    try:
        active_data = json.loads(parts[0].strip())
        council_data = json.loads(parts[1].strip())
        
        active = active_data.get("active_shadows", [])
        post_test["total_positions"] = len(active)
        
        pnls = [float(p.get("unrealized_pnl_pct", 0) or 0) for p in active]
        pos = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) > 0]
        neg = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) < 0]
        zero = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) == 0]
        
        post_test["pnl_distribution"] = {
            "wins": len(pos),
            "losses": len(neg),
            "neutrals": len(zero),
            "win_rate_active": round(len(pos) / len(active) * 100, 1) if active else 0,
            "avg_pnl_pct": round(sum(pnls) / len(pnls), 3) if pnls else 0
        }
        
        for p in active:
            if "STX" in p.get("symbol", ""):
                post_test["stx_status"] = p
                break
                
        post_test["council_verdict"] = council_data.get("consensus", {})
        
        # Calculate Delta
        b_pnl = baseline.get("pnl_distribution", {})
        post_test["delta"] = {
            "win_count_diff": post_test["pnl_distribution"]["wins"] - b_pnl.get("wins", 0),
            "loss_count_diff": post_test["pnl_distribution"]["losses"] - b_pnl.get("losses", 0),
            "win_rate_diff_pct": round(post_test["pnl_distribution"]["win_rate_active"] - b_pnl.get("win_rate_active", 0), 2),
            "avg_pnl_diff_pct": round(post_test["pnl_distribution"]["avg_pnl_pct"] - b_pnl.get("avg_pnl_pct", 0), 3),
            "stx_pnl_diff": round(float(post_test["stx_status"].get("unrealized_pnl_pct", 0)) - float(baseline.get("stx_status", {}).get("unrealized_pnl_pct", 0)), 2)
        }
        
        with open("scratch/shadow_test_post.json", "w", encoding="utf-8") as f:
            json.dump(post_test, f, indent=2, ensure_ascii=False)
            
        print("=== 1.45 DK TEST SONUCU (POST-TEST) ===")
        print(json.dumps(post_test["delta"], indent=2))
        print("Mevcut Dağılım:", json.dumps(post_test["pnl_distribution"]))
        print("STX Son Durum: PnL %", post_test["stx_status"].get("unrealized_pnl_pct"))
        
    except Exception as e:
        print("Post-test error:", e)
        print("Raw output:", res.stdout[:500])
