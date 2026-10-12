import subprocess
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/whale-wick-radar && echo '---DIVIDER---' && curl -s http://127.0.0.1:8000/api/analytics/darwin-stance"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
parts = res.stdout.split("---DIVIDER---")

if len(parts) >= 2:
    try:
        wick = json.loads(parts[0].strip())
        stance = json.loads(parts[1].strip())
        
        print("==================================================")
        print("🐋 VPS BALİNA İĞNESİ & LİKİDASYON RADARI (CANLI)")
        print("==================================================")
        print(f"Çöküş/Panik Rejimi: {wick.get('is_panic_regime')}")
        print(f"Panik Skoru: {wick.get('panic_score')}")
        print(f"Piyasa Kanama Oranı: %{wick.get('bleeding_ratio')}")
        print(f"Ağır Düşüş Sayısı: {wick.get('heavy_drop_count')}")
        print(f"Ortalama Balina İğnesi Boyu: %{wick.get('avg_needle_depth_pct')}")
        print(f"Ortalama Taban Tepkisi: %{wick.get('avg_rebound_pct')}")
        print(f"Maksimum İğne: {wick.get('max_needle_asset', {}).get('symbol')} (%{wick.get('max_needle_asset', {}).get('daily_needle_depth_pct')})")
        print(f"Aktif Düşen Bıçak Sayısı: {wick.get('falling_knives_count')}")
        print(f"Özet: {wick.get('summary')}")
        print(f"Defans Hükmü: {wick.get('defense_verdict')}")
        
        print("\n==================================================")
        print("🧬 VPS DARWIN DURUŞU & ÇÖKÜŞ ÖĞRENİMİ (CANLI)")
        print("==================================================")
        print(f"Aktif Duruş: {stance.get('active_stance')} ({stance.get('stance_label')})")
        print(f"Piyasa Rejimi: {stance.get('market_regime')}")
        print(f"Nakit Koruma Kalkanı: {stance.get('cash_preservation_active')}")
        print(f"Kümülatif Tecrübe Sayısı: {stance.get('cumulative_trades_count')}")
        print(f"Öğrenilen Çöküş Mutasyonları:")
        for m in stance.get("learned_mutations", []):
            print(f"  * {m.get('rule')}: {m.get('action')}")
            
    except Exception as e:
        print("Parse error:", e)
        print("Raw output:", res.stdout)
else:
    print("Execution output error:")
    print("STDOUT:", res.stdout)
    print("STDERR:", res.stderr)
