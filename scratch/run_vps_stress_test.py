import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=cd /home/ASUS/tradingview-webhook-bot && source .venv/bin/activate && python scripts/test_regime_matrix_stress.py"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
print(res.stdout)
if res.stderr:
    print("STDERR:", res.stderr)
