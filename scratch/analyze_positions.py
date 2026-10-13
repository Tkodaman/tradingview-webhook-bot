import requests
import json

def analyze(symbol):
    # 15m
    r15 = requests.get(f'https://api.binance.com/api/v3/klines?symbol={symbol}&interval=15m&limit=60', timeout=5).json()
    closes15 = [float(k[4]) for k in r15]
    highs15 = [float(k[2]) for k in r15]
    lows15 = [float(k[3]) for k in r15]
    volumes15 = [float(k[5]) for k in r15]

    # 1h
    r1h = requests.get(f'https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1h&limit=50', timeout=5).json()
    closes1h = [float(k[4]) for k in r1h]
    highs1h = [float(k[2]) for k in r1h]
    lows1h = [float(k[3]) for k in r1h]

    # 4h
    r4h = requests.get(f'https://api.binance.com/api/v3/klines?symbol={symbol}&interval=4h&limit=50', timeout=5).json()
    closes4h = [float(k[4]) for k in r4h]

    cur_price = closes15[-1]

    def calc_ema(arr, span):
        alpha = 2 / (span + 1)
        val = arr[0]
        for x in arr[1:]:
            val = alpha * x + (1 - alpha) * val
        return val

    ema9_15 = calc_ema(closes15, 9)
    ema21_15 = calc_ema(closes15, 21)
    ema50_15 = calc_ema(closes15, 50)
    ema20_1h = calc_ema(closes1h, 20)
    ema50_1h = calc_ema(closes1h, 50)

    # ATR 14 1h
    tr_list = []
    for i in range(1, len(closes1h)):
        tr = max(highs1h[i] - lows1h[i], abs(highs1h[i] - closes1h[i-1]), abs(lows1h[i] - closes1h[i-1]))
        tr_list.append(tr)
    atr1h = sum(tr_list[-14:]) / 14 if len(tr_list) >= 14 else tr_list[-1]

    # Support / Resistance
    recent_low_1h = min(lows1h[-15:])
    recent_high_1h = max(highs1h[-15:])

    # TP / SL Levels based on ATR & Key Structure
    # Conservatively:
    sl_price = cur_price - (atr1h * 1.5)
    tp1_price = cur_price + (cur_price * 0.035)  # +3.5%
    tp2_price = cur_price + (cur_price * 0.055)  # +5.5%
    tp3_price = cur_price + (cur_price * 0.085)  # +8.5%

    return {
        'symbol': symbol,
        'current_price': cur_price,
        'ema9_15m': ema9_15,
        'ema21_15m': ema21_15,
        'ema50_15m': ema50_15,
        'ema20_1h': ema20_1h,
        'ema50_1h': ema50_1h,
        'atr1h': atr1h,
        'atr1h_pct': (atr1h / cur_price) * 100,
        'support_structure': recent_low_1h,
        'resistance_structure': recent_high_1h,
        'tp1': tp1_price,
        'tp2': tp2_price,
        'tp3': tp3_price,
        'suggested_sl': sl_price,
        'sl_pct': ((cur_price - sl_price) / cur_price) * 100
    }

for s in ['CRVUSDT', 'STRKUSDT']:
    res = analyze(s)
    print(f"================== {s} ==================")
    print(f"Anlık Fiyat: {res['current_price']}")
    print(f"15m Trend: EMA9={res['ema9_15m']:.5f}, EMA21={res['ema21_15m']:.5f}, EMA50={res['ema50_15m']:.5f}")
    print(f"1h Trend: EMA20={res['ema20_1h']:.5f}, EMA50={res['ema50_1h']:.5f}")
    print(f"1h ATR: {res['atr1h']:.5f} (%{res['atr1h_pct']:.2f})")
    print(f"Yerel Destek: {res['support_structure']:.5f} | Yerel Direnç: {res['resistance_structure']:.5f}")
    print(f"Önerilen SL: {res['suggested_sl']:.5f} (-%{res['sl_pct']:.2f})")
    print(f"Hedef TP1 (+%3.5): {res['tp1']:.5f}")
    print(f"Hedef TP2 (+%5.5): {res['tp2']:.5f}")
    print(f"Hedef TP3 (+%8.5): {res['tp3']:.5f}")
    print()
