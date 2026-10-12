import subprocess
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
    "--command=curl -s http://127.0.0.1:8000/api/analytics/shadow-archive"
]

res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
try:
    data = json.loads(res.stdout)
    print("=== LIVE VPS SHADOW ARCHIVE ENDPOINT RESPONSE ===")
    print(json.dumps(data, indent=2, ensure_ascii=False))
except Exception as e:
    print("Error:", e)
    print("STDOUT:", res.stdout)
    print("STDERR:", res.stderr)
