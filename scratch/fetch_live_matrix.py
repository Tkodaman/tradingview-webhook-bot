import subprocess
import json
import requests

def get_vps_matrix():
    cmd = [
        "gcloud.cmd", "compute", "ssh", "instance-20261003-182635",
        "--zone=europe-west4-a", "--project=tolgakodaman", "--tunnel-through-iap",
        "--command=curl -s http://localhost:8000/api/matrix"
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        raw = res.stdout.strip()
        # Find json start
        idx = raw.find('{')
        if idx != -1:
            data = json.loads(raw[idx:])
            return data
    except Exception as e:
        print("VPS fetch error:", e)
    return None

def main():
    data = get_vps_matrix()
    if not data or 'grouped' not in data:
        print("Could not get data from VPS, querying Binance directly...")
        return
    
    crypto = data['grouped'].get('CRYPTO', [])
    print(f"Total Crypto in Matrix: {len(crypto)}\n")
    for i, c in enumerate(crypto, 1):
        sym = c.get('symbol')
        price = c.get('price')
        chg = c.get('change_pct')
        vol = c.get('volume_ratio')
        rsi = c.get('rsi')
        conf = c.get('confidence_score')
        dec = c.get('decision')
        badge = c.get('badge')
        reason = c.get('reason')
        phase = c.get('momentum_phase')
        tier = c.get('tier')
        print(f"#{i:02d} | {sym:<18} | Fiyat: {price:<10} | 24h: {chg:>+6.2f}% | Vol: {vol:>4.1f}x | RSI: {rsi} | Güven: %{conf} | Sinyal: {dec} | Rozet: {badge} | Faz: {phase}")

if __name__ == '__main__':
    main()
