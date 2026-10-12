import subprocess
import json
import time
import sys

sys.stdout.reconfigure(encoding='utf-8')

# 1. Read 90m baseline
try:
    with open("scratch/shadow_90m_test_baseline.json", "r", encoding="utf-8") as f:
        baseline = json.load(f)
except Exception as e:
    baseline = {}

# 2. Fetch live data after 90m
cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-active && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/shadow-summary && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/regime-council && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/darwin-stance"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
parts = res.stdout.split("---DIVIDER---")

post_90m = {
    "end_timestamp": time.time(),
    "end_time_str": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
    "duration_minutes": round((time.time() - baseline.get("start_timestamp", time.time())) / 60, 1),
    "active_positions_count": 0,
    "pnl_distribution": {},
    "closed_stats": {},
    "delta": {},
    "council_verdict": {},
    "darwin_mutations": []
}

if len(parts) >= 4:
    try:
        active_data = json.loads(parts[0].strip())
        summary_data = json.loads(parts[1].strip())
        council_data = json.loads(parts[2].strip())
        darwin_data = json.loads(parts[3].strip())
        
        active = active_data.get("active_shadows", [])
        post_90m["active_positions_count"] = len(active)
        
        pnls = [float(p.get("unrealized_pnl_pct", 0) or 0) for p in active]
        pos = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) > 0]
        neg = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) < 0]
        zero = [p for p in active if float(p.get("unrealized_pnl_pct", 0) or 0) == 0]
        
        sorted_p = sorted(active, key=lambda x: float(x.get("unrealized_pnl_pct", 0) or 0), reverse=True)
        
        post_90m["pnl_distribution"] = {
            "wins": len(pos),
            "losses": len(neg),
            "neutrals": len(zero),
            "win_rate_active": round(len(pos) / len(active) * 100, 1) if active else 0,
            "avg_pnl_pct": round(sum(pnls) / len(pnls), 3) if pnls else 0
        }
        
        post_90m["top_gainers"] = [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"]} for x in sorted_p[:8]]
        post_90m["top_losers"] = [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"]} for x in sorted_p[-8:]]
        
        post_90m["closed_stats"] = summary_data.get("stats", {})
        post_90m["council_verdict"] = council_data.get("consensus", {})
        post_90m["darwin_mutations"] = darwin_data.get("learned_mutations", [])
        
        # Calculate Deltas
        b_dist = baseline.get("pnl_distribution", {})
        post_90m["delta"] = {
            "active_count_diff": post_90m["active_positions_count"] - baseline.get("active_positions_count", 0),
            "win_count_diff": post_90m["pnl_distribution"]["wins"] - b_dist.get("wins", 0),
            "loss_count_diff": post_90m["pnl_distribution"]["losses"] - b_dist.get("losses", 0),
            "win_rate_diff_pct": round(post_90m["pnl_distribution"]["win_rate_active"] - b_dist.get("win_rate_active", 0), 2),
            "avg_pnl_diff_pct": round(post_90m["pnl_distribution"]["avg_pnl_pct"] - b_dist.get("avg_pnl_pct", 0), 3),
            "new_closed_trades": post_90m["closed_stats"].get("total_trades", 0) - baseline.get("closed_trades_count", 0)
        }
        
        with open("scratch/shadow_90m_test_post.json", "w", encoding="utf-8") as f:
            json.dump(post_90m, f, indent=2, ensure_ascii=False)
            
        print("=== 90 DAKİKALIK TEST SONUÇLARI DEĞERLENDİRİLDİ ===")
        print(f"Toplam Test Süresi: {post_90m['duration_minutes']} dakika")
        print("Deltalar:", json.dumps(post_90m["delta"], indent=2))
        print("Güncel Dağılım:", json.dumps(post_90m["pnl_distribution"], indent=2))
        print("En Çok Kazandıranlar:", [x["sym"] + f" (%{x['pnl']})" for x in post_90m["top_gainers"][:5]])
        
    except Exception as e:
        print("Parse error:", e)
        print("Raw output:", res.stdout[:500])
else:
    print("Execution output error:")
    print("STDOUT:", res.stdout)
    print("STDERR:", res.stderr)
