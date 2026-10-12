import urllib.request
import json
import sys
import time
import math

sys.stdout.reconfigure(encoding='utf-8')

# 1. Fetch 1d klines for STXUSDT (last 15 days)
url_daily = "https://api.binance.com/api/v3/klines?symbol=STXUSDT&interval=1d&limit=15"
req_d = urllib.request.Request(url_daily, headers={"User-Agent": "Mozilla/5.0"})
daily_klines = []
try:
    with urllib.request.urlopen(req_d, timeout=5) as resp:
        daily_klines = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("Daily klines error:", e)

# 2. Fetch 4h klines for STXUSDT (last 30 bars ~ 5 days)
url_4h = "https://api.binance.com/api/v3/klines?symbol=STXUSDT&interval=4h&limit=30"
req_4h = urllib.request.Request(url_4h, headers={"User-Agent": "Mozilla/5.0"})
klines_4h = []
try:
    with urllib.request.urlopen(req_4h, timeout=5) as resp:
        klines_4h = json.loads(resp.read().decode("utf-8"))
except Exception as e:
    print("4h klines error:", e)

print("=== STX 15-DAY DAILY CANDLES & VOLATILITY CONTRACTION ===")
daily_data = []
for k in daily_klines:
    # [open_time, open, high, low, close, volume, ...]
    d_str = time.strftime("%Y-%m-%d", time.gmtime(k[0]/1000))
    o, h, l, c, v = float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])
    rng_pct = ((h - l) / l) * 100
    chg_pct = ((c - o) / o) * 100
    daily_data.append({
        "date": d_str,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "range_pct": round(rng_pct, 2),
        "change_pct": round(chg_pct, 2),
        "vol": round(v, 0)
    })
    print(f"{d_str} | O:{o:.4f} H:{h:.4f} L:{l:.4f} C:{c:.4f} | Günlük Aralık: %{rng_pct:.2f} | Değişim: %{chg_pct:+.2f} | Hacim: {v:,.0f}")

# Calculate averages for compression phase (days 1 to 10) vs breakout day
if len(daily_data) >= 11:
    comp_phase = daily_data[-11:-1]
    breakout_day = daily_data[-1]
    
    avg_comp_rng = sum(d["range_pct"] for d in comp_phase) / len(comp_phase)
    avg_comp_vol = sum(d["vol"] for d in comp_phase) / len(comp_phase)
    
    print("\n=== SIKIŞMA (COMPRESSION) VS PATLAMA (BREAKOUT) İSTATİSTİKLERİ ===")
    print(f"10 Günlük Ortalama Günlük Dalgalanma Aralığı: %{avg_comp_rng:.2f}")
    print(f"10 Günlük Ortalama Günlük Hacim: {avg_comp_vol:,.0f}")
    print(f"Patlama Günü Aralığı: %{breakout_day['range_pct']:.2f} ({breakout_day['range_pct']/avg_comp_rng:.2f}x Genişleme!)")
    print(f"Patlama Günü Hacmi: {breakout_day['vol']:,.0f} ({breakout_day['vol']/avg_comp_vol:.2f}x Hacim Patlaması!)")
    print(f"Sıkışma Tabanı: {min(d['low'] for d in comp_phase):.4f} - Tavanı: {max(d['high'] for d in comp_phase):.4f}")
