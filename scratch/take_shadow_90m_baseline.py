import subprocess
import json
import time
import sys

sys.stdout.reconfigure(encoding='utf-8')

# Script to take comprehensive 90-minute baseline snapshot from VPS
cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-active && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/shadow-summary && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/regime-council"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
parts = res.stdout.split("---DIVIDER---")

baseline_90m = {
    "start_timestamp": time.time(),
    "start_time_str": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
    "test_duration_minutes": 90,
    "active_positions_count": 0,
    "pnl_distribution": {},
    "closed_trades_count": 0,
    "closed_stats": {},
    "top_gainers": [],
    "top_losers": [],
    "active_positions": [],
    "council_verdict": {}
}

if len(parts) >= 3:
    try:
        active_data = json.loads(parts[0].strip())
        summary_data = json.loads(parts[1].strip())
        council_data = json.loads(parts[2].strip())
        
        active = active_data.get("active_shadows", [])
        baseline_90m["active_positions_count"] = len(active)
        baseline_90m["active_positions"] = [
            {
                "symbol": p.get("symbol"),
                "entry_price": p.get("entry_price"),
                "current_price": p.get("current_price"),
                "pnl_pct": p.get("unrealized_pnl_pct"),
                "status": p.get("status"),
                "tp": p.get("target_profit_price"),
                "sl": p.get("stop_loss_price")
            }
            for p in active
        ]
        
        pnls = [float(p.get("unrealized_pnl_pct", 0) or 0) for p in active]
        pos = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) > 0]
        neg = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) < 0]
        zero = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) == 0]
        
        sorted_p = sorted(active, key=lambda x: float(x.get("unrealized_pnl_pct", 0) or 0), reverse=True)
        
        baseline_90m["pnl_distribution"] = {
            "wins": len(pos),
            "losses": len(neg),
            "neutrals": len(zero),
            "win_rate_active": round(len(pos) / len(active) * 100, 1) if active else 0,
            "avg_pnl_pct": round(sum(pnls) / len(pnls), 3) if pnls else 0
        }
        baseline_90m["top_gainers"] = [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"]} for x in sorted_p[:8]]
        baseline_90m["top_losers"] = [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"]} for x in sorted_p[-8:]]
        
        baseline_90m["closed_trades_count"] = summary_data.get("stats", {}).get("total_trades", 0)
        baseline_90m["closed_stats"] = summary_data.get("stats", {})
        baseline_90m["council_verdict"] = council_data.get("consensus", {})
        
        with open("scratch/shadow_90m_test_baseline.json", "w", encoding="utf-8") as f:
            json.dump(baseline_90m, f, indent=2, ensure_ascii=False)
            
        print("=== 90 DAKİKALIK TEST BAŞLANGIÇ REFERANSI (BASELINE) ALINDI ===")
        print(f"Başlangıç Saati: {baseline_90m['start_time_str']}")
        print(f"Toplam Açık Pozisyon: {baseline_90m['active_positions_count']}")
        print(json.dumps(baseline_90m["pnl_distribution"], indent=2))
        print("Lider Kârlar:", [x["sym"] + f" (%{x['pnl']})" for x in baseline_90m["top_gainers"][:5]])
        
    except Exception as e:
        print("Parse error:", e)
        print("Raw output:", res.stdout[:500])
else:
    print("Execution output error:")
    print("STDOUT:", res.stdout)
    print("STDERR:", res.stderr)
