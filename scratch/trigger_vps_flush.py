import subprocess
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=/home/ASUS/tradingview-webhook-bot/.venv/bin/python -c \"import requests; r = requests.get('http://127.0.0.1:8000/api/analytics/shadow-flush-stale', params={'min_hours': 2.0, 'max_pnl_abs': 0.01}); print(r.text)\""
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
print(res.stdout)
if res.stderr:
    print("STDERR:", res.stderr)
