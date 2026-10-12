import urllib.request
import json
import sys
import time
import math

sys.stdout.reconfigure(encoding='utf-8')

def fetch_klines(symbol, interval, limit=20):
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Error fetching {interval} klines: {e}")
        return []

def fetch_depth(symbol):
    url = f"https://api.binance.com/api/v3/depth?symbol={symbol}&limit=50"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"bids": [], "asks": []}

daily_raw = fetch_klines("FETUSDT", "1d", 20)
h4_raw = fetch_klines("FETUSDT", "4h", 30)
h1_raw = fetch_klines("FETUSDT", "1h", 24)
depth = fetch_depth("FETUSDT")

print("=================================================================")
print("          FET (FETUSDT) ALGORİTMİK DERİN ANALİZ RAPORU          ")
print("=================================================================")

# Process Daily Klines
daily = []
for k in daily_raw:
    d_str = time.strftime("%Y-%m-%d", time.gmtime(k[0]/1000))
    o, h, l, c, v = float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])
    rng_pct = ((h - l) / l) * 100
    chg_pct = ((c - o) / o) * 100
    daily.append({"date": d_str, "open": o, "high": h, "low": l, "close": c, "range_pct": rng_pct, "chg_pct": chg_pct, "vol": v})

print("\n--- GÜNLÜK MUMLAR (SON 15 GÜN) ---")
for d in daily[-15:]:
    print(f"{d['date']} | O:{d['open']:.4f} H:{d['high']:.4f} L:{d['low']:.4f} C:{d['close']:.4f} | Dalgalanma: %{d['range_pct']:.2f} | Değişim: %{d['chg_pct']:+.2f} | Hacim: {d['vol']:,.0f}")

# Calculate EMAs and RSI on Daily closes
closes = [d["close"] for d in daily]
def calc_ema(prices, period):
    if len(prices) < period:
        return None
    k = 2 / (period + 1)
    ema = prices[0]
    for p in prices[1:]:
        ema = (p * k) + (ema * (1 - k))
    return ema

ema9 = calc_ema(closes, 9)
ema21 = calc_ema(closes, 21) if len(closes) >= 21 else calc_ema(closes, len(closes))

# RSI 14
gains, losses = [], []
for i in range(1, len(closes)):
    diff = closes[i] - closes[i-1]
    gains.append(max(0, diff))
    losses.append(max(0, -diff))
if len(gains) >= 14:
    avg_gain = sum(gains[-14:]) / 14
    avg_loss = sum(losses[-14:]) / 14
    rs = avg_gain / (avg_loss + 1e-9)
    rsi14 = 100 - (100 / (1 + rs))
else:
    rsi14 = 50.0

# VCP Metrics for FET over last 10 days
comp_phase = daily[-11:-1] if len(daily) >= 11 else daily[:-1]
curr_day = daily[-1]

avg_comp_rng = sum(d["range_pct"] for d in comp_phase) / len(comp_phase)
avg_comp_vol = sum(d["vol"] for d in comp_phase) / len(comp_phase)
box_low = min(d["low"] for d in comp_phase)
box_high = max(d["high"] for d in comp_phase)

print("\n--- VCP (DARALMA & SIKIŞMA) KARŞILAŞTIRMASI ---")
print(f"Son 10 Gün Ortalama Günlük Dalgalanma: %{avg_comp_rng:.2f}")
print(f"Bugünkü Dalgalanma: %{curr_day['range_pct']:.2f}")
print(f"10 Günlük Hacim Ortalaması: {avg_comp_vol:,.0f} FET")
print(f"Bugünkü Hacim: {curr_day['vol']:,.0f} FET (Oran: {curr_day['vol']/avg_comp_vol:.2f}x)")
print(f"Sıkışma Kutusu Tabanı: {box_low:.4f} $ | Tavanı: {box_high:.4f} $")
print(f"Anlık Fiyat: {curr_day['close']:.4f} $")
print(f"Kutu İçi Konum: %{((curr_day['close'] - box_low) / (box_high - box_low)) * 100:.1f} (0%=Taban, 100%=Tavan)")

# 4h Trend & Structure
h4_closes = [float(k[4]) for k in h4_raw]
h4_highs = [float(k[2]) for k in h4_raw]
h4_lows = [float(k[3]) for k in h4_raw]

print("\n--- 4 SAATLİK STRÜKTÜR & GÖSTERGELER ---")
print(f"RSI (Günlük): {rsi14:.1f}")
print(f"EMA9: {ema9:.4f} $ | EMA21: {ema21:.4f} $")
print(f"Fiyatın EMA9'a Göre Durumu: {'ÜZERİNDE (BOĞA)' if curr_day['close'] >= ema9 else 'ALTINDA (BASKI ALTINDA)'}")

# Order Book Analysis
bids = depth.get("bids", [])[:20]
asks = depth.get("asks", [])[:20]
total_bid_vol = sum(float(b[1]) for b in bids)
total_ask_vol = sum(float(a[1]) for a in asks)
imbalance = total_bid_vol / (total_ask_vol + 1e-9)

print("\n--- DERİNLİK & TAHTA (ORDER BOOK) BASKISI ---")
print(f"Alış Derinliği (Top 20): {total_bid_vol:,.0f} FET")
print(f"Satış Derinliği (Top 20): {total_ask_vol:,.0f} FET")
print(f"Alış / Satış Güç Oranı (Bid/Ask): {imbalance:.2f}x {'(Alıcılar Baskın)' if imbalance > 1.2 else '(Satıcılar Baskın)' if imbalance < 0.8 else '(Dengeli)'}")
