import urllib.request
import json
import sys

sys.stdout.reconfigure(encoding='utf-8')

# Calculate exact Pivot Points & Fibonacci Extensions for STXUSDT
high = 0.4262
low = 0.3779
close = 0.4249

# Pivot Point
pp = (high + low + close) / 3
r1 = (2 * pp) - low
s1 = (2 * pp) - high
r2 = pp + (high - low)
r3 = high + 2 * (pp - low)

# Fib extensions from 0.3779 to 0.4262
diff = high - low
fib_1272 = high + 0.272 * diff
fib_1618 = high + 0.618 * diff

# Usd to Try conversion from BtcTurk
usdt_try = 20.917 / 0.4226  # ~49.5 TRY/USDT

print(f"Pivot Point (PP): {pp:.4f} (${pp*usdt_try:.2f} TL)")
print(f"R1 Resistance: {r1:.4f} (${r1*usdt_try:.2f} TL)")
print(f"Fib 1.272 Ext: {fib_1272:.4f} (${fib_1272*usdt_try:.2f} TL)")
print(f"R2 Resistance / Fib 1.618: {r2:.4f} (${r2*usdt_try:.2f} TL) / {fib_1618:.4f} (${fib_1618*usdt_try:.2f} TL)")
print(f"Support 1 (S1): {s1:.4f} (${s1*usdt_try:.2f} TL)")
