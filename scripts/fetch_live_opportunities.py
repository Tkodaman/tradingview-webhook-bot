import subprocess
import base64
import sys

remote_code = '''
import requests
import json
import sys

try:
    res = requests.get('http://localhost:8000/api/market/live-matrix', timeout=10)
    data = res.json()
except Exception as e:
    print('Hata:', e)
    sys.exit(1)

grouped = data.get('grouped', {})
print("=== PIYASA CANLI TARAMA VE LIDERLER ===")
for group_name, items in grouped.items():
    print(f"\\n=================== {group_name} ({len(items)} Varlik) ===================")
    ranked = sorted(items, key=lambda x: (float(x.get('confidence_score') or 0), float(x.get('volume_ratio') or 0)), reverse=True)
    for i, a in enumerate(ranked[:8], 1):
        sym = a.get('symbol')
        score = a.get('confidence_score', 0)
        action = a.get('action') or a.get('recommendation', 'HOLD')
        price = a.get('price') or a.get('close', 0)
        rsi = a.get('rsi', 0)
        vol = a.get('volume_ratio') or a.get('volume_surge', 0)
        chg = a.get('change_percent') or a.get('price_change_24h', 0)
        adx = a.get('adx', 0)
        adx_trend = a.get('adx_trend', '')
        regime = a.get('regime', '')
        reason = a.get('reason') or a.get('details', '')
        stop = a.get('stop_loss') or a.get('sl')
        tp = a.get('take_profit') or a.get('tp')
        print(f"{i}. [{sym}] {action} | Skor: {score} | Fiyat: {price} | RSI: {rsi} | Hacim: {vol}x | 24s: {chg}% | ADX: {adx} ({adx_trend}) | Rejim: {regime}")
        if stop or tp:
            print(f"   TP: {tp} | SL: {stop}")
        if reason:
            print(f"   Analiz: {reason}")
'''

b64 = base64.b64encode(remote_code.encode('utf-8')).decode('utf-8')
bash_cmd = f"echo {b64} | base64 -d > /tmp/scan_market.py && cd /home/ASUS/tradingview-webhook-bot && .venv/bin/python /tmp/scan_market.py"

ssh_cmd = [
    "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
    "--zone=europe-west4-a",
    "--project=tolgakodaman",
    "--tunnel-through-iap",
    f"--command={bash_cmd}"
]

p = subprocess.run(ssh_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
with open("market_scan_results.txt", "w", encoding="utf-8") as f:
    f.write(p.stdout)
    if p.stderr:
        f.write("\nSTDERR:\n" + p.stderr)

print("Scan saved to market_scan_results.txt")
