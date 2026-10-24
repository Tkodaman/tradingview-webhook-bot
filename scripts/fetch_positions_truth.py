import subprocess
import base64

remote_code = '''
import requests
import json

def get(path):
    try:
        r = requests.get(f"http://localhost:8000{path}", timeout=10)
        return r.json()
    except Exception as e:
        return {"error": str(e)}

pos = get("/api/positions/active")
truth = get("/api/engine/system-truth")

print("=== ACTIVE POSITIONS ===")
print(json.dumps(pos, indent=2))

print("\\n=== SYSTEM TRUTH ===")
print(json.dumps(truth, indent=2))
'''

b64 = base64.b64encode(remote_code.encode('utf-8')).decode('utf-8')
bash_cmd = f"echo {b64} | base64 -d > /tmp/check_positions.py && cd /home/ASUS/tradingview-webhook-bot && .venv/bin/python /tmp/check_positions.py"

ssh_cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a",
    "--project=tolgakodaman",
    "--tunnel-through-iap",
    f"--command={bash_cmd}"
]

p = subprocess.run(ssh_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
with open("positions_truth_results.txt", "w", encoding="utf-8") as f:
    f.write(p.stdout)
    if p.stderr:
        f.write("\nSTDERR:\n" + p.stderr)

print("Saved to positions_truth_results.txt")
