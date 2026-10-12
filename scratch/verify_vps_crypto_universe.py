import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=cd /home/ASUS/tradingview-webhook-bot && .venv/bin/python -c \"import json; from services.data_ingestion.asset_universe_manager import asset_universe_manager; t = asset_universe_manager.get_active_tickers(); print(json.dumps({'count': len(t['CRYPTO']), 'list': t['CRYPTO']}, indent=2))\""
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
print(res.stdout)
if res.stderr:
    print("STDERR:", res.stderr)
