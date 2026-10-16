import requests

try:
    r = requests.get('http://127.0.0.1:8000/api/market/live-matrix', timeout=10).json()
    grouped = r.get('grouped', {})
    for m, items in grouped.items():
        print(f"\n=================== {m} (TOP 8) ===================")
        for it in items[:8]:
            sym = it.get('symbol')
            rank = it.get('rank_index')
            phase = it.get('momentum_phase')
            tier = it.get('tier')
            conf = it.get('confidence_score') or 0.0
            chg = it.get('change_pct') or 0.0
            rsi = it.get('rsi')
            vr = it.get('volume_ratio')
            cmf = it.get('cmf')
            xr = it.get('xray_ratio')
            gate = it.get('decision_gate')
            ready = it.get('entry_ready')
            persist = it.get('persist_s')
            runway = it.get('runway_real')
            reason = (it.get('reason') or '')[:75]
            
            ready_str = f"⏱️HAZIR({int(persist or 0)}s)" if ready else ""
            print(f"#{rank:<2} {sym:<10} | {phase:<17} | Tier:{tier} | Conf:%{conf:<4.1f} | Chg:%{chg:<+5.2f} | RSI:{rsi} | Vol:{vr}x | CMF:{cmf} | XR:{xr} | Gate:{gate} | {ready_str} | {reason}")
except Exception as e:
    print(f"Hata: {e}")
