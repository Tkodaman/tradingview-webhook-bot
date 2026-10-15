import requests

try:
    r = requests.get('http://127.0.0.1:8000/api/market/live-matrix', timeout=10).json()
    crypto = r.get('grouped', {}).get('CRYPTO', [])[:10]
    for i, c in enumerate(crypto):
        sym = c.get('symbol')
        conf = c.get('confidence_score') or 0.0
        chg = c.get('change_pct') or 0.0
        phase = c.get('momentum_phase')
        reason = (c.get('reason') or '')[:60]
        print(f"#{i+1:2d} | {sym:10s} | Conf: %{conf:4.1f} | Chg: %{chg:+5.2f} | Phase: {phase} | {reason}")
except Exception as e:
    print(f"Error querying live-matrix: {e}")
