import subprocess
import json
import time
import sys

sys.stdout.reconfigure(encoding='utf-8')

# Script to scrape live VPS shadow arena baseline
cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-active && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/whale-wick-radar && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/darwin-podium-audit"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
parts = res.stdout.split("---DIVIDER---")

baseline = {
    "timestamp": time.time(),
    "time_str": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
    "total_positions": 0,
    "pnl_distribution": {},
    "top_gainers": [],
    "top_losers": [],
    "stx_status": {},
    "podium_candidates": [],
    "regime_metrics": {}
}

if len(parts) >= 3:
    try:
        active_data = json.loads(parts[0].strip())
        wick_data = json.loads(parts[1].strip())
        podium_data = json.loads(parts[2].strip())
        
        active = active_data.get("active_shadows", [])
        baseline["total_positions"] = len(active)
        
        pnls = [float(p.get("unrealized_pnl_pct", 0) or 0) for p in active]
        pos = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) > 0]
        neg = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) < 0]
        zero = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) == 0]
        
        sorted_p = sorted(active, key=lambda x: float(x.get("unrealized_pnl_pct", 0) or 0), reverse=True)
        
        baseline["pnl_distribution"] = {
            "wins": len(pos),
            "losses": len(neg),
            "neutrals": len(zero),
            "win_rate_active": round(len(pos) / len(active) * 100, 1) if active else 0,
            "avg_pnl_pct": round(sum(pnls) / len(pnls), 3) if pnls else 0
        }
        baseline["top_gainers"] = [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"], "entry": x["entry_price"], "cur": x["current_price"]} for x in sorted_p[:5]]
        baseline["top_losers"] = [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"], "entry": x["entry_price"], "cur": x["current_price"]} for x in sorted_p[-5:]]
        
        # Check STX
        for p in active:
            if "STX" in p.get("symbol", ""):
                baseline["stx_status"] = p
                break
                
        baseline["regime_metrics"] = {
            "is_panic": wick_data.get("is_panic_regime"),
            "panic_score": wick_data.get("panic_score"),
            "bleeding_ratio": wick_data.get("bleeding_ratio"),
            "avg_needle_depth": wick_data.get("avg_needle_depth_pct")
        }
        
        baseline["podium_candidates"] = podium_data.get("active_candidates", [])[:4]
        
        with open("scratch/shadow_test_baseline.json", "w", encoding="utf-8") as f:
            json.dump(baseline, f, indent=2, ensure_ascii=False)
            
        print("=== BASELINE SNAPSHOT ALINDI ===")
        print(json.dumps(baseline["pnl_distribution"], indent=2))
        print("Top gainers:", [x["sym"] + f" (%{x['pnl']})" for x in baseline["top_gainers"]])
        print("STX status:", baseline["stx_status"].get("symbol"), f"PnL: %{baseline['stx_status'].get('unrealized_pnl_pct')}")
        
    except Exception as e:
        print("Parse error:", e)
        print("Raw output:", res.stdout[:500])
else:
    print("Execution output error:")
    print("STDOUT:", res.stdout)
    print("STDERR:", res.stderr)
