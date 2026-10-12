import requests
r = requests.get('http://127.0.0.1:8000/api/market-matrix').json()
crypto = r.get('grouped', {}).get('CRYPTO', [])[:10]
for i, c in enumerate(crypto):
    sym = c.get('symbol')
    conf = c.get('confidence_score')
    chg = c.get('change_pct')
    phase = c.get('momentum_phase')
    reason = (c.get('reason') or '')[:60]
    print(f"#{i+1:2d} | {sym:10s} | Conf: %{conf:4.1f} | Chg: %{chg:+5.2f} | Phase: {phase} | {reason}")
