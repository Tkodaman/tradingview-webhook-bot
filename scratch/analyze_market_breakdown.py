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
    
    crypto_pos = [p for p in active if "USDT" in p.get("symbol", "")]
    nasdaq_pos = [p for p in active if "USDT" not in p.get("symbol", "") and not any(p.get("symbol", "").startswith(b) for b in ["THYAO", "ASELS", "GARAN", "KCHOL", "TUPRS", "BIMAS", "AKBNK", "ISCTR", "EREGL", "SAHOL", "SISE", "YKBNK", "PGSUS", "ENKAI", "FROTO", "TOASO", "TCELL", "EKGYO", "KOZAL", "PETKM"])]
    bist_pos = [p for p in active if p not in crypto_pos and p not in nasdaq_pos]
    
    def analyze_group(name, items):
        if not items:
            return {"count": 0}
        pnls = [float(x.get('unrealized_pnl_pct', 0)) for x in items]
        wins = [x for x in items if float(x.get('unrealized_pnl_pct', 0)) > 0]
        losses = [x for x in items if float(x.get('unrealized_pnl_pct', 0)) < 0]
        zeros = [x for x in items if float(x.get('unrealized_pnl_pct', 0)) == 0]
        avg = sum(pnls) / len(pnls)
        sorted_items = sorted(items, key=lambda x: float(x.get('unrealized_pnl_pct', 0)), reverse=True)
        return {
            "name": name,
            "total": len(items),
            "wins": len(wins),
            "losses": len(losses),
            "neutrals": len(zeros),
            "avg_pnl_pct": round(avg, 2),
            "top_3_gainers": [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"]} for x in sorted_items[:3]],
            "bottom_3_losers": [{"sym": x["symbol"], "pnl": x["unrealized_pnl_pct"]} for x in sorted_items[-3:]]
        }
        
    rep_crypto = analyze_group("KRİPTO (40 Dinamik Hedef)", crypto_pos)
    rep_nasdaq = analyze_group("NASDAQ (60 Dinamik Hedef)", nasdaq_pos)
    rep_bist = analyze_group("BIST (20 Dinamik Hedef)", bist_pos)
    
    print("=== DİNAMİK HEDEF LİSTESİ PAZAR ANALİZİ ===")
    print(json.dumps({
        "total_active_shadows": len(active),
        "crypto": rep_crypto,
        "nasdaq": rep_nasdaq,
        "bist": rep_bist
    }, indent=2, ensure_ascii=False))

except Exception as e:
    print("Error:", e)
    print("Raw output:", res.stdout[:400])
